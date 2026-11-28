# PDF extraction integration contract

This extends the document-intake API without breaking the existing extraction result schema. Runtime uploads remain in ignored data storage. The user explicitly authorized the synthetic reference PDFs and exports under `demo/` for teammate integration. Extraction operates on PDF bytes, never on the supplied manifest or generation script. The supplied manifest may be used only for independent validation.

## Ownership and integration

- Root is assembler and owns this contract, worklog, dependencies and final corpus verification.
- Parser lane owns app/extraction.py and its private helper modules under app/extraction_support/ only.
- Ingestion lane owns app/ingestion.py, scripts/ingest_documents.py, backend wiring in app/main.py and app/storage.py, and tests/test_ingestion.py. It must preserve existing API contracts and coordinate parser interfaces directly.
- Extraction verification lane owns tests/test_extraction.py and docs/extraction-validation.md, plus ignored output/extraction-validation artifacts. It does not alter the engine or frontend.
- Existing UI lanes retain web/index.html, web/styles.css, web/app.js, docs/ui.md and tests/test_ui.py. Extraction lanes may not edit these files. Root handles any UI integration after those lanes finish.

## Parser interface

`extract_pdf(path: Path) -> dict` returns a JSON-serializable rich artifact. `to_api_extraction(artifact: dict) -> dict` projects that artifact into the existing schema_version 1.0 extraction shape accepted by app.schemas.Extraction. `ExtractionError(Exception)` carries a sanitized, actionable failure. No network calls, guideline decisions or generated clinical recommendations.

The rich artifact contains:

- `schema_version`: `1.0`.
- `source`: original filename, SHA-256, total page count and PDF metadata, with non-JSON values normalized.
- `pages`: one item for every original page, with positive page number, complete canonical text, layout text, dimensions, structured lines/blocks with bounding boxes when available, detected tables with cells and bounding boxes, and image metadata. Preserve every readable page and never silently truncate.
- `patient`: evidence-linked identity fields when present, preserving raw text and source page/quote. Unknown fields stay absent; no guessing.
- `document`: extracted date/title/provider/category hints with provenance where possible. Dates must distinguish report, collection and historical event dates.
- `sections`: heading, complete text and page reference for all identified narrative sections, including history, treatments and conclusions. Do not discard routine material or label any report as irrelevant.
- `observations`: actual table measurements and other reliably parsed fields, with name, original value text, unit, reference range/flags when available and source_page/source_quote. Any numeric normalization is additional to the original text, not a replacement.
- `quality`: coverage counts, explicit warning list and pages requiring OCR/review. Never claim complete extraction for unreadable/raster-only pages. No invented confidence percentages.

The API projection uses only `{schema_version, pages: [{page,text}], observations: [{name,value,unit,source_page,source_quote}], warnings}`. Every projected quote must occur in its source page after whitespace normalization. Richer table/section/identity fields remain available in the full artifact export.

## Ingestion behavior

- Authenticated `POST /api/v1/documents/{id}/extract` explicitly extracts the saved original PDF, validates the projection, persists both the projection and full artifact, and invalidates any prior guideline matching through the existing store behavior.
- Authenticated `GET /api/v1/documents/{id}/artifact` returns the complete rich JSON artifact, or 404 if not extracted.
- The upload API retains intake-only semantics for external workers. When the local parser capability is available, the workspace automatically follows a successful upload with the extraction endpoint and reports both stages separately. Extraction uses the actual saved PDF bytes, with no model call, sample-manifest lookup or precomputed-output dependency. Explicit Extract/Re-extract remains available for retry and existing documents.
- A failed extraction retains the uploaded original and exposes an actionable retry path. OCR/review warnings must remain visible rather than labeling an unreadable page as complete. Cancelling a batch skips pending files while the active upload/extraction finishes.
- The CLI recursively discovers PDFs under an explicit input directory, safely creates registered copies with generated document IDs, runs extraction and writes per-document JSON/text plus a corpus index/profile under an explicit ignored output directory. It reports per-file successes and failures without leaking page text in terminal logs.
- Re-running the CLI must not duplicate documents already ingested with identical source bytes. Original files and accompanying manifest/generator remain untouched.
- The corpus export preserves each report's date and provenance; it must not collapse contradictory or historical values into a falsely current result. It should be consumable by the guideline team without scraping the UI.
- There is one process/replica and SQLite storage; no new cloud services or clinical rules are introduced.

## Acceptance

Account for all 20 supplied pages and compare extraction coverage with an independent text engine and rendered representative pages. Verify exact values, signs, units, dates, negations and attribution in tables and narratives against the PDFs. Specifically check that the separate liver-enzyme and platelet reports retain separate source dates and that no guideline eligibility or FIB-4 decision is inferred by this component.

The manifest is a validation aid, not an authoritative clinical guideline. A complete source-text archive is required even if a fact is not recognized by the structured parser. State that limit explicitly in the coverage report.
