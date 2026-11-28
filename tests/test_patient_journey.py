import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import create_app


class PatientJourneyTests(unittest.TestCase):
    def test_account_uploads_feed_one_dashboard_with_original_pdf_evidence(self):
        fixtures = Path(__file__).resolve().parents[1] / "demo" / "pdfs"
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "APP_ENV": "development", "APP_API_TOKEN": "worker-only-test-token", "DATA_DIR": directory,
        }), TestClient(create_app()) as client:
            signup = client.post("/api/v1/auth/signup", json={
                "username": "journey-claire", "name": "Claire MERCIER", "password": "SyntheticJourneyPassword42!",
            })
            self.assertIn(signup.status_code, (200, 201), signup.text)
            headers = {"X-CSRF-Token": signup.json()["csrf_token"]}
            self.assertEqual(client.get("/api/v1/documents").status_code, 401)
            saved = client.patch("/api/v1/patient/profile", headers=headers, json={
                "name": "Claire MERCIER", "date_of_birth": "1981-03-14", "age": 45, "sex": "female",
            })
            self.assertEqual(saved.status_code, 200, saved.text)
            originals = {}
            for number in (18, 19, 20):
                path, = fixtures.glob(f"{number}_*.pdf")
                source = path.read_bytes()
                uploaded = client.post("/api/v1/patient/documents", headers=headers,
                                       files={"file": (path.name, source, "application/pdf")})
                self.assertEqual(uploaded.status_code, 201, uploaded.text)
                document_id = uploaded.json()["id"]
                originals[document_id] = source
                extracted = client.post(f"/api/v1/patient/documents/{document_id}/extract", headers=headers)
                self.assertEqual(extracted.status_code, 200, extracted.text)
            dashboard_response = client.get("/api/v1/patient/dashboard")
            self.assertEqual(dashboard_response.status_code, 200, dashboard_response.text)
            dashboard = dashboard_response.json()
            self.assertEqual(dashboard["summary"]["documents_total"], 3)
            self.assertEqual(dashboard["summary"]["documents_extracted"], 3)
            liver = next(item for item in dashboard["recommendations"] if item["id"] == "liver-fibrosis-fib4")
            self.assertEqual({source["document_id"] for source in liver["sources"]}, set(originals))
            self.assertIsNone(liver["confidence"])
            for source in liver["sources"]:
                self.assertGreater(source["source_page"], 0)
                self.assertTrue(source["source_quote"].strip())
                response = client.get(f"/api/v1/patient/documents/{source['document_id']}/file")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(hashlib.sha256(response.content).digest(), hashlib.sha256(originals[source["document_id"]]).digest())
                self.assertIn("inline", response.headers["content-disposition"])
                self.assertIn("frame-ancestors 'self'", response.headers["content-security-policy"])
            profile = client.get("/api/v1/patient/profile").json()
            self.assertEqual((profile["name"], profile["age"], profile["sex"]), ("Claire MERCIER", 45, "female"))
            reset = client.delete("/api/v1/patient/extractions", headers=headers)
            self.assertEqual(reset.status_code, 200, reset.text)
            self.assertEqual(reset.json()["documents_reset"], 3)
            after = client.get("/api/v1/patient/dashboard").json()
            self.assertEqual(after["summary"]["documents_total"], 3)
            self.assertEqual(after["summary"]["documents_extracted"], 0)
            self.assertEqual(after["recommendations"], [])
            document_id = next(iter(originals))
            self.assertEqual(client.get(f"/api/v1/patient/documents/{document_id}/file").content, originals[document_id])
            self.assertEqual(client.post("/api/v1/auth/logout", headers=headers).status_code, 204)
            self.assertEqual(client.get("/api/v1/patient/dashboard").status_code, 401)
            other = client.post("/api/v1/auth/signup", json={
                "username": "journey-other", "name": "Another account", "password": "SyntheticOtherPassword42!",
            })
            self.assertIn(other.status_code, (200, 201), other.text)
            self.assertEqual(client.get("/api/v1/patient/documents").json(), {"documents": []})
            self.assertEqual(client.get(f"/api/v1/patient/documents/{document_id}/file").status_code, 404)
