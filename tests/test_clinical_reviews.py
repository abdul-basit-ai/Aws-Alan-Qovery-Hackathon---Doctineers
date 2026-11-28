import hashlib
import json
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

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
TEAM = PATIENT + "/care-team"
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

    def assign(self, patient, doctor_id):
        response = patient.put(TEAM, json={"doctor_id": doctor_id})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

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
        entries = response.json()["reviews"]
        self.assertEqual(len(entries), 1)
        return entries[0]["recommendation"]

    def write(self, doctor, patient_id, recommendation, decision="routine", comment="  Reviewed the evidence.  ", **kwargs):
        route = f"{DOCTOR}/patients/{patient_id}/reviews/{recommendation['review_key']}"
        return doctor.put(route, json={"decision": decision, "comment": comment,
                                       "evidence_version": recommendation["evidence_version"]}, **kwargs)

    def evidence(self, doctor, patient_id, document_id, suffix=""):
        return doctor.get(f"{DOCTOR}/patients/{patient_id}/documents/{document_id}/file{suffix}")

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

    def test_roles_assignment_evidence_and_csrf_are_account_scoped(self):
        patient, user = self.account("patient-one", "Claire Martin")
        doctor, doc_user = self.account("doctor-one", "Dr One", "doctor")
        other, other_user = self.account("doctor-two", "Dr Two", "doctor")
        self.assertEqual(user["role"], "patient")
        self.assertEqual(doctor.get(AUTH + "/session").json()["user"]["role"], "doctor")
        spoof = patient.post(AUTH + "/login", json={"username": "patient-one", "password": PASSWORD, "role": "doctor"})
        self.assertEqual(spoof.status_code, 422)
        self.assertEqual(patient.get(DOCTOR + "/reviews").status_code, 403)
        self.assertEqual(doctor.get(DASHBOARD).status_code, 403)
        self.assertEqual(doctor.get(PATIENT + "/documents").status_code, 403)
        self.assertEqual(patient.get(TEAM).json(), {"doctor": None})
        self.assertEqual([item["id"] for item in patient.get(PATIENT + "/doctors").json()["doctors"]],
                         [doc_user["id"], other_user["id"]])
        self.assertEqual(patient.put(TEAM, json={"doctor_id": user["id"]}).status_code, 404)
        self.assertEqual(patient.put(TEAM, headers={"X-CSRF-Token": "wrong"}, json={"doctor_id": doc_user["id"]}).status_code, 403)
        document_id, content = self.upload(patient)
        unrelated_id, _ = self.upload(patient, "unrelated.pdf", extract=False)
        self.assertEqual(doctor.get(DOCTOR + "/reviews").json()["reviews"], [])
        self.assertEqual(self.evidence(doctor, user["id"], document_id).status_code, 404)
        self.assign(patient, doc_user["id"])
        recommendation = self.recommendation(doctor)
        self.assertTrue(recommendation["critical"])
        self.assertEqual(patient.get(DASHBOARD).json()["care_team"]["doctor"]["id"], doc_user["id"])
        self.assertEqual(other.get(DOCTOR + "/reviews").json()["reviews"], [])
        self.assertEqual(self.evidence(other, user["id"], document_id).status_code, 404)
        self.assertEqual(self.write(other, user["id"], recommendation).status_code, 404)
        self.assertEqual(self.write(doctor, user["id"], recommendation, headers={"X-CSRF-Token": "wrong"}).status_code, 403)
        self.assertEqual(self.write(doctor, user["id"], recommendation, comment="   ").status_code, 422)
        self.assertEqual(self.write(doctor, user["id"], recommendation, comment="x" * 2001).status_code, 422)
        self.assertEqual(self.evidence(doctor, user["id"], unrelated_id).status_code, 404)
        file = self.evidence(doctor, user["id"], document_id)
        self.assertEqual(file.content, content)
        self.assertIn("inline", file.headers["content-disposition"])
        self.assertIn("frame-ancestors 'self'", file.headers["content-security-policy"])
        self.assertIn("attachment", self.evidence(doctor, user["id"], document_id, "?download=true").headers["content-disposition"])

    def test_current_reviews_overlay_patient_view_and_keep_original_model_evidence(self):
        patient, user = self.account("patient-one", "Claire Martin")
        doctor, doc_user = self.account("doctor-one", "Dr One", "doctor")
        document_id, content = self.upload(patient)
        self.assign(patient, doc_user["id"])
        original = self.recommendation(doctor)
        self.assertEqual(patient.get(DASHBOARD).json()["summary"]["needs_review"], 1)
        for decision in ("critical", "routine", "dismissed"):
            response = self.write(doctor, user["id"], original, decision)
            self.assertEqual(response.status_code, 200, response.text)
            saved = response.json()["review"]
            self.assertEqual(saved["doctor"], {"id": doc_user["id"], "name": "Dr One"})
            self.assertEqual(saved["comment"], "Reviewed the evidence.")
            dashboard = patient.get(DASHBOARD).json()
            recommendation = next(item for item in dashboard["recommendations"] if item["id"] == original["id"])
            self.assertEqual(recommendation["clinical_review"], saved)
            self.assertEqual(recommendation["review_status"], "reviewed")
            self.assertEqual(recommendation["critical"], decision == "critical")
            self.assertEqual(recommendation["severity"], {"critical": "review", "routine": "routine", "dismissed": "dismissed"}[decision])
            self.assertEqual(recommendation["status"], "dismissed" if decision == "dismissed" else original["status"])
            self.assertEqual((recommendation["model_critical"], recommendation["model_status"], recommendation["model_severity"]),
                             (original["critical"], original["status"], original["severity"]))
            for field in ("rationale", "criteria", "evidence", "computed", "sources"):
                self.assertEqual(recommendation[field], original[field])
            self.assertEqual(dashboard["summary"]["needs_review"], 0)
            self.assertEqual(dashboard["summary"]["recommendations"], 1 if decision == "dismissed" else 2)
            self.assertEqual(doctor.get(DOCTOR + "/reviews").json()["summary"], {"pending": 0, "reviewed": 1})
            self.assertEqual(self.evidence(doctor, user["id"], document_id).content, content)
        with TestClient(create_app()) as restarted:
            cookie = f"{SESSION_COOKIE}={patient.cookies[SESSION_COOKIE]}"
            result = restarted.get(DASHBOARD, headers={"Cookie": cookie}).json()
            dismissed = next(item for item in result["recommendations"] if item["id"] == original["id"])
            self.assertEqual(dismissed["clinical_review"]["decision"], "dismissed")

    def test_review_invalidates_on_profile_answers_and_doctor_reassignment(self):
        patient, user = self.account("patient-one", "Claire Martin")
        doctor, doc_user = self.account("doctor-one", "Dr One", "doctor")
        other, other_user = self.account("doctor-two", "Dr Two", "doctor")
        document_id, _ = self.upload(patient)
        self.assign(patient, doc_user["id"])
        original = self.recommendation(doctor)
        self.assertEqual(self.write(doctor, user["id"], original).status_code, 200)
        self.assertEqual(patient.patch(PATIENT + "/profile", json={"age": 45}).status_code, 200)
        refreshed = self.recommendation(doctor)
        self.assertIsNone(refreshed["clinical_review"])
        self.assertEqual(refreshed["review_key"], original["review_key"])
        self.assertEqual(self.write(doctor, user["id"], original).status_code, 409)
        self.assertEqual(self.write(doctor, user["id"], refreshed).status_code, 200)
        questions = patient.get(DASHBOARD).json()["questions"]
        question = next(item for item in questions if item["id"] == "parental_hip_fracture")
        answer = f"{PATIENT}/assessment/patients/{question['patient_key']}/answers/{question['id']}"
        self.assertEqual(patient.put(answer, json={"answer": "no"}).status_code, 200)
        changed = self.recommendation(doctor)
        self.assertIsNone(changed["clinical_review"])
        self.assertEqual(self.write(doctor, user["id"], refreshed).status_code, 409)
        self.assertEqual(self.write(doctor, user["id"], changed).status_code, 200)
        self.assign(patient, other_user["id"])
        self.assertEqual(doctor.get(DOCTOR + "/reviews").json()["reviews"], [])
        self.assertEqual(self.evidence(doctor, user["id"], document_id).status_code, 404)
        self.assertEqual(self.write(doctor, user["id"], changed).status_code, 404)
        self.assertIsNone(self.recommendation(other)["clinical_review"])
        self.assign(patient, doc_user["id"])
        self.assertIsNone(self.recommendation(doctor)["clinical_review"])
        self.assertEqual(self.write(doctor, user["id"], changed).status_code, 409)
        self.assign(patient, None)
        self.assertEqual(patient.get(TEAM).json(), {"doctor": None})
        self.assertEqual(self.evidence(doctor, user["id"], document_id).status_code, 404)

    def test_reset_new_evidence_and_delete_invalidate_reviews_and_source_access(self):
        patient, user = self.account("patient-one", "Claire Martin")
        doctor, doc_user = self.account("doctor-one", "Dr One", "doctor")
        document_id, _ = self.upload(patient)
        self.assign(patient, doc_user["id"])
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
        self.upload(patient, "new-source.pdf")
        self.assertIsNone(self.recommendation(doctor)["clinical_review"])
        self.assertEqual(self.write(doctor, user["id"], refreshed).status_code, 409)
        self.assertEqual(patient.delete(PATIENT + "/documents").json(), {"documents_deleted": 2})
        self.assertEqual(doctor.get(DOCTOR + "/reviews").json()["reviews"], [])
        self.assertEqual(self.evidence(doctor, user["id"], document_id).status_code, 404)


if __name__ == "__main__":
    unittest.main()
