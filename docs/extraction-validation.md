# PDF extraction validation

The supplied corpus contains 20 synthetic French reports from 2019 through 2026. Every original SHA-256 digest matched before and after extraction. All 20 pages had selectable text. Their canonical text preserved all 23,551 non-whitespace characters, and each of the 432 lines matched the independently reconstructed reading order after whitespace normalization.

| Coverage | Verified result |
| --- | --- |
| Text and geometry | 20 pages, 432 lines and 4,261 positioned words. The layout text and word sequence reproduce the canonical text after whitespace normalization. |
| Narrative and tables | 60 sections, 8 tables and 45 table observations. Every row matched its printed name, original value, unit, flag and reference cell, including empty units. |
| Attribution | Every report's patient identity, birth date, age at the time and report date matched the supplied manifest. All six laboratory reports preserved their collection dates. Every structured field, section, date mention and observation carried a quote found on its attributed page. |
| Extraction warnings | Zero for the 20 supplied pages. The generated mixed-document fixture flagged its blank and image-only pages for OCR and review, while preserving the readable page. |

## Checks across reports

| Report | Evidence preserved |
| --- | --- |
| 07, 09 | The low-energy fall and distal radius fracture remain in the emergency narrative. The later eye report explicitly describes HbA1c 6.7% as a previously reported value. |
| 10, 13 | The discharge text preserves oral prednisone 20 mg each morning for one month, then 15 mg for one month and 10 mg for two months. The history attributes diabetes to the patient and the hip fracture at age 72 to her mother. Report 13 records steroid cessation in May 2025. |
| 15 | All five DXA rows retained their flags and reference text. The lumbar T-score is −2.7 DS and the lumbar Z-score is −2.4 DS. The source conclusion remains available as narrative. |
| 18 | The 2 July 2026 specimen contains ASAT 44 U/L, ALAT 36 U/L and HbA1c 6.8%. Its eight rows contain no platelet measurement. |
| 19 | The 21 July 2026 specimen contains platelets 195 G/L with a printed reference interval of 150–400 G/L. Its eight rows contain no ASAT or ALAT measurement. |
| 20 | The September report prints a prior July referral FIB-4 of 1.69, a measured liver stiffness of 4.8 kPa and a conclusion ruling out significant or advanced fibrosis. The score appears once as a source-quoted table observation in report 20. |

Numerical summaries above use English decimal notation. The artifact retains the printed French decimal commas, signs, reference comparisons and markers.

## Verification method

Run from the repository root using a Python environment with `requirements.txt` installed.

```sh
python -m unittest discover -s tests -p test_extraction.py -v
```

All eight tests passed with the supplied corpus present. Four tests exercise generated PDFs, including a two-page report with conflicting dates, a signed and flagged table value, readable text mixed with blank and image-only pages, password protection and malformed input. Four regression tests use the locally supplied PDFs. They skip when that directory is absent.

The corpus tests use pypdf to read the original PDF text operators independently of the pdfplumber line and table parser. They reconstruct lines from the original text positions and table cells from the printed column headings. They also compare the saved raw text directly with pypdf's reading and verify the API projection against the application schema. The manifest supplies expected document membership, identity and dates only. PDFium renders of reports 10, 15, 18, 19 and 20 were also checked visually for narrative attribution, dates, table columns, reference values and conclusions.

## Use by the matching team

Two additional runtime-upload tests in `tests/test_upload_pipeline.py` start with empty temporary stores. All 20 supplied PDFs are uploaded under random filenames, with no pre-existing artifacts, and extracted through the authenticated API. They verify source bytes, text, source cells, ETags and 45 observations across 20 independently registered documents. A generated PDF with a new random marker and measurement also returns its uploaded values. These tests leave the current workspace and teammate exports unchanged.

Consume the rich artifact for section narratives, printed observation flags and reference intervals, geometry, identity and date roles. The compact API projection provides page text, observation values and quotes. Medication schedules, family history, negations and earlier results can occur in prose, so a missing observation does not establish clinical absence. Keep the document identifier, page and quote when combining records across time. The extraction records the FIB-4 printed in report 20 and performs no score calculation or clinical eligibility assessment.

The results measure text preservation on these 20 selectable-text pages. Whitespace and reading order can differ from PDF content-stream order. The raw text, layout text and original PDF allow inspection. Arbitrary forms, complex multi-column layouts, handwriting and images need separate validation. This extractor flags pages needing OCR or review and performs no OCR.
