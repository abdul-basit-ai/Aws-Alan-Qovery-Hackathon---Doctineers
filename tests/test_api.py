import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import llm
from app.main import create_app


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {
            "APP_ENV": "development", "APP_API_TOKEN": "test-token", "DATA_DIR": self.directory.name,
            "MAX_UPLOAD_MB": "1", "AWS_REGION": "", "BEDROCK_MODEL_ID": "", "LLM_PROVIDER": "bedrock",
        })
        self.environment.start()
        self.client = TestClient(create_app())
        self.client.__enter__()
        self.headers = {"Authorization": "Bearer test-token"}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.environment.stop()
        self.directory.cleanup()

    def upload(self, filename="report.pdf", data=b"%PDF-1.7\nSynthetic test fixture\n%%EOF"):
        response = self.client.post("/api/v1/documents", files={"file": (filename, data, "application/pdf")}, headers=self.headers)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def extraction(self):
        return {
            "schema_version": "1.0", "pages": [{"page": 1, "text": "Synthetic measurement 12 units."}],
            "observations": [{"name": "Synthetic measurement", "value": "12", "unit": "units", "source_page": 1, "source_quote": "measurement 12 units"}],
            "warnings": [],
        }

    def matching(self):
        return {
            "schema_version": "1.0",
            "recommendations": [{"id": "test-rule", "title": "Synthetic worker fixture", "rationale": "Integration test only", "critical": True,
                "evidence": [{"guideline_id": "test", "citation": "Synthetic citation", "source_url": "https://example.org/test"}]}],
        }

    def put_matching(self, base, payload):
        extraction = self.client.get(base + "/extraction", headers=self.headers)
        headers = {**self.headers, "If-Match": extraction.headers.get("etag", '"unknown"')}
        return self.client.put(base + "/matching", json=payload, headers=headers)

    def test_auth_and_health(self):
        self.assertEqual(self.client.get("/health/live").status_code, 200)
        self.assertEqual(self.client.get("/health/ready").status_code, 200)
        for path in ["/api/v1/capabilities", "/api/v1/documents"]:
            self.assertEqual(self.client.get(path).status_code, 401)
            self.assertEqual(self.client.get(path, headers={"Authorization": "Bearer wrong"}).status_code, 401)
        response = self.client.get("/api/v1/capabilities", headers=self.headers)
        self.assertEqual(response.json(), {"extraction": True, "matching": False, "assessment": True, "bedrock": False, "claude": False, "llm_provider": "bedrock"})
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_upload_round_trip_and_download_auth(self):
        document = self.upload("../../report.pdf")
        self.assertEqual(document["filename"], "report.pdf")
        self.assertEqual(document["status"], "awaiting_extraction")
        self.assertIsNone(document["page_count"])
        self.assertEqual(self.client.get("/api/v1/documents", headers=self.headers).json()["documents"], [document])
        path = f"/api/v1/documents/{document['id']}"
        self.assertEqual(self.client.get(path, headers=self.headers).json(), document)
        self.assertEqual(self.client.get(path + "/file").status_code, 401)
        download = self.client.get(path + "/file", headers=self.headers)
        self.assertEqual(download.status_code, 200)
        self.assertTrue(download.content.startswith(b"%PDF"))
        self.assertIn("attachment", download.headers["content-disposition"])
        self.assertEqual(self.client.get(path + "/extraction", headers=self.headers).status_code, 404)
        self.assertEqual(self.client.get(path + "/matching", headers=self.headers).status_code, 404)

    def test_invalid_and_oversize_uploads_do_not_persist(self):
        for filename, content, status in [("report.pdf", b"not a PDF", 415), ("report.txt", b"%PDF-1.7", 415), ("report.pdf", b"%PDF-1.7" + b"x" * 1048576, 413)]:
            response = self.client.post("/api/v1/documents", files={"file": (filename, content)}, headers=self.headers)
            self.assertEqual(response.status_code, status)
        self.assertEqual(self.client.get("/api/v1/documents", headers=self.headers).json(), {"documents": []})
        self.assertEqual(list((Path(self.directory.name) / "documents").iterdir()), [])

    def test_request_body_limit_without_content_length(self):
        response = self.client.post("/api/v1/agent/chat", content=iter([b"x" * 1048576] * 3), headers=self.headers)
        self.assertEqual(response.status_code, 413)

    def test_extraction_requires_real_unique_source_pages_and_quotes(self):
        document = self.upload()
        path = f"/api/v1/documents/{document['id']}/extraction"
        bad_page = self.extraction()
        bad_page["observations"][0]["source_page"] = 2
        duplicate_page = self.extraction()
        duplicate_page["pages"].append(copy.deepcopy(duplicate_page["pages"][0]))
        invented_quote = self.extraction()
        invented_quote["observations"][0]["source_quote"] = "Invented quote"
        for payload in [bad_page, duplicate_page, invented_quote]:
            response = self.client.put(path, json=payload, headers=self.headers)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertNotIn("input", response.text)
        response = self.client.put(path, json=self.extraction(), headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.client.get(path, headers=self.headers).json(), self.extraction())
        detail = self.client.get(path.removesuffix("/extraction"), headers=self.headers).json()
        self.assertEqual(detail["status"], "extracted")
        self.assertEqual(detail["page_count"], 1)

    def test_matching_requires_extraction_and_clinical_review(self):
        document = self.upload()
        base = f"/api/v1/documents/{document['id']}"
        self.assertEqual(self.put_matching(base, self.matching()).status_code, 409)
        self.client.put(base + "/extraction", json=self.extraction(), headers=self.headers)
        payload = self.matching()
        noncritical = copy.deepcopy(payload["recommendations"][0])
        noncritical.update(id="test-rule-2", critical=False)
        payload["recommendations"].append(noncritical)
        response = self.put_matching(base, payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([row["review_status"] for row in response.json()["recommendations"]], ["pending", "not_required"])
        self.assertEqual(self.client.get(base + "/matching", headers=self.headers).json(), response.json())
        payload["recommendations"][0]["review_status"] = "approved"
        self.assertEqual(self.put_matching(base, payload).status_code, 422)
        self.client.put(base + "/extraction", json=self.extraction(), headers=self.headers)
        self.assertEqual(self.client.get(base + "/matching", headers=self.headers).status_code, 404)
        self.assertEqual(self.client.get(base, headers=self.headers).json()["status"], "extracted")

    def test_matching_rejects_missing_evidence_and_duplicate_ids(self):
        document = self.upload()
        base = f"/api/v1/documents/{document['id']}"
        self.client.put(base + "/extraction", json=self.extraction(), headers=self.headers)
        payload = self.matching()
        payload["recommendations"][0]["evidence"] = []
        self.assertEqual(self.put_matching(base, payload).status_code, 422)
        payload = self.matching()
        payload["recommendations"] *= 2
        self.assertEqual(self.put_matching(base, payload).status_code, 422)

    def test_matching_requires_current_extraction_version(self):
        document = self.upload()
        base = f"/api/v1/documents/{document['id']}"
        extraction = self.client.put(base + "/extraction", json=self.extraction(), headers=self.headers)
        first_etag = extraction.headers["etag"]
        self.assertEqual(self.client.get(base + "/extraction", headers=self.headers).headers["etag"], first_etag)
        self.assertEqual(self.client.put(base + "/matching", json=self.matching(), headers=self.headers).status_code, 428)
        newer = self.extraction()
        newer["warnings"] = ["Updated extraction"]
        self.client.put(base + "/extraction", json=newer, headers=self.headers)
        outdated = self.client.put(base + "/matching", json=self.matching(), headers={**self.headers, "If-Match": first_etag})
        self.assertEqual(outdated.status_code, 412)
        self.assertEqual(self.client.get(base + "/matching", headers=self.headers).status_code, 404)
        self.assertEqual(self.put_matching(base, self.matching()).status_code, 200)

    def test_delete_removes_files_and_results(self):
        document = self.upload()
        base = f"/api/v1/documents/{document['id']}"
        self.client.put(base + "/extraction", json=self.extraction(), headers=self.headers)
        self.put_matching(base, self.matching())
        self.assertEqual(self.client.delete(base, headers=self.headers).status_code, 204)
        for suffix in ["", "/extraction", "/matching", "/file"]:
            self.assertEqual(self.client.get(base + suffix, headers=self.headers).status_code, 404)
        self.assertEqual(list((Path(self.directory.name) / "documents").iterdir()), [])
        with self.client.app.state.store.connection() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM results").fetchone()[0], 0)

    def test_chat_uses_extracted_context_and_sanitizes_provider_failure(self):
        document = self.upload()
        body = {"message": "Summarize this document", "document_id": document["id"]}
        self.assertEqual(self.client.post("/api/v1/agent/chat", json=body, headers=self.headers).status_code, 409)
        self.client.put(f"/api/v1/documents/{document['id']}/extraction", json=self.extraction(), headers=self.headers)
        with patch.object(llm, "chat", return_value={"reply": "Test adapter response", "model_id": "test-model"}) as mock:
            response = self.client.post("/api/v1/agent/chat", json=body, headers=self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertIn("Synthetic measurement", mock.call_args.args[1])
        with patch.object(llm, "chat", side_effect=llm.ClaudeUnavailable("private provider detail")):
            response = self.client.post("/api/v1/agent/chat", json=body, headers=self.headers)
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("private provider detail", response.text)

    def test_invalid_provider_fails_closed(self):
        with patch.dict(os.environ, {"LLM_PROVIDER": "unsupported-provider"}):
            response = self.client.get("/api/v1/capabilities", headers=self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.json()["bedrock"])
            self.assertFalse(response.json()["claude"])
            response = self.client.post("/api/v1/agent/chat", json={"message": "Test"}, headers=self.headers)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json(), {"detail": "Claude is unavailable. Check the configured model provider and credentials."})

    def test_gateway_configuration_needs_no_aws_and_exposes_no_credentials(self):
        configuration = {
            "LLM_PROVIDER": "gateway", "GATEWAY_BASE_URL": "https://gateway.example.test",
            "GATEWAY_API_KEY": "synthetic-gateway-secret", "GATEWAY_MODEL_ID": "claude-sonnet",
            "AWS_REGION": "", "BEDROCK_MODEL_ID": "", "AWS_ACCESS_KEY_ID": "", "AWS_SECRET_ACCESS_KEY": "",
        }
        with patch.dict(os.environ, configuration):
            response = self.client.get("/api/v1/capabilities", headers=self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {
                "extraction": True, "matching": False, "assessment": True, "bedrock": False, "claude": True, "llm_provider": "gateway",
            })
            self.assertNotIn(configuration["GATEWAY_API_KEY"], response.text)
            self.assertNotIn(configuration["GATEWAY_BASE_URL"], response.text)
            with patch.object(llm, "chat", side_effect=llm.ClaudeUnavailable(configuration["GATEWAY_API_KEY"])):
                failure = self.client.post("/api/v1/agent/chat", json={"message": "Test"}, headers=self.headers)
                self.assertEqual(failure.status_code, 503)
                self.assertNotIn(configuration["GATEWAY_API_KEY"], failure.text)

    def test_production_requires_token_and_persistence_survives_restart(self):
        document = self.upload()
        with TestClient(create_app()) as restarted:
            response = restarted.get(f"/api/v1/documents/{document['id']}", headers=self.headers)
            self.assertEqual(response.status_code, 200)
        with patch.dict(os.environ, {"APP_ENV": "production", "APP_API_TOKEN": ""}):
            with self.assertRaises(RuntimeError):
                create_app()


if __name__ == "__main__":
    unittest.main()
