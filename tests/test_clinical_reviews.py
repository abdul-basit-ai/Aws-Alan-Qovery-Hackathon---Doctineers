import hashlib
import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.clinical_reviews import _hash
from app.main import create_app
from app.patient_api import SESSION_COOKIE

if __package__:
    from .test_prevention import lab_pdf
else:
    from test_prevention import lab_pdf


AUTH = "/api/v1/auth"
PATIENT = "/api/v1/patient"
DOCTOR = "/api/v1/doctor"
DASHBOARD = PATIENT + "/dashboard"
PASSWORD = "demo"


class ClinicalReviewTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"DATA_DIR": str(self.directory), "APP_ENV": "development", "APP_API_TOKEN": "worker-only"}))
        self.app = create_app()

    def account(self, username, name, role=None):
        client = self.enterContext(TestClient(self.app))
        payload = {"username": username, "name": name, "password": PASSWORD}
        if role is not None:
            payload["role"] = role
        response = client.post(AUTH + "/signup", json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
        return client, response.json()["user"]

    def upload(self, patient, filename="lab.pdf", extract=True):
        content = lab_pdf([("ASAT", "44", "UI/L"), ("ALAT", "36", "UI/L"), ("Plaquettes", "195", "G/L")], "01/03/2025")
        upload = patient.post(PATIENT + "/documents", files={"file": (filename, content, "application/pdf")})
        self.assertEqual(upload.status_code, 201, upload.text)
        document_id = upload.json()["id"]
        if extract:
            result = patient.post(f"{PATIENT}/documents/{document_id}/extract")
            self.assertEqual(result.status_code, 200, result.text)
        return document_id, content

    def recommendation(self, doctor):
        response = doctor.get(DOCTOR + "/reviews")
        self.assertEqual(response.status_code, 200, response.text)
        entries = [row for row in response.json()["reviews"] if not row["is_history"]]
        self.assertEqual(len(entries), 1)
        return entries[0]["recommendation"]

    def write(self, doctor, patient_id, recommendation, decision="routine", comment="  Reviewed the evidence.  ", **kwargs):
        route = f"{DOCTOR}/patients/{patient_id}/reviews/{recommendation['review_key']}"
        return doctor.put(route, json={"decision": decision, "comment": comment,
                                       "evidence_version": recommendation["evidence_version"]}, **kwargs)

    def evidence(self, doctor, patient_id, document_id, suffix=""):
        return doctor.get(f"{DOCTOR}/patients/{patient_id}/documents/{document_id}/file{suffix}")

    def assert_anonymized(self, response, original):
        self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else "")
        self.assertNotEqual(response.content, original)
        self.assertIn("Report-", response.headers["content-disposition"])
        page = PdfReader(io.BytesIO(response.content)).pages[0].extract_text()
        self.assertIn("ASAT", page)
        self.assertNotIn("Claire Martin", page)
        self.assertNotIn("12/03/1980", page)

    def test_existing_session_and_profile_migrate_to_patient_without_replacing_password(self):
        user_id = str(uuid4())
        salt = b"legacy-model-salt"
        digest = hashlib.pbkdf2_hmac("sha256", PASSWORD.encode(), salt, 600_000)
        token = "a" * 43
        profile = {"name": "Historical Account", "age": 55, "sex": None, "date_of_birth": None, "manual_fields": ["name", "age"]}
        with closing(sqlite3.connect(self.directory / "accounts.sqlite3")) as database, database:
            database.executescript(
                "CREATE TABLE users (id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE, salt BLOB NOT NULL, "
                "password_hash BLOB NOT NULL, password_iterations INTEGER NOT NULL, profile TEXT NOT NULL);"
                "CREATE TABLE sessions (token_hash BLOB PRIMARY KEY, user_id TEXT NOT NULL, expires_at INTEGER NOT NULL);"
            )
            database.execute("INSERT INTO users VALUES (?, ?, ?, ?, ?, ?)", (user_id, "old-user", salt, digest, 600_000, json.dumps(profile)))
            database.execute("INSERT INTO sessions VALUES (?, ?, ?)", (hashlib.sha256(token.encode()).digest(), user_id, int(time.time()) + 3600))
        with TestClient(self.app) as client:
            session = client.get(AUTH + "/session", headers={"Cookie": f"{SESSION_COOKIE}={token}"})
            self.assertEqual(session.json()["user"]["role"], "patient")
            restored = client.get(PATIENT + "/profile", headers={"Cookie": f"{SESSION_COOKIE}={token}"})
            self.assertEqual(restored.json()["age"], 55)
            login = client.post(AUTH + "/login", json={"username": "old-user", "password": PASSWORD})
            self.assertEqual(login.status_code, 200, login.text)
            self.assertEqual(login.json()["user"], session.json()["user"])

    def test_legacy_assigned_reviews_migrate_with_resolver_and_available_evidence(self):
        patient, user = self.account("patient-one", "Claire Martin")
        doctor, doctor_user = self.account("doctor-one", "Dr One", "doctor")
        other, _ = self.account("doctor-two", "Dr Two", "doctor")
        document_id, content = self.upload(patient)
        current = next(item for item in patient.get(DASHBOARD).json()["recommendations"] if item["critical"])
        model = {key: value for key, value in current.items()
                 if key not in {"review_key", "evidence_version", "clinical_review", "context_documents"}}
        workspace = self.app.state.accounts.workspace(user["id"])
        assignment_version = uuid4().hex
        reviewed_at = "2026-11-28T08:00:00+00:00"
        with self.app.state.accounts.connection() as connection:
            profile = json.loads(connection.execute("SELECT profile FROM users WHERE id=?", (user["id"],)).fetchone()[0])
            old_state = _hash({"records": workspace.assessment_inputs(), "profile": profile,
                               "answer_state": sorted(workspace.answers().items()), "generation": workspace.extraction_generation(),
                               "assignment": assignment_version})
            connection.executescript(
                "CREATE TABLE doctor_assignments (patient_id TEXT PRIMARY KEY, doctor_id TEXT NOT NULL, version TEXT NOT NULL);"
                "CREATE TABLE clinical_reviews (patient_id TEXT NOT NULL REFERENCES doctor_assignments(patient_id), "
                "review_key TEXT NOT NULL, evidence_version TEXT NOT NULL, decision TEXT NOT NULL, comment TEXT NOT NULL, "
                "reviewed_at TEXT NOT NULL, PRIMARY KEY(patient_id, review_key));"
            )
            connection.execute("INSERT INTO doctor_assignments VALUES (?, ?, ?)", (user["id"], doctor_user["id"], assignment_version))
            connection.executemany("INSERT INTO clinical_reviews VALUES (?, ?, ?, ?, ?, ?)", [
                (user["id"], current["review_key"], _hash((old_state, model)), "routine", "Original decision.", reviewed_at),
                (user["id"], uuid4().hex, "unavailable-old-version", "dismissed", "Earlier decision.", reviewed_at),
            ])

        cookies = lambda client: {"Cookie": f"{SESSION_COOKIE}={client.cookies[SESSION_COOKIE]}"}
        with TestClient(create_app()) as migrated:
            dashboard = migrated.get(DASHBOARD, headers=cookies(patient)).json()
            resolved = next(item for item in dashboard["recommendations"] if item["review_key"] == current["review_key"])
            self.assertEqual(resolved["clinical_review"]["doctor"], {"id": doctor_user["id"], "name": doctor_user["name"]})
            self.assertEqual(resolved["clinical_review"]["comment"], "Original decision.")
            self.assertEqual(resolved["clinical_review"]["reviewed_at"], reviewed_at)
            self.assertEqual(resolved["sources"], current["sources"])
            history = migrated.get(DOCTOR + "/reviews", headers=cookies(doctor)).json()
            self.assertEqual(history["summary"], {"pending": 0, "reviewed": 2})
            self.assertTrue(all(entry["is_history"] for entry in history["reviews"]))
            unavailable = next(entry["recommendation"] for entry in history["reviews"]
                               if entry["recommendation"]["clinical_review"]["comment"] == "Earlier decision.")
            self.assertEqual(unavailable["sources"], [])
            self.assertIn("snapshot was not stored", unavailable["rationale"])
            self.assertEqual(migrated.get(DOCTOR + "/reviews", headers=cookies(other)).json()["reviews"], [])
            pdf = migrated.get(f"{DOCTOR}/patients/{user['id']}/documents/{document_id}/file", headers=cookies(doctor))
            self.assert_anonymized(pdf, content)

    def test_only_doctors_see_shared_pending_evidence_and_mutations_require_csrf(self):
        patient, user = self.account("patient-one", "Claire Martin")
        doctor, _ = self.account("doctor-one", "Dr One", "doctor")
        other, _ = self.account("doctor-two", "Dr Two", "doctor")
        self.assertEqual(user["role"], "patient")
        self.assertEqual(doctor.get(AUTH + "/session").json()["user"]["role"], "doctor")
        spoof = patient.post(AUTH + "/login", json={"username": "patient-one", "password": PASSWORD, "role": "doctor"})
        self.assertEqual(spoof.status_code, 422)
        self.assertEqual(patient.get(DOCTOR + "/reviews").status_code, 403)
        self.assertEqual(doctor.get(DASHBOARD).status_code, 403)
        self.assertEqual(doctor.get(PATIENT + "/documents").status_code, 403)
        self.assertEqual(patient.get(PATIENT + "/care-team").status_code, 404)
        self.assertEqual(patient.get(PATIENT + "/doctors").status_code, 404)
        self.assertEqual(doctor.get(DOCTOR + "/reviews").json()["reviews"], [])
        document_id, content = self.upload(patient)
        unrelated_id, _ = self.upload(patient, "unrelated.pdf", extract=False)
        recommendation = self.recommendation(doctor)
        self.assertTrue(recommendation["critical"])
        self.assertNotIn("care_team", patient.get(DASHBOARD).json())
        self.assertEqual(self.recommendation(other), recommendation)
        self.assert_anonymized(self.evidence(other, user["id"], document_id), content)
        self.assertEqual(self.evidence(patient, user["id"], document_id).status_code, 403)
        self.assertEqual(self.write(patient, user["id"], recommendation).status_code, 403)
        self.assertEqual(self.write(doctor, user["id"], recommendation, headers={"X-CSRF-Token": "wrong"}).status_code, 403)
        self.assertEqual(self.write(doctor, user["id"], recommendation, comment="   ").status_code, 422)
        self.assertEqual(self.write(doctor, user["id"], recommendation, comment="x" * 2001).status_code, 422)
        self.assertEqual(self.evidence(doctor, user["id"], unrelated_id).status_code, 404)
        file = self.evidence(doctor, user["id"], document_id)
        self.assert_anonymized(file, content)
        self.assertIn("inline", file.headers["content-disposition"])
        self.assertIn("frame-ancestors 'self'", file.headers["content-security-policy"])
        self.assertIn("attachment", self.evidence(doctor, user["id"], document_id, "?download=true").headers["content-disposition"])

    def test_two_doctors_racing_produce_one_immutable_resolution_and_one_history_owner(self):
        patient, user = self.account("patient-one", "Claire Martin")
        doctors = [self.account("doctor-one", "Dr One", "doctor"), self.account("doctor-two", "Dr Two", "doctor")]
        document_id, content = self.upload(patient)
        original = self.recommendation(doctors[0][0])
        original_patient = next(item for item in patient.get(DASHBOARD).json()["recommendations"] if item["critical"])
        self.assertEqual(self.recommendation(doctors[1][0]), original)
        self.assertEqual(patient.get(DASHBOARD).json()["summary"]["needs_review"], 1)
        start = threading.Barrier(2)

        def submit(index):
            start.wait(timeout=10)
            return self.write(doctors[index][0], user["id"], original, "routine" if index == 0 else "dismissed",
                              comment=f"  Doctor decision {index}.  ")

        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(submit, range(2)))
        self.assertEqual(sorted(response.status_code for response in responses), [200, 409])
        winner_index = next(index for index, response in enumerate(responses) if response.status_code == 200)
        winner, winner_user = doctors[winner_index]
        loser = doctors[1 - winner_index][0]
        saved = responses[winner_index].json()["review"]
        self.assertEqual(saved["doctor"], {"id": winner_user["id"], "name": winner_user["name"]})
        self.assertEqual(saved["comment"], f"Doctor decision {winner_index}.")
        self.assertEqual(self.write(winner, user["id"], original, "critical").status_code, 409)
        self.assertEqual(loser.get(DOCTOR + "/reviews").json(), {"reviews": [], "summary": {"pending": 0, "reviewed": 0}})
        self.assertEqual(self.evidence(loser, user["id"], document_id).status_code, 404)
        self.assert_anonymized(self.evidence(winner, user["id"], document_id), content)
        inbox = winner.get(DOCTOR + "/reviews").json()
        self.assertEqual(inbox["summary"], {"pending": 0, "reviewed": 1})
        entry, = inbox["reviews"]
        self.assertTrue(entry["is_history"])
        self.assertEqual(entry["recommendation"]["clinical_review"], saved)
        self.assertEqual(entry["recommendation"]["evidence_version"], original["evidence_version"])

        dashboard = patient.get(DASHBOARD).json()
        recommendation = next(item for item in dashboard["recommendations"] if item["id"] == original["id"])
        self.assertEqual(recommendation["clinical_review"], saved)
        self.assertEqual(recommendation["review_status"], "reviewed")
        self.assertFalse(recommendation["critical"])
        self.assertEqual(recommendation["severity"], saved["decision"])
        self.assertEqual(recommendation["status"], "dismissed" if saved["decision"] == "dismissed" else original["status"])
        self.assertEqual((recommendation["model_critical"], recommendation["model_status"], recommendation["model_severity"]),
                         (original["critical"], original["status"], original["severity"]))
        for field in ("rationale", "criteria", "evidence", "computed", "sources"):
            self.assertEqual(recommendation[field], original_patient[field])
        self.assertEqual(dashboard["summary"]["needs_review"], 0)
        with TestClient(create_app()) as restarted:
            cookie = f"{SESSION_COOKIE}={patient.cookies[SESSION_COOKIE]}"
            result = restarted.get(DASHBOARD, headers={"Cookie": cookie}).json()
            persisted = next(item for item in result["recommendations"] if item["id"] == original["id"])
            self.assertEqual(persisted["clinical_review"], saved)

    def test_profile_and_answer_changes_open_new_versions_and_preserve_only_resolvers_history(self):
        patient, user = self.account("patient-one", "Claire Martin")
        doctor, doc_user = self.account("doctor-one", "Dr One", "doctor")
        other, other_user = self.account("doctor-two", "Dr Two", "doctor")
        document_id, _ = self.upload(patient)
        original = self.recommendation(doctor)
        self.assertEqual(self.write(doctor, user["id"], original, "critical").status_code, 200)
        dashboard = patient.get(DASHBOARD).json()
        self.assertEqual(dashboard["summary"]["needs_review"], 0)
        self.assertTrue(next(item for item in dashboard["recommendations"] if item["id"] == original["id"])["critical"])
        self.assertEqual(patient.patch(PATIENT + "/profile", json={"age": 45}).status_code, 200)
        refreshed = self.recommendation(doctor)
        self.assertIsNone(refreshed["clinical_review"])
        self.assertEqual(refreshed["review_key"], original["review_key"])
        self.assertEqual(self.write(doctor, user["id"], original).status_code, 409)
        self.assertEqual(self.recommendation(other), refreshed)
        self.assertEqual(self.write(other, user["id"], refreshed, "dismissed").status_code, 200)
        questions = patient.get(DASHBOARD).json()["questions"]
        question = next(item for item in questions if item["id"] == "parental_hip_fracture")
        answer = f"{PATIENT}/assessment/patients/{question['patient_key']}/answers/{question['id']}"
        self.assertEqual(patient.put(answer, json={"answer": "no"}).status_code, 200)
        changed = self.recommendation(doctor)
        self.assertIsNone(changed["clinical_review"])
        self.assertEqual(self.write(doctor, user["id"], refreshed).status_code, 409)
        self.assertEqual(self.recommendation(other), changed)
        for client, resolver, source in ((doctor, doc_user, original), (other, other_user, refreshed)):
            inbox = client.get(DOCTOR + "/reviews").json()
            self.assertEqual(inbox["summary"], {"pending": 1, "reviewed": 1})
            historical, = (entry["recommendation"] for entry in inbox["reviews"] if entry["is_history"])
            self.assertEqual(historical["clinical_review"]["doctor"]["id"], resolver["id"])
            self.assertEqual(historical["evidence_version"], source["evidence_version"])
            self.assertEqual(historical["sources"], source["sources"])
            self.assertEqual(self.evidence(client, user["id"], document_id).status_code, 200)

    def test_reset_new_evidence_and_delete_invalidate_reviews_and_source_access(self):
        patient, user = self.account("patient-one", "Claire Martin")
        doctor, _ = self.account("doctor-one", "Dr One", "doctor")
        document_id, _ = self.upload(patient)
        original = self.recommendation(doctor)
        self.assertEqual(self.write(doctor, user["id"], original).status_code, 200)
        self.assertEqual(patient.delete(PATIENT + "/extractions").json(), {"documents_reset": 1})
        self.assertEqual(doctor.get(DOCTOR + "/reviews").json()["reviews"], [])
        self.assertEqual(self.evidence(doctor, user["id"], document_id).status_code, 404)
        self.assertEqual(self.write(doctor, user["id"], original).status_code, 404)
        self.assertEqual(patient.post(f"{PATIENT}/documents/{document_id}/extract").status_code, 200)
        refreshed = self.recommendation(doctor)
        self.assertIsNone(refreshed["clinical_review"])
        self.assertNotEqual(refreshed["evidence_version"], original["evidence_version"])
        self.assertEqual(self.write(doctor, user["id"], original).status_code, 409)
        self.assertEqual(self.write(doctor, user["id"], refreshed).status_code, 200)
        next_id, _ = self.upload(patient, "new-source.pdf")
        self.assertIsNone(self.recommendation(doctor)["clinical_review"])
        self.assertEqual(self.write(doctor, user["id"], refreshed).status_code, 409)
        self.assertEqual(patient.delete(f"{PATIENT}/documents/{document_id}").status_code, 204)
        self.assertTrue(all(not entry["is_history"] for entry in doctor.get(DOCTOR + "/reviews").json()["reviews"]))
        self.assertEqual(self.evidence(doctor, user["id"], document_id).status_code, 404)
        self.assertEqual(self.evidence(doctor, user["id"], next_id).status_code, 200)
        self.assertEqual(patient.delete(PATIENT + "/documents").json(), {"documents_deleted": 1})
        self.assertEqual(doctor.get(DOCTOR + "/reviews").json()["reviews"], [])
        self.assertEqual(self.evidence(doctor, user["id"], document_id).status_code, 404)


if __name__ == "__main__":
    unittest.main()
