# Shared doctor review workflow

## Scope and ownership

Root assembles and owns docs/worklog/Git, handoff and final integration. Backend peer pdf_ingestion owns app/accounts.py, app/patient_api.py, app/clinical_reviews.py and tests/test_clinical_reviews.py. Frontend peer api owns web/index.html, web/app.js, web/styles.css and tests/test_ui.py. Peers coordinate directly and escalate interface conflicts before crossing ownership. No code comments, new dependencies, clinical-rule changes, live data deletion or Qovery deployment. Run focused changed tests only.

The [anonymized follow-up contract](anonymized-followup-contract.md) extends this workflow with identity-redacted evidence and doctor-owned information requests. Its newer access/presentation rules take precedence where they differ below.

## User-authorized behavior

All registered doctor accounts share unclaimed pending clinical reviews automatically. A doctor requesting more information claims that open case; its replies and attachments are visible only to that doctor until resolution. There is no patient selection or assignment step. The first doctor to submit a valid decision resolves that evidence version atomically. It disappears from every doctor's pending list and is visible as history only to its resolving doctor. Other doctors cannot overwrite it or access its resolved evidence unless it independently supports another pending review. Patient accounts retain only their own documents and see the resolving doctor's name, decision, comment and timestamp. Doctor roles remain self-selected hackathon roles, not professional identity verification.

Resolution supports critical, routine and dismissed, all requiring a nonempty comment. Critical still means clinical priority but no longer awaiting review. Routine moves out of clinical-review priority; dismissed remains separately visible. Preserve original rules, rationale, criteria and sources. Each resolved review is read-only history; changed sources/profile/answers create a new pending version without applying the old decision. Retain past decisions in the resolver's history when data changes. To honor existing data-removal behavior, deleting original PDFs or clearing extractions removes that patient's associated review history; no deleted report content remains exposed through stored review snapshots. Existing completed assigned reviews migrate with their original doctor's identity; assignment no longer controls access.

## API

Existing role signup/login/session contracts stay unchanged. Patient care-team/doctor-selection routes are removed; UI must not call them. All mutations retain CSRF and role checks.

- GET /api/v1/patient/dashboard retains its usual shape and clinical_review overlay. No doctor selection is required. Active recommendations retain review_key/evidence_version; clinical_review is null or {decision,comment,doctor:{id,name},reviewed_at}. Only a decision matching the current version applies. Keep original model fields for overridden output.
- GET /api/v1/doctor/reviews -> {reviews:[{patient:{id,name,username},recommendation:<card shape>,is_history:boolean}],summary:{pending,reviewed}}. Pending entries from all patient accounts are shared with every doctor; history entries are exclusively that doctor's resolved reviews, including older evidence versions. Use review_key + evidence_version + is_history to distinguish entries in the UI. Historical entries carry clinical_review and preserve their original recommendation snapshot. They are read-only.
- PUT /api/v1/doctor/patients/{patient_id}/reviews/{review_key} with {decision,comment,evidence_version} -> {review:<clinical_review>}. Atomically resolve only an unresolved current version. Return409 if already resolved (including by the same doctor) or stale;404 nonexistent;403 wrong role/CSRF. A stale open form must refresh and remove a review resolved by another doctor, not overwrite it.
- GET /api/v1/doctor/patients/{patient_id}/documents/{document_id}/file -> anonymized PDF with neutral filename and existing protection headers, only when cited by a pending review available to that doctor or by their own review history. Other doctors lose access once the only supporting review is resolved. Deleted/reset evidence returns404.

Persist resolving doctor explicitly rather than inferring it from an assignment. Enforce one resolution per patient/review key/evidence version with a unique constraint and transaction. Include a patient revision nonce plus original evidence/profile/answers/generation in fingerprints; retain source invalidation and role migration. Preserve existing accounts/documents/credentials.

## UI

Remove the choose-doctor prompt, Profile care-team form, assignment API calls and assignment state. Patient-facing status may simply explain that flagged recommendations go automatically to the platform's doctors. Doctor inbox uses Awaiting review, My review history and All my available reviews; no other doctor's resolved reviews ever appear. History cards show the decision/comment/date without editable forms. Refresh on focus/visibility and existing visible-only polling to reflect another doctor's resolution; preserve drafts for still-open unchanged items. On409 refresh immediately and remove an unavailable item, clearing its draft/evidence panel.

Keep compact Why: existing FIB-4 guideline formula/citation first, relevant report excerpts next, criteria and extra evidence collapsed. Supporting labels11px/source links12px stay unchanged.

## Acceptance

Two doctor accounts both see one patient's pending review without assignment. Simultaneous or stale submissions yield exactly one winner. Winner sees it in their history, other doctor sees no row and cannot read its PDF. Patient sees winner's comment and routine/dismissed priority. Changed evidence creates a fresh pending version while prior history remains with winner. Deleted/reset PDFs remove related history/evidence. Use temporary stores/accounts and focused browser cases; root verifies one integrated two-doctor flow without full suites.
