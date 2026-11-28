# Synthetic demo and teammate handoff

This directory is intentionally versioned for the team. All 20 supplied PDFs explicitly identify their patient and medical content as fictitious. The saved results are reference artifacts for integration; the application extracts future uploads from their actual bytes and does not load these answers automatically.

## Files

- `pdfs/`: the 20 unchanged synthetic source PDFs, ready for uploading through the app.
- `manifest.json`: supplied expected identity, dates and document membership for tests. It is not an extraction input or an authoritative clinical guideline.
- `handoff/corpus.json`: complete document artifacts and source provenance.
- `handoff/profile.json`: patient identity and chronological report timeline.
- `handoff/documents/`: individual JSON artifacts and readable page text.
- `teammate-handoff.zip`: sources, saved exports and integration documentation in one portable archive.

Start with [the teammate integration guide](../docs/teammate-extraction-handoff.md). Keep document IDs, source pages, quotes and collection/report dates with any matching result. Prose may contain information that is not normalized into the observation list.

## Read saved results

```python
import json
from pathlib import Path

corpus = json.loads(Path("demo/handoff/corpus.json").read_text(encoding="utf-8"))
for document in corpus["documents"]:
    artifact = document["artifact"]
    print(document["id"], len(artifact["pages"]), len(artifact["observations"]))
```

## Test a fresh upload

Start the app following the root README, create an account, then upload files from `demo/pdfs/` in the Documents tab. Accounts begin with an empty document library. Uploads automatically run extraction, and the Dashboard recomputes recommendations across the account's reports. Saved handoff IDs belong to the reference workspace; new uploads receive their own IDs. Use returned IDs when testing live API calls. See the [patient workspace contract](../docs/patient-workspace-contract.md) for session authentication and account API routes.

Run the reproducible parser and upload checks:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_extraction tests.test_upload_pipeline -v
```

Tests prefer these committed fixtures and use temporary stores; they do not import saved handoff answers or alter the active workspace. The app's **Clear extracted data** option removes saved results only after confirmation, keeps uploaded PDFs for another run, and leaves this reference dataset unchanged.
