# Patient workspace

Mo is presented as a Proactive Prevention Care Agent, with three primary tabs for Dashboard, Documents and Profile. The copy emphasizes prevention opportunities, screening and follow-up, evidence and clinical review. It does not imply continuous background monitoring or automatic clinical approval. Alan’s public site inspired the cream and lilac palette, rounded typography and pill-shaped controls. The workspace uses Mo branding and original illustrations. FastAPI serves the interface and its assets locally.

## Accounts

Create an account with a name, username, password of4?128characters and Patient or Doctor role, or sign in to an existing account. Sign-in restores the stored role. The UI restores the session through `GET /api/v1/auth/session`. Authentication uses same-origin HttpOnly cookies; the session CSRF value stays only in page memory and accompanies authenticated mutations. Passwords and session values are not written to browser storage. New accounts start without the legacy workspace's documents.

Signing out clears rendered patient information, the PDF viewer, drafts and pending requests. Session/version guards prevent older responses from restoring another account's data. Session expiry returns to sign-in with a recovery message. Failed sign-out preserves the current screen and offers retry.

## Dashboard

The default screen loads all recommendations and questions from `GET /api/v1/patient/dashboard`, independent of the selected document. Cards preserve clinical-review status, patient identity, rationale, criterion status and supplied guideline citations. Expand a recommendation to see each criterion’s symbol and text label. “Not enough information” means the assessment could not establish the criterion. Unknown confidence is omitted. Visible warnings include missing data, conflicting identities and unavailable evidence.

Underlined source buttons open the original PDF in Documents at its cited page. Top links are deduplicated by document and page; expandable details retain each quote with its own source link. Only the dashboard's verified `sources` collection creates PDF evidence links. Answers use the account-scoped prevention-answer endpoint and render its returned dashboard.

## Documents

Upload up to 20 PDFs per batch. Each original uploads first and is then extracted before the next file starts. Per-file states distinguish upload, extraction, review-needed, failure and cancellation. Extraction warnings or unreadable pages are never shown as an unqualified success. Cancel pending finishes the current upload/extraction and skips remaining files. Completed batches collapse their per-file details; the summary retains review and failure counts.

The library supports filename search. Selecting a PDF shows the actual same-origin original in an inline viewer, an attachment download and its extracted text and observations. Source navigation scrolls the viewer into view. Native PDF rendering depends on the browser; opening the original in a new tab and downloading remain available.

Failed extraction retains the original and exposes Extract PDF for retry. Re-extraction refreshes the dashboard. Export JSON downloads the full authenticated artifact; absent artifacts prompt re-extraction. Late extraction responses cannot overwrite another selected document.

Deleting a document requires a native confirmation dialog. Clear extracted data explicitly removes all account extracted text, observations, full artifacts, matching results and saved prevention answers while keeping uploaded PDFs and existing exported files. Cancel and Escape make no mutation. Failures preserve state and allow retry. Conflicting operations disable reset. These actions affect only the signed-in account.

Delete all documents is available in Documents and the Profile data-management panel. Its separate confirmation explicitly removes every original PDF, extracted result and saved prevention answer using authenticated `DELETE /api/v1/patient/documents`. The account, saved personal profile and unsaved profile draft remain. Cancel is initially focused, Escape cancels, failures permit retry, and upload/extraction/refresh operations disable both entry points. Success clears the PDF viewer, selection, queued filenames and derived dashboard results; an older document response cannot restore them. Previously exported files are unaffected.

## Profile

Name, age, sex and optional date of birth are editable with manual/document provenance labels. Detected suggestions retain their PDF/page and quote. Use value adds a suggestion to the draft; Save profile is required before it becomes authoritative. PATCH sends only changed fields. Ordinary document refreshes preserve unsaved drafts, and detected names never silently replace entered names.

## Accessibility and validation

Primary and account-access tabs support arrow, Home and End keys. Forms have associated labels, notices announce updates, confirmations use native focus containment and return focus to their opener, and the layout fits mobile widths. Every API-derived text value is rendered with text nodes; supplied guideline links are limited to HTTP(S).

Run `MO_RUN_UI_TESTS=1 .venv/Scripts/python.exe -m unittest tests.test_ui -v` with the local app running and `requirements-ui.txt` installed. On PowerShell, set `$env:MO_RUN_UI_TESTS='1'` before invoking Python. The suite uses intercepted synthetic API fixtures, never live records or model requests. It covers signup isolation, source-page navigation, evidence, question answers, profile drafts, automatic extraction, review and failure recovery, queue cancellation, reset/delete confirmations, logout races and responsive keyboard navigation. Screenshots are written to ignored `output/patient-ui-qa/`.

## Care team and doctor inbox

Patients choose a registered doctor in Profile. Their clinical-review recommendations become available to that doctor with original PDF evidence. Choosing another doctor or removing the assignment revokes the prior doctor's access. Patients see assignment guidance when no doctor is selected.

Doctor accounts open a dedicated inbox rather than a patient document workspace. Reviews include patient identity, the model's reasoning and linked evidence, a critical/routine/wrongly-flagged decision and a required comment. Patient recommendations display the current doctor decision, comment and timestamp. Routine decisions leave the clinical-review priority; dismissed items remain separately visible. Updated evidence requires a new review. Refresh and visible-page updates preserve unsaved review drafts.

Supporting-document labels use11px and recommendation source links use12px on desktop and mobile, with underlines and comfortable line height. Long report excerpts have a short verbatim preview and an expandable full quote.
