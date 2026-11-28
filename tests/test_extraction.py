import hashlib
import io
import json
import tempfile
import unittest
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.extraction import ExtractionError, extract_pdf, to_api_extraction
from app.schemas import Extraction


CORPUS = Path(__file__).resolve().parents[1] / "demo"
if not (CORPUS / "pdfs").is_dir():
    CORPUS = Path(__file__).resolve().parents[1] / "data/documents/claire_45yo_20_pdfs"


def normalized(text):
    return " ".join(text.split())


def source_rows(pdf_page):
    baselines = defaultdict(list)

    def capture(text, matrix, text_matrix, font, size):
        if text.strip():
            baselines[round(text_matrix[5], 2)].append((text_matrix[4], normalized(text)))

    raw = pdf_page.extract_text(visitor_text=capture)
    rows = [dict(sorted(baselines[y])) for y in sorted(baselines, reverse=True)]
    return raw, rows


def table_rows_from_source(rows):
    headers = ("ANALYSE / BIOMARQUEUR", "RÉSULTAT", "UNITÉ", "VALEURS DE RÉF.")
    for index, row in enumerate(rows):
        if tuple(row.values()) == headers:
            columns = tuple(row)
            cells = []
            for line in rows[index + 1:]:
                if columns[0] not in line or columns[1] not in line:
                    break
                cells.append(tuple(line.get(x, "") for x in columns))
            return cells
    return []


def add_text_page(writer, fragments):
    page = writer.add_blank_page(width=500, height=700)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/TestFont"): font}),
    })
    stream = DecodedStreamObject()
    operators = [
        f"BT /TestFont 10 Tf 1 0 0 1 {x} {y} Tm <{text.encode('ascii').hex()}> Tj ET"
        for x, y, text in fragments
    ]
    stream.set_data("\n".join(operators).encode("ascii"))
    page.replace_contents(stream)


class ExtractionBoundaryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "fixture.pdf"

    def test_multipage_table_and_conflicting_report_dates(self):
        writer = PdfWriter()
        add_text_page(writer, [(35, 650, "Report date: 01/01/2026"), (35, 600, "First visit.")])
        add_text_page(writer, [
            (35, 650, "Report date: 02/01/2026"),
            (35, 600, "Analyte"), (200, 600, "Result"), (280, 600, "Unit"), (350, 600, "Range"),
            (35, 580, "Control"), (200, 580, "-1.5 *"), (280, 580, "units"), (350, 580, "> 0"),
        ])
        writer.write(self.path)
        artifact = extract_pdf(self.path)
        self.assertEqual([page["page"] for page in artifact["pages"]], [1, 2])
        self.assertEqual([p["document"]["report_date"]["iso_date"] for p in artifact["pages"]],
                         ["2026-01-01", "2026-01-02"])
        self.assertNotIn("report_date", artifact["document"])
        observation, = artifact["observations"]
        self.assertEqual((observation["name"], observation["value_raw"], observation["unit"],
                          observation["reference_range"], observation["flag"], observation["source_page"]),
                         ("Control", "-1.5 *", "units", "> 0", "*", 2))
        projected = Extraction.model_validate(to_api_extraction(artifact))
        self.assertIn(projected.observations[0].source_quote, projected.pages[1].text)
        self.assertFalse(artifact["quality"]["warnings"])

    def test_blank_and_image_only_pages_require_review(self):
        writer = PdfWriter()
        add_text_page(writer, [(35, 650, "Readable cover")])
        writer.add_blank_page(width=500, height=700)
        scan = Image.new("RGB", (300, 100), "white")
        ImageDraw.Draw(scan).text((10, 10), "Raster-only text", fill="black")
        raster = io.BytesIO()
        scan.save(raster, format="PDF")
        writer.append(PdfReader(raster))
        writer.write(self.path)
        artifact = extract_pdf(self.path)
        self.assertEqual(artifact["source"]["page_count"], 3)
        self.assertEqual(artifact["quality"]["readable_pages"], 1)
        self.assertEqual(artifact["quality"]["pages_requiring_ocr"], [2, 3])
        self.assertEqual(artifact["quality"]["pages_requiring_review"], [2, 3])
        cover, blank, image = artifact["pages"]
        self.assertEqual(cover["text"], "Readable cover")
        self.assertEqual((blank["text"], image["text"]), ("", ""))
        self.assertFalse(blank["images"])
        self.assertTrue(image["images"])
        self.assertFalse(artifact["observations"])
        self.assertTrue(to_api_extraction(artifact)["warnings"])

    def test_locked_pdf_produces_actionable_error(self):
        writer = PdfWriter()
        writer.add_blank_page(width=500, height=700)
        writer.encrypt("synthetic-password", algorithm="RC4-128")
        writer.write(self.path)
        with self.assertRaisesRegex(ExtractionError, "password|unlocked"):
            extract_pdf(self.path)

    def test_malformed_pdf_produces_sanitized_error(self):
        for data in (b"unreadable private contents", b"%PDF-1.7\nunreadable private contents"):
            with self.subTest(header=data[:4]):
                self.path.write_bytes(data)
                with self.assertRaises(ExtractionError) as caught:
                    extract_pdf(self.path)
                self.assertNotIn("private", str(caught.exception))
                self.assertNotIn(str(self.path), str(caught.exception))


@unittest.skipUnless((CORPUS / "pdfs").is_dir(), "The optional synthetic PDF corpus is absent")
class ExtractionCorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads((CORPUS / "manifest.json").read_text(encoding="utf-8"))
        cls.records = {}
        for path in sorted((CORPUS / "pdfs").glob("*.pdf")):
            original = path.read_bytes()
            reader = PdfReader(io.BytesIO(original))
            raw, rows = source_rows(reader.pages[0])
            cls.records[path.name] = (path, hashlib.sha256(original).hexdigest(), len(reader.pages),
                                      raw, rows, extract_pdf(path))

    def test_every_original_and_ordered_page_line(self):
        self.assertEqual(len(self.records), 20)
        self.assertEqual(set(self.records), {doc["filename"] for doc in self.manifest["documents"]})
        for name, (path, digest, count, raw, rows, artifact) in self.records.items():
            with self.subTest(document=name[:2]):
                self.assertEqual(artifact["source"]["filename"], name)
                self.assertEqual(artifact["source"]["sha256"], digest)
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
                self.assertEqual(count, 1)
                self.assertEqual(artifact["source"]["page_count"], count)
                page, = artifact["pages"]
                self.assertEqual(page["page"], 1)
                self.assertEqual(page["raw_text"], raw)
                self.assertEqual(Counter("".join(page["text"].split())), Counter("".join(raw.split())))
                expected = [normalized(" ".join(row.values())) for row in rows]
                self.assertEqual([normalized(line) for line in page["text"].splitlines()], expected)
                self.assertEqual([normalized(line["text"]) for line in page["lines"]], expected)
                self.assertEqual(normalized(page["layout_text"]), normalized(page["text"]))
                self.assertEqual(" ".join(w["text"] for w in page["words"]), normalized(page["text"]))
                self.assertEqual(artifact["quality"]["warnings"], [])
                self.assertEqual(artifact["quality"]["pages_requiring_ocr"], [])
                assigned = [word for line in page["lines"] for word in line["word_indices"]]
                self.assertEqual(sorted(assigned), list(range(len(page["words"]))))
                for word in page["words"]:
                    x0, top, x1, bottom = word["bbox"]
                    self.assertTrue(0 <= x0 < x1 <= page["width"])
                    self.assertTrue(0 <= top < bottom <= page["height"])

    def test_evidence_identity_dates_and_projection(self):
        patient = self.manifest["patient"]
        for document in self.manifest["documents"]:
            with self.subTest(document=document["num"]):
                artifact = self.records[document["filename"]][-1]
                page, = artifact["pages"]
                identity = artifact["patient"]
                self.assertEqual(set(identity["name"]["value"].removeprefix("Mme ").split()),
                                 set(patient["full_name"].split()))
                self.assertEqual(identity["date_of_birth"]["iso_date"], patient["birth_date"])
                self.assertEqual(identity["age"]["value"], document["patient_age"].split()[0])
                self.assertEqual(identity["sex"]["value"], patient["sex"])
                self.assertEqual(artifact["document"]["report_date"]["iso_date"], document["iso_date"])
                if document["category"] == "lab":
                    self.assertEqual(artifact["document"]["collection_date"]["iso_date"], document["iso_date"])
                for field in (*identity.values(), *artifact["document"].values(), *artifact["date_mentions"],
                              *artifact["sections"], *artifact["observations"]):
                    self.assertEqual(field["source_page"], page["page"])
                    self.assertTrue(field["source_quote"].strip())
                    self.assertIn(normalized(field["source_quote"]), normalized(page["text"]))
                for section in artifact["sections"]:
                    self.assertEqual(normalized(section["heading"] + " " + section["text"]),
                                     normalized(section["source_quote"]))
                projection = Extraction.model_validate(to_api_extraction(artifact))
                self.assertEqual(projection.pages[0].text, page["text"])
                self.assertEqual(len(projection.observations), len(artifact["observations"]))
                self.assertEqual(json.loads(json.dumps(artifact))["source"], artifact["source"])

    def test_all_table_cells_match_independent_pdf_text_positions(self):
        total = 0
        for name, (_, _, _, _, rows, artifact) in self.records.items():
            with self.subTest(document=name[:2]):
                expected = table_rows_from_source(rows)
                tables = artifact["pages"][0]["tables"]
                self.assertEqual(len(tables), int(bool(expected)))
                actual = [tuple(c["text"] for c in row["cells"]) for t in tables for row in t["rows"]]
                self.assertEqual(actual, expected)
                observations = artifact["observations"]
                self.assertEqual(len(observations), len(expected))
                for item, (label, raw, unit, reference) in zip(observations, expected):
                    self.assertEqual((item["name"], item["value_raw"], item.get("unit", ""),
                                      item.get("reference_range", "")), (label, raw, unit, reference))
                    self.assertEqual(item["value"], raw.removesuffix(" *"))
                    self.assertEqual(item.get("flag"), "*" if raw.endswith(" *") else None)
                total += len(expected)
        self.assertEqual(total, 45)

    def test_longitudinal_narratives_negations_and_referral_score(self):
        artifacts = {int(name[:2]): record[-1] for name, record in self.records.items()}
        checks = {
            7: ["de sa propre hauteur", "traumatisme de faible énergie", "distale du radius gauche",
                "diabète de type 2", "Metformine 1000 mg matin et soir"],
            9: ["dernière HbA1c rapportée à 6,7 %", "Absence totale de signe de rétinopathie"],
            10: ["diabète de type 2", "Mère opérée d'une fracture cervicale vraie du col fémoral à 72 ans",
                 "PREDNISONE (CORTANCYL) par voie orale", "20 mg le matin pendant 1 mois, puis 15 mg le matin "
                 "pendant 1 mois, puis 10 mg le matin pendant 2 mois", "4 mois consécutifs"],
            13: ["arrêtée en mai 2025"],
            15: ["T-score = -2,7 DS", "Z-score = -2,4 DS", "col fémoral (-2,1 DS)"],
            18: ["hémogramme non prescrit"],
            20: ["stade F0-F1", "ne présente pas de maladie fibrosante du foie"],
        }
        for number, phrases in checks.items():
            with self.subTest(document=number):
                sections = [normalized(section["text"]) for section in artifacts[number]["sections"]]
                for phrase in phrases:
                    self.assertTrue(any(phrase in section for section in sections), phrase)
        enzyme_rows = {r["name"]: r["value"] for r in artifacts[18]["observations"]}
        self.assertEqual((enzyme_rows["ASAT (TGO)"], enzyme_rows["ALAT (TGP)"],
                          enzyme_rows["Hémoglobine glyquée (HbA1c)"]), ("44", "36", "6,8"))
        self.assertFalse(any("plaquette" in name.lower() for name in enzyme_rows))
        blood_rows = {r["name"]: r["value"] for r in artifacts[19]["observations"]}
        self.assertEqual(blood_rows["Plaquettes (Numération)"], "195")
        self.assertFalse(any("ASAT" in name or "ALAT" in name for name in blood_rows))
        scores = [(number, row["value"]) for number, artifact in artifacts.items()
                  for row in artifact["observations"] if "FIB-4" in row["name"]]
        self.assertEqual(scores, [(20, "1,69")])
        liver_rows = {r["name"]: (r["value"], r.get("unit")) for r in artifacts[20]["observations"]}
        self.assertEqual(liver_rows["Élasticité hépatique médiane (LSM)"], ("4,8", "kPa"))
