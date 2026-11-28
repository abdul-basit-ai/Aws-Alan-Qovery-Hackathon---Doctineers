import copy
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None


DOCUMENT = {"id": "synthetic-labs", "filename": "SYNTHETIC-Labs.pdf", "size_bytes": 1400, "status": "extracted", "created_at": "2026-11-28T10:00:00Z", "page_count": 2, "error": None}
EXTRACTION = {"schema_version": "1.0", "pages": [{"page": 1, "text": "Synthetic test only."}, {"page": 2, "text": "Example measurement 42 units."}], "observations": [{"name": "Example", "value": "42", "unit": "units", "source_page": 2, "source_quote": "Example measurement 42 units."}], "warnings": []}
SOURCE = {"document_id": DOCUMENT["id"], "filename": DOCUMENT["filename"], "source_page": 2, "source_quote": "Example measurement 42 units.", "date": "2026-11-28"}
PROFILE = {"name": "Alex Example", "age": None, "sex": None, "date_of_birth": None, "field_sources": {"name": "manual"}, "warnings": ["Review conflicting report identities."], "suggestions": [{**SOURCE, "field": "age", "value": 54}]}
RECOMMENDATION = {"id": "synthetic-review", "title": "Synthetic review recommendation", "rationale": "Synthetic fixture, not medical advice.", "patient_name": "Alex Example", "patient_key": "synthetic-patient", "severity": "review", "critical": True, "review_status": "pending", "status": "action_recommended", "confidence": None, "sources": [SOURCE], "criteria": [{"name": "Example criterion", "status": "met", "evidence": [SOURCE]}], "evidence": [{"citation": "Synthetic guideline citation", "source_url": "https://example.invalid/guideline"}]}


@unittest.skipUnless(os.environ.get("MO_RUN_UI_TESTS") == "1", "Set MO_RUN_UI_TESTS=1 for intercepted browser checks.")
class PatientWorkspaceBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sync_playwright is None:
            raise RuntimeError("Install requirements-ui.txt to run browser checks.")
        cls.runtime = sync_playwright().start()
        executable = os.environ.get("MO_UI_BROWSER_EXECUTABLE") or os.environ.get("MO_UI_BROWSER_PATH")
        edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        options = {"headless": True}
        if executable or edge.exists():
            options["executable_path"] = executable or str(edge)
        cls.browser = cls.runtime.chromium.launch(**options)
        cls.base_url = os.environ.get("MO_UI_BASE_URL", "http://127.0.0.1:8000")
        cls.output = Path(__file__).resolve().parents[1] / "output" / "patient-ui-qa"
        cls.output.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.runtime.stop()

    def setUp(self):
        self.documents = [copy.deepcopy(DOCUMENT)]
        self.extractions = {DOCUMENT["id"]: copy.deepcopy(EXTRACTION)}
        self.profile = copy.deepcopy(PROFILE)
        self.authenticated = True
        self.role = "patient"
        self.review_decision = None
        self.review_version = "synthetic-v1"
        self.fail_review_conflict = False
        self.resolved_elsewhere = False
        self.doctor_history = []
        self.doctor_expired = False
        self.followups = []
        self.fail_anonymization = False
        self.fail_share = False
        self.fail_request_conflict = False
        self.calls = []
        self.fail_extract = False
        self.review_extract = False
        self.fail_reset = False
        self.fail_delete_all = False
        self.delay_document = False
        self.pending_document = None
        self.delay_extract = False
        self.pending_extract = None
        self.delay_dashboard = False
        self.pending_dashboard = None
        self.page_errors = []
        self.context = self.browser.new_context(viewport={"width": 1440, "height": 1050})
        self.page = self.context.new_page()
        self.page.on("pageerror", lambda error: self.page_errors.append(str(error)))
        self.context.route("**/api/v1/**", self.route)

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.page_errors, [])

    def dashboard(self):
        has_results = bool(self.extractions)
        dismissed = self.review_decision and self.review_decision["decision"] == "dismissed"
        return {"profile": self.profile, "summary": {"documents_total": len(self.documents), "documents_extracted": len(self.extractions), "recommendations": int(has_results and not dismissed), "needs_review": int(has_results and not self.review_decision)}, "recommendations": [self.recommendation()] if has_results else [], "questions": [{"id": "synthetic-question", "text": "Is this synthetic detail correct?", "answer": None, "patient_key": "synthetic-patient", "patient_name": "Alex Example"}] if has_results else [], "warnings": ["Synthetic source needs verification."] if has_results else [], "generated_at": "2026-11-28T10:00:00Z"}

    def recommendation(self):
        result = {**copy.deepcopy(RECOMMENDATION), "review_key": "synthetic-review-key", "evidence_version": self.review_version, "clinical_review": self.review_decision}
        if self.review_decision:
            decision = self.review_decision["decision"]
            result.update(model_critical=True, model_status=result["status"], model_severity=result["severity"], review_status="reviewed")
            if decision != "critical":
                result.update(critical=False, severity=decision, status="dismissed" if decision == "dismissed" else "recommended")
        return result

    def review(self, decision="routine", comment="Synthetic doctor feedback."):
        return {"decision": decision, "comment": comment, "doctor": {"id": "synthetic-doctor", "name": "Dr Example"}, "reviewed_at": "2026-11-28T12:00:00Z"}

    def request_fixture(self, identifier="synthetic-request", doctor_name="Dr Example"):
        return {"id": identifier, "review_key": "synthetic-review-key", "doctor": {"id": identifier + "-doctor", "name": doctor_name}, "message": "Please share an existing report or clarify the treatment history.", "status": "awaiting_patient", "created_at": "2026-11-28T12:00:00Z", "replies": []}

    def doctor_item(self, history=False):
        recommendation = self.recommendation()
        recommendation["patient_name"] = "Case A104"
        for source in recommendation["sources"]:
            source["filename"] = "Report-a104.pdf"
        documents = [{"id": DOCUMENT["id"], "filename": "Report-a104.pdf"}, {"id": "synthetic-extra", "filename": "Report-b205.pdf"}]
        followups = copy.deepcopy(self.followups)
        for request in followups:
            if history:
                request["status"] = "closed"
            for reply in request["replies"]:
                for document in reply["documents"]:
                    document["filename"] = "Report-a104.pdf"
        status = "resolved" if history else "answered" if any(request["status"] == "answered" for request in followups) else "awaiting_patient" if followups else "pending"
        return {"patient": {"id": "synthetic-patient-account", "label": "Case A104", "name": "Case A104", "age": 54, "sex": "female"}, "recommendation": recommendation, "is_history": history, "documents": documents, "followups": followups, "case_status": status}

    def fulfill(self, route, payload=None, status=200):
        route.fulfill(status=status, content_type="application/json", body="" if status == 204 else json.dumps(payload))

    def route(self, route):
        request = route.request
        path = urlsplit(request.url).path.removeprefix("/api/v1")
        method = request.method
        self.calls.append((method, path, request.headers, request.post_data if "multipart" not in request.headers.get("content-type", "") else None))
        if path == "/auth/session":
            self.fulfill(route, {"user": {"id": "synthetic-user", "name": self.profile["name"], "username": "alex.test", "role": self.role}, "csrf_token": "synthetic-csrf"} if self.authenticated else {"detail": "Not signed in"}, 200 if self.authenticated else 401)
            return
        if path in {"/auth/signup", "/auth/login"}:
            self.authenticated = True
            if path.endswith("signup"):
                self.profile["name"] = request.post_data_json["name"]
                self.role = request.post_data_json.get("role", "patient")
            self.fulfill(route, {"user": {"id": "synthetic-user", "name": self.profile["name"], "username": "alex.test", "role": self.role}, "csrf_token": "synthetic-csrf"}, 201 if path.endswith("signup") else 200)
            return
        if method != "GET":
            self.assertEqual(request.headers.get("x-csrf-token"), "synthetic-csrf")
        if path == "/auth/logout":
            self.authenticated = False
            self.fulfill(route, status=204)
        elif path == "/doctor/reviews":
            if self.doctor_expired:
                self.fulfill(route, {"detail": "Session expired"}, 401)
            else:
                pending = [] if self.review_decision or self.resolved_elsewhere else [self.doctor_item()]
                self.fulfill(route, {"reviews": pending + self.doctor_history, "summary": {"pending": len(pending), "reviewed": len(self.doctor_history)}})
        elif path.startswith("/doctor/patients/") and path.endswith("/file"):
            if self.fail_anonymization:
                self.fulfill(route, {"detail": "This PDF requires manual anonymization."}, 422)
            else:
                route.fulfill(status=200, content_type="application/pdf", body=b"%PDF-1.4\n%%EOF")
        elif path.startswith("/doctor/patients/") and path.endswith("/documents.zip"):
            if self.fail_anonymization:
                self.fulfill(route, {"detail": "This PDF requires manual anonymization."}, 422)
            else:
                route.fulfill(status=200, content_type="application/zip", body=b"PK synthetic anonymized archive")
        elif path.startswith("/doctor/patients/") and path.endswith("/requests"):
            payload = request.post_data_json
            if self.fail_request_conflict:
                self.review_version = "synthetic-v2"
                self.fulfill(route, {"detail": "Case evidence changed"}, 409)
            else:
                self.assertEqual(payload["evidence_version"], self.review_version)
                followup = self.request_fixture()
                followup["message"] = payload["message"]
                self.followups.append(followup)
                self.fulfill(route, {"request": followup}, 201)
        elif path.startswith("/doctor/patients/") and "/reviews/" in path:
            payload = request.post_data_json
            if self.resolved_elsewhere:
                self.fulfill(route, {"detail": "Review already resolved by another doctor"}, 409)
            elif self.fail_review_conflict:
                self.review_version = "synthetic-v2"
                self.fulfill(route, {"detail": "Evidence changed"}, 409)
            else:
                self.assertEqual(payload["evidence_version"], self.review_version)
                self.review_decision = self.review(payload["decision"], payload["comment"])
                self.doctor_history.append(self.doctor_item(True))
                self.fulfill(route, {"review": self.review_decision})
        elif path == "/patient/review-requests":
            self.fulfill(route, {"requests": self.followups})
        elif path.startswith("/patient/review-requests/") and path.endswith("/replies"):
            followup = next(item for item in self.followups if item["id"] == path.split("/")[3])
            payload = request.post_data_json
            if followup["status"] == "closed":
                self.fulfill(route, {"detail": "This request is closed"}, 409)
            elif self.fail_share and payload.get("document_ids"):
                self.fulfill(route, {"detail": "This PDF cannot be anonymized safely"}, 422)
            else:
                followup["replies"].append({"id": "synthetic-reply-" + str(len(followup["replies"])), "comment": payload.get("comment", ""), "created_at": "2026-11-28T13:00:00Z", "documents": [{"id": identifier, "filename": next(document["filename"] for document in self.documents if document["id"] == identifier)} for identifier in payload.get("document_ids", [])]})
                followup["status"] = "answered"
                self.review_version = "synthetic-replied-version"
                self.fulfill(route, {"request": followup}, 201)
        elif path == "/patient/documents" and method == "GET":
            self.fulfill(route, {"documents": self.documents})
        elif path == "/patient/documents" and method == "DELETE":
            if self.fail_delete_all:
                self.fulfill(route, {"detail": "Document storage is temporarily unavailable."}, 503)
            else:
                count = len(self.documents)
                self.documents.clear()
                self.extractions.clear()
                self.profile["suggestions"] = []
                self.profile["warnings"] = []
                self.fulfill(route, {"documents_deleted": count})
        elif path == "/patient/documents" and method == "POST":
            identifier = "synthetic-upload-" + str(len(self.documents))
            document = {**DOCUMENT, "id": identifier, "filename": identifier + ".pdf", "status": "awaiting_extraction", "page_count": None}
            self.documents.append(document)
            self.fulfill(route, document, 201)
        elif path == "/patient/dashboard":
            if self.delay_dashboard:
                self.pending_dashboard = route
            else:
                self.fulfill(route, self.dashboard())
        elif path == "/patient/profile":
            if method == "PATCH":
                self.profile.update(request.post_data_json)
                self.profile["field_sources"].update({field: "manual" for field in request.post_data_json})
            self.fulfill(route, self.profile)
        elif path.startswith("/patient/assessment/"):
            dashboard = self.dashboard()
            dashboard["questions"][0]["answer"] = request.post_data_json["answer"]
            self.fulfill(route, dashboard)
        elif path == "/patient/extractions":
            if self.fail_reset:
                self.fulfill(route, {"detail": "Storage temporarily unavailable."}, 503)
            else:
                self.extractions.clear()
                for document in self.documents:
                    document.update(status="awaiting_extraction", page_count=None)
                self.profile["suggestions"] = []
                self.fulfill(route, {"documents_reset": len(self.documents)})
        elif path.startswith("/patient/documents/"):
            parts = path.split("/")
            identifier = parts[3]
            document = next((item for item in self.documents if item["id"] == identifier), None)
            suffix = parts[4] if len(parts) > 4 else ""
            if suffix == "file":
                route.fulfill(status=200, content_type="application/pdf", body=b"%PDF-1.4\n%%EOF")
            elif suffix == "extract":
                if self.delay_extract:
                    self.pending_extract = route
                elif self.fail_extract:
                    self.fulfill(route, {"detail": "Synthetic PDF cannot be parsed."}, 422)
                else:
                    extraction = copy.deepcopy(EXTRACTION)
                    if self.review_extract:
                        extraction["warnings"] = ["OCR or source review needed."]
                    self.extractions[identifier] = extraction
                    document.update(status="extracted", page_count=2)
                    self.fulfill(route, extraction)
            elif suffix in {"extraction", "artifact"}:
                self.fulfill(route, self.extractions.get(identifier, {"detail": "No extraction"}), 200 if identifier in self.extractions else 404)
            elif method == "DELETE":
                self.documents = [item for item in self.documents if item["id"] != identifier]
                self.extractions.pop(identifier, None)
                self.fulfill(route, status=204)
            else:
                if self.delay_document:
                    self.pending_document = route
                else:
                    self.fulfill(route, document)
        else:
            self.fail("Unexpected API request: " + method + " " + path)

    def start(self):
        self.page.goto(self.base_url)
        expect(self.page.locator("#app-screen" if self.authenticated else "#auth-screen")).to_be_visible()
        if self.authenticated:
            expect(self.page.locator("#doctor-loading" if self.role == "doctor" else "#dashboard-loading")).to_be_hidden()

    def documents_tab(self):
        self.page.locator("#tab-documents").click()

    def select_document(self):
        self.documents_tab()
        self.page.locator(".document-item").first.click()
        expect(self.page.locator("#viewer-loading")).to_be_hidden()

    def upload(self, count=1):
        self.documents_tab()
        self.page.locator("#file-input").set_input_files([{"name": f"SYNTHETIC-{number}.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 synthetic"} for number in range(count)])

    def test_signup_starts_empty_and_posts_real_contract(self):
        self.authenticated = False
        self.documents = []
        self.extractions = {}
        self.start()
        story = self.page.locator(".auth-story").bounding_box()
        form = self.page.locator(".auth-form-wrap").bounding_box()
        self.assertGreaterEqual(form["x"], story["x"] + story["width"] - 1)
        self.page.locator("#signup-tab").click()
        self.page.locator("#signup-name").fill("New Example")
        self.page.locator("#auth-username").fill("new.example")
        self.page.locator("#auth-password").fill("demo")
        self.page.locator("#auth-submit").click()
        expect(self.page.locator("#app-screen")).to_be_visible()
        expect(self.page.locator("#summary-documents")).to_have_text("0")
        expect(self.page.locator("#recommendations-list")).to_contain_text("Start by adding")
        body = json.loads(next(call[3] for call in self.calls if call[1] == "/auth/signup"))
        self.assertEqual(body, {"username": "new.example", "name": "New Example", "password": "demo", "role": "patient"})
        self.assertEqual(self.page.evaluate("localStorage.length + sessionStorage.length"), 0)

    def test_dashboard_sources_open_original_page_and_evidence(self):
        self.start()
        expect(self.page.locator("#recommendations-list")).to_contain_text("Clinical review: pending")
        self.assertNotIn("%", self.page.locator("#recommendations-list").inner_text())
        self.page.locator(".recommendation-details > summary").click()
        expect(self.page.locator(".recommendation-details")).to_contain_text("Synthetic guideline citation")
        expect(self.page.locator(".source-quote")).to_have_text(SOURCE["source_quote"])
        self.page.locator(".recommendation-card .source-link").first.click()
        expect(self.page.locator("#view-documents")).to_be_visible()
        expect(self.page.locator("#pdf-viewer")).to_have_attribute("src", "/api/v1/patient/documents/synthetic-labs/file#page=2")
        expect(self.page.locator("#download-pdf")).to_have_attribute("href", "/api/v1/patient/documents/synthetic-labs/file?download=true")
        self.page.screenshot(path=str(self.output / "documents-desktop.png"), full_page=True)

    def test_question_answer_and_profile_draft(self):
        self.start()
        self.page.get_by_role("button", name="Yes", exact=True).click()
        expect(self.page.get_by_role("button", name="Yes", exact=True)).to_have_attribute("aria-pressed", "true")
        self.page.locator("#tab-profile").click()
        expect(self.page.locator("#source-name")).to_have_text("Entered by you")
        self.page.get_by_role("button", name="Use value", exact=True).click()
        expect(self.page.locator("#profile-age")).to_have_value("54")
        self.assertFalse(any(call[0] == "PATCH" for call in self.calls))
        self.page.locator("#save-profile").click()
        expect(self.page.locator("#profile-save-status")).to_have_text("Profile saved.")
        patch = next(json.loads(call[3]) for call in self.calls if call[0] == "PATCH")
        self.assertEqual(patch, {"age": 54})
        expect(self.page.locator("#profile-name")).to_have_value("Alex Example")

    def test_criteria_distinguish_met_negative_and_unknown(self):
        states = [("met", "Met"), ("not_met", "Not met"), ("unknown", "Not enough information")]
        criteria = [{"name": f"Criterion {index}", "status": state, "evidence": []}
                    for index, (state, _) in enumerate(states, start=1)]
        with patch.dict(RECOMMENDATION, {"criteria": criteria}):
            self.start()
            self.page.locator(".recommendation-details > summary").click()
            self.page.locator(".criteria-group > summary").click()
            marks = []
            for index, (state, label) in enumerate(states, start=1):
                row = self.page.locator(f'.criterion-row[data-state="{state}"]')
                expect(row.get_by_text(f"Criterion {index}", exact=True)).to_be_visible()
                expect(row.get_by_text(label, exact=True)).to_be_visible()
                mark = row.locator("svg.criterion-check, .criterion-check svg")
                expect(mark).to_be_visible()
                marks.append(mark.inner_html())
            self.assertEqual(len(set(marks)), 3)

    def test_upload_extracts_then_review_status(self):
        self.review_extract = True
        self.start()
        self.upload()
        expect(self.page.locator("#upload-queue")).to_contain_text("Extracted · review needed")
        expect(self.page.locator("#library-count")).to_have_text("2 files")
        calls = [(method, path) for method, path, _, _ in self.calls if method == "POST"]
        self.assertEqual(calls, [("POST", "/patient/documents"), ("POST", "/patient/documents/synthetic-upload-1/extract")])

    def test_why_starts_with_guideline_then_compact_report_excerpts(self):
        from app.prevention import LIVER_GUIDELINE
        narrative = "Médicaux : Asthme persistant léger ; diabète de type 2. " + "Extrait synthétique conservé pour ce test. " * 12
        history = {**SOURCE, "source_quote": narrative}
        additional = {**SOURCE, "source_quote": "Synthetic additional ALT value: 23."}
        with patch.dict(RECOMMENDATION, {"evidence": [copy.deepcopy(LIVER_GUIDELINE)], "sources": [SOURCE, history, history, additional]}):
            self.start()
            why = self.page.locator(".recommendation-details")
            why.locator(":scope > summary").click()
            first = why.locator(":scope > .guideline-list")
            expect(first).to_have_text(LIVER_GUIDELINE["citation"])
            self.assertEqual(first.evaluate("element => element.previousElementSibling.tagName"), "SUMMARY")
            previews = why.locator(".report-excerpts > .report-excerpt")
            expect(previews).to_have_count(2)
            expect(previews.first.locator(":scope > .source-quote")).to_contain_text("Médicaux : Asthme persistant léger")
            self.assertLessEqual(len(previews.first.locator(":scope > .source-quote").inner_text()), 261)
            expect(why.locator(".criteria-group")).not_to_have_attribute("open", "")
            expect(why.locator(".criteria-list")).not_to_be_visible()
            expect(why.locator(".additional-evidence > summary")).to_have_text("More report evidence (1)")
            expect(why.locator(".additional-evidence .report-excerpt")).not_to_be_visible()
            full = previews.first.locator(".full-report-quote")
            full.locator("summary").click()
            expect(full.locator(".source-quote")).to_have_text(narrative.strip())
            full.locator("summary").click()
            self.page.screenshot(path=str(self.output / "compact-why-desktop.png"), full_page=True)
            self.page.set_viewport_size({"width": 390, "height": 844})
            source = previews.first.locator(":scope > .source-link")
            self.assertEqual(source.evaluate("element => getComputedStyle(element).fontSize"), "12px")
            self.page.screenshot(path=str(self.output / "compact-why-mobile.png"), full_page=True)

    def test_failed_extraction_preserves_pdf_and_manual_retry(self):
        self.fail_extract = True
        self.start()
        self.upload()
        expect(self.page.locator("#upload-queue")).to_contain_text("Uploaded · extraction failed")
        expect(self.page.locator("#file-input")).to_be_enabled()
        self.page.locator(".document-item").filter(has_text="synthetic-upload-1.pdf").click()
        expect(self.page.locator("#viewer-loading")).to_be_hidden()
        self.fail_extract = False
        self.page.locator("#extract-button").click()
        expect(self.page.locator("#extraction-status")).to_have_text("Extracted from this PDF")
        expect(self.page.locator("#extraction-content")).to_contain_text("42")

    def test_cancel_pending_finishes_current_file_and_busy_reset(self):
        self.delay_extract = True
        self.start()
        self.upload(3)
        expect(self.page.locator("#upload-queue")).to_contain_text("Extracting")
        expect(self.page.locator("#reset-button")).to_be_disabled()
        expect(self.page.locator("#delete-all-button")).to_be_disabled()
        expect(self.page.locator("#profile-delete-all-button")).to_be_disabled()
        self.page.locator("#cancel-queue").click()
        self.fulfill(self.pending_extract, EXTRACTION)
        expect(self.page.locator("#upload-queue .queue-item[data-state=cancelled]")).to_have_count(2)
        self.assertEqual(sum(call[0] == "POST" and call[1] == "/patient/documents" for call in self.calls), 1)

    def test_reset_cancel_confirm_error_retry_keeps_original(self):
        self.start()
        self.select_document()
        self.page.locator("#reset-button").click()
        expect(self.page.locator("#confirm-description")).to_contain_text("saved prevention answers")
        self.page.keyboard.press("Escape")
        self.assertFalse(any(call[0] == "DELETE" for call in self.calls))
        self.assertEqual(self.page.evaluate("document.activeElement.id"), "reset-button")
        self.page.locator("#reset-button").click()
        self.fail_reset = True
        self.page.locator("#confirm-action").click()
        expect(self.page.locator("#confirm-error")).to_contain_text("Please retry")
        self.fail_reset = False
        self.page.locator("#confirm-action").click()
        expect(self.page.locator("#confirm-dialog")).not_to_be_visible()
        expect(self.page.locator("#library-count")).to_have_text("1 files")
        expect(self.page.locator("#extraction-content")).to_contain_text("Extract this report")
        expect(self.page.locator("#pdf-viewer")).to_have_attribute("src", "/api/v1/patient/documents/synthetic-labs/file#page=1")
        self.page.locator("#tab-dashboard").click()
        expect(self.page.locator("#summary-recommendations")).to_have_text("0")

    def test_delete_requires_confirmation(self):
        self.start()
        self.select_document()
        self.page.locator("#delete-button").click()
        expect(self.page.locator("#confirm-detail")).to_have_text(DOCUMENT["filename"])
        self.page.locator("#cancel-confirm").click()
        self.assertEqual(len(self.documents), 1)
        self.page.locator("#delete-button").click()
        self.page.locator("#confirm-action").click()
        expect(self.page.locator("#library-count")).to_have_text("0 files")
        expect(self.page.locator("#pdf-viewer")).to_have_attribute("src", "about:blank")

    def test_delete_all_cancel_error_retry_preserves_account_and_profile_draft(self):
        self.start()
        self.select_document()
        self.page.locator("#delete-all-button").click()
        expect(self.page.locator("#confirm-description")).to_contain_text("every original PDF")
        expect(self.page.locator("#confirm-description")).to_contain_text("saved prevention answers")
        self.assertEqual(self.page.evaluate("document.activeElement.id"), "cancel-confirm")
        self.page.keyboard.press("Escape")
        self.assertFalse(any(method == "DELETE" for method, _, _, _ in self.calls))
        self.assertEqual(self.page.evaluate("document.activeElement.id"), "delete-all-button")
        self.page.locator("#tab-profile").click()
        self.page.locator("#profile-name").fill("Unsaved Example")
        self.page.locator("#profile-delete-all-button").click()
        expect(self.page.locator("#confirm-detail")).to_contain_text("Your account and saved personal details remain")
        self.fail_delete_all = True
        self.page.locator("#confirm-action").click()
        expect(self.page.locator("#confirm-error")).to_contain_text("Please retry")
        self.assertEqual(len(self.documents), 1)
        self.fail_delete_all = False
        self.page.locator("#confirm-action").click()
        expect(self.page.locator("#confirm-dialog")).not_to_be_visible()
        expect(self.page.locator("#library-count")).to_have_text("0 files")
        expect(self.page.locator("#pdf-viewer")).to_have_attribute("src", "about:blank")
        expect(self.page.locator("#profile-name")).to_have_value("Unsaved Example")
        expect(self.page.locator("#save-profile")).to_be_enabled()
        expect(self.page.locator("#account-name")).to_have_text("Alex Example")
        self.assertEqual(self.profile["name"], "Alex Example")
        self.assertTrue(self.authenticated)
        self.assertFalse(any(method == "PATCH" for method, _, _, _ in self.calls))
        self.page.locator("#tab-dashboard").click()
        expect(self.page.locator("#summary-documents")).to_have_text("0")
        expect(self.page.locator("#summary-recommendations")).to_have_text("0")

    def test_delete_all_mobile_ignores_late_document_response(self):
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.start()
        self.delay_document = True
        self.documents_tab()
        self.page.locator(".document-item").first.click()
        expect(self.page.locator("#viewer-loading")).to_be_visible()
        self.page.locator("#delete-all-button").click()
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 390)
        self.page.locator("#confirm-action").click()
        expect(self.page.locator("#library-count")).to_have_text("0 files")
        self.fulfill(self.pending_document, DOCUMENT)
        expect(self.page.locator("#pdf-viewer")).to_have_attribute("src", "about:blank")
        expect(self.page.locator("#viewer-content")).not_to_be_visible()
        expect(self.page.locator("#extraction-content")).to_be_empty()

    def test_logout_blocks_late_dashboard_and_clears_private_dom(self):
        self.start()
        self.select_document()
        self.page.locator("#tab-dashboard").click()
        self.delay_dashboard = True
        self.page.locator("#refresh-button").click()
        expect(self.page.locator("#dashboard-loading")).to_be_visible()
        self.page.locator("#logout-button").click()
        expect(self.page.locator("#auth-screen")).to_be_visible()
        self.fulfill(self.pending_dashboard, self.dashboard())
        expect(self.page.locator("#recommendations-list")).to_be_empty()
        expect(self.page.locator("#pdf-viewer")).to_have_attribute("src", "about:blank")
        expect(self.page.locator("#app-screen")).not_to_be_visible()

    def test_mobile_tabs_keyboard_and_dialog_fit(self):
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.start()
        self.page.screenshot(path=str(self.output / "dashboard-mobile.png"), full_page=True)
        self.page.locator("#tab-dashboard").focus()
        self.page.keyboard.press("ArrowRight")
        expect(self.page.locator("#view-documents")).to_be_visible()
        self.page.locator("#reset-button").click()
        self.assertEqual(self.page.evaluate("document.activeElement.id"), "cancel-confirm")
        self.page.screenshot(path=str(self.output / "reset-mobile.png"), full_page=True)
        self.page.keyboard.press("Escape")
        self.page.locator("#tab-profile").click()
        expect(self.page.locator("#view-profile")).to_be_visible()
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 390)
        self.page.screenshot(path=str(self.output / "profile-mobile.png"), full_page=True)

    def test_doctor_signup_and_login_use_stored_role(self):
        self.authenticated = False
        self.start()
        self.page.locator("#signup-tab").click()
        self.page.locator("#signup-role").select_option("doctor")
        self.page.locator("#signup-name").fill("Dr Example")
        self.page.locator("#auth-username").fill("doctor.example")
        self.page.locator("#auth-password").fill("demo")
        self.page.locator("#auth-submit").click()
        expect(self.page.locator("#doctor-screen")).to_be_visible()
        expect(self.page.locator(".doctor-review-card")).to_have_count(1)
        expect(self.page.locator("#patient-navigation")).not_to_be_visible()
        body = next(json.loads(call[3]) for call in self.calls if call[1] == "/auth/signup")
        self.assertEqual(body["role"], "doctor")
        self.assertFalse(any(path.startswith("/patient") for _, path, _, _ in self.calls))
        self.page.locator("#logout-button").click()
        expect(self.page.locator("#auth-screen")).to_be_visible()
        self.page.locator("#login-tab").click()
        self.page.locator("#auth-password").fill("demo")
        self.page.locator("#auth-submit").click()
        expect(self.page.locator("#doctor-screen")).to_be_visible()
        login = next(json.loads(call[3]) for call in self.calls if call[1] == "/auth/login")
        self.assertNotIn("role", login)

    def test_patient_shared_review_feedback_without_assignment(self):
        self.start()
        expect(self.page.locator("#review-routing-status")).to_contain_text("automatically available")
        expect(self.page.locator("#care-team-form")).to_have_count(0)
        self.page.locator("#tab-profile").click()
        self.page.locator("#profile-name").fill("Unsaved patient draft")
        self.review_decision = self.review("routine", "Routine follow-up is appropriate.")
        self.page.locator("#tab-dashboard").click()
        self.page.locator("#refresh-button").click()
        expect(self.page.locator("#recommendations-list .clinical-review-feedback")).to_contain_text("Routine follow-up is appropriate.")
        expect(self.page.locator("#recommendations-list .status-badge")).to_have_text("Routine")
        expect(self.page.locator("#summary-review")).to_have_text("0")
        self.review_decision = self.review("dismissed", "This finding was wrongly flagged.")
        self.page.locator("#refresh-button").click()
        expect(self.page.locator("#dismissed-section")).to_be_visible()
        expect(self.page.locator("#dismissed-recommendations .clinical-review-feedback")).to_contain_text("This finding was wrongly flagged.")
        expect(self.page.locator("#recommendations-list .recommendation-card")).to_have_count(0)
        expect(self.page.locator("#summary-recommendations")).to_have_text("0")
        self.page.locator("#tab-profile").click()
        expect(self.page.locator("#profile-name")).to_have_value("Unsaved patient draft")
        self.assertFalse(any(path in {"/patient/doctors", "/patient/care-team"} for _, path, _, _ in self.calls))

    def test_shared_review_history_versions_are_read_only(self):
        self.role = "doctor"
        self.start()
        pending = self.page.locator('.doctor-review-card[data-is-history="false"]')
        pending.locator("select[name=decision]").select_option("routine")
        pending.locator("textarea[name=comment]").fill("First version reviewed.")
        self.page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(self.page.locator("#doctor-loading")).to_be_hidden()
        expect(pending.locator("textarea[name=comment]")).to_have_value("First version reviewed.")
        pending.locator(".review-submit").click()
        expect(self.page.locator("#doctor-summary")).to_contain_text("1 reviewed")
        expect(pending).to_have_count(0)
        self.page.locator("#doctor-filter").select_option("reviewed")
        history = self.page.locator('.doctor-review-card[data-is-history="true"]')
        expect(history).to_have_count(1)
        expect(history.locator(".clinical-review-feedback")).to_contain_text("First version reviewed.")
        expect(history.locator(".review-form")).to_have_count(0)
        self.review_version = "synthetic-v2"
        self.review_decision = None
        self.page.locator("#doctor-refresh").click()
        expect(self.page.locator("#doctor-summary")).to_contain_text("1 awaiting review")
        self.page.locator("#doctor-filter").select_option("all")
        expect(self.page.locator(".doctor-review-card")).to_have_count(2)
        expect(pending).to_have_attribute("data-evidence-version", "synthetic-v2")
        expect(history).to_have_attribute("data-evidence-version", "synthetic-v1")
        pending.locator("select[name=decision]").select_option("dismissed")
        pending.locator("textarea[name=comment]").fill("New evidence reviewed separately.")
        pending.locator(".review-submit").click()
        expect(history).to_have_count(2)
        expect(self.page.locator(".review-form")).to_have_count(0)
        self.assertEqual(len(set(history.evaluate_all("cards => cards.map(card => card.dataset.identity)"))), 2)
        self.page.screenshot(path=str(self.output / "shared-history-desktop.png"), full_page=True)
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 390)
        self.page.screenshot(path=str(self.output / "shared-history-mobile.png"), full_page=True)

    def test_shared_review_resolved_elsewhere_clears_stale_form_and_evidence(self):
        self.role = "doctor"
        self.start()
        card = self.page.locator(".doctor-review-card")
        card.locator(".source-link").first.click()
        expect(self.page.locator("#doctor-pdf-viewer")).not_to_have_attribute("src", "about:blank")
        card.locator("textarea[name=comment]").fill("This stale draft must not be submitted twice.")
        self.resolved_elsewhere = True
        card.locator(".review-submit").click()
        expect(self.page.locator("#notice")).to_contain_text("already resolved")
        expect(self.page.locator(".doctor-review-card")).to_have_count(0)
        expect(self.page.locator("#doctor-pdf-viewer")).to_have_attribute("src", "about:blank")
        self.page.locator("#doctor-filter").select_option("reviewed")
        expect(self.page.locator(".doctor-review-card")).to_have_count(0)
        self.assertEqual(self.page.evaluate("state.reviewDrafts.size"), 0)
        self.assertEqual(sum(method == "PUT" and "/doctor/" in path for method, path, _, _ in self.calls), 1)

    def test_shared_review_changed_version_discards_old_draft(self):
        self.role = "doctor"
        self.start()
        card = self.page.locator(".doctor-review-card")
        card.locator("textarea[name=comment]").fill("Comment on the old evidence.")
        self.fail_review_conflict = True
        card.locator(".review-submit").click()
        expect(card).to_have_attribute("data-evidence-version", "synthetic-v2")
        expect(card.locator("textarea[name=comment]")).to_have_value("")
        expect(self.page.locator("#notice")).to_contain_text("previous draft was cleared")
        self.fail_review_conflict = False
        card.locator("textarea[name=comment]").fill("Comment on the new evidence.")
        card.locator(".review-submit").click()
        expect(self.page.locator("#doctor-summary")).to_contain_text("1 reviewed")

    def test_doctor_evidence_and_expired_session_clear_private_state(self):
        self.role = "doctor"
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.start()
        self.page.locator(".doctor-review-card .source-link").first.click()
        expect(self.page.locator("#doctor-pdf-viewer")).to_have_attribute("src", "/api/v1/doctor/patients/synthetic-patient-account/documents/synthetic-labs/file#page=2")
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 390)
        self.page.locator("#doctor-close-evidence").click()
        self.page.locator(".doctor-review-card .review-form textarea").fill("Private draft")
        self.page.screenshot(path=str(self.output / "doctor-inbox-mobile.png"), full_page=True)
        self.doctor_expired = True
        self.page.locator("#doctor-refresh").click()
        expect(self.page.locator("#auth-screen")).to_be_visible()
        expect(self.page.locator("#doctor-reviews")).to_be_empty()
        expect(self.page.locator("#doctor-pdf-viewer")).to_have_attribute("src", "about:blank")
        expect(self.page.locator("#auth-error")).to_contain_text("session expired")

    def test_anonymous_case_bundle_request_and_owner_reply_thread(self):
        self.role = "doctor"
        self.start()
        card = self.page.locator(".doctor-review-card")
        expect(card.locator(".doctor-patient-identity")).to_have_text("Case A104 · Age 54 · female")
        self.assertNotIn("Alex Example", card.inner_text())
        self.assertNotIn("alex.test", card.inner_text())
        self.assertNotIn(DOCUMENT["filename"], card.inner_text())
        expect(card.locator(".supporting-pdf-links .source-link")).to_have_count(2)
        with self.page.expect_download() as download, self.page.expect_request("**/documents.zip?**") as bundle_request:
            card.locator(".download-case-bundle").click()
        self.assertTrue(download.value.suggested_filename.startswith("anonymized-case-"))
        self.assertIn("evidence_version=synthetic-v1", bundle_request.value.url)
        expect(card.locator(".request-disclosure")).not_to_have_attribute("open", "")
        card.locator(".request-disclosure > summary").click()
        message = card.locator(".followup-request-form textarea")
        message.fill("Please clarify your treatment and share the existing report.")
        self.fail_request_conflict = True
        card.locator(".followup-request-submit").click()
        expect(card.locator(".followup-request-error")).to_contain_text("Case evidence changed")
        expect(message).to_have_value("Please clarify your treatment and share the existing report.")
        self.fail_request_conflict = False
        card.get_by_role("button", name="I have reviewed the current case").click()
        card.locator(".followup-request-submit").click()
        expect(card.locator(".case-status")).to_have_text("Waiting for patient")
        expect(card.locator(".request-disclosure")).not_to_have_attribute("open", "")
        self.followups[0]["status"] = "answered"
        self.followups[0]["replies"] = [{"id": "reply-example", "comment": "Treatment unchanged; the report is attached.", "created_at": "2026-11-28T13:00:00Z", "documents": [{"id": DOCUMENT["id"], "filename": DOCUMENT["filename"]}]}]
        self.review_version = "answered-v3"
        self.page.locator("#doctor-refresh").click()
        expect(card.locator(".case-status")).to_have_text("Patient replied")
        card.locator(".doctor-followups > summary").click()
        expect(card.locator(".followup-reply")).to_contain_text("Treatment unchanged")
        expect(card.locator(".followup-attachments")).to_contain_text("Report-a104.pdf")
        card.locator(".review-form textarea").fill("Follow-up reviewed.")
        card.locator(".review-submit").click()
        self.page.locator("#doctor-filter").select_option("reviewed")
        expect(card.locator(".followup-request-form")).to_have_count(0)
        expect(card.locator(".review-form")).to_have_count(0)
        expect(card.locator(".case-status")).to_have_text("Completed")

    def test_patient_comment_and_one_click_share_use_existing_library(self):
        self.followups = [self.request_fixture("request-one", "Dr One"), self.request_fixture("request-two", "Dr Two")]
        self.start()
        first = self.page.locator('.patient-request-card[data-request-id="request-one"]')
        expect(first.locator(".patient-reply-disclosure")).not_to_have_attribute("open", "")
        self.assertTrue(first.evaluate("card => !!card.closest('.dashboard-aside')"))
        self.page.screenshot(path=str(self.output / "compact-followup-desktop.png"), full_page=True)
        first.locator(".patient-reply-disclosure > summary").click()
        first.locator("textarea").fill("Please keep my unsent reply.")
        self.page.locator("#refresh-button").click()
        expect(first.locator("textarea")).to_have_value("Please keep my unsent reply.")
        self.select_document()
        self.page.locator("#share-request-select").select_option("request-two")
        expect(self.page.locator("#share-recipient")).to_contain_text("only with Dr Two")
        self.fail_share = True
        self.page.locator("#share-document-button").click()
        expect(self.page.locator("#notice")).to_contain_text("Nothing was shared")
        self.assertEqual(self.followups[1]["replies"], [])
        self.fail_share = False
        self.page.locator("#share-document-button").click()
        expect(self.page.locator("#notice")).to_contain_text("PDF shared with Dr Two")
        self.assertEqual(self.followups[1]["replies"][0]["documents"], [{"id": DOCUMENT["id"], "filename": DOCUMENT["filename"]}])
        self.assertEqual(self.followups[0]["replies"], [])
        self.assertEqual(len(self.documents), 1)
        self.assertFalse(any(method == "POST" and path == "/patient/documents" for method, path, _, _ in self.calls))
        self.page.locator("#tab-dashboard").click()
        expect(first.locator("textarea")).to_have_value("Please keep my unsent reply.")
        first.locator(".reply-submit").click()
        expect(self.page.locator("#notice")).to_contain_text("Reply sent with Dr One")
        self.assertEqual(self.followups[0]["replies"][0]["comment"], "Please keep my unsent reply.")
        self.assertEqual(self.followups[0]["replies"][0]["documents"], [])
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 390)
        self.page.screenshot(path=str(self.output / "compact-followup-mobile.png"), full_page=True)

    def test_unsafe_anonymized_pdf_and_bundle_never_open_original(self):
        self.role = "doctor"
        self.fail_anonymization = True
        self.start()
        card = self.page.locator(".doctor-review-card")
        card.locator(".supporting-pdf-links .source-link").first.click()
        expect(self.page.locator("#notice")).to_contain_text("Manual anonymization is required")
        expect(self.page.locator("#doctor-pdf-viewer")).to_have_attribute("src", "about:blank")
        expect(self.page.locator("#doctor-open-pdf")).not_to_have_attribute("href", "/api/v1/patient/documents/synthetic-labs/file")
        card.locator(".download-case-bundle").click()
        expect(self.page.locator("#notice")).to_contain_text("bundle was not created")
        self.assertFalse(any(path.startswith("/patient/") for _, path, _, _ in self.calls))

    def test_answer_only_initial_case_context_pdfs_and_legacy_fallback(self):
        self.role = "doctor"
        case = self.doctor_item()
        case["recommendation"].update(
            title="Synthetic DXA recommendation",
            rationale="Indication found: menopause and parental hip fracture reported by the patient.",
            sources=[],
            criteria=[{"name": "Menopause", "status": "met", "evidence": [{"source": "patient_answer", "answer": "yes"}]}, {"name": "Parent hip fracture", "status": "met", "evidence": [{"source": "patient_answer", "answer": "yes"}]}],
            context_documents=[{"document_id": DOCUMENT["id"], "filename": "Private-patient-name.pdf"}, {"document_id": "context-extra", "filename": "Private-birthdate.pdf"}],
        )
        case["documents"] = [{"id": DOCUMENT["id"], "filename": "Report-initial.pdf", "context": True}]
        self.assertEqual(case["followups"], [])
        with patch.object(self, "doctor_item", side_effect=lambda history=False: copy.deepcopy(case)):
            self.start()
            card = self.page.locator(".doctor-review-card")
            section = card.locator(".supporting-pdfs")
            expect(section.locator(".source-label")).to_have_text("Case PDFs (2)")
            expect(section.locator(".source-link")).to_have_count(2)
            expect(section.locator(".source-link").first).to_be_visible()
            expect(section).to_contain_text("Patient answers triggered this recommendation")
            expect(section).to_contain_text("not as proof")
            expect(section).to_contain_text("Report-initial.pdf")
            self.assertNotIn("Private-patient-name", card.inner_text())
            self.assertNotIn("Private-birthdate", card.inner_text())
            self.assertNotIn("page 1", section.inner_text())
            expect(card.locator(".request-disclosure")).not_to_have_attribute("open", "")
            self.assertFalse(any(method == "POST" and path.endswith("/requests") for method, path, _, _ in self.calls))
            section.locator(".source-link").first.click()
            expect(self.page.locator("#doctor-pdf-viewer")).to_have_attribute("src", "/api/v1/doctor/patients/synthetic-patient-account/documents/synthetic-labs/file#page=1")
            self.page.locator("#doctor-close-evidence").click()
            case["documents"] = []
            self.page.locator("#doctor-refresh").click()
            expect(section.locator(".source-link")).to_have_count(2)
            expect(section).not_to_contain_text("Report-initial.pdf")
            case["recommendation"]["context_documents"] = []
            case["recommendation"]["sources"] = [{"document_id": "source-only", "source_page": 2, "filename": "Private-original.pdf"}]
            case["recommendation"]["criteria"][0]["evidence"] = [{"document_id": "criteria-only", "source_page": 3, "filename": "Private-original.pdf"}]
            self.page.locator("#doctor-refresh").click()
            expect(section.locator(".source-label")).to_have_text("All supporting PDFs (2)")
            expect(section).to_contain_text("Report-source-only.pdf")
            expect(section).to_contain_text("Report-criteria-onl.pdf")
            self.assertNotIn("Private-original", section.inner_text())
            case["recommendation"]["sources"] = []
            case["recommendation"]["criteria"][0]["evidence"] = [{"source": "patient_answer", "answer": "yes"}]
            self.page.locator("#doctor-refresh").click()
            expect(section.locator(".case-documents-empty")).to_contain_text("No report references are available")
            expect(section.locator(".source-link")).to_have_count(0)
            expect(section.locator(".download-case-bundle")).to_have_count(0)


if __name__ == "__main__":
    unittest.main()
