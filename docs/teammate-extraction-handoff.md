# Extraction data for guideline integration

The 20 synthetic demo documents and their extracted results are available in the repository under `demo/`. The existing local workspace remains available too. Use the saved artifacts to build matching while the same parser handles future uploaded PDFs at runtime.

## Offline handoff

Clone main and open `demo/handoff/`. The original local copy remains in ignored `output/extraction/`. Both provide:

| File | Intended use |
| --- | --- |
| `corpus.json` | Complete `documents` array. Each entry has its document `id`, input paths and full `artifact`. |
| `profile.json` | Patients grouped by evidenced identity, with a dated `timeline` of reports. Unassigned records are explicit. |
| `documents/{id}.json` | Individual full artifact: original-file hash, identity, dates, text/layout, tables, observations, sections and quality notes. |
| `documents/{id}.txt` | Readable page text for inspection. |

Use `artifact.observations` for recognized table measurements and `artifact.sections` plus `artifact.pages` for narrative material. A medication, family history item, negation or historical result may exist only in prose. A missing structured measurement does not establish that the source lacks the fact.

Each observation includes the printed value, unit when present, reference information when present, source page and exact source quote. Keep the parent document ID with those fields. Report dates and specimen collection dates are separate. Preserve history instead of collapsing reports into a single current value. Check `quality.warnings`, `pages_requiring_review` and `pages_requiring_ocr` before consuming results.

The committed archive `demo/teammate-handoff.zip` packages the synthetic PDFs, manifest, saved exports, contracts and validation report. It excludes credentials and the live database. The JSON contains source medical text from the explicitly synthetic demo corpus. The same archive is available locally as `output/teammate-extraction-handoff.zip`. Source PDFs are also directly available under `demo/pdfs/` for upload tests.

## Live API integration

1. Upload with `POST /api/v1/documents`, then run `POST /api/v1/documents/{id}/extract`. The UI performs both stages automatically when extraction is available.
2. Read the complete artifact from `GET /api/v1/documents/{id}/artifact`.
3. Read `GET /api/v1/documents/{id}/extraction` and retain its `ETag`. This compact projection carries pages, observations and warnings; richer fields remain in the artifact.
4. Submit matching results to `PUT /api/v1/documents/{id}/matching` with `If-Match` set to that extraction ETag. If extraction changed, the API returns 412 and matching must be recomputed.

Use the configured workspace bearer token for all API calls. Critical recommendations remain pending clinical review. Replacing extraction invalidates earlier matches. A new upload receives a new document ID; use IDs returned by that workspace rather than assuming IDs from an offline export already exist in another deployment.

The authenticated `DELETE /api/v1/extractions` endpoint clears saved extraction/artifact/matching results and resets documents to awaiting extraction. It keeps uploaded PDFs and document IDs, and leaves offline exports untouched. The app exposes this through **Clear extracted data** with confirmation. An extraction started before a reset cannot restore its old results; it returns 409 and must be started again.

See [integration contract](integration-contract.md), [artifact contract](extraction-contract.md) and [validation report](extraction-validation.md). Local extraction performs no clinical calculations or guideline decisions. These results validate the supplied selectable-text documents; OCR is not implemented.

## Patient account interface

The prevention-rules branch is integrated. The new UI uses account-isolated routes described in the [patient workspace contract](patient-workspace-contract.md). Sign up or log in through `/api/v1/auth`, retain the session cookie and send the returned CSRF token on mutations. Upload to `/api/v1/patient/documents`, extract there, and read `/api/v1/patient/dashboard` for recommendations spanning all account documents. The response includes source PDF IDs/pages/quotes, criteria, guideline citations and patient questions. `/api/v1/patient/profile` handles manual demographics and sourced suggestions.

The existing bearer-token worker API and reference exports remain available. Reference document IDs are not account document IDs; use IDs returned by new account uploads. An account cannot read another account's original PDF or inherit the legacy workspace automatically. Do not copy secrets or runtime user data into this public handoff.

Doctor review integration is documented in [doctor-review-contract.md](doctor-review-contract.md). Pending reviews go automatically to all platform doctors. The first doctor to resolve a version posts a critical/routine/dismissed decision and patient-visible comment; only that doctor retains it in their read-only history. The account dashboard overlays valid clinician decisions and preserves the underlying rule evidence. Existing saved extraction fixtures are unchanged.

[Anonymized follow-up contract](anonymized-followup-contract.md) defines doctor-redacted PDF/bundle delivery and patient replies using existing library IDs. Raw patient extraction and original PDF APIs remain available only to that patient; doctor-facing projections omit identity fields.
