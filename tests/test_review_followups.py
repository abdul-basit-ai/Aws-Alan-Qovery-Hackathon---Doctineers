import io
import os
import tempfile
import threading
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pypdf import PdfReader

from app import anonymization
from app.main import create_app

if __package__:
    from .test_prevention import lab_pdf
else:
    from test_prevention import lab_pdf


DEMO = Path(__file__).resolve().parents[1] / "demo" / "pdfs"
PATIENT = "/api/v1/patient"
DOCTOR = "/api/v1/doctor"
REQUESTS = PATIENT + "/review-requests"
PRIVATE_VALUES = ("claire", "mercier", "private.patient", "14/03/1981", "1981-03-14", "2 81 03 75 111 042 18")


class ReviewFollowupTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"DATA_DIR": directory, "APP_ENV": "development", "APP_API_TOKEN": "worker-only"}))
        self.app = create_app()
        self.patient, self.patient_id = self.account("private.patient", "Claire Mercier", "patient")
        self.doctor, self.doctor_id = self.account("doctor-one", "Dr One", "doctor")
        self.other, self.other_id = self.account("doctor-two", "Dr Two", "doctor")
        profile = self.patient.patch(PATIENT + "/profile", json={"age": 45, "sex": "female", "date_of_birth": "1981-03-14"})
        self.assertEqual(profile.status_code, 200, profile.text)

    def account(self, username, name, role):
        client = self.enterContext(TestClient(self.app))
        result = client.post("/api/v1/auth/signup", json={"username": username, "name": name, "role": role, "password": "demo"})
        self.assertEqual(result.status_code, 201, result.text)
        data = result.json()
        client.headers["X-CSRF-Token"] = data["csrf_token"]
        return client, data["user"]["id"]

    def upload(self, number=None, *, filename=None, data=None, extract=True):
        if number is not None:
            source, = DEMO.glob(f"{number:02d}_*.pdf")
            data = source.read_bytes()
            filename = filename or source.name
        result = self.patient.post(PATIENT + "/documents", files={"file": (filename, data, "application/pdf")})
        self.assertEqual(result.status_code, 201, result.text)
        identifier = result.json()["id"]
        if extract:
            result = self.patient.post(f"{PATIENT}/documents/{identifier}/extract")
            self.assertEqual(result.status_code, 200, result.text)
        return identifier, data

    def inbox(self, doctor):
        result = doctor.get(DOCTOR + "/reviews")
        self.assertEqual(result.status_code, 200, result.text)
        for value in PRIVATE_VALUES:
            self.assertNotIn(value, result.text.lower())
        return result.json()

    def liver(self, doctor):
        case, = (item for item in self.inbox(doctor)["reviews"] if not item["is_history"]
                 and item["recommendation"]["id"] == "liver-fibrosis-fib4")
        return case

    def review_path(self, item):
        return f"{DOCTOR}/patients/{self.patient_id}/reviews/{item['recommendation']['review_key']}"

    def pdf_path(self, document_id):
        return f"{DOCTOR}/patients/{self.patient_id}/documents/{document_id}/file"

    def request(self, doctor, item, message="Could you share the follow-up report?", **kwargs):
        return doctor.post(self.review_path(item) + "/requests",
                           json={"evidence_version": item["recommendation"]["evidence_version"], "message": message}, **kwargs)

    def resolve(self, doctor, item, decision="routine", comment="Evidence reviewed."):
        return doctor.put(self.review_path(item), json={"evidence_version": item["recommendation"]["evidence_version"],
                                                       "decision": decision, "comment": comment})

    def bundle(self, doctor, item):
        return doctor.get(self.review_path(item) + "/documents.zip",
                          params={"evidence_version": item["recommendation"]["evidence_version"]})

    def assert_private_pdf(self, content):
        reader = PdfReader(io.BytesIO(content))
        text = "\n".join(page.extract_text() for page in reader.pages).lower() + str(reader.metadata).lower()
        for private in PRIVATE_VALUES:
            self.assertNotIn(private, text)
        self.assertIn("45 ans", text)
        return text

    def initial_case(self):
        enzymes = self.upload(18, filename="Claire-Mercier-private-report.pdf")
        platelets = self.upload(19)
        return enzymes, platelets, self.liver(self.doctor)

    def test_neutral_doctor_json_pdf_and_complete_bundle_leave_patient_originals_unchanged(self):
        enzymes, platelets, item = self.initial_case()
        self.assertEqual(item["patient"], {"id": self.patient_id, "label": item["patient"]["label"],
                                           "name": item["patient"]["label"], "age": 45, "sex": "female"})
        self.assertTrue(item["patient"]["label"].startswith("Case "))
        self.assertEqual(item["recommendation"]["patient_name"], item["patient"]["label"])
        self.assertEqual({document["id"] for document in item["documents"]}, {enzymes[0], platelets[0]})
        self.assertEqual(item["recommendation"]["context_documents"], [])
        self.assertTrue(all(not document.get("context") for document in item["documents"]))
        for document_id, original in (enzymes, platelets):
            anonymized = self.doctor.get(self.pdf_path(document_id))
            self.assertEqual(anonymized.status_code, 200)
            self.assertNotEqual(anonymized.content, original)
            self.assertIn('inline; filename="Report-', anonymized.headers["content-disposition"])
            self.assertIn("frame-ancestors 'self'", anonymized.headers["content-security-policy"])
            self.assertEqual(anonymized.headers["cache-control"], "no-store")
            self.assert_private_pdf(anonymized.content)
            self.assertEqual(self.patient.get(f"{PATIENT}/documents/{document_id}/file").content, original)
        bundle = self.bundle(self.doctor, item)
        self.assertEqual(bundle.status_code, 200)
        self.assertIn("application/zip", bundle.headers["content-type"])
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
            self.assertEqual(set(archive.namelist()), {document["filename"] for document in item["documents"]})
            joined = " ".join(self.assert_private_pdf(archive.read(name)) for name in archive.namelist())
            self.assertIn("asat", joined)
            self.assertIn("plaquettes", joined)
        with patch("app.clinical_reviews.MAX_BUNDLE_BYTES", 1):
            self.assertEqual(self.bundle(self.doctor, item).status_code, 413)
        helper = anonymization.anonymize_pdf
        calls = []

        def break_second(data, context):
            calls.append(True)
            if len(calls) == 2:
                raise anonymization.AnonymizationError()
            return helper(data, context)

        with patch.object(anonymization, "anonymize_pdf", side_effect=break_second):
            failure = self.bundle(self.doctor, item)
        self.assertEqual(failure.status_code, 422)
        self.assertEqual(failure.json(), {"detail": "This PDF requires manual anonymization before sharing."})

    def test_answer_only_dxa_has_initial_anonymized_context_and_keeps_it_after_citation_changes(self):
        original_id, original_bytes = self.upload(18, filename="Claire-Mercier-initial.pdf")
        unrelated_id, _ = self.upload(filename="unrelated.pdf", data=lab_pdf([("ASAT", "20", "UI/L")], "01/03/2025"))
        dashboard_path = PATIENT + "/dashboard"
        dashboard = self.patient.get(dashboard_path).json()
        menopause = next(question for question in dashboard["questions"] if question["id"] == "menopause"
                         and "mercier" in question["patient_name"].casefold())
        for question_id in ("menopause", "parental_hip_fracture"):
            path = f"{PATIENT}/assessment/patients/{menopause['patient_key']}/answers/{question_id}"
            answer = self.patient.put(path, json={"answer": "yes"})
            self.assertEqual(answer.status_code, 200, answer.text)

        def dxa():
            return next(entry for entry in self.inbox(self.doctor)["reviews"] if entry["recommendation"]["id"] == "bone-density-dxa")

        initial = dxa()
        self.assertEqual(initial["case_status"], "pending")
        self.assertEqual(initial["followups"], [])
        self.assertEqual(initial["recommendation"]["sources"], [])
        self.assertTrue(initial["recommendation"]["rationale"].startswith("Indication found: postmenopausal"))
        self.assertEqual([evidence["source"] for criterion in initial["recommendation"]["criteria"]
                          for evidence in criterion["evidence"]], ["patient_answer", "patient_answer"])
        context, = initial["documents"]
        self.assertEqual(context["id"], original_id)
        self.assertTrue(context["context"])
        self.assertEqual(initial["recommendation"]["context_documents"], [{"document_id": original_id, "filename": context["filename"]}])
        self.assertEqual(self.other.get(self.pdf_path(original_id)).status_code, 200)
        self.assertEqual(self.doctor.get(self.pdf_path(unrelated_id)).status_code, 404)
        pdf = self.doctor.get(self.pdf_path(original_id))
        self.assertEqual(pdf.status_code, 200)
        self.assertNotEqual(pdf.content, original_bytes)
        self.assert_private_pdf(pdf.content)
        self.assertEqual(self.patient.get(f"{PATIENT}/documents/{original_id}/file").content, original_bytes)

        self.assertEqual(self.request(self.doctor, initial).status_code, 201)
        source_id, _ = self.upload(15)
        refreshed = dxa()
        self.assertEqual(refreshed["recommendation"]["context_documents"], [])
        self.assertEqual({source["document_id"] for source in refreshed["recommendation"]["sources"]}, {source_id})
        self.assertEqual({document["id"]: document.get("context", False) for document in refreshed["documents"]},
                         {original_id: True, source_id: False})
        self.assertEqual(self.other.get(self.pdf_path(original_id)).status_code, 404)
        self.assertEqual(self.doctor.get(self.pdf_path(original_id)).status_code, 200)
        self.assertEqual(self.resolve(self.doctor, initial).status_code, 409)
        self.assertEqual(self.resolve(self.doctor, refreshed).status_code, 200)
        history = dxa()
        self.assertTrue(history["is_history"])
        self.assertEqual(history["documents"], refreshed["documents"])
        bundle = self.bundle(self.doctor, history)
        self.assertEqual(bundle.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
            self.assertEqual(set(archive.namelist()), {document["filename"] for document in refreshed["documents"]})
        self.assertEqual(self.patient.delete(f"{PATIENT}/documents/{original_id}").status_code, 204)
        self.assertTrue(all(not item["is_history"] for item in self.inbox(self.doctor)["reviews"]))
        self.assertEqual(self.bundle(self.doctor, history).status_code, 404)

    def test_followup_claim_replies_new_completed_evidence_and_resolution_are_owner_only(self):
        enzymes, _, pending = self.initial_case()
        csrf_missing = self.request(self.doctor, pending, headers={"X-CSRF-Token": "wrong"})
        self.assertEqual(csrf_missing.status_code, 403)
        opened = self.request(self.doctor, pending, "Please share the report for Claire Mercier.")
        self.assertEqual(opened.status_code, 201, opened.text)
        request = opened.json()["request"]
        self.assertNotIn("Claire", opened.text)
        self.assertEqual(request["status"], "awaiting_patient")
        self.assertEqual(self.request(self.other, pending).status_code, 409)
        self.assertEqual(self.resolve(self.other, pending).status_code, 409)
        self.assertEqual(self.inbox(self.other)["reviews"], [])
        self.assertEqual(self.other.get(self.pdf_path(enzymes[0])).status_code, 404)
        self.assertEqual(self.bundle(self.other, pending).status_code, 404)
        self.assertEqual(self.liver(self.doctor)["case_status"], "awaiting_patient")
        patient_request, = self.patient.get(REQUESTS).json()["requests"]
        self.assertEqual(patient_request["doctor"]["id"], self.doctor_id)
        self.assertIn("Claire Mercier", patient_request["message"])
        path = REQUESTS + f"/{request['id']}/replies"
        outsider, _ = self.account("other-patient", "Other Patient", "patient")
        self.assertEqual(outsider.post(path, json={"comment": "Unrelated."}).status_code, 404)
        self.assertEqual(self.patient.post(path, json={"comment": "  "}).status_code, 422)
        self.assertEqual(self.patient.post(path, json={"document_ids": [str(uuid4())]}).status_code, 404)
        unsafe, _ = self.upload(filename="unsafe.pdf", data=b"%PDF-1.7\nThis is not readable.", extract=False)
        self.assertEqual(self.patient.post(path, json={"document_ids": [unsafe]}).status_code, 422)
        self.assertEqual(self.liver(self.doctor)["case_status"], "awaiting_patient")
        raw_reply = "Claire Mercier, private.patient, 14/03/1981, INS: 2 81 03 75 111 042 18. I have the result."
        posted = self.patient.post(path, json={"comment": raw_reply})
        self.assertEqual(posted.status_code, 201, posted.text)
        self.assertEqual(posted.json()["request"]["replies"][0]["comment"], raw_reply)
        answered = self.liver(self.doctor)
        self.assertEqual(answered["case_status"], "answered")
        self.assertEqual(answered["followups"][0]["status"], "answered")
        self.assertEqual(self.resolve(self.doctor, pending).status_code, 409)

        followup_id, original = self.upload(20, filename="Claire-Mercier-followup.pdf")
        attached = self.patient.post(path, json={"document_ids": [followup_id, followup_id]})
        self.assertEqual(attached.status_code, 201, attached.text)
        shared, = attached.json()["request"]["replies"][1]["documents"]
        self.assertEqual(shared, {"id": followup_id, "filename": "Claire-Mercier-followup.pdf"})
        completed = self.liver(self.doctor)
        self.assertEqual(completed["recommendation"]["status"], "completed")
        self.assertFalse(completed["recommendation"]["critical"])
        self.assertIn(followup_id, {document["id"] for document in completed["documents"]})
        self.assertEqual(self.inbox(self.other)["reviews"], [])
        self.assertEqual(self.other.get(self.pdf_path(followup_id)).status_code, 404)
        self.assertEqual(self.patient.get(f"{PATIENT}/documents/{followup_id}/file").content, original)
        self.assertEqual(self.resolve(self.doctor, answered).status_code, 409)
        decision = self.resolve(self.doctor, completed, "critical", "Reviewed Claire Mercier's follow-up evidence.")
        self.assertEqual(decision.status_code, 200, decision.text)
        self.assertNotIn("Mercier", decision.text)
        patient_case = next(item for item in self.patient.get(PATIENT + "/dashboard").json()["recommendations"]
                            if item["id"] == "liver-fibrosis-fib4")
        self.assertTrue(patient_case["critical"])
        self.assertEqual(patient_case["severity"], "review")
        history, = self.inbox(self.doctor)["reviews"]
        self.assertTrue(history["is_history"])
        self.assertEqual(history["followups"][0]["status"], "closed")
        self.assertEqual(self.bundle(self.doctor, history).status_code, 200)
        self.assertEqual(self.patient.post(path, json={"comment": "After closing."}).status_code, 409)

        self.assertEqual(self.patient.delete(f"{PATIENT}/documents/{followup_id}").status_code, 204)
        self.assertEqual(self.patient.get(REQUESTS).json()["requests"], [])
        self.assertTrue(all(not item["is_history"] for item in self.inbox(self.doctor)["reviews"]))
        self.assertEqual(self.doctor.get(self.pdf_path(followup_id)).status_code, 404)

    def test_request_claim_is_atomic_and_reset_revokes_reply_and_evidence(self):
        enzymes, _, pending = self.initial_case()
        barrier = threading.Barrier(2)

        def claim(doctor):
            barrier.wait(timeout=10)
            return self.request(doctor, pending)

        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(claim, (self.doctor, self.other)))
        self.assertEqual(sorted(response.status_code for response in responses), [201, 409])
        winner = self.doctor if responses[0].status_code == 201 else self.other
        self.assertEqual(self.liver(winner)["case_status"], "awaiting_patient")
        request, = self.patient.get(REQUESTS).json()["requests"]
        self.assertEqual(self.patient.delete(PATIENT + "/extractions").status_code, 200)
        self.assertEqual(self.patient.get(REQUESTS).json()["requests"], [])
        self.assertEqual(self.patient.post(REQUESTS + f"/{request['id']}/replies", json={"comment": "Stale."}).status_code, 404)
        self.assertEqual(self.inbox(winner)["reviews"], [])
        self.assertEqual(winner.get(self.pdf_path(enzymes[0])).status_code, 404)
        self.assertEqual(self.patient.get(f"{PATIENT}/documents/{enzymes[0]}/file").content, enzymes[1])


if __name__ == "__main__":
    unittest.main()
