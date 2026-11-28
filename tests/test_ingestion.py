import hashlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app import ingestion
from app.main import create_app
from app.storage import Store
from scripts import ingest_documents


def pdf_bytes(*lines: str) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=500, height=600)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    })
    content = DecodedStreamObject()
    commands = "\n".join(f"1 0 0 1 36 {540 - 20 * index} Tm ({line}) Tj" for index, line in enumerate(lines))
    content.set_data(f"BT /F1 12 Tf\n{commands}\nET".encode("ascii"))
    page.replace_contents(content)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


class IngestionApiTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        configuration = patch.dict(os.environ, {
            "APP_ENV": "development", "APP_API_TOKEN": "ingestion-token", "DATA_DIR": temporary.name,
            "MAX_UPLOAD_MB": "20",
        })
        configuration.start()
        self.addCleanup(configuration.stop)
        self.client = TestClient(create_app()).__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.headers = {"Authorization": "Bearer ingestion-token"}
        self.original = pdf_bytes("Report fixture", "A synthetic page for API extraction.")
        upload = self.client.post("/api/v1/documents", headers=self.headers,
                                  files={"file": ("source-report.pdf", self.original, "application/pdf")})
        self.assertEqual(upload.status_code, 201)
        self.document_id = upload.json()["id"]
        self.base = f"/api/v1/documents/{self.document_id}"
        self.assertEqual(upload.json()["status"], "awaiting_extraction")

    def test_authenticated_extraction_persists_versioned_projection_and_rich_artifact(self):
        self.assertEqual(self.client.post(self.base + "/extract").status_code, 401)
        self.assertEqual(self.client.get(self.base + "/artifact").status_code, 401)
        self.assertEqual(self.client.get(self.base + "/artifact", headers=self.headers).status_code, 404)
        self.assertTrue(self.client.get("/api/v1/capabilities", headers=self.headers).json()["extraction"])
        extracted = self.client.post(self.base + "/extract", headers=self.headers)
        self.assertEqual(extracted.status_code, 200, extracted.text)
        projection = self.client.get(self.base + "/extraction", headers=self.headers)
        self.assertEqual(extracted.headers["etag"], projection.headers["etag"])
        self.assertEqual(extracted.json(), projection.json())
        artifact = self.client.get(self.base + "/artifact", headers=self.headers).json()
        self.assertEqual(artifact["source"]["filename"], "source-report.pdf")
        self.assertEqual(artifact["source"]["sha256"], hashlib.sha256(self.original).hexdigest())
        self.assertEqual(artifact["pages"][0]["text"], extracted.json()["pages"][0]["text"])
        self.assertTrue(artifact["pages"][0]["words"])
        self.assertEqual(self.client.get(self.base + "/file", headers=self.headers).content, self.original)
        with TestClient(create_app()) as restarted:
            self.assertEqual(restarted.get(self.base + "/artifact", headers=self.headers).json(), artifact)
        deleted = self.client.delete(self.base, headers=self.headers)
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(self.client.get(self.base + "/artifact", headers=self.headers).status_code, 404)

    def test_replacing_extraction_invalidates_matching_and_manual_put_also_removes_artifact(self):
        extracted = self.client.post(self.base + "/extract", headers=self.headers)
        self.assertEqual(extracted.status_code, 200)
        matching = self.client.put(self.base + "/matching", json={"schema_version": "1.0", "recommendations": []},
                                   headers={**self.headers, "If-Match": extracted.headers["etag"]})
        self.assertEqual(matching.status_code, 200, matching.text)
        self.assertEqual(self.client.post(self.base + "/extract", headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get(self.base + "/matching", headers=self.headers).status_code, 404)
        updated = self.client.put(self.base + "/extraction", headers=self.headers,
                                  json={**extracted.json(), "warnings": ["Worker replacement"]})
        self.assertEqual(updated.status_code, 200)
        self.assertNotEqual(updated.headers["etag"], extracted.headers["etag"])
        self.assertEqual(self.client.get(self.base + "/artifact", headers=self.headers).status_code, 404)

    def test_invalid_projection_is_rejected_before_persistence(self):
        with patch.object(ingestion.extraction, "to_api_extraction", return_value={"pages": []}):
            response = self.client.post(self.base + "/extract", headers=self.headers)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get(self.base + "/artifact", headers=self.headers).status_code, 404)
        self.assertEqual(self.client.get(self.base + "/extraction", headers=self.headers).status_code, 404)
        self.assertEqual(self.client.get(self.base, headers=self.headers).json()["status"], "awaiting_extraction")

    def test_unavailable_parser_preserves_upload_and_worker_support(self):
        with patch.object(ingestion, "extraction", None):
            capability = self.client.get("/api/v1/capabilities", headers=self.headers).json()
            self.assertFalse(capability["extraction"])
            response = self.client.post(self.base + "/extract", headers=self.headers)
            self.assertEqual(response.status_code, 503)
            manual = self.client.put(self.base + "/extraction", headers=self.headers,
                                     json={"schema_version": "1.0", "pages": [{"page": 1, "text": "Worker text"}]})
            self.assertEqual(manual.status_code, 200)

    def test_missing_document_and_storage_errors_publish_no_artifact(self):
        missing = "/api/v1/documents/00000000-0000-4000-8000-000000000000"
        self.assertEqual(self.client.post(missing + "/extract", headers=self.headers).status_code, 404)
        self.assertEqual(self.client.get(missing + "/artifact", headers=self.headers).status_code, 404)
        store = self.client.app.state.store
        with patch.object(store, "save_extraction", side_effect=sqlite3.OperationalError("private database detail")):
            failure = self.client.post(self.base + "/extract", headers=self.headers)
        self.assertEqual(failure.status_code, 503)
        self.assertNotIn("private database detail", failure.text)
        store.file_path(self.document_id).unlink()
        self.assertEqual(self.client.post(self.base + "/extract", headers=self.headers).status_code, 503)
        self.assertEqual(self.client.get(self.base + "/artifact", headers=self.headers).status_code, 404)
        self.assertEqual(self.client.get(self.base + "/extraction", headers=self.headers).status_code, 404)

    def test_failed_artifact_write_rolls_back_projection_and_matching(self):
        first = self.client.post(self.base + "/extract", headers=self.headers)
        store = self.client.app.state.store
        old_artifact = store.result(self.document_id, "artifact")
        store.save_matching(self.document_id, {"recommendations": []}, first.headers["etag"])
        new_payload = {**first.json(), "warnings": ["Changed"]}
        with self.assertRaises(TypeError):
            store.save_extraction(self.document_id, new_payload, artifact={"invalid": object()})
        self.assertEqual(store.result(self.document_id, "extraction"), first.json())
        self.assertEqual(store.result(self.document_id, "artifact"), old_artifact)
        self.assertIsNotNone(store.result(self.document_id, "matching"))
        self.assertEqual(store.get(self.document_id)["status"], "matched")


class IngestionBatchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.input = self.root / "input"
        self.input.mkdir()
        self.output = self.root / "output"
        self.store = Store(self.root / "data")
        self.store.initialize()

    def test_concurrent_deduplication_works_across_store_instances(self):
        content = pdf_bytes("Report fixture", "Same source bytes.")

        def register(index):
            store = Store(self.store.root)
            return store.create(ingestion.new_document(f"source-{index}.pdf", len(content)), content, reuse_existing=True)

        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = {document["id"] for document in pool.map(register, range(4))}
        self.assertEqual(len(ids), 1)
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(len(list(self.store.uploads.glob("*.pdf"))), 1)

    def test_cli_exports_chronology_provenance_and_partial_failures_without_duplicates(self):
        early = pdf_bytes("Report date: 2022-05-23", "Patient: Example Name", "Date of birth: 1980-01-01",
                          "Collection date: 2022-05-20", "Historical note from 2021-05-01.")
        later = pdf_bytes("Report date: 2024-02-09", "Patient: Example Name", "Date of birth: 1980-01-01",
                          "Collection date: 2024-02-08", "An updated narrative.")
        other = pdf_bytes("Report date: 2023-01-09", "Patient: Example Name", "Date of birth: 1990-01-01")
        unknown = pdf_bytes("Report date: 2023-01-11", "Patient: Example Name")
        fixtures = {
            "z-earlier.PDF": early, "a-later.pdf": later, "another-patient.pdf": other,
            "nested/alias.pdf": early, "nested/unknown.pdf": unknown, "damaged.pdf": b"%PDF-1.7\nbroken body",
            "manifest.json": b"not a source for extraction",
        }
        (self.input / "nested").mkdir()
        for filename, content in fixtures.items():
            (self.input / filename).write_bytes(content)
        previous_upload = self.store.create(ingestion.new_document("existing-upload.pdf", len(early)), early)
        args = ["--input", str(self.input), "--output", str(self.output), "--data-dir", str(self.store.root)]
        with patch("sys.stdout", new_callable=io.StringIO) as stdout, patch("sys.stderr", new_callable=io.StringIO) as stderr:
            self.assertEqual(ingest_documents.main(args), 1)
        self.assertIn("Extracted 5/6 input PDFs into 4 unique documents", stdout.getvalue())
        self.assertIn("damaged.pdf", stderr.getvalue())
        self.assertNotIn("Historical note", stdout.getvalue() + stderr.getvalue())
        corpus = json.loads((self.output / "corpus.json").read_text(encoding="utf-8"))
        self.assertEqual(len(corpus["documents"]), 4)
        first = corpus["documents"][0]
        self.assertEqual(first["id"], previous_upload["id"])
        self.assertEqual(first["input_paths"], ["nested/alias.pdf", "z-earlier.PDF"])
        self.assertEqual(first["artifact"]["source"]["filename"], "existing-upload.pdf")
        profile = json.loads((self.output / "profile.json").read_text(encoding="utf-8"))
        patient_timeline = profile["patients"][0]["timeline"]
        self.assertEqual([entry["date"] for entry in patient_timeline], ["2022-05-23", "2024-02-09"])
        self.assertEqual([entry["document"]["collection_date"]["iso_date"] for entry in patient_timeline],
                         ["2022-05-20", "2024-02-08"])
        self.assertIn("Historical note from 2021-05-01.", patient_timeline[0]["pages"][0]["text"])
        self.assertEqual(len(profile["patients"]), 2)
        self.assertEqual(profile["unassigned_documents"][0]["missing_identity_fields"], ["date_of_birth"])
        for record in corpus["documents"]:
            stored = self.store.result(record["id"], "artifact")
            self.assertEqual(record["artifact"], stored)
            self.assertTrue((self.output / record["artifact_path"]).is_file())
            self.assertTrue((self.output / record["text_path"]).is_file())
        stored_ids = {document["id"] for document in self.store.list()}
        renewed = ingestion.ingest_directory(self.input, self.output, self.store.root)
        self.assertEqual(renewed, corpus)
        self.assertEqual({document["id"] for document in self.store.list()}, stored_ids)
        self.assertEqual(len(stored_ids), 5)
        self.assertEqual({name: (self.input / name).read_bytes() for name in fixtures}, fixtures)

    def test_profile_keeps_conflicting_patient_identifiers_separate(self):
        for index, lines in enumerate([("INS: 12 34",), ("INS: 56 78",), ("A report without an identifier.",)]):
            content = pdf_bytes("Patient: Example Name", "Date of birth: 1980-01-01", *lines)
            (self.input / f"fixture-{index}.pdf").write_bytes(content)
        ingestion.ingest_directory(self.input, self.output, self.store.root)
        profile = json.loads((self.output / "profile.json").read_text(encoding="utf-8"))
        self.assertEqual({patient["identity"]["ins"] for patient in profile["patients"]}, {"1234", "5678"})
        self.assertEqual([len(patient["timeline"]) for patient in profile["patients"]], [1, 1])
        self.assertEqual(profile["unassigned_documents"][0]["missing_identity_fields"], ["ins"])


if __name__ == "__main__":
    unittest.main()
