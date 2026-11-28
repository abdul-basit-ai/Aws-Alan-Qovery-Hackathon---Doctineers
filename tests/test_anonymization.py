import io
import json
import re
import unittest
from pathlib import Path

import pymupdf
from pypdf import PdfReader

from app.anonymization import AnonymizationError, anonymize_pdf, build_context, sanitize_payload, sanitize_text


DEMO = Path(__file__).resolve().parents[1] / "demo"


def selectable(*lines):
    doc = pymupdf.open()
    page = doc.new_page()
    for index, line in enumerate(lines):
        page.insert_text((40, 65 + 23 * index), line, fontsize=11)
    return doc


def text_in(content):
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)


class AnonymizationTests(unittest.TestCase):
    def test_payload_recognizes_aliases_dates_and_numbers_keeps_demographics(self):
        profile = {"name": "Élodie Martin", "date_of_birth": "1986-02-24", "username": "em-private"}
        artifact = {"patient": {"name": {"value": "Mme MARTIN Élodie"}, "ins": {"value": "2 86 02 75 111 042 18"}}}
        context = build_context(profile, [artifact])
        payload = {"label": "Patient: Élodie Martin | Age: 40 | Sex: F | Weight: 71 kg",
                   "notes": ["ELODIE / Martin / em-private. 24 février 1986; February 24, 1986; 24-02-86.",
                             "NIR: 286027511104218; SSN: 123-45-6789. Report date: 02/07/2026."],
                   "date_of_birth": "1986-02-24", "score": 42, "source_page": 1}
        result = sanitize_payload(payload, context)
        encoded = json.dumps(result, ensure_ascii=False).casefold()
        for identifier in ("élodie", "elodie", "martin", "em-private", "février", "february", "24-02-86",
                           "286027511104218", "123-45-6789", "1986-02-24"):
            self.assertNotIn(identifier, encoded)
        for fact in ("Age: 40", "Sex: F", "Weight: 71 kg", "02/07/2026"):
            self.assertIn(fact, json.dumps(result))
        self.assertEqual(result["score"], 42)
        self.assertEqual(payload["date_of_birth"], "1986-02-24")

    def test_unknown_labeled_identity_and_repeats_in_comments(self):
        sanitized = sanitize_text("Patient name: Jane Smith | DOB: May 8, 1975 | Age: 51.\n"
                                  "Smith returned on 07/02/2026. Date of birth: 1975-05-08. SSN: 123456789.",
                                  build_context({}, []))
        for value in ("Jane", "Smith", "May 8", "1975", "123456789"):
            self.assertNotIn(value, sanitized)
        self.assertIn("Age: 51", sanitized)
        self.assertIn("07/02/2026", sanitized)

    def test_new_pdf_discards_private_objects_and_hidden_identifiers(self):
        with selectable("Patient name: Jane Smith | DOB: 1975-05-08 | Age: 51 | Sex: F | Weight: 71 kg",
                        "US SSN: 123-45-6789", "Smith returned on 02/07/2026. AST 44 U/L.",
                        "May 8, 1975. 08/05/1975. Jane reviewed the result.") as original:
            original.set_metadata({"author": "private-author", "subject": "private-subject"})
            original.set_xml_metadata("<meta>private-xml</meta>")
            original.set_toc([[1, "private-bookmark", 1]])
            original.embfile_add("private-attachment.txt", b"private-attachment-body")
            page = original[0]
            page.add_text_annot((40, 250), "private-annotation")
            field = pymupdf.Widget()
            field.field_name = "private-form"
            field.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
            field.rect = pymupdf.Rect(40, 270, 190, 290)
            field.field_value = "private-form-value"
            page.add_widget(field)
            page.insert_text((40, 315), "private-hidden", render_mode=3)
            source = original.tobytes()
        clean = anonymize_pdf(source, build_context({}, []))
        self.assertIn("Jane Smith", text_in(source))
        visible = text_in(clean)
        for fact in ("Age: 51", "Sex: F", "Weight: 71 kg", "AST 44 U/L", "02/07/2026"):
            self.assertIn(fact, visible)
        for forbidden in ("private-", "Jane", "Smith", "1975", "123-45-6789"):
            self.assertNotIn(forbidden, visible)
        with pymupdf.open(stream=clean) as reopened:
            self.assertEqual(reopened.embfile_count(), 0)
            self.assertFalse(reopened.get_toc())
            self.assertFalse(reopened.get_xml_metadata())
            self.assertFalse(list(reopened[0].annots()))
            self.assertFalse(list(reopened[0].widgets()))
            self.assertFalse(reopened.metadata.get("author"))
            for xref in range(1, reopened.xref_length()):
                self.assertNotIn("private-", reopened.xref_object(xref))
                self.assertNotIn(b"private-", reopened.xref_stream(xref) or b"")

    def test_rejects_image_mixed_blank_and_malformed_input(self):
        with selectable("Clinical measurement 42 units") as doc:
            pixmap = doc[0].get_pixmap(matrix=pymupdf.Matrix(0.2, 0.2))
            doc[0].insert_image(pymupdf.Rect(45, 100, 135, 160), pixmap=pixmap)
            mixed = doc.tobytes()
        with pymupdf.open() as doc:
            page = doc.new_page()
            blank = doc.tobytes()
            page.insert_image(page.rect, pixmap=pixmap)
            scanned = doc.tobytes()
        for source in (mixed, scanned, blank, b"private-patient-corrupt"):
            with self.subTest(length=len(source)):
                with self.assertRaisesRegex(AnonymizationError, "manual anonymization"):
                    anonymize_pdf(source, build_context({}, []))

    def test_twenty_demo_pdfs_remove_identity_and_keep_clinical_cells(self):
        records = json.loads((DEMO / "handoff/corpus.json").read_text(encoding="utf-8"))["documents"]
        self.assertEqual(len(records), 20)
        artifacts = [record["artifact"] for record in records]
        context = build_context({}, artifacts)
        cells = 0
        for artifact in artifacts:
            filename = artifact["source"]["filename"]
            with self.subTest(document=filename[:2]):
                source = (DEMO / "pdfs" / filename).read_bytes()
                clean = anonymize_pdf(source, context)
                text = text_in(clean)
                condensed = "".join(text.split()).casefold()
                self.assertNotRegex(text.casefold(), r"mercier|claire|14/03/1981|1981-03-14")
                self.assertNotIn("281037511104218", condensed)
                self.assertIn(artifact["document"]["report_date"]["value"], text)
                self.assertIn(f'({artifact["patient"]["age"]["value"]}ans)', condensed)
                self.assertIn("sexe:f", condensed)
                for observation in artifact["observations"]:
                    for key in ("name", "value_raw", "unit", "reference_range"):
                        value = observation.get(key)
                        if value:
                            self.assertIn("".join(value.split()).casefold(), condensed)
                    cells += 1
                if filename.startswith("07"):
                    self.assertIsNotNone(re.search(r"Poids\s+67\s+kg", text))
                self.assertEqual((DEMO / "pdfs" / filename).read_bytes(), source)
        self.assertEqual(cells, 45)
