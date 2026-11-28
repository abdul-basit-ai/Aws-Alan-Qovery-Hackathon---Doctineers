# Extraction data for guideline integration

The existing 20 synthetic demo documents and their extracted results remain in the local workspace. They are available for building the matching component while the same parser handles future uploaded PDFs at runtime.

## Offline handoff

The ignored `output/extraction/` directory contains:

| File | Intended use |
| --- | --- |
| `corpus.json` | Complete `documents` array. Each entry has its document `id`, input paths and full `artifact`. |
| `profile.json` | Patients grouped by evidenced identity, with a dated `timeline` of reports. Unassigned records are explicit. |
| `documents/{id}.json` | Individual full artifact: original-file hash, identity, dates, text/layout, tables, observations, sections and quality notes. |
| `documents/{id}.txt` | Readable page text for inspection. |

Use `artifact.observations` for recognized table measurements and `artifact.sections` plus `artifact.pages` for narrative material. A medication, family history item, negation or historical result may exist only in prose. A missing structured measurement does not establish that the source lacks the fact.

Each observation includes the printed value, unit when present, reference information when present, source page and exact source quote. Keep the parent document ID with those fields. Report dates and specimen collection dates are separate. Preserve history instead of collapsing reports into a single current value. Check `quality.warnings`, `pages_requiring_review` and `pages_requiring_ocr` before consuming results.

The archive `output/teammate-extraction-handoff.zip` packages these saved exports with the contracts and validation report for manual sharing. It excludes credentials, the database and original PDFs. The JSON contains source medical text from the explicitly synthetic demo corpus. The archive and exports are local artifacts and are not in GitHub.

## Live API integration

1. Upload with `POST /api/v1/documents`, then run `POST /api/v1/documents/{id}/extract`. The UI performs both stages automatically when extraction is available.
2. Read the complete artifact from `GET /api/v1/documents/{id}/artifact`.
3. Read `GET /api/v1/documents/{id}/extraction` and retain its `ETag`. This compact projection carries pages, observations and warnings; richer fields remain in the artifact.
4. Submit matching results to `PUT /api/v1/documents/{id}/matching` with `If-Match` set to that extraction ETag. If extraction changed, the API returns 412 and matching must be recomputed.

Use the configured workspace bearer token for all API calls. Critical recommendations remain pending clinical review. Replacing extraction invalidates earlier matches. A new upload receives a new document ID; use IDs returned by that workspace rather than assuming IDs from an offline export already exist in another deployment.

See [integration contract](integration-contract.md), [artifact contract](extraction-contract.md) and [validation report](extraction-validation.md). Local extraction performs no clinical calculations or guideline decisions. These results validate the supplied selectable-text documents; OCR is not implemented.
