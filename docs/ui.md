# Mo document workspace

The workspace is served by FastAPI at `/`. Local HTML, CSS and JavaScript provide the interface without a frontend build or external assets.

## Document workflow

Connect using the workspace API token. It stays in page memory and is cleared on disconnect or reload. Local development without a configured token connects automatically. Connection settings offer an explicit retry; the interface does not poll or repeatedly call the model.

Select or drop up to 20 PDFs per batch. Each new file uploads and then runs through the local extraction pipeline before the next file starts. The queue distinguishes uploading, extracting, extracted, review needed, upload failure and uploaded-but-extraction-failed states. Extraction runs against the newly uploaded original at runtime; it does not depend on preloaded sample outputs. Existing workspace results remain available.

The progress indicator counts completed upload-and-extraction items. Cancel pending files lets the current file's upload and extraction finish. No automatic retry risks duplicating an upload after an uncertain network result; refresh to check the library first. A parsing failure preserves the original and exposes the existing **Extract PDF** retry action. Warnings, OCR needs or blank extracted pages are marked for review instead of clean success. If the server has no extraction capability, uploads retain the intake-only awaiting-extraction behavior.

Search by filename and filter by processing status. Filtering changes only the library view. Select a document to inspect its status, download its original PDF, or open the deletion confirmation dialog. Deletion removes the original and saved results only after explicit confirmation.

New uploads automatically invoke local extraction when available. Use **Extract PDF** from Overview or Extracted data for an existing unprocessed document or a retry. Both paths read the uploaded PDF locally; they do not call Claude or perform guideline matching. Review the resulting warnings, observations and source text. Pages that need OCR are reported rather than presented as successfully read. Each observation has a source-page button that opens and focuses the corresponding text.

Use **Download extracted JSON** to save the full extraction artifact, including available page text, tables, metadata and structured fields. Downloads use authenticated API requests and a sanitized filename. If an external worker supplied extraction without a full artifact, the UI explains that the artifact is unavailable and offers local re-extraction where enabled.

**Re-extract PDF** replaces saved extraction and invalidates previous guideline matches. Only one extraction request can run in this tab at a time; manual extraction is disabled during an upload batch. While the selected document is extracting, its chat and deletion actions are disabled. You may browse another document; a late response cannot select it, replace its results or contribute the wrong chat context. Background upload/extraction preserves an unrelated selected document and its conversation. An initially empty workspace opens the final uploaded document after the batch, unless a general conversation or draft would be interrupted. Extraction errors preserve an explicit retry path. A timeout does not prove server-side failure: refresh before retrying.

Refresh after an external worker submits results. Guideline results preserve supporting citations, safe source links and critical recommendations marked clinical review pending. The interface never approves recommendations or fabricates missing results. Servers without the extraction capability retain the honest waiting-for-integration views.

## Clear saved extraction results

The library's **Clear extracted data** action opens a confirmation dialog. Confirming removes all workspace extracted text, observations, full extraction artifacts and guideline matching results. Uploaded PDFs, their library entries and previously exported/downloaded files remain unchanged. You can extract the originals again afterward. This action does not run until the dialog is confirmed.

The action is disabled while uploads, extraction, deletion, refresh or document loading are active. Cancellation and Escape leave data untouched. While a reset is running, its dialog cannot be dismissed as if the operation had been cancelled. A successful reset clears local chat and result context, refreshes the library and marks originals awaiting extraction. In-flight chat replies cannot restore the cleared context. Errors keep the current view and expose a retry; an authentication error requires reconnecting.

## Assistant workflow

The composer identifies its context and selected provider. An extracted document contributes its saved extraction. A selected PDF without extraction is explicitly excluded: the assistant stays in general mode and sends `document_id: null`. The original PDF is never silently included in a chat request.

Suggested questions fill the composer and require an explicit send. Enter sends; Shift+Enter inserts a newline. Each question is independent; displayed conversation history is not submitted to the model. Answers can be copied as plain text. Clear conversation cancels the browser request and clears local messages; it cannot guarantee cancellation of a provider request already received by the server.

Changing documents or refreshing selected results clears the displayed thread and invalidates any response from the previous context. A delayed answer cannot appear under another document. Disconnect also aborts outstanding browser requests and clears document content, the token and messages. Provider configuration is distinct from verified access; failures remain visible without simulated replies.

## Navigation and accessibility

Phone navigation switches between Documents, Workspace and Assistant. Desktop retains all three areas. Native modal dialogs support keyboard focus and Escape. Deletion initially focuses Cancel. Tabs support Left/Right and Home/End. Library buttons support Up/Down and Home/End; Enter opens the focused document. Press `/` outside a form or dialog to focus document search. Upload is available through a standard file input and keyboard-accessible drop area. Status changes and notices use live regions, and source jumps honor reduced-motion preferences.

## Integration and privacy

The API contract remains in `docs/integration-contract.md`. Capability `extraction` enables automatic `POST /documents/{id}/extract` immediately after a successful upload and the manual retry/re-extract action. `GET /documents/{id}/artifact` supplies the downloadable full JSON. Capability `claude` independently controls assistant availability and `llm_provider` labels the gateway or direct Bedrock path; the older `bedrock` capability remains a compatibility fallback. Credentials and gateway URLs stay server-side. The browser keeps the workspace token only in memory and attaches it to same-origin API requests. There is no localStorage, sessionStorage, analytics or external script.

API-provided filenames, source text, guidelines and model replies render through DOM text nodes. Guideline URLs permit only HTTP or HTTPS and use `noopener noreferrer`. Original downloads use authenticated fetch and temporary object URLs.

## Verification

Run `node --check web/app.js` for JavaScript syntax. Browser coverage lives in `tests/test_ui.py` with synthetic API fixtures: no real medical files or live model calls are required. Verify mixed upload outcomes and cancellation, search/filter, deletion, source navigation, unsafe text rendering, context changes during chat, disconnected states, keyboard navigation and mobile overflow. Browser-test results are recorded in the root worklog.
