import json
import re
import sqlite3
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from app.schemas import Extraction
from app.storage import DocumentMissing, ExtractionReset, Store

try:
    from app import extraction
except ModuleNotFoundError as error:
    if error.name not in {"pdfplumber", "pypdf"}:
        raise
    extraction = None


class IngestionError(Exception):
    pass


class ParserUnavailable(IngestionError):
    pass


def parser_available() -> bool:
    return extraction is not None


def new_document(filename: str, size_bytes: int) -> dict:
    return {
        "id": str(uuid4()),
        "filename": filename,
        "size_bytes": size_bytes,
        "status": "awaiting_extraction",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "page_count": None,
        "error": None,
    }


def extract_document(store: Store, document_id: str) -> tuple[dict, dict]:
    generation = store.extraction_generation()
    document = store.get(document_id)
    if extraction is None:
        raise ParserUnavailable("PDF extraction is unavailable. Install the PDF parser dependencies.")
    try:
        path = store.file_path(document_id)
    except ValueError:
        raise OSError("The original document storage path is unavailable.") from None
    if not path.is_file():
        raise FileNotFoundError(path)
    try:
        artifact = extraction.extract_pdf(path)
        artifact["source"]["filename"] = document["filename"]
        payload = Extraction.model_validate(extraction.to_api_extraction(artifact)).model_dump(mode="json")
    except extraction.ExtractionError as error:
        raise IngestionError(str(error)) from None
    except ValidationError:
        raise IngestionError("The extraction did not meet the API schema and evidence requirements.") from None
    try:
        store.save_extraction(document_id, payload, artifact=artifact, expected_generation=generation)
    except (TypeError, ValueError):
        raise IngestionError("The full extraction could not be represented as JSON.") from None
    return payload, artifact


def _extract_input(store: Store, path: Path) -> tuple[str, dict]:
    content = path.read_bytes()
    if not re.match(rb"%PDF-\d\.\d", content[:8]):
        raise IngestionError("The file does not have a valid PDF signature.")
    document = store.create(new_document(path.name, len(content)), content, reuse_existing=True)
    document_id = document["id"]
    artifact = store.result(document_id, "artifact")
    if artifact is None:
        _, artifact = extract_document(store, document_id)
    return document_id, artifact


def _write(path: Path, text: str) -> None:
    stream = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(text)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _write_json(path: Path, value: dict) -> None:
    _write(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def _chronology(document: dict) -> tuple[str | None, str | None]:
    for kind in ("report_date", "collection_date", "exam_date", "discharge_date", "admission_date"):
        date = document.get(kind, {}).get("iso_date")
        if date:
            return date, kind
    return None, None


def _timeline_entry(record: dict) -> dict:
    artifact = record["artifact"]
    date, date_kind = _chronology(artifact["document"])
    return {
        "document_id": record["id"],
        "input_paths": record["input_paths"],
        "artifact_path": record["artifact_path"],
        "text_path": record["text_path"],
        "date": date,
        "date_kind": date_kind,
        "source": artifact["source"],
        "patient": artifact["patient"],
        "document": artifact["document"],
        "date_mentions": artifact.get("date_mentions", []),
        "pages": [{"page": page["page"], "text": page["text"]} for page in artifact["pages"]],
        "observations": artifact["observations"],
        "sections": artifact["sections"],
        "quality": artifact["quality"],
    }


def _profile(documents: list[dict]) -> dict:
    candidates = {}
    unassigned = []
    for record in documents:
        entry = _timeline_entry(record)
        patient = entry["patient"]
        name = patient.get("name", {}).get("value")
        birth_date = patient.get("date_of_birth", {}).get("iso_date")
        missing = [field for field, value in (("name", name), ("date_of_birth", birth_date)) if not value]
        if missing:
            unassigned.append({"missing_identity_fields": missing, "document": entry})
            continue
        normalized_name = " ".join(unicodedata.normalize("NFKC", name).casefold().split())
        ins = "".join(patient.get("ins", {}).get("value", "").split())
        candidates.setdefault((normalized_name, birth_date), []).append((entry, name, ins))

    patients = []
    for (_, birth_date), entries in candidates.items():
        identifiers = {ins for _, _, ins in entries if ins}
        conflicting = len(identifiers) > 1
        shared_identifier = next(iter(identifiers), "") if not conflicting else ""
        groups = {}
        for entry, name, ins in entries:
            if conflicting and not ins:
                unassigned.append({"missing_identity_fields": ["ins"], "document": entry})
                continue
            identifier = ins if conflicting else shared_identifier
            if identifier not in groups:
                identity = {"name": name, "date_of_birth": birth_date}
                if identifier:
                    identity["ins"] = identifier
                groups[identifier] = {"identity": identity, "timeline": []}
            groups[identifier]["timeline"].append(entry)
        patients.extend(groups.values())
    return {"schema_version": "1.0", "patients": patients, "unassigned_documents": unassigned}


def _export_document(output: Path, document_id: str, artifact: dict) -> dict:
    artifact_path = Path("documents") / f"{document_id}.json"
    text_path = artifact_path.with_suffix(".txt")
    _write_json(output / artifact_path, artifact)
    text = "\n\n".join(f"[Page {page['page']}]\n{page['text']}" for page in artifact["pages"])
    _write(output / text_path, text + "\n")
    return {
        "id": document_id,
        "artifact_path": artifact_path.as_posix(),
        "text_path": text_path.as_posix(),
        "artifact": artifact,
        "input_paths": [],
    }


def ingest_directory(input_dir: Path, output_dir: Path, data_dir: Path) -> dict:
    if not parser_available():
        raise ParserUnavailable("PDF extraction is unavailable. Install the PDF parser dependencies.")
    input_dir = input_dir.resolve()
    output_dir = output_dir.resolve()
    store = Store(data_dir)
    if not input_dir.is_dir():
        raise IngestionError("The input directory does not exist.")
    destinations = (output_dir, (output_dir / "documents").resolve(), store.root, store.uploads.resolve())
    if any(path.is_relative_to(input_dir) for path in destinations):
        raise IngestionError("Choose export and storage locations outside the input directory.")
    paths = sorted(path for path in input_dir.rglob("*") if path.suffix.lower() == ".pdf" and path.is_file())
    if not paths:
        raise IngestionError("The input directory contains no PDFs.")

    store.initialize()
    (output_dir / "documents").mkdir(parents=True, exist_ok=True)
    records = {}
    files = []
    for path in paths:
        report = {"input_path": path.relative_to(input_dir).as_posix()}
        try:
            if not path.resolve().is_relative_to(input_dir):
                raise IngestionError("The linked PDF is outside the input directory.")
            document_id, artifact = _extract_input(store, path)
            if document_id not in records:
                records[document_id] = _export_document(output_dir, document_id, artifact)
            records[document_id]["input_paths"].append(report["input_path"])
            report.update(status="extracted", document_id=document_id, quality=artifact["quality"])
        except (IngestionError, ExtractionReset) as error:
            report.update(status="failed", error=str(error))
        except (OSError, sqlite3.Error, DocumentMissing):
            report.update(status="failed", error="The PDF or its extraction could not be read or stored.")
        files.append(report)

    def chronological_key(record):
        date, _ = _chronology(record["artifact"]["document"])
        return date is None, date or "", record["input_paths"][0]

    documents = sorted(records.values(), key=chronological_key)
    corpus = {"schema_version": "1.0", "documents": documents, "files": files}
    _write_json(output_dir / "corpus.json", corpus)
    _write_json(output_dir / "profile.json", _profile(documents))
    return corpus
