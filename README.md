<div align="center">

# Mo · preventive care evidence workspace

**Doctineers hackathon prototype** · PDF extraction · source-linked review · FastAPI and SQLite

</div>

> **Problem.** When findings are scattered across reports, it takes time to trace a flag back to the right document and page before reviewing it.
>
> **Answer.** Mo turns uploaded PDF reports into a sourced timeline and patient dashboard. The prototype applies two rule sets, for bone-health/DXA and liver-fibrosis/FIB-4, and routes critical flags to a review inbox with identity-redacted evidence.

<div align="center">

[See the evidence](#what-the-demo-verifies) · [Run locally](#run-locally) · [Review workflow](#review-workflow) · [Integration and deployment](#integration-and-deployment)

</div>

## From a report to a review

```mermaid
flowchart LR
    UP["Patient uploads PDF"] --> EX["Extract text, tables and source quotes"]
    EX --> WS["Account dashboard and original PDFs"]
    EX --> RU["DXA and FIB-4 rules"]
    RU -->|Sourced results or missing information| WS
    RU -->|Critical flag| IR["Shared review inbox"]
    EX -->|Supported evidence PDF| RD["Identity-redacted copy"]
    RD --> IR
    IR -->|Decision or follow-up request| WS
    WS -->|Reply or share a library PDF| IR
    classDef patient fill:#e7f2ff,stroke:#3273ba,color:#173759
    classDef evidence fill:#e2f6ef,stroke:#28846a,color:#114d3d
    classDef review fill:#fff1d8,stroke:#b06a1f,color:#664114
    class UP,WS patient
    class EX,RU,RD evidence
    class IR review
```

FastAPI serves the browser workspace and session-based account API. SQLite and the PDF store sit under one persistent data directory. Each new patient account starts with an empty library. Uploads run local extraction from the PDF bytes, and source links preserve the document, page, quote and relevant dates. [Application](app/main.py) · [Patient workspace contract](docs/patient-workspace-contract.md) · [Extraction contract](docs/extraction-contract.md)

## What the demo verifies

| Checked artifact | What it shows |
| --- | --- |
| [Extraction checks](docs/extraction-validation.md) | The committed corpus contains **20 synthetic French PDFs**, all with selectable text. Validation records **432 lines**, **8 tables** and **45 structured observations**, with matching source quotes and unchanged original file hashes. |
| [Patient journey test](tests/test_patient_journey.py) | Three synthetic reports produce a single dashboard item with all three originals linked. The test verifies page and quote presence, original PDF integrity, and account isolation. |
| [Review and follow-up tests](tests/test_review_followups.py) | The synthetic review flow exercises anonymized evidence bundles, doctor-owned follow-ups and original-file preservation. |

These checks cover the supplied documents and test fixtures. Clinical accuracy, OCR, broader guideline coverage and professional identity verification remain outside the prototype's demonstrated scope. Scanned pages are flagged for follow-up. The [synthetic demo guide](demo/README.md) includes the PDFs, saved JSON/text extractions and a [teammate handoff archive](demo/teammate-handoff.zip).

## Run locally

Use Python 3.12. From the repository root, run the following in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:APP_ENV='development'
$env:DATA_DIR='./data'
.\.venv\Scripts\python.exe scripts/run_local.py
```

Open [the local workspace](http://127.0.0.1:8000), create a patient account and upload one or more files from [the synthetic demo corpus](demo/pdfs). Use **Documents** to see extraction status and PDFs, **Profile** to edit demographics or accept sourced suggestions, and **Dashboard** to follow evidence and review status. The account flow works without model credentials. [Browser guide](docs/ui.md)

To export the synthetic corpus as dated JSON and page text, run the batch parser against a separate local store. Repeated ingestion reuses document IDs for matching PDF bytes.

```powershell
.\.venv\Scripts\python.exe scripts/ingest_documents.py --input demo/pdfs --output output/extraction --data-dir data/demo-ingestion
```

## Review workflow

- **Patient workspace.** Sessions isolate access to originals and account data. Patient API mutations require CSRF protection. Report-derived suggestions retain their provenance and require acceptance when they conflict with saved demographics.
- **Doctor inbox.** Accounts with the demo doctor role can see eligible pending cases. The first doctor to resolve a version keeps that decision and comment in their history. Changes to supporting data can reopen review. Doctor signup is self-selected in this prototype. [Review contract](docs/doctor-review-contract.md)
- **Evidence and replies.** Doctor-facing copies redact recognized identities and retain clinical text and demographics such as age. Unsupported PDFs are withheld from doctor delivery. A doctor who requests more information owns that follow-up and receives the patient's comments or shared library PDFs. Redaction has defined detection limits, so use the synthetic corpus for demos. [Anonymized follow-up contract](docs/anonymized-followup-contract.md)

## Integration and deployment

The [integration contract](docs/integration-contract.md) covers the separate bearer-token worker workspace, local or external extraction submissions, versioned matching results and `/openapi.json`. The [teammate handoff guide](docs/teammate-extraction-handoff.md) describes the saved artifact format.

Optional Claude chat gives single-turn assistance with a selected extraction. The local launcher loads supported variables from the ignored `.env` and honors variables set in the process. The [example configuration](.env.example) shows the gateway settings. Direct Bedrock mode uses the AWS SDK credential chain. PDF extraction, rules and review are server-side workflows separate from chat. Keep credentials on the server. [Provider setup](docs/deployment.md)

The [deployment guide](docs/deployment.md) covers Docker, one process and replica with a persistent `DATA_DIR`, health endpoints, cookies and Qovery on AWS. The [hackathon checklist](docs/hackathon-checklist.md) records the deployment and gateway checks performed during the project. [Hosted demo link from the project notes](https://z85bc093c-z71d7918a-gtw.z3bfa4a28.rustrocks.me)

## Verify

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
node --check web/app.js
```

The standard tests use temporary stores, synthetic PDFs and mocked model-provider requests. The [browser guide](docs/ui.md) covers the optional Playwright desktop and mobile checks. [Worklog](worklog.md)
