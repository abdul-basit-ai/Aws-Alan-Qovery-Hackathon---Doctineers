import json
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock

from app import prevention
from app.patient_views import dashboard_view, profile_view


def store_with(records, pending=0, answers=None):
    store = Mock(spec=["assessment_inputs", "list", "answers"])
    store.assessment_inputs.return_value = records
    store.list.return_value = [{"id": record["id"]} for record in records] + [{} for _ in range(pending)]
    store.answers.return_value = answers or {}
    return store


def report(number, name="Example Patient", birth="1980-12-31", sex="F", identifier=None):
    patient = {}
    lines = []
    for field, value in (("name", name), ("date_of_birth", birth), ("sex", sex), ("age", "25"), ("ins", identifier)):
        if value is not None:
            line = f"{field}: {value}"
            lines.append(line)
            patient[field] = {"value": value, "source_page": 1, "source_quote": line}
            if field == "date_of_birth":
                patient[field]["iso_date"] = value
    return {"id": str(number), "filename": f"report-{number}.pdf", "artifact": {
        "patient": patient, "document": {"report_date": {"iso_date": "2006-06-30"}},
        "pages": [{"page": 1, "text": "\n".join(lines)}],
    }}


class PatientViewTests(unittest.TestCase):
    def test_demographics_have_original_proof_and_current_age(self):
        item = report(1)
        profile = profile_view(store_with([item]), {})
        today = date.today()
        expected = today.year - 1980 - ((today.month, today.day) < (12, 31))
        self.assertEqual((profile["name"], profile["date_of_birth"], profile["sex"], profile["age"]),
                         ("Example Patient", "1980-12-31", "female", expected))
        self.assertEqual(profile["field_sources"], dict.fromkeys(("name", "date_of_birth", "sex", "age"), "document"))
        by_field = {proof["field"]: proof for proof in profile["suggestions"]}
        self.assertEqual(by_field["age"]["source_quote"], "date_of_birth: 1980-12-31")
        self.assertEqual(by_field["age"]["date"], "2006-06-30")
        self.assertEqual(by_field["age"]["document_id"], item["id"])
        self.assertIsNone(profile_view(store_with([report(2, birth=None)]), {})["age"])

    def test_manual_values_and_multiple_identities(self):
        saved = {"name": "Patient Example", "age": 63, "sex": None, "manual_fields": ["name", "age", "sex"]}
        profile = profile_view(store_with([report(1)]), saved)
        self.assertEqual((profile["name"], profile["age"], profile["sex"]), ("Patient Example", 63, None))
        self.assertEqual(profile["field_sources"]["age"], "manual")
        self.assertEqual(profile["date_of_birth"], "1980-12-31")
        self.assertTrue(profile["warnings"])
        store = store_with([report(1), report(2, name="Second Person", birth="1990-01-01")])
        dashboard = dashboard_view(store, {"name": "Viewer", "manual_fields": ["name"]})
        self.assertIsNone(dashboard["profile"]["date_of_birth"])
        self.assertIsNone(dashboard["profile"]["sex"])
        self.assertTrue(dashboard["profile"]["warnings"])
        self.assertEqual({card["patient_name"] for card in dashboard["recommendations"]}, {"Example Patient", "Second Person"})
        self.assertEqual(len({card["patient_key"] for card in dashboard["recommendations"]}), 2)

    def test_conflicting_identifiers_and_unreadable_evidence(self):
        first = report(1, identifier="01")
        second = report(2, identifier="02")
        result = dashboard_view(store_with([first, second]), {})
        self.assertFalse(result["recommendations"])
        self.assertTrue(result["warnings"])
        first["artifact"]["patient"]["sex"]["source_page"] = 14
        self.assertIsNone(profile_view(store_with([first]), {})["sex"])
        first["artifact"]["observations"] = [{"name": "ASAT", "value": "41", "unit": "U/L",
                                              "source_page": 3, "source_quote": "Absent quote"}]
        card = dashboard_view(store_with([first]), {})
        self.assertFalse(any(source["source_page"] == 3 for r in card["recommendations"] for source in r["sources"]))
        self.assertTrue(any("reference" in warning for warning in card["warnings"]))

    def test_unlinked_partial_reports_do_not_fill_each_others_identity(self):
        name_only = report(1, birth=None, sex=None)
        birth_only = report(2, name=None)
        result = profile_view(store_with([name_only, birth_only]), {})
        self.assertIsNone(result["date_of_birth"])
        self.assertIsNone(result["name"])
        saved = {"name": "Example Patient", "manual_fields": ["name"]}
        self.assertIsNone(profile_view(store_with([birth_only]), saved)["date_of_birth"])
        anonymous = report(3, name=None, birth=None)
        linked = profile_view(store_with([report(4, sex=None), anonymous]), saved)
        self.assertEqual(linked["date_of_birth"], "1980-12-31")
        self.assertIsNone(linked["sex"])

    def test_all_demo_documents_produce_traceable_cards(self):
        path = Path(__file__).resolve().parents[1] / "demo/handoff/corpus.json"
        records = [{"id": row["id"], "artifact": row["artifact"], "filename": row["artifact"]["source"]["filename"]}
                   for row in json.loads(path.read_text(encoding="utf-8"))["documents"]]
        result = dashboard_view(store_with(records, pending=1), {})
        self.assertEqual(result["summary"], {"documents_total": 21, "documents_extracted": 20,
                                            "recommendations": 2, "needs_review": 1})
        pages = {r["id"]: {p["page"]: p["text"] for p in r["artifact"]["pages"]} for r in records}
        for card in result["recommendations"]:
            self.assertIsNone(card["confidence"])
            self.assertIsNone(card["evidence"][0]["source_url"])
            for link in card["sources"]:
                self.assertIn(link["source_quote"], pages[link["document_id"]][link["source_page"]])
        cards = {r["id"]: r for r in result["recommendations"]}
        liver = cards["liver-fibrosis-fib4"]
        self.assertEqual((liver["computed"]["fib4"], liver["status"], liver["severity"]), (1.69, "completed", "routine"))
        self.assertTrue({"18", "19", "20"}.issubset({source["filename"][:2] for source in liver["sources"]}))
        bone = cards["bone-density-dxa"]
        self.assertEqual((bone["computed"]["t_score"], bone["review_status"], bone["severity"]), (-2.7, "pending", "review"))
        self.assertTrue({"07", "10", "15"}.issubset({source["filename"][:2] for source in bone["sources"]}))

    def test_answered_questions_keep_their_patient_key(self):
        item = report(1)
        key = prevention.patient_key("Example Patient", "1980-12-31")
        answers = {(key, "menopause"): {"answer": "no", "answered_at": "2026-02-04"}}
        result = dashboard_view(store_with([item], answers=answers), {})
        answered, = [q for q in result["questions"] if q["id"] == "menopause"]
        self.assertEqual((answered["answer"], answered["patient_key"]), ("no", key))
        self.assertTrue(any("missing" in warning for warning in result["warnings"]))
        bone = next(r for r in result["recommendations"] if r["id"] == "bone-density-dxa")
        self.assertTrue(any(e.get("source") == "patient_answer" for c in bone["criteria"] for e in c["evidence"]))
        self.assertFalse(bone["sources"])
