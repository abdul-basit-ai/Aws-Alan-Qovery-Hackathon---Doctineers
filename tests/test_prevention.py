import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from app.main import create_app
from app.prevention import assess, patient_key

if __package__:
    from .test_extraction import add_text_page
else:
    from test_extraction import add_text_page


def artifact(day, lines=(), observations=(), name="Mme Claire Martin"):
    text = "\n".join(lines) or "Compte-rendu"
    return {
        "patient": {
            "name": {"value": name}, "date_of_birth": {"iso_date": "1980-03-12"},
            "sex": {"value": "F"}, "age": {"value": "45"},
        },
        "document": {"report_date": {"iso_date": day}},
        "pages": [{"page": 1, "text": text}],
        "sections": [{"heading": "", "text": text, "source_page": 1, "source_quote": text}] if lines else [],
        "observations": [
            {"name": label, "value": value, "unit": unit, "source_page": 1, "source_quote": f"{label} {value} {unit}"}
            for label, value, unit in observations
        ],
    }


def record(number, item):
    return {"id": f"doc-{number}", "filename": f"{number:02d}.pdf", "artifact": item}


WRIST = artifact("2025-01-10", ["Chute de sa propre hauteur, traumatisme de faible énergie.",
                                "Fracture distale du radius gauche.", "Antécédents : diabète de type 2."])
FAMILY = artifact("2025-02-03", ["Mère opérée d'une fracture cervicale vraie du col fémoral à 72 ans.",
                                 "PREDNISONE (CORTANCYL) par voie orale, 20 mg puis 10 mg, 4 mois consécutifs."])
LIVER_ENZYMES = artifact("2025-03-01", observations=[("ASAT (TGO)", "44", "UI/L"), ("ALAT (TGP)", "36", "UI/L"),
                                                     ("Hémoglobine glyquée (HbA1c)", "6,8", "%")])
BLOOD_COUNT = artifact("2025-03-08", observations=[("Plaquettes (Numération)", "195", "G/L")])
DXA = artifact("2025-04-02", ["Rachis lombaire : T-score = -2,7 DS ; Z-score = -2,4 DS.", "Col fémoral (-2,1 DS)."])
FIBROSCAN = artifact("2025-04-20", observations=[("Élasticité hépatique médiane (LSM)", "4,8", "kPa")])


def rules(result):
    patient, = result["patients"]
    return patient, {item["id"]: item for item in patient["recommendations"]}


class PreventionRuleTests(unittest.TestCase):
    def test_fib4_combines_enzymes_and_platelets_from_two_documents(self):
        patient, found = rules(assess([record(18, LIVER_ENZYMES)], {}))
        liver = found["liver-fibrosis-fib4"]
        self.assertEqual(liver["status"], "needs_information")
        self.assertEqual([item["item"] for item in patient["missing_data"]], ["Platelet count (complete blood count)"])

        patient, found = rules(assess([record(18, LIVER_ENZYMES), record(19, BLOOD_COUNT)], {}))
        liver = found["liver-fibrosis-fib4"]
        self.assertEqual(liver["computed"]["fib4"], 1.69)
        self.assertEqual(liver["computed"]["age"], 45)
        self.assertEqual(liver["status"], "action_recommended")
        self.assertTrue(liver["critical"])
        self.assertEqual(liver["review_status"], "pending")
        self.assertIn("combining 2 documents", liver["rationale"])
        sources = {evidence["document_id"] for criterion in liver["criteria"] for evidence in criterion["evidence"]}
        self.assertEqual(sources, {"doc-18", "doc-19"})
        self.assertEqual(patient["missing_data"], [])

    def test_later_fibroscan_completes_the_liver_pathway(self):
        _, found = rules(assess([record(18, LIVER_ENZYMES), record(19, BLOOD_COUNT), record(20, FIBROSCAN)], {}))
        liver = found["liver-fibrosis-fib4"]
        self.assertEqual(liver["status"], "completed")
        self.assertFalse(liver["critical"])
        self.assertEqual(liver["computed"]["liver_stiffness_kpa"], 4.8)

    def test_low_fib4_is_not_indicated(self):
        normal = artifact("2025-03-01", observations=[("ASAT", "20", "UI/L"), ("ALAT", "25", "UI/L"),
                                                      ("Plaquettes", "300000", "/mm3")])
        _, found = rules(assess([record(1, normal)], {}))
        self.assertEqual(found["liver-fibrosis-fib4"]["status"], "not_indicated")
        self.assertEqual(found["liver-fibrosis-fib4"]["computed"]["platelets"], 300)

    def test_fragility_fracture_family_history_and_steroids_indicate_dxa(self):
        patient, found = rules(assess([record(7, WRIST), record(10, FAMILY)], {}))
        bone = found["bone-density-dxa"]
        self.assertEqual(bone["status"], "action_recommended")
        self.assertEqual(bone["review_status"], "pending")
        statuses = {criterion["name"]: criterion["status"] for criterion in bone["criteria"]}
        self.assertEqual(statuses["Fragility fracture"], "met")
        self.assertEqual(statuses["Parent's hip fracture"], "met")
        self.assertEqual(statuses["Oral glucocorticoids for 3 months or more"], "met")
        parent = next(c for c in bone["criteria"] if c["name"] == "Parent's hip fracture")
        self.assertEqual(parent["evidence"][0]["document_id"], "doc-10")
        self.assertNotIn("parental_hip_fracture", [question["id"] for question in patient["questions"]])

    def test_dxa_result_reports_osteoporosis(self):
        _, found = rules(assess([record(7, WRIST), record(10, FAMILY), record(15, DXA)], {}))
        bone = found["bone-density-dxa"]
        self.assertEqual(bone["computed"]["t_score"], -2.7)
        self.assertEqual(bone["status"], "action_recommended")
        self.assertTrue(bone["critical"])
        self.assertIn("Osteoporosis", bone["title"])

    def test_missing_family_history_becomes_a_question_and_answer_closes_it(self):
        menopause = artifact("2025-05-01", ["Patiente ménopausée depuis 2024, sans traitement hormonal."])
        patient, found = rules(assess([record(13, menopause)], {}))
        self.assertEqual(found["bone-density-dxa"]["status"], "needs_information")
        self.assertEqual([question["id"] for question in patient["questions"]], ["parental_hip_fracture"])

        key = patient["patient_key"]
        answer = {(key, "parental_hip_fracture"): {"answer": "yes", "answered_at": "2025-05-02T10:00:00+00:00"}}
        patient, found = rules(assess([record(13, menopause)], answer))
        bone = found["bone-density-dxa"]
        self.assertEqual(bone["status"], "action_recommended")
        parent = next(c for c in bone["criteria"] if c["name"] == "Parent's hip fracture")
        self.assertEqual(parent["evidence"][0]["source"], "patient_answer")
        self.assertEqual(patient["questions"][0]["answer"], "yes")

    def test_negated_and_premenopausal_mentions_are_ignored(self):
        notes = artifact("2025-05-01", ["Pas de fracture de faible énergie.", "Patiente non ménopausée."])
        patient, found = rules(assess([record(1, notes)], {}))
        statuses = {c["name"]: c["status"] for c in found["bone-density-dxa"]["criteria"]}
        self.assertEqual(statuses["Fragility fracture"], "unknown")
        self.assertEqual(statuses["Postmenopausal"], "unknown")
        self.assertIn("menopause", [question["id"] for question in patient["questions"]])

    def test_documents_group_by_identity_and_unidentified_are_unassigned(self):
        other = artifact("2025-01-01", ["Fracture du poignet."], name="Jean Dupont")
        anonymous = {"pages": [{"page": 1, "text": "Texte"}], "observations": []}
        result = assess([record(1, WRIST), record(2, artifact("2025-02-01", name="MARTIN Claire")),
                         record(3, other), record(4, anonymous)], {})
        self.assertEqual(sorted(p["document_count"] for p in result["patients"]), [1, 2])
        self.assertEqual([item["document_id"] for item in result["unassigned_documents"]], ["doc-4"])
        self.assertEqual(patient_key("Mme Claire Martin", "1980-03-12"), patient_key("MARTIN Claire", "1980-03-12"))


def lab_pdf(rows, day):
    fragments = [(35, 650, "Patient: Claire Martin | Date of birth: 12/03/1980 (45 years) | Sex: F"),
                 (35, 636, f"Report date: {day}"),
                 (35, 600, "ANALYSE"), (220, 600, "RESULTAT"), (300, 600, "UNITE"), (370, 600, "VALEURS")]
    for index, (label, value, unit) in enumerate(rows):
        y = 586 - 14 * index
        fragments += [(35, y, label), (220, y, value), (300, y, unit), (370, y, "10 - 40")]
    writer = PdfWriter()
    add_text_page(writer, fragments)
    stream = io.BytesIO()
    writer.write(stream)
    return stream.getvalue()


DEMO = Path(__file__).resolve().parents[1] / "demo" / "pdfs"


@unittest.skipUnless(DEMO.is_dir(), "The synthetic demo corpus is absent")
class DemoCorpusRuleTests(unittest.TestCase):
    def test_claire_timeline_reproduces_the_clinical_story(self):
        from app.extraction import extract_pdf

        inputs = [{"id": path.name[:2], "filename": path.name, "artifact": extract_pdf(path)} for path in sorted(DEMO.glob("*.pdf"))]
        result = assess(inputs, {})
        self.assertEqual(result["unassigned_documents"], [])
        patient, found = rules(result)
        self.assertEqual(patient["document_count"], 20)
        liver = found["liver-fibrosis-fib4"]
        self.assertEqual(liver["computed"]["fib4"], 1.69)
        self.assertEqual(liver["status"], "completed")
        sources = {criterion["name"]: {e["document_id"] for e in criterion["evidence"]} for criterion in liver["criteria"]}
        self.assertEqual(sources["AST (ASAT)"], {"18"})
        self.assertEqual(sources["Platelet count (complete blood count)"], {"19"})
        self.assertEqual(sources["Liver elastography (FibroScan)"], {"20"})
        bone = found["bone-density-dxa"]
        self.assertEqual(bone["computed"]["t_score"], -2.7)
        self.assertTrue(bone["critical"])
        sources = {criterion["name"]: {e["document_id"] for e in criterion["evidence"]} for criterion in bone["criteria"]}
        self.assertIn("07", sources["Fragility fracture"])
        self.assertIn("10", sources["Parent's hip fracture"])
        self.assertIn("10", sources["Oral glucocorticoids for 3 months or more"])

        without_followup = [item for item in inputs if item["id"] not in {"15", "20"}]
        _, found = rules(assess(without_followup, {}))
        self.assertEqual(found["liver-fibrosis-fib4"]["title"], "FIB-4 1.69: order a FibroScan")
        self.assertEqual(found["bone-density-dxa"]["title"], "Prescribe a bone densitometry (DXA)")


class AssessmentApiTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"APP_ENV": "development", "APP_API_TOKEN": "rules", "DATA_DIR": directory}))
        self.client = self.enterContext(TestClient(create_app()))
        self.client.headers["Authorization"] = "Bearer rules"

    def add(self, content):
        upload = self.client.post("/api/v1/documents", files={"file": (f"{uuid4().hex}.pdf", content, "application/pdf")})
        self.assertEqual(upload.status_code, 201)
        self.assertEqual(self.client.post(f"/api/v1/documents/{upload.json()['id']}/extract").status_code, 200)
        return upload.json()["id"]

    def liver(self):
        result = self.client.get("/api/v1/assessment")
        self.assertEqual(result.status_code, 200)
        patient, found = rules(result.json())
        return patient, found["liver-fibrosis-fib4"]

    def test_each_upload_reevaluates_and_answers_persist(self):
        self.assertEqual(self.client.get("/api/v1/assessment").json()["patients"], [])
        enzymes = self.add(lab_pdf([("ASAT", "44", "UI/L"), ("ALAT", "36", "UI/L")], "01/03/2025"))
        patient, liver = self.liver()
        self.assertEqual(liver["status"], "needs_information")
        self.add(lab_pdf([("Plaquettes", "195", "G/L")], "08/03/2025"))
        patient, liver = self.liver()
        self.assertEqual(liver["computed"]["fib4"], 1.69)
        self.assertEqual(liver["status"], "action_recommended")
        self.assertIn(enzymes, {e["document_id"] for c in liver["criteria"] for e in c["evidence"]})

        question = next(q for q in patient["questions"] if q["id"] == "parental_hip_fracture")
        path = f"/api/v1/assessment/patients/{patient['patient_key']}/answers/{question['id']}"
        answered = self.client.put(path, json={"answer": "yes"})
        self.assertEqual(answered.status_code, 200)
        patient, _ = rules(answered.json())
        self.assertEqual(next(q for q in patient["questions"] if q["id"] == "parental_hip_fracture")["answer"], "yes")
        patient, _ = rules(self.client.get("/api/v1/assessment").json())
        self.assertEqual(next(q for q in patient["questions"] if q["id"] == "parental_hip_fracture")["answer"], "yes")
        self.assertEqual(self.client.put(path, json={"answer": "unknown"}).status_code, 200)
        patient, _ = rules(self.client.get("/api/v1/assessment").json())
        self.assertIsNone(next(q for q in patient["questions"] if q["id"] == "parental_hip_fracture")["answer"])

    def test_answer_validation(self):
        base = "/api/v1/assessment/patients"
        self.assertEqual(self.client.put(f"{base}/not-a-key/answers/menopause", json={"answer": "yes"}).status_code, 422)
        self.assertEqual(self.client.put(f"{base}/{'a' * 16}/answers/unknown-question", json={"answer": "yes"}).status_code, 404)
        self.assertEqual(self.client.put(f"{base}/{'a' * 16}/answers/menopause", json={"answer": "maybe"}).status_code, 422)
        self.assertEqual(self.client.get("/api/v1/assessment", headers={"Authorization": "Bearer wrong"}).status_code, 401)


if __name__ == "__main__":
    unittest.main()
