import copy
import json
import os
import re
import unittest
from pathlib import Path
from urllib.parse import urlsplit

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None


SYNTHETIC_DOCUMENTS = [
    {"id": "synthetic-labs", "filename": "SYNTHETIC-Lab-report.pdf", "size_bytes": 34200, "status": "matched", "created_at": "2026-11-28T10:30:00Z", "page_count": 2, "error": None},
    {"id": "synthetic-history", "filename": "SYNTHETIC-Medical-history.pdf", "size_bytes": 15800, "status": "awaiting_extraction", "created_at": "2026-11-28T09:00:00Z", "page_count": None, "error": None},
]
SYNTHETIC_EXTRACTION = {
    "schema_version": "1.0",
    "pages": [{"page": 1, "text": "SYNTHETIC TEST DOCUMENT. No real patient. Routine laboratory report."}, {"page": 2, "text": "SYNTHETIC TEST DOCUMENT. Example measurement: 42 arbitrary units. " + "Long-source-token-" * 30}],
    "observations": [{"name": "Synthetic measurement", "value": "42", "unit": "arbitrary units", "source_page": 2, "source_quote": "Example measurement: 42 arbitrary units."}],
    "warnings": ["Synthetic extraction fixture for browser verification only."],
}
SYNTHETIC_MATCHING = {
    "schema_version": "1.0",
    "recommendations": [{"id": "synthetic-review", "title": "Synthetic recommendation awaiting review", "rationale": "A fixture to verify clinical review presentation, not medical guidance.", "critical": True, "review_status": "pending", "evidence": [{"guideline_id": "SYNTHETIC-GUIDELINE", "citation": "Synthetic source, browser test only.", "source_url": "https://example.invalid/synthetic-guideline"}]}],
}


@unittest.skipUnless(os.environ.get("MO_RUN_UI_TESTS") == "1", "Set MO_RUN_UI_TESTS=1 and install requirements-ui.txt to run browser verification.")
class WorkspaceBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sync_playwright is None:
            raise RuntimeError("Browser verification was requested; install requirements-ui.txt first.")
        cls.base_url = os.environ.get("MO_UI_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
        cls.output_dir = Path(__file__).resolve().parents[1] / "output" / "ui-qa"
        cls.output_dir.mkdir(parents=True, exist_ok=True)
        cls.playwright = sync_playwright().start()
        options = {"headless": True}
        executable = os.environ.get("MO_UI_BROWSER_EXECUTABLE") or os.environ.get("MO_UI_BROWSER_PATH")
        edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        if executable:
            options["executable_path"] = executable
        elif edge.exists():
            options["executable_path"] = str(edge)
        try:
            cls.browser = cls.playwright.chromium.launch(**options)
        except Exception:
            cls.playwright.stop()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.documents = copy.deepcopy(SYNTHETIC_DOCUMENTS)
        self.chat_requests = []
        self.upload_requests = []
        self.deleted = []
        self.unexpected_requests = []
        self.page_errors = []
        self.connection_failure = False
        self.delay_chat = False
        self.pending_chat_route = None
        self.delay_upload = False
        self.pending_upload_route = None
        self.pending_upload_document = None
        self.extraction_available = False
        self.extracted_documents = {"synthetic-labs"}
        self.extraction_requests = []
        self.fail_extraction = False
        self.delay_extraction = False
        self.pending_extraction_route = None
        self.extraction_payload = copy.deepcopy(SYNTHETIC_EXTRACTION)
        self.api_events = []
        self.clear_requests = []
        self.clear_status = 200
        self.matching_documents = {"synthetic-labs"}
        self.delay_documents = False
        self.pending_documents_route = None
        self.delay_delete = False
        self.pending_delete_route = None
        self.context = self.browser.new_context(viewport={"width": 1440, "height": 1000}, service_workers="block", reduced_motion="reduce")
        self.context.route("**/api/v1**", self.handle_api)
        self.page = self.context.new_page()
        self.page.on("pageerror", lambda error: self.page_errors.append(str(error)))

    def tearDown(self):
        self.page.screenshot(path=str(self.output_dir / f"{self._testMethodName}.png"), full_page=True)
        self.context.close()
        self.assertEqual(self.unexpected_requests, [], "Every API request must be mocked.")
        self.assertEqual(self.page_errors, [], "The browser must not encounter JavaScript errors.")

    def handle_api(self, route):
        request = route.request
        path = urlsplit(request.url).path.removeprefix("/api/v1")
        method = request.method
        self.api_events.append((method, path))

        def respond(payload, status=200):
            route.fulfill(status=status, content_type="application/json", body=json.dumps(payload))

        if self.connection_failure and path in ["/capabilities", "/documents"]:
            respond({"detail": "Synthetic connection unavailable. Please reconnect."}, 503)
        elif method == "GET" and path == "/capabilities":
            respond({"claude": True, "llm_provider": "gateway", "bedrock": False, "extraction": self.extraction_available, "matching": False})
        elif method == "GET" and path == "/documents":
            if self.delay_documents:
                self.pending_documents_route = route
            else:
                respond({"documents": self.documents})
        elif method == "DELETE" and path == "/extractions":
            self.clear_requests.append(request.headers.get("authorization"))
            if self.clear_status != 200:
                respond({"detail": "Synthetic reset unavailable; please retry."}, self.clear_status)
            else:
                count = len(self.extracted_documents | self.matching_documents)
                self.extracted_documents.clear()
                self.matching_documents.clear()
                for document in self.documents:
                    document.update(status="awaiting_extraction", page_count=None, error=None)
                respond({"documents_reset": count})
        elif method == "POST" and path == "/documents":
            payload = request.post_data_buffer.decode("utf-8", errors="replace")
            match = re.search(r'filename="([^"]+)"', payload)
            filename = match.group(1) if match else "SYNTHETIC-upload.pdf"
            self.upload_requests.append(filename)
            if "rejected" in filename:
                respond({"detail": "Synthetic upload rejected by fixture."}, 422)
            else:
                document = {"id": f"synthetic-upload-{len(self.upload_requests)}", "filename": filename, "size_bytes": 48, "status": "awaiting_extraction", "created_at": "2026-11-28T11:00:00Z", "page_count": None, "error": None}
                self.documents.insert(0, document)
                if self.delay_upload:
                    self.pending_upload_route = route
                    self.pending_upload_document = document
                else:
                    respond(document, 201)
        elif method == "POST" and path == "/agent/chat":
            self.chat_requests.append(request.post_data_json)
            if self.delay_chat:
                self.pending_chat_route = route
            else:
                respond({"reply": "SYNTHETIC assistant response: the supplied source contains an example measurement.", "model_id": "synthetic-claude"})
        elif path.startswith("/documents/"):
            parts = path.strip("/").split("/")
            document_id = parts[1]
            document = next((entry for entry in self.documents if entry["id"] == document_id), None)
            if document is None:
                respond({"detail": "Synthetic document not found."}, 404)
            elif method == "DELETE" and len(parts) == 2:
                self.deleted.append(document_id)
                self.documents = [entry for entry in self.documents if entry["id"] != document_id]
                if self.delay_delete:
                    self.pending_delete_route = route
                else:
                    route.fulfill(status=204, body="")
            elif method == "GET" and len(parts) == 2:
                respond(document)
            elif method == "POST" and parts[-1] == "extract":
                self.extraction_requests.append(document_id)
                if self.fail_extraction:
                    respond({"detail": "Synthetic PDF requires an unlocked copy."}, 422)
                else:
                    document.update(status="extracted", page_count=2)
                    self.extracted_documents.add(document_id)
                    if self.delay_extraction:
                        self.pending_extraction_route = route
                    else:
                        respond(self.extraction_payload)
            elif method == "GET" and parts[-1] == "artifact":
                if document_id in self.extracted_documents:
                    respond({"schema_version": "1.0", "source": {"filename": document["filename"]}, "pages": SYNTHETIC_EXTRACTION["pages"]})
                else:
                    respond({"detail": "No full artifact yet."}, 404)
            elif method == "GET" and parts[-1] == "extraction":
                available = document_id in self.extracted_documents
                respond(self.extraction_payload if available else {"detail": "No extraction yet."}, 200 if available else 404)
            elif method == "GET" and parts[-1] == "matching":
                available = document_id in self.matching_documents
                respond(SYNTHETIC_MATCHING if available else {"detail": "No matching yet."}, 200 if available else 404)
            elif method == "GET" and parts[-1] == "file":
                route.fulfill(status=200, content_type="application/pdf", body=b"%PDF-1.4\nSYNTHETIC BROWSER FIXTURE\n%%EOF")
            else:
                self.unexpected_requests.append(f"{method} {path}")
                route.abort()
        else:
            self.unexpected_requests.append(f"{method} {path}")
            route.abort()

    def open_workspace(self):
        self.page.goto(self.base_url, wait_until="networkidle")
        expect(self.page.locator("#connection-label")).to_have_text("Connected")
        if self.documents:
            expect(self.page.locator("#document-title")).to_have_text(self.documents[0]["filename"])
            expect(self.page.locator("#document-panel")).to_have_attribute("aria-busy", "false")

    def select_document(self, filename):
        self.page.locator("#document-list button").filter(has_text=filename).click()
        expect(self.page.locator("#document-title")).to_have_text(filename)
        expect(self.page.locator("#document-panel")).to_have_attribute("aria-busy", "false")

    def assert_no_horizontal_overflow(self):
        dimensions = self.page.evaluate("({width: innerWidth, content: document.documentElement.scrollWidth})")
        self.assertLessEqual(dimensions["content"], dimensions["width"] + 1, dimensions)

    def test_empty_state_and_connection_failure(self):
        self.documents = []
        self.open_workspace()
        expect(self.page.locator("#welcome-panel")).to_be_visible()
        expect(self.page.locator("#document-panel")).to_be_hidden()
        self.page.screenshot(path=str(self.output_dir / "desktop-empty-1440.png"), full_page=True)
        self.connection_failure = True
        self.page.reload(wait_until="networkidle")
        expect(self.page.locator("#notice")).to_be_visible()
        expect(self.page.locator("#notice")).to_contain_text("Synthetic connection unavailable")
        expect(self.page.locator("#chat-input")).to_be_disabled()
        expect(self.page.locator("#file-input")).to_be_disabled()
        self.connection_failure = False
        self.page.locator("#connection-button").click()
        self.page.locator("#connection-form button[type=submit]").click()
        expect(self.page.locator("#connection-label")).to_have_text("Connected")
        self.assert_no_horizontal_overflow()

    def test_search_and_status_filter(self):
        self.open_workspace()
        self.page.locator("#document-search").fill("medical-history")
        expect(self.page.locator("#document-list button")).to_have_count(1)
        expect(self.page.locator("#document-list")).to_contain_text("SYNTHETIC-Medical-history.pdf")
        self.page.locator("#document-search").fill("no-synthetic-match")
        expect(self.page.locator("#document-list button")).to_have_count(0)
        self.page.locator("#clear-search-button").click()
        self.page.locator("#document-filter").select_option("matched")
        expect(self.page.locator("#document-list button")).to_have_count(1)
        expect(self.page.locator("#document-list")).to_contain_text("SYNTHETIC-Lab-report.pdf")
        self.page.locator("#document-filter").select_option("all")
        expect(self.page.locator("#document-list button")).to_have_count(2)

    def test_upload_queue_reports_success_and_failure(self):
        self.open_workspace()
        self.page.locator("#file-input").set_input_files([
            {"name": "SYNTHETIC-good.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 synthetic good"},
            {"name": "SYNTHETIC-rejected.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 synthetic rejected"},
        ])
        expect(self.page.locator('#upload-queue [data-state="success"]')).to_have_count(1)
        expect(self.page.locator('#upload-queue [data-state="error"]')).to_have_count(1)
        self.assertEqual(self.upload_requests, ["SYNTHETIC-good.pdf", "SYNTHETIC-rejected.pdf"])
        expect(self.page.locator("#upload-queue")).to_contain_text("Synthetic upload rejected")

    def test_source_navigation_and_clinical_review(self):
        self.open_workspace()
        self.page.locator("#tab-extraction").click()
        self.page.locator('.source-jump[data-source-page="2"]').click()
        expect(self.page.locator("#source-page-2")).to_have_attribute("open", "")
        expect(self.page.locator("#source-page-2")).to_contain_text("Example measurement: 42 arbitrary units")
        self.page.locator("#tab-matching").click()
        expect(self.page.locator("#panel-matching")).to_contain_text(re.compile("Clinical review pending", re.IGNORECASE))
        expect(self.page.locator("#panel-matching")).to_contain_text("SYNTHETIC-GUIDELINE")
        expect(self.page.locator("#panel-matching button").filter(has_text=re.compile("Approve", re.IGNORECASE))).to_have_count(0)
        self.select_document("SYNTHETIC-Medical-history.pdf")
        self.page.locator("#tab-extraction").click()
        expect(self.page.locator("#panel-extraction")).to_contain_text(re.compile("Awaiting extraction", re.IGNORECASE))
        expect(self.page.locator("#panel-extraction")).not_to_contain_text("Synthetic measurement")

    def test_cancel_upload_queue_preserves_current_request_only(self):
        self.open_workspace()
        self.delay_upload = True
        self.page.locator("#file-input").set_input_files([
            {"name": "SYNTHETIC-first.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 first synthetic file"},
            {"name": "SYNTHETIC-second.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 second synthetic file"},
            {"name": "SYNTHETIC-third.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 third synthetic file"},
        ])
        expect(self.page.locator('#upload-queue [data-state="uploading"]')).to_have_count(1)
        self.page.locator("#cancel-queue-button").click()
        expect(self.page.locator('#upload-queue [data-state="cancelled"]')).to_have_count(2)
        self.assertIsNotNone(self.pending_upload_route)
        self.pending_upload_route.fulfill(status=201, content_type="application/json", body=json.dumps(self.pending_upload_document))
        expect(self.page.locator('#upload-queue [data-state="success"]')).to_have_count(1)
        self.assertEqual(self.upload_requests, ["SYNTHETIC-first.pdf"])

    def test_delete_requires_confirmation(self):
        self.open_workspace()
        self.page.locator("#delete-button").click()
        expect(self.page.locator("#delete-dialog")).to_be_visible()
        expect(self.page.locator("#delete-filename")).to_have_text("SYNTHETIC-Lab-report.pdf")
        self.page.locator("#cancel-delete-button").click()
        self.assertEqual(self.deleted, [])
        expect(self.page.locator("#document-title")).to_have_text("SYNTHETIC-Lab-report.pdf")
        self.page.locator("#delete-button").click()
        self.page.locator("#confirm-delete-button").click()
        expect(self.page.locator("#document-list button")).to_have_count(1)
        self.assertEqual(self.deleted, ["synthetic-labs"])
        expect(self.page.locator("#document-title")).to_have_text("SYNTHETIC-Medical-history.pdf")

    def test_chat_context_and_disconnect_clear_sensitive_content(self):
        self.open_workspace()
        self.page.locator("#chat-input").fill("Summarize this synthetic document.")
        self.page.locator("#send-button").click()
        expect(self.page.locator("#chat-messages")).to_contain_text("SYNTHETIC assistant response")
        self.assertEqual(self.chat_requests[0]["document_id"], "synthetic-labs")
        self.select_document("SYNTHETIC-Medical-history.pdf")
        expect(self.page.locator("#chat-messages")).not_to_contain_text("SYNTHETIC assistant response")
        expect(self.page.locator("#chat-context")).to_contain_text(re.compile("not included|no extracted context", re.IGNORECASE))
        self.page.locator("#chat-input").fill("What information is available?")
        self.page.locator("#send-button").click()
        expect(self.page.locator("#chat-input")).to_be_enabled()
        self.assertEqual(self.chat_requests[-1]["document_id"], None)
        self.page.locator("#connection-button").click()
        self.page.locator("#disconnect-button").click()
        expect(self.page.locator("#chat-messages")).not_to_contain_text("SYNTHETIC assistant response")
        expect(self.page.locator("#document-list")).not_to_contain_text("SYNTHETIC-")
        expect(self.page.locator("#document-title")).to_have_text("")
        for panel in ["overview", "extraction", "matching"]:
            expect(self.page.locator(f"#panel-{panel}")).to_have_text("")
        expect(self.page.locator("#chat-input")).to_be_disabled()
        self.assertEqual(self.page.evaluate("[localStorage.length, sessionStorage.length]"), [0, 0])

    def test_changing_document_discards_pending_chat_reply(self):
        self.open_workspace()
        self.delay_chat = True
        self.page.locator("#chat-input").fill("Synthetic delayed question about this source.")
        with self.page.expect_request("**/api/v1/agent/chat"):
            self.page.locator("#send-button").click()
        expect(self.page.locator("#send-button")).to_be_disabled()
        self.assertIsNotNone(self.pending_chat_route)
        self.select_document("SYNTHETIC-Medical-history.pdf")
        self.pending_chat_route.fulfill(status=200, content_type="application/json", body=json.dumps({"reply": "SYNTHETIC STALE ANSWER MUST NEVER APPEAR", "model_id": "synthetic-claude"}))
        expect(self.page.locator("#chat-input")).to_be_enabled()
        expect(self.page.locator("#chat-messages")).not_to_contain_text("SYNTHETIC STALE ANSWER")
        expect(self.page.locator("#chat-messages")).not_to_contain_text("Synthetic delayed question")
        self.assertEqual(self.chat_requests[0]["document_id"], "synthetic-labs")

    def test_keyboard_tabs_and_dialog_focus(self):
        self.open_workspace()
        self.page.locator("#tab-overview").focus()
        self.page.keyboard.press("ArrowRight")
        expect(self.page.locator("#tab-extraction")).to_be_focused()
        expect(self.page.locator("#tab-extraction")).to_have_attribute("aria-selected", "true")
        self.page.keyboard.press("End")
        expect(self.page.locator("#tab-matching")).to_be_focused()
        self.page.keyboard.press("Home")
        expect(self.page.locator("#tab-overview")).to_be_focused()
        self.page.locator("#connection-button").focus()
        self.page.keyboard.press("Enter")
        expect(self.page.locator("#connection-dialog")).to_be_visible()
        focused_ids = []
        for _ in range(8):
            self.page.keyboard.press("Tab")
            self.assertTrue(self.page.evaluate("document.activeElement === document.body || document.querySelector('#connection-dialog').contains(document.activeElement)"))
            focused_ids.append(self.page.evaluate("document.activeElement.id"))
        self.assertIn("api-token", focused_ids)
        self.page.keyboard.press("Escape")
        expect(self.page.locator("#connection-dialog")).to_be_hidden()

    def test_desktop_and_mobile_layouts(self):
        self.open_workspace()
        self.assert_no_horizontal_overflow()
        self.page.screenshot(path=str(self.output_dir / "desktop-overview-1440.png"), full_page=True)
        self.page.locator("#tab-extraction").click()
        self.page.locator('.source-jump[data-source-page="2"]').click()
        self.assert_no_horizontal_overflow()
        self.page.screenshot(path=str(self.output_dir / "desktop-evidence-1440.png"), full_page=True)
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.assert_no_horizontal_overflow()
        self.page.screenshot(path=str(self.output_dir / "mobile-workspace-390.png"), full_page=True)
        for panel in ["documents", "assistant", "workspace"]:
            self.page.locator(f'[data-panel-switch="{panel}"]:visible').first.click()
            expect(self.page.locator("body")).to_have_attribute("data-mobile-panel", panel)
            self.assert_no_horizontal_overflow()
            self.page.screenshot(path=str(self.output_dir / f"mobile-{panel}-390.png"), full_page=True)

    def test_extract_pdf_download_json_and_enable_document_context(self):
        self.extraction_available = True
        self.open_workspace()
        self.select_document("SYNTHETIC-Medical-history.pdf")
        self.page.locator('[data-action="extract-pdf"]:visible').click()
        expect(self.page.locator("#panel-extraction")).to_be_visible()
        expect(self.page.locator("#panel-extraction")).to_contain_text("Synthetic measurement")
        expect(self.page.locator("#chat-context-label")).to_have_text("DOCUMENT CONTEXT")
        self.assertEqual(self.extraction_requests, ["synthetic-history"])
        with self.page.expect_download() as event:
            self.page.locator('[data-action="download-extracted-json"]:visible').click()
        download = event.value
        self.assertEqual(download.suggested_filename, "SYNTHETIC-Medical-history.extracted.json")
        payload = json.loads(Path(download.path()).read_text(encoding="utf-8"))
        self.assertEqual(payload["source"]["filename"], "SYNTHETIC-Medical-history.pdf")
        self.assertEqual(payload["pages"], SYNTHETIC_EXTRACTION["pages"])
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.assert_no_horizontal_overflow()

    def test_failed_extraction_can_be_retried_without_false_success(self):
        self.extraction_available = True
        self.fail_extraction = True
        self.open_workspace()
        self.select_document("SYNTHETIC-Medical-history.pdf")
        self.page.locator('[data-action="extract-pdf"]:visible').click()
        expect(self.page.locator("#notice")).to_contain_text("Synthetic PDF requires an unlocked copy")
        expect(self.page.locator('[data-action="extract-pdf"]:visible')).to_be_enabled()
        expect(self.page.locator("#chat-context-label")).to_have_text("GENERAL MODE")
        self.fail_extraction = False
        self.page.locator('[data-action="extract-pdf"]:visible').click()
        expect(self.page.locator("#chat-context-label")).to_have_text("DOCUMENT CONTEXT")
        self.assertEqual(self.extraction_requests, ["synthetic-history", "synthetic-history"])

    def test_extracting_one_document_does_not_replace_another_selection(self):
        self.extraction_available = True
        self.delay_extraction = True
        self.open_workspace()
        self.select_document("SYNTHETIC-Medical-history.pdf")
        with self.page.expect_request("**/documents/synthetic-history/extract"):
            self.page.locator('[data-action="extract-pdf"]:visible').click()
        expect(self.page.locator("#chat-input")).to_be_disabled()
        expect(self.page.locator('[data-action="extract-pdf"]:visible')).to_be_disabled()
        self.select_document("SYNTHETIC-Lab-report.pdf")
        self.pending_extraction_route.fulfill(status=200, content_type="application/json", body=json.dumps(SYNTHETIC_EXTRACTION))
        expect(self.page.locator("#notice")).to_contain_text("Extraction saved")
        expect(self.page.locator("#document-title")).to_have_text("SYNTHETIC-Lab-report.pdf")
        expect(self.page.locator("#chat-context")).to_have_text("SYNTHETIC-Lab-report.pdf")
        expect(self.page.locator("#tab-overview")).to_have_attribute("aria-selected", "true")
        expect(self.page.locator("#chat-input")).to_be_enabled()

    def test_fresh_upload_automatically_extracts_without_model_call(self):
        self.documents = []
        self.extraction_available = True
        self.extraction_payload["warnings"] = []
        self.open_workspace()
        self.page.locator("#file-input").set_input_files({"name": "SYNTHETIC-runtime.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 new runtime upload"})
        expect(self.page.locator('#upload-queue [data-state="success"]')).to_contain_text("Extracted")
        expect(self.page.locator("#document-title")).to_have_text("SYNTHETIC-runtime.pdf")
        expect(self.page.locator("#panel-extraction")).to_contain_text("Synthetic measurement")
        expect(self.page.locator("#chat-context-label")).to_have_text("DOCUMENT CONTEXT")
        self.assertEqual(self.upload_requests, ["SYNTHETIC-runtime.pdf"])
        self.assertEqual(self.extraction_requests, ["synthetic-upload-1"])
        posts = [event for event in self.api_events if event[0] == "POST"]
        self.assertEqual(posts, [("POST", "/documents"), ("POST", "/documents/synthetic-upload-1/extract")])
        self.assertEqual(self.chat_requests, [])

    def test_auto_extraction_failure_keeps_original_and_manual_retry(self):
        self.documents = []
        self.extraction_available = True
        self.fail_extraction = True
        self.open_workspace()
        self.page.locator("#file-input").set_input_files({"name": "SYNTHETIC-needs-retry.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 retry fixture"})
        expect(self.page.locator('#upload-queue [data-state="extraction-error"]')).to_contain_text("Uploaded · extraction failed")
        expect(self.page.locator("#document-list button")).to_have_count(1)
        expect(self.page.locator('[data-action="extract-pdf"]:visible')).to_be_enabled()
        self.assertEqual(self.deleted, [])
        self.assertEqual(self.documents[0]["status"], "awaiting_extraction")
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.locator('[data-panel-switch="documents"]:visible').first.click()
        self.assert_no_horizontal_overflow()
        self.page.screenshot(path=str(self.output_dir / "auto-extraction-failure-mobile-390.png"), full_page=True)
        self.page.locator('[data-panel-switch="workspace"]:visible').first.click()
        self.fail_extraction = False
        self.extraction_payload["warnings"] = []
        self.page.locator('[data-action="extract-pdf"]:visible').click()
        expect(self.page.locator('#upload-queue [data-state="success"]')).to_contain_text("Extracted")
        expect(self.page.locator("#panel-extraction")).to_contain_text("Synthetic measurement")
        self.assertEqual(self.upload_requests, ["SYNTHETIC-needs-retry.pdf"])
        self.assertEqual(self.extraction_requests, ["synthetic-upload-1", "synthetic-upload-1"])

    def test_auto_extraction_flags_empty_scanned_page_for_review(self):
        self.documents = []
        self.extraction_available = True
        self.extraction_payload.update(pages=[{"page": 1, "text": ""}], observations=[], warnings=["OCR required: this scanned page has no selectable text."])
        self.open_workspace()
        self.page.locator("#file-input").set_input_files({"name": "SYNTHETIC-scan.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 scan fixture"})
        expect(self.page.locator('#upload-queue [data-state="review"]')).to_contain_text("review needed")
        expect(self.page.locator('#upload-queue [data-state="success"]')).to_have_count(0)
        expect(self.page.locator("#panel-extraction")).to_contain_text("OCR required")
        expect(self.page.locator("#upload-summary")).to_contain_text("1 need review")
        self.assertEqual(self.chat_requests, [])

    def test_cancel_pending_keeps_current_upload_and_extraction(self):
        self.documents = []
        self.extraction_available = True
        self.extraction_payload["warnings"] = []
        self.delay_extraction = True
        self.open_workspace()
        self.page.locator("#file-input").set_input_files([
            {"name": "SYNTHETIC-current.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 current fixture"},
            {"name": "SYNTHETIC-pending.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 pending fixture"},
        ])
        expect(self.page.locator('#upload-queue [data-state="extracting"]')).to_have_count(1)
        self.page.locator("#cancel-queue-button").click()
        expect(self.page.locator('#upload-queue [data-state="cancelled"]')).to_have_count(1)
        self.pending_extraction_route.fulfill(status=200, content_type="application/json", body=json.dumps(self.extraction_payload))
        expect(self.page.locator('#upload-queue [data-state="success"]')).to_have_count(1)
        self.assertEqual(self.upload_requests, ["SYNTHETIC-current.pdf"])
        self.assertEqual(self.extraction_requests, ["synthetic-upload-1"])

    def test_auto_extraction_preserves_unrelated_chat_and_selection(self):
        self.extraction_available = True
        self.delay_extraction = True
        self.open_workspace()
        self.page.locator("#chat-input").fill("Existing context question")
        self.page.locator("#send-button").click()
        expect(self.page.locator("#chat-messages")).to_contain_text("SYNTHETIC assistant response")
        self.page.locator("#file-input").set_input_files({"name": "SYNTHETIC-background.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 background fixture"})
        expect(self.page.locator('#upload-queue [data-state="extracting"]')).to_have_count(1)
        expect(self.page.locator("#chat-messages")).to_contain_text("SYNTHETIC assistant response")
        expect(self.page.locator('[data-action="extract-pdf"]:visible')).to_be_disabled()
        self.pending_extraction_route.fulfill(status=200, content_type="application/json", body=json.dumps(self.extraction_payload))
        expect(self.page.locator('#upload-queue [data-state="review"]')).to_have_count(1)
        expect(self.page.locator("#file-input")).to_be_enabled()
        expect(self.page.locator("#document-title")).to_have_text("SYNTHETIC-Lab-report.pdf")
        expect(self.page.locator("#chat-context")).to_have_text("SYNTHETIC-Lab-report.pdf")
        expect(self.page.locator("#chat-messages")).to_contain_text("SYNTHETIC assistant response")
        self.assertEqual(len(self.chat_requests), 1)

    def test_disconnect_during_auto_extraction_discards_late_results(self):
        self.documents = []
        self.extraction_available = True
        self.delay_extraction = True
        self.open_workspace()
        self.page.locator("#file-input").set_input_files([
            {"name": "SYNTHETIC-before-disconnect.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 current fixture"},
            {"name": "SYNTHETIC-not-started.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 pending fixture"},
        ])
        expect(self.page.locator('#upload-queue [data-state="extracting"]')).to_have_count(1)
        self.page.locator("#connection-button").click()
        self.page.locator("#disconnect-button").click()
        self.pending_extraction_route.fulfill(status=200, content_type="application/json", body=json.dumps(self.extraction_payload))
        expect(self.page.locator("#upload-queue")).to_be_empty()
        expect(self.page.locator("#document-list button")).to_have_count(0)
        expect(self.page.locator("#document-title")).to_have_text("")
        expect(self.page.locator("#file-input")).to_be_disabled()
        self.assertEqual(self.upload_requests, ["SYNTHETIC-before-disconnect.pdf"])
        self.assertEqual(self.extraction_requests, ["synthetic-upload-1"])

    def test_auto_extraction_preserves_general_question_in_empty_workspace(self):
        self.documents = []
        self.extraction_available = True
        self.delay_extraction = True
        self.open_workspace()
        self.page.locator("#file-input").set_input_files({"name": "SYNTHETIC-general-context.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 general context fixture"})
        expect(self.page.locator('#upload-queue [data-state="extracting"]')).to_have_count(1)
        self.page.locator("#chat-input").fill("General question during the upload")
        self.page.locator("#send-button").click()
        expect(self.page.locator("#chat-messages")).to_contain_text("SYNTHETIC assistant response")
        self.pending_extraction_route.fulfill(status=200, content_type="application/json", body=json.dumps(self.extraction_payload))
        expect(self.page.locator('#upload-queue [data-state="review"]')).to_have_count(1)
        expect(self.page.locator("#file-input")).to_be_enabled()
        expect(self.page.locator("#welcome-panel")).to_be_visible()
        expect(self.page.locator("#chat-context-label")).to_have_text("GENERAL MODE")
        expect(self.page.locator("#chat-messages")).to_contain_text("SYNTHETIC assistant response")
        self.assertEqual(self.chat_requests[0]["document_id"], None)

    def test_clear_extractions_cancel_keyboard_and_mobile(self):
        self.open_workspace()
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.locator('[data-panel-switch="documents"]:visible').first.click()
        self.page.locator("#clear-extractions-button").click()
        expect(self.page.locator("#clear-extractions-dialog")).to_be_visible()
        expect(self.page.locator("#clear-extractions-dialog")).to_contain_text("Your uploaded PDFs remain")
        expect(self.page.locator("#clear-extractions-dialog")).to_contain_text("exported or downloaded files are unaffected")
        expect(self.page.locator("#cancel-clear-extractions")).to_be_focused()
        self.assert_no_horizontal_overflow()
        self.page.screenshot(path=str(self.output_dir / "clear-extractions-mobile-390.png"), full_page=True)
        self.page.keyboard.press("Escape")
        expect(self.page.locator("#clear-extractions-dialog")).to_be_hidden()
        expect(self.page.locator("#clear-extractions-button")).to_be_focused()
        self.page.locator("#clear-extractions-button").click()
        self.page.locator("#cancel-clear-extractions").click()
        self.assertEqual(self.clear_requests, [])
        self.assertEqual(len(self.documents), 2)
        self.assertIn("synthetic-labs", self.extracted_documents)

    def test_clear_extractions_confirm_preserves_pdfs_and_discards_chat(self):
        self.open_workspace()
        self.page.locator("#connection-button").click()
        self.page.locator("#api-token").fill("synthetic-reset-token")
        self.page.locator("#connection-form button[type=submit]").click()
        expect(self.page.locator("#document-panel")).to_have_attribute("aria-busy", "false")
        self.delay_chat = True
        self.page.locator("#chat-input").fill("Pending question before clearing")
        with self.page.expect_request("**/agent/chat"):
            self.page.locator("#send-button").click()
        self.page.locator("#clear-extractions-button").click()
        self.page.locator("#confirm-clear-extractions").click()
        expect(self.page.locator("#clear-extractions-dialog")).to_be_hidden()
        expect(self.page.locator("#notice")).to_contain_text("Extracted data cleared")
        expect(self.page.locator("#document-list button")).to_have_count(2)
        expect(self.page.locator("#document-panel")).to_have_attribute("aria-busy", "false")
        self.pending_chat_route.fulfill(status=200, content_type="application/json", body=json.dumps({"reply": "STALE PRE-RESET ANSWER", "model_id": "synthetic"}))
        expect(self.page.locator("#chat-messages")).not_to_contain_text("Pending question")
        expect(self.page.locator("#chat-messages")).not_to_contain_text("STALE PRE-RESET")
        expect(self.page.locator("#chat-context-label")).to_have_text("GENERAL MODE")
        self.page.locator("#tab-extraction").click()
        expect(self.page.locator("#panel-extraction")).to_contain_text("Awaiting extraction")
        self.page.locator("#tab-matching").click()
        expect(self.page.locator("#panel-matching")).not_to_contain_text("SYNTHETIC-GUIDELINE")
        self.assertEqual(self.clear_requests, ["Bearer synthetic-reset-token"])
        self.assertEqual(self.deleted, [])
        self.assertTrue(all(item["status"] == "awaiting_extraction" and item["page_count"] is None for item in self.documents))
        with self.page.expect_download() as event:
            self.page.locator("#download-button").click()
        self.assertIn(b"SYNTHETIC BROWSER FIXTURE", Path(event.value.path()).read_bytes())

    def test_clear_extractions_error_retains_results_and_allows_retry(self):
        self.clear_status = 503
        self.open_workspace()
        self.page.locator("#tab-extraction").click()
        self.page.locator("#clear-extractions-button").click()
        self.page.locator("#confirm-clear-extractions").click()
        expect(self.page.locator("#clear-extractions-error")).to_contain_text("Synthetic reset unavailable")
        expect(self.page.locator("#confirm-clear-extractions")).to_be_enabled()
        expect(self.page.locator("#panel-extraction")).to_contain_text("Synthetic measurement")
        self.assertIn("synthetic-labs", self.extracted_documents)
        self.clear_status = 200
        self.page.locator("#confirm-clear-extractions").click()
        expect(self.page.locator("#clear-extractions-dialog")).to_be_hidden()
        expect(self.page.locator("#panel-extraction")).to_contain_text("Awaiting extraction")
        self.assertEqual(len(self.clear_requests), 2)
        self.assertEqual(len(self.documents), 2)

    def test_clear_extractions_auth_failure_requires_reconnect(self):
        self.clear_status = 401
        self.open_workspace()
        self.page.locator("#clear-extractions-button").click()
        self.page.locator("#confirm-clear-extractions").click()
        expect(self.page.locator("#clear-extractions-dialog")).to_be_hidden()
        expect(self.page.locator("#connection-label")).to_have_text("Reconnect workspace")
        expect(self.page.locator("#clear-extractions-button")).to_be_disabled()
        expect(self.page.locator("#chat-input")).to_be_disabled()
        self.assertIn("synthetic-labs", self.extracted_documents)
        self.assertEqual(self.deleted, [])

    def test_clear_extractions_is_disabled_during_mutations_and_refresh(self):
        self.extraction_available = True
        self.delay_upload = True
        self.delay_extraction = True
        self.open_workspace()
        self.page.locator("#file-input").set_input_files({"name": "SYNTHETIC-busy.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 busy fixture"})
        expect(self.page.locator('#upload-queue [data-state="uploading"]')).to_have_count(1)
        expect(self.page.locator("#clear-extractions-button")).to_be_disabled()
        self.pending_upload_route.fulfill(status=201, content_type="application/json", body=json.dumps(self.pending_upload_document))
        expect(self.page.locator('#upload-queue [data-state="extracting"]')).to_have_count(1)
        expect(self.page.locator("#clear-extractions-button")).to_be_disabled()
        self.pending_extraction_route.fulfill(status=200, content_type="application/json", body=json.dumps(self.extraction_payload))
        expect(self.page.locator("#clear-extractions-button")).to_be_enabled()
        self.delay_documents = True
        self.page.locator("#refresh-button").click()
        expect(self.page.locator("#clear-extractions-button")).to_be_disabled()
        self.delay_documents = False
        self.pending_documents_route.fulfill(status=200, content_type="application/json", body=json.dumps({"documents": self.documents}))
        expect(self.page.locator("#clear-extractions-button")).to_be_enabled()
        self.delay_delete = True
        self.page.locator("#delete-button").click()
        self.page.locator("#confirm-delete-button").click()
        expect(self.page.locator("#clear-extractions-button")).to_be_disabled()
        self.pending_delete_route.fulfill(status=204, body="")
        expect(self.page.locator("#clear-extractions-button")).to_be_enabled()
        self.assertEqual(self.clear_requests, [])


if __name__ == "__main__":
    unittest.main()
