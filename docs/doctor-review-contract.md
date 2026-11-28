# Doctor review workflow

## Scope and ownership

Root assembles, owns documentation/worklog/Git and final integration checks. Backend peer pdf_ingestion owns app/accounts.py, app/patient_api.py, new app/clinical_reviews.py and tests/test_clinical_reviews.py. Frontend peer api owns web/index.html, web/app.js, web/styles.css and tests/test_ui.py. Peers coordinate directly on this contract; escalate incompatible changes to root before editing another lane. No clinical-rule changes, live data modification, deployments, new dependencies or code comments. Existing accounts migrate to patient and preserve their data. Four-character signup minimum remains.

## Behavior

Signup accepts role patient|doctor (default patient). Login discovers the stored role; clients cannot elevate it. This hackathon supports self-selected doctor accounts, not professional-identity verification. Patients select one registered doctor in Profile; only that doctor may view their clinical-review queue and original evidence PDFs. All currently critical recommendations are automatically available to the assigned doctor, without a per-document send step. No email or external messaging. Assignment can be removed or changed, immediately revoking the prior doctor's access. No assigned doctor means visible guidance to select one.

Doctors choose critical (clinical review needed), routine (recommended, not critical), or dismissed (wrongly flagged/not needed), with a required concise comment. Display doctor name, decision, comment and timestamp alongside the patient's recommendation. Routine results have severity routine and critical false. Dismissed results remain visible as dismissed, separate from active priorities. Preserve original model rationale, criteria and evidence. Reviewed critical items no longer count as awaiting review. New or changed evidence/profile/answers invalidates prior decisions and returns current critical items to pending review. Protect stale review submissions with a fingerprint and prevent non-assigned access. Only current recommendations/evidence appear after deletion/reset; no orphaned patient data in queue.

## API contract

Session user adds role (patient|doctor); all old fields retained. Signup accepts optional role; login remains username/password.

All following routes use the existing session cookie and CSRF for mutations. Patient routes reject doctor sessions. Doctor routes reject patient sessions.

- GET /api/v1/patient/doctors -> {doctors:[{id,name,username}]}.
- GET /api/v1/patient/care-team -> {doctor:{id,name,username}|null}.
- PUT /api/v1/patient/care-team with {doctor_id:UUID|null} -> same care-team shape.
- GET /api/v1/patient/dashboard retains shape and adds care_team:{doctor:{id,name,username}|null}. Each recommendation adds review_key (opaque stable key), evidence_version (opaque hash), clinical_review (null or {decision:critical|routine|dismissed,comment,doctor:{id,name},reviewed_at}). review_status becomes reviewed when current decision exists. Dismissed recommendation status is dismissed, severity dismissed, critical false. Summary needs_review counts pending critical only; recommendations excludes dismissed. Existing raw model fields remain available as model_critical/model_status/model_severity when overridden.
- GET /api/v1/doctor/reviews -> {reviews:[{patient:{id,name,username},recommendation:<same enriched recommendation shape>}],summary:{pending,reviewed}}. Include current model-critical recommendations even after a doctor's routine/dismissed decision, so decisions can be revisited. Empty queue is valid.
- PUT /api/v1/doctor/patients/{patient_id}/reviews/{review_key} with {decision,comment,evidence_version} -> {review:<clinical_review shape>}. Return409 if source version changed;404 for nonexistent/unassigned item;403 wrong role or CSRF. Comments trimmed/nonempty, max2000characters. Assigned doctor can replace their current decision.
- GET /api/v1/doctor/patients/{patient_id}/documents/{document_id}/file -> original authenticated PDF, inline and optional ?download=true. Only PDFs cited by a current model-flagged recommendation for the assigned patient can be accessed, including after a routine or dismissed decision. Preserve existing PDF response headers.

## Frontend

Role selector on signup, stored-role routing on login/session restore. Patient retains existing tabs and workflows; Profile includes a care-team doctor selector and saved-state/error feedback. Dashboard shows assignment guidance and clinician decisions. Doctor gets a dedicated review inbox with pending/reviewed views or filters, patient identity, original model evidence/rationale/criteria, linked original PDFs, decision selector and required comment. Inside Why, show existing guideline citation/formula first, relevant verbatim report excerpts next, and collapse detailed criteria/additional evidence. Use smaller supporting-document labels and source links. Use the established cream/lilac visual language, keyboard-friendly forms, busy/error/retry states, mobile layout and clear logout. Poll or refresh while visible so newly submitted reviews/requests are reflected without signing out; preserve unsaved forms during refresh. Handle session changes and stale requests without leaking prior account data.

## Validation

Use temporary accounts/stores only. Backend focused cases cover migration, stored roles, assignment isolation, CSRF, routine/dismissed feedback, invalidation and stale submissions. Frontend focused cases cover doctor signup/routing, queue actions and patient feedback. Root performs one actual patient-to-doctor-to-patient browser flow. Avoid full-suite reruns; do not call Qovery.
