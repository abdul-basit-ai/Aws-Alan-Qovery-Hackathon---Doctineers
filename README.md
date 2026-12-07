<h1 align="center">Mo · Preventive care evidence workspace</h1>

<p align="center"><strong>MOmentum</strong> · Matching you with the exam you should have<br>Doctineers prototype for the Alan × Qovery × AWS AI Health Hack</p>

<p align="center">
  <a href="Dockerfile"><img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-257DE0?style=flat"></a>
  <a href="requirements.txt"><img alt="FastAPI 0.116.1" src="https://img.shields.io/badge/FastAPI-0.116.1-008672?style=flat"></a>
  <a href="app/prevention.py"><img alt="Implemented rule sets 2" src="https://img.shields.io/badge/Rule_sets-2-7661C8?style=flat"></a>
  <a href="docs/extraction-validation.md"><img alt="Synthetic PDFs 20" src="https://img.shields.io/badge/Synthetic_PDFs-20-B44C18?style=flat"></a>
</p>

<p align="center"><a href="#how-mo-works">How Mo works</a> · <a href="#evidence-from-the-demo">Demo evidence</a> · <a href="#run-locally">Run locally</a> · <a href="https://docs.google.com/presentation/d/1YZrQOdjrFcUnIdX2FkhfN-MkwjQegWue/edit?rtpof=true">Hackathon slides</a></p>

## Prevention that starts with your existing records

**The problem.** You may already qualify for a recommended preventive examination without knowing it. The clues can be scattered across reports you have already uploaded—your age, medical history, past results, or treatment. When those records are never matched to French prevention recommendations, an opportunity for earlier assessment can be missed, including examinations covered by Assurance Maladie when the eligibility and prescription criteria are met. [French screening and coverage information](https://www.service-public.gouv.fr/particuliers/vosdroits/F218)

**Our solution.** **MOmentum brings a preventive-care agent into Mo.** Its goal is to match your existing medical documents with French prevention guidance and reimbursement criteria, identify tests you may be eligible for, and explain the evidence behind each suggestion. It connects the information already in your record, asks for missing details, and brings the suggested examination and supporting documents to a doctor for review. [Matching workflow](app/prevention.py) · [Assurance Maladie examination criteria](https://www.ameli.fr/assure/sante/assurance-maladie/prevention-depistages/osteodensitometrie)

<p align="center"><img src="docs/figures/momentum-prevention-loop.png" width="960" alt="Slide 4 from the MOmentum presentation showing the loop from patient records and prevention guidance through PDF extraction, decision support, Mo explanations, and doctor review."></p>

*Figure 1. The prevention loop from slide 4 of the supplied hackathon presentation. It illustrates the broader product vision, connecting existing records and guidelines to a suggested examination and medical review.* [MOmentum presentation, slide 4](https://docs.google.com/presentation/d/1YZrQOdjrFcUnIdX2FkhfN-MkwjQegWue/edit?rtpof=true)

The current prototype implements two pathways for bone-density testing (DXA) and liver-fibrosis risk assessment (FIB-4). It preserves the original PDF, page, and supporting quote for each extracted finding. A missing piece of history can trigger a patient question, and a flagged case can reach the doctor's inbox with its evidence attached. [Patient workspace](docs/patient-workspace-contract.md) · [Implemented rules](app/prevention.py)

<p align="center"><img src="docs/figures/momentum-criterion-example.png" width="960" alt="Hackathon slide showing a family-history question that supplies a missing bone-health criterion."></p>

*Figure 2. In this illustrative hackathon scenario, the record already establishes menopause. Asking whether the patient’s mother fractured a hip supplies the missing family-history detail. The prototype keeps patient answers distinguishable from facts quoted from reports.* [MOmentum presentation, slide 5](https://docs.google.com/presentation/d/1YZrQOdjrFcUnIdX2FkhfN-MkwjQegWue/edit?rtpof=true) · [Question and rule definitions](app/prevention.py)

## How Mo works

<p align="center"><img src="docs/figures/mo-review-flow.svg" width="960" alt="A patient uploads a PDF, local extraction preserves page evidence, and two rule sets evaluate the case. A flagged case reaches a doctor who can decide or request more information."></p>

*Figure 3. A flag sends the supporting material into the shared inbox. The reviewing doctor can record a decision or ask the patient for a comment or another report.* [Extraction](app/extraction.py) · [Matching](app/prevention.py) · [Review and follow-up contract](docs/anonymized-followup-contract.md)

- **Patient workspace.** Each new account starts with an empty library. Uploads run local PDF extraction. The dashboard links findings to source pages, shows missing information and updates as more reports or patient answers arrive. [Browser guide](docs/ui.md)
- **Doctor review.** Doctor accounts share the pending inbox. The first doctor to resolve a version records a decision and comment visible to the patient. A doctor who requests more information receives the reply and any library PDF the patient shares. Doctor roles are self-selected for the hackathon. [Review contract](docs/doctor-review-contract.md) · [Follow-up contract](docs/anonymized-followup-contract.md)
- **Evidence access.** Patients retain their originals. The doctor receives copies with recognized identity fields redacted. Unsupported files are withheld. When a rule depends entirely on patient answers, the interface labels documents from the same assessment as case context. [PDF redaction and access rules](docs/anonymized-followup-contract.md)

The presentation also illustrates how reassessment could work after new lab results. Its example follows a FIB-4 score from 0.9 to 1.1 to 1.45. Those values belong to the concept illustration. The committed demo below uses a different, documented sequence. [View the original slide at full size](docs/figures/momentum-followup-example.png) · [MOmentum presentation, slide 6](https://docs.google.com/presentation/d/1YZrQOdjrFcUnIdX2FkhfN-MkwjQegWue/edit?rtpof=true)

## Evidence from the demo

<p align="center"><img src="docs/figures/mo-evidence-trace.svg" width="960" alt="Synthetic reports 18, 19 and 20 supply July liver enzymes, a separate July platelet count, and a September elastography report quoting the July referral score."></p>

*Figure 4. Report 20 quotes the July referral score and records a September measurement. Keeping those dates distinct lets the reader identify the new result. The patient-journey test checks that the liver assessment links all three originals with source pages and quotes.* [Report 18 text](demo/handoff/documents/6285b3ca-eaf8-4b97-a76b-a8d38756f161.txt) · [Report 19 text](demo/handoff/documents/b11b5a7d-a724-4686-84ed-12606356ebb0.txt) · [Report 20 text](demo/handoff/documents/fcdb289c-7ca1-4452-af75-d0dad1e2b57c.txt) · [Patient-journey test](tests/test_patient_journey.py)

| What the team checked | Recorded result |
| --- | --- |
| Corpus and originals | 20 synthetic French PDFs from 2019–2026, each with one selectable-text page. All original SHA-256 digests matched before and after extraction. |
| Reading order and tables | 432 lines matched independently reconstructed reading order after whitespace normalization. Eight tables yielded 45 observations checked against their printed cells. |
| Attribution | Every structured field, section, date mention and observation carried a quote found on its attributed page. All six laboratory reports retained their collection dates. |

The validation measures extraction fidelity on the supplied documents. The parser flags pages that need OCR. Clinical accuracy and patient outcomes remain unmeasured. [Extraction validation and methods](docs/extraction-validation.md) · [Saved ingestion report](demo/handoff/ingestion-verification.json)

## Run locally

From the repository root, use Python 3.12 and PowerShell. The patient upload and review workflow runs with local storage and requires no model credentials.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:APP_ENV='development'
$env:DATA_DIR='./data'
.\.venv\Scripts\python.exe scripts/run_local.py
```

1. Open the [local workspace](http://127.0.0.1:8000) and create a patient account for the fictional **Claire MERCIER**. To match the journey fixture, save a profile with date of birth **1981-03-14**, age **45** and sex **female**. [Journey fixture](tests/test_patient_journey.py)
2. In **Documents**, upload files beginning with **18** and **19** from the synthetic corpus. Open the FIB-4 item in **Dashboard** and follow a citation to its page. [Demo PDFs](demo/pdfs)
3. Add file **20**, return to the dashboard and inspect the September follow-up alongside the July sources. The journey test checks the three-document evidence set and the integrity of each downloadable original. [Expected evidence](tests/test_patient_journey.py)

To reproduce the extraction checks in another PowerShell window and export the corpus to a separate store, run the following from the same repository root.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_extraction.py -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_patient_journey.py -v
.\.venv\Scripts\python.exe scripts/ingest_documents.py --input demo/pdfs --output output/extraction --data-dir data/demo-ingestion
```

The export contains per-document artifacts and page text. The repository also includes the saved output and a portable archive for inspecting the data without starting the application. [Synthetic demo guide](demo/README.md) · [Teammate handoff archive](demo/teammate-handoff.zip) · [Extraction format](docs/teammate-extraction-handoff.md)

## Integration and deployment

FastAPI serves the browser and the account API. Workers use a separate bearer-token API for extraction submissions and versioned matching results. Optional Claude chat uses the configured gateway or Amazon Bedrock. The document pipeline and deterministic rules run locally. [Integration contract](docs/integration-contract.md) · [Example settings](.env.example)

The Docker and Qovery configuration uses one process, one replica and persistent storage for SQLite and PDFs under `DATA_DIR`. The project notes record the original hosted demo and deployment checks. [Deployment guide](docs/deployment.md) · [Hackathon checklist](docs/hackathon-checklist.md) · [Hosted demo recorded by the team](https://z85bc093c-z71d7918a-gtw.z3bfa4a28.rustrocks.me)

For the complete standard test suite, run `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`. The repository also provides optional browser tests and a JavaScript syntax check (`node --check web/app.js`). [Browser checks](docs/ui.md) · [Project worklog](worklog.md)
