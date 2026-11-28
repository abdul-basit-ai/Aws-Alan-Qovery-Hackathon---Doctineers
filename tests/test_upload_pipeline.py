import hashlib
import io
import os
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter

from app.main import create_app

if __package__:
    from .test_extraction import CORPUS, add_text_page, normalized, source_rows, table_rows_from_source
else:
    from test_extraction import CORPUS, add_text_page, normalized, source_rows, table_rows_from_source


class RuntimeUploadTests(unittest.TestCase):
    documents = "/api/v1/documents"

    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "APP_ENV": "development", "APP_API_TOKEN": "upload-test", "DATA_DIR": directory,
            "MAX_UPLOAD_MB": "20",
        }))
        self.client = self.enterContext(TestClient(create_app()))
        self.assertEqual(self.client.get(self.documents).status_code, 401)
        self.client.headers["Authorization"] = "Bearer upload-test"
        self.assertEqual(self.client.get(self.documents).json(), {"documents": []})

    def upload_and_extract(self, content):
        filename = f"{uuid4().hex}.pdf"
        upload = self.client.post(self.documents, files={"file": (filename, content, "application/pdf")})
        self.assertEqual(upload.status_code, 201)
        document = upload.json()
        self.assertEqual(document["status"], "awaiting_extraction")
        base = f"{self.documents}/{document['id']}"
        self.assertEqual(self.client.get(base + "/artifact").status_code, 404)

        response = self.client.post(base + "/extract")
        self.assertEqual(response.status_code, 200)
        projected = response.json()
        stored = self.client.get(base + "/extraction")
        self.assertEqual(stored.status_code, 200)
        self.assertRegex(response.headers["etag"], r'^"[a-f0-9]{64}"$')
        self.assertEqual(stored.headers["etag"], response.headers["etag"])
        self.assertEqual(stored.json(), projected)
        result = self.client.get(base + "/artifact")
        self.assertEqual(result.status_code, 200)
        artifact = result.json()
        self.assertEqual(artifact["source"]["filename"], filename)
        self.assertEqual(artifact["source"]["sha256"], hashlib.sha256(content).hexdigest())
        self.assertEqual(self.client.get(base + "/file").content, content)

        pdf = PdfReader(io.BytesIO(content))
        self.assertEqual(artifact["source"]["page_count"], len(pdf.pages))
        self.assertEqual(len(artifact["pages"]), len(pdf.pages))
        self.assertEqual(len(projected["pages"]), len(pdf.pages))
        for index, original in enumerate(pdf.pages):
            raw, rows = source_rows(original)
            expected_text = "\n".join(normalized(" ".join(row.values())) for row in rows)
            self.assertEqual(artifact["pages"][index]["raw_text"], raw)
            self.assertEqual(projected["pages"][index], {"page": index + 1, "text": expected_text})
            self.assertEqual(artifact["pages"][index]["text"], expected_text)
        self.assertEqual(len(projected["observations"]), len(artifact["observations"]))
        for observation in projected["observations"]:
            page = projected["pages"][observation["source_page"] - 1]
            self.assertIn(normalized(observation["source_quote"]), normalized(page["text"]))
        return document["id"], artifact

    def test_newly_generated_pdf_uses_the_uploaded_values(self):
        unique = uuid4()
        marker = f"Runtime sample {unique.hex}"
        value = str(1000 + unique.int % 9000)
        writer = PdfWriter()
        add_text_page(writer, [
            (35, 650, marker),
            (35, 600, "Analyte"), (200, 600, "Result"), (280, 600, "Unit"), (350, 600, "Range"),
            (35, 580, "Control"), (200, 580, value), (280, 580, "units"), (350, 580, "> 0"),
        ])
        output = io.BytesIO()
        writer.write(output)
        document_id, artifact = self.upload_and_extract(output.getvalue())
        self.assertIn(marker, artifact["pages"][0]["text"])
        row, = artifact["observations"]
        self.assertEqual((row["name"], row["value"], row["unit"]), ("Control", value, "units"))
        document, = self.client.get(self.documents).json()["documents"]
        self.assertEqual((document["id"], document["status"]), (document_id, "extracted"))

    @unittest.skipUnless((CORPUS / "pdfs").is_dir(), "The optional synthetic PDF corpus is absent")
    def test_twenty_renamed_uploads_from_an_empty_store(self):
        paths = sorted((CORPUS / "pdfs").glob("*.pdf"))
        self.assertEqual(len(paths), 20)
        expected = {}
        total_pages = total_observations = 0
        for path in paths:
            with self.subTest(document=path.name[:2]):
                content = path.read_bytes()
                document_id, artifact = self.upload_and_extract(content)
                rows = source_rows(PdfReader(io.BytesIO(content)).pages[0])[1]
                printed_rows = table_rows_from_source(rows)
                observed = [(row["name"], row["value_raw"], row.get("unit", ""), row["reference_range"])
                            for row in artifact["observations"]]
                self.assertEqual(observed, printed_rows)
                self.assertNotIn(document_id, expected)
                expected[document_id] = artifact["source"]["filename"]
                total_pages += artifact["source"]["page_count"]
                total_observations += len(observed)
        stored = self.client.get(self.documents).json()["documents"]
        self.assertEqual({d["id"]: d["filename"] for d in stored}, expected)
        self.assertTrue(all(d["status"] == "extracted" for d in stored))
        self.assertEqual((len(stored), total_pages, total_observations), (20, 20, 45))
