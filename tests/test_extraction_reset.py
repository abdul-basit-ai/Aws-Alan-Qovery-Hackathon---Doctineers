import io
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from app import ingestion
from app.main import create_app


class ExtractionResetTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        environment = patch.dict(os.environ, {
            "APP_ENV": "development", "APP_API_TOKEN": "reset-test-token", "DATA_DIR": temporary.name,
            "MAX_UPLOAD_MB": "20",
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.client = TestClient(create_app()).__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.store = self.client.app.state.store
        self.headers = {"Authorization": "Bearer reset-test-token"}
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        buffer = io.BytesIO()
        writer.write(buffer)
        self.original = buffer.getvalue()

    def upload(self, filename):
        response = self.client.post("/api/v1/documents", headers=self.headers,
                                    files={"file": (filename, self.original, "application/pdf")})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def extract(self, document_id):
        base = f"/api/v1/documents/{document_id}"
        response = self.client.post(base + "/extract", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def match(self, document_id, etag):
        return self.client.put(f"/api/v1/documents/{document_id}/matching",
                               json={"schema_version": "1.0", "recommendations": []},
                               headers={**self.headers, "If-Match": etag})

    def test_clears_all_results_and_retains_originals_and_document_metadata(self):
        first = self.upload("matched.pdf")
        second = self.upload("extracted.pdf")
        pending = self.upload("untouched.pdf")
        first_extraction = self.extract(first["id"])
        self.assertEqual(self.match(first["id"], first_extraction.headers["etag"]).status_code, 200)
        self.extract(second["id"])

        unauthenticated = self.client.delete("/api/v1/extractions")
        self.assertEqual(unauthenticated.status_code, 401)
        self.assertEqual(self.store.get(first["id"])["status"], "matched")
        reset = self.client.delete("/api/v1/extractions", headers=self.headers)
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertEqual(reset.json(), {"documents_reset": 2})

        current = self.client.get("/api/v1/documents", headers=self.headers).json()["documents"]
        self.assertCountEqual(current, [first, second, pending])
        for original in (first, second, pending):
            base = f"/api/v1/documents/{original['id']}"
            for result in ("extraction", "artifact", "matching"):
                self.assertEqual(self.client.get(f"{base}/{result}", headers=self.headers).status_code, 404)
            self.assertEqual(self.client.get(base + "/file", headers=self.headers).content, self.original)
        self.assertEqual(self.match(first["id"], first_extraction.headers["etag"]).status_code, 409)
        again = self.client.delete("/api/v1/extractions", headers=self.headers)
        self.assertEqual(again.json(), {"documents_reset": 0})

        manual = self.client.put(f"/api/v1/documents/{first['id']}/extraction", headers=self.headers,
                                 json={"schema_version": "1.0", "pages": [{"page": 1, "text": "New worker result"}]})
        self.assertEqual(manual.status_code, 200, manual.text)

    def test_reset_rolls_back_results_document_state_and_generation_on_failure(self):
        document_id = self.upload("retained.pdf")["id"]
        extraction = self.extract(document_id)
        self.assertEqual(self.match(document_id, extraction.headers["etag"]).status_code, 200)
        document = self.store.get(document_id)
        generation = self.store.extraction_generation()
        with self.store.connection() as connection:
            connection.execute("CREATE TRIGGER prevent_reset BEFORE DELETE ON results "
                               "BEGIN SELECT RAISE(ABORT, 'private database fault'); END;")

        reset = self.client.delete("/api/v1/extractions", headers=self.headers)
        self.assertEqual(reset.status_code, 503)
        self.assertEqual(reset.json(), {"detail": "Document storage is temporarily unavailable."})
        self.assertEqual(self.store.get(document_id), document)
        self.assertEqual(self.store.extraction_generation(), generation)
        for kind in ("extraction", "matching", "artifact"):
            self.assertIsNotNone(self.store.result(document_id, kind))

    def test_running_extraction_is_discarded_after_even_an_empty_reset(self):
        document_id = self.upload("processing.pdf")["id"]
        base = f"/api/v1/documents/{document_id}"
        started = threading.Event()
        resume = threading.Event()
        parse = ingestion.extraction.extract_pdf

        def paused_parse(path):
            started.set()
            if not resume.wait(timeout=10):
                raise TimeoutError("Test parser was not resumed.")
            return parse(path)

        with TestClient(create_app()) as other_client, ThreadPoolExecutor(max_workers=1) as pool:
            with patch.object(ingestion.extraction, "extract_pdf", side_effect=paused_parse):
                pending = pool.submit(self.client.post, base + "/extract", headers=self.headers)
                try:
                    self.assertTrue(started.wait(timeout=10))
                    reset = other_client.delete("/api/v1/extractions", headers=self.headers)
                    self.assertEqual(reset.status_code, 200, reset.text)
                    self.assertEqual(reset.json(), {"documents_reset": 0})
                finally:
                    resume.set()
                blocked = pending.result(timeout=10)

        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertIn("cleared", blocked.json()["detail"])
        self.assertEqual(self.store.get(document_id)["status"], "awaiting_extraction")
        self.assertIsNone(self.store.result(document_id, "extraction"))
        self.assertIsNone(self.store.result(document_id, "artifact"))
        self.extract(document_id)
        self.assertIsNotNone(self.store.result(document_id, "artifact"))


if __name__ == "__main__":
    unittest.main()
