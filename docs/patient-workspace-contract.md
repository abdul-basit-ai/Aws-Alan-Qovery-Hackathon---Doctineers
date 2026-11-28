# Patient workspace implementation contract

This replaces the document-first UI with an authenticated patient dashboard. The teammate's prevention-rules branch is merged first; existing worker API contracts and saved legacy data remain intact. No other branch is merged or deleted.

## Parallel ownership

- Root assembles, owns this contract, worklog, README, final validation and Git publication.
- Accounts/API lane owns app/accounts.py, app/patient_api.py, app/main.py, app/storage.py and tests/test_accounts.py. It provides real sessions and isolated per-account document stores, endpoints and manual profile persistence.
- Views lane owns app/patient_views.py and tests/test_patient_views.py. It provides deterministic profile enrichment and dashboard presentation from existing prevention outputs. It does not change clinical rules.
- Frontend lane owns web/index.html, web/styles.css, web/app.js, tests/test_ui.py and docs/ui.md. It implements the complete new UI against this contract.

Peers coordinate directly on interfaces and escalate ownership changes to root. No live data reset, teammate-branch edits, plaintext passwords, fabricated confidence or clinical rule changes. No code comments.

## Accounts and requests

- POST /api/v1/auth/signup with {username, name, password, role?}; passwords are4..128characters and role is patient(default) or doctor; POST /api/v1/auth/login with {username, password}; GET /api/v1/auth/session. Successful responses return {user: {id, username, name, role}, csrf_token} and establish or read an opaque HttpOnly session cookie. Session lookup without a valid session returns 401.
- POST /api/v1/auth/logout revokes the session and expires the cookie, returning 204. Authenticated mutations send X-CSRF-Token from the session response. Signup/login enforce same-origin requests and JSON bodies. No credentials in browser storage.
- Sessions expire after 24 hours and are stored as token hashes. Passwords use salted PBKDF2-HMAC-SHA256 with at least 600,000 iterations, constant-time verification and bounded input. Secure cookies outside development, SameSite=Lax, basic bounded login throttling.
- New account data lives under DATA_DIR/accounts/{uuid}/ using the existing Store implementation. Legacy workspace data remains in DATA_DIR and is not automatically assigned to any account. Production legacy worker routes still require APP_API_TOKEN.

## Patient API

All /api/v1/patient routes require a patient-role session cookie, enforce account ownership and use that account's Store only. JSON and status semantics follow the legacy API unless specified.

- GET /documents -> {documents: [...]} and POST /documents (multipart file) -> document201. UI follows upload with POST /documents/{id}/extract.
- DELETE /documents -> {documents_deleted: N} permanently removes all original PDFs, extracted results and prevention answers in the signed-in account. Requires CSRF, preserves the account and manual profile, and invalidates in-flight extraction/answer writes. The UI requires confirmation. Interrupted physical file cleanup retries on the next store initialization.
- GET /documents/{id}, /extraction, /artifact; DELETE /documents/{id}; POST /documents/{id}/extract; DELETE /extractions -> {documents_reset}. The reset clears saved results and prevention answers for this account only and keeps original PDFs. Preserve stale-parser protection.
- GET /documents/{id}/file returns the actual PDF inline by default, suitable for same-origin iframe preview and #page=N navigation. ?download=true returns an attachment. Wrong-account IDs return 404. CSP permits same-origin PDF frames while app pages remain protected.
- GET /profile and PATCH /profile accept/return name, age, sex and optional date_of_birth. Age is integer0..120; sex is female|male|other|unknown|null. Explicitly entered values are authoritative and recorded as manual fields. No automatic overwrite by lab reports.
- GET /dashboard recomputes the view from all of this account's saved documents, profile and prevention answers; no selected-document parameter.
- PUT /assessment/patients/{patient_key}/answers/{question_id} with {answer: yes|no|unknown} validates against this account's current assessment and returns the updated dashboard. Preserve evidence and clinical-review semantics.

## Views interface

app/patient_views.py exports profile_view(store, saved_profile: dict) -> dict and dashboard_view(store, saved_profile: dict) -> dict. saved_profile contains name, age, sex, date_of_birth and manual_fields (list of explicitly set fields). Signup supplies the entered name as manual. Helpers are read-only; account persistence belongs to the accounts lane.

profile_view returns those four display fields plus field_sources (field -> manual or document), suggestions ([{field,value,document_id,filename,source_page,source_quote}]) and warnings. Fill only missing non-manual values from consistent extracted identity data. Infer current age from evidenced birth date, preserving source/report date; do not mistake age printed on an old report for current age. Conflicts remain explicit. Stored manual profile values never silently relabel another patient's report.

dashboard_view returns {profile, summary: {documents_total,documents_extracted,recommendations,needs_review}, recommendations: [...], questions: [...], warnings: [...], generated_at}. It calls the integrated prevention engine against the account's complete document set, preserves separate patient groups, and flattens presentation only.

Each recommendation preserves its engine id/title/rationale/status/critical/review_status/criteria/evidence/computed fields, adds patient_key and patient_name, severity (review|information|routine), confidence (null unless actually provided), and sources ([{document_id,filename,source_page,source_quote,date}]) collected from criterion evidence. Severity expresses workflow priority, not a new clinical risk prediction. Questions retain engine id/text/answer plus patient_key. Do not invent missing guideline URLs/PDFs, confidence percentages or source quotes. Identity conflicts and missing required data remain visible.

## UX acceptance

Login/signup screen, then three primary tabs: Dashboard, Documents, Profile. White/slate/blue visual direction with generous whitespace and focused cards. The default dashboard shows cross-document recommendations without selecting a PDF. Each card has a severity/status label, underlined source links opening the original PDF at its source page, and expandable concise reasoning with criteria, source quotes and supplied guideline citations. Confidence is omitted or explicitly unavailable when the engine has no confidence score.

Documents offers multiple PDF upload, per-file upload/extraction state, original-PDF preview, download, deletion and confirmed account extraction reset. Profile offers editable demographics with source attribution and optional detected values. Retain login/session recovery, logout clearing, mobile navigation, keyboard use and accessible dialogs. Do not prefill an account with another workspace's patient data.

## Implementation references

[OWASP password storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) supports the selected PBKDF2 work factor. [Starlette response documentation](https://starlette.dev/responses/) defines HttpOnly, Secure and SameSite cookie options. These are implementation references, not claims of a completed security audit.

## Doctor reviews

The [doctor review contract](doctor-review-contract.md) extends this interface with automatic shared routing to platform doctors, a doctor-only inbox, resolver-only history and versioned clinician decisions. Existing accounts migrate to patient without changing credentials or documents. The base view helpers preserve raw clinical rules; the review service overlays the current clinician decision for API presentation. Current decisions move items to routine or dismissed when appropriate, retain original model reasoning, and expose the doctor comment and date. Source/profile/answer changes invalidate old decisions.

## Doctor follow-up and document sharing

Patients retain original PDF access. Doctor delivery uses anonymized copies and neutral filenames. GET /review-requests lists the signed-in patient's requests; POST /review-requests/{id}/replies sends a comment or owned document IDs to the requesting doctor. See [anonymized-followup-contract.md](anonymized-followup-contract.md) for message shapes, case ownership, source versions and privacy boundaries.
