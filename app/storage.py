import hashlib
import json
import sqlite3
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path


class DocumentMissing(Exception):
    pass


class ExtractionMissing(Exception):
    pass


class ExtractionChanged(Exception):
    pass


class ExtractionReset(Exception):
    pass


class Store:
    def __init__(self, directory: str | Path):
        self.root = Path(directory).resolve()
        self.uploads = self.root / "documents"
        self.database = self.root / "mo.sqlite3"
        self.lock = threading.RLock()

    @contextmanager
    def connection(self):
        connection = sqlite3.connect(self.database, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self.uploads.mkdir(exist_ok=True)
        if self.uploads.resolve().parent != self.root:
            raise RuntimeError("Document storage must remain inside DATA_DIR.")
        if self.database.is_symlink():
            raise RuntimeError("Database storage cannot be a symlink.")
        with self.connection() as connection:
            connection.executescript(
                "CREATE TABLE IF NOT EXISTS documents ("
                "id TEXT PRIMARY KEY, filename TEXT NOT NULL, size_bytes INTEGER NOT NULL, "
                "status TEXT NOT NULL, created_at TEXT NOT NULL, page_count INTEGER, error TEXT);"
                "CREATE TABLE IF NOT EXISTS results ("
                "document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE, "
                "kind TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(document_id, kind));"
                "CREATE TABLE IF NOT EXISTS extraction_state ("
                "id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL);"
                "INSERT OR IGNORE INTO extraction_state VALUES (1, 0);"
                "CREATE TABLE IF NOT EXISTS answers ("
                "patient_key TEXT NOT NULL, question_id TEXT NOT NULL, answer TEXT NOT NULL, "
                "answered_at TEXT NOT NULL, PRIMARY KEY(patient_key, question_id));"
                "CREATE TABLE IF NOT EXISTS pending_pdf_removals (id TEXT PRIMARY KEY);"
            )
            pending = connection.execute("SELECT 1 FROM pending_pdf_removals LIMIT 1").fetchone()
        if pending:
            self._remove_deleted_files()

    def assessment_inputs(self):
        with self.lock, self.connection() as connection:
            rows = connection.execute(
                "SELECT d.id, d.filename, r.kind, r.payload FROM documents d JOIN results r ON r.document_id=d.id "
                "WHERE r.kind IN ('artifact', 'extraction') ORDER BY d.created_at, d.id"
            ).fetchall()
        inputs = {}
        for row in rows:
            if row["kind"] == "artifact" or row["id"] not in inputs:
                inputs[row["id"]] = {"id": row["id"], "filename": row["filename"], "artifact": json.loads(row["payload"])}
        return list(inputs.values())

    def answers(self):
        with self.connection() as connection:
            rows = connection.execute("SELECT * FROM answers").fetchall()
        return {(row["patient_key"], row["question_id"]): {"answer": row["answer"], "answered_at": row["answered_at"]} for row in rows}

    def save_answer(
        self, patient_key: str, question_id: str, answer: str | None, answered_at: str, *, expected_generation: int | None = None,
    ):
        with self.lock, self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if expected_generation is not None and expected_generation != self._extraction_generation(connection):
                raise ExtractionReset("Extraction was cleared before this answer could be saved. Review the dashboard and try again.")
            if answer is None:
                connection.execute("DELETE FROM answers WHERE patient_key=? AND question_id=?", (patient_key, question_id))
            else:
                connection.execute(
                    "INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?)", (patient_key, question_id, answer, answered_at)
                )

    def ready(self):
        with self.connection() as connection:
            connection.execute("SELECT COUNT(*) FROM documents").fetchone()
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("UPDATE documents SET id=id WHERE 0")
        with tempfile.TemporaryFile(dir=self.root) as probe:
            probe.write(b"ready")
            probe.flush()

    def file_path(self, document_id: str):
        path = self.uploads / f"{document_id}.pdf"
        if path.resolve().parent != self.uploads.resolve() or path.is_symlink():
            raise ValueError("Invalid document storage path.")
        return path

    def create(self, document: dict, content: bytes, *, reuse_existing: bool = False):
        with self.lock:
            path = self.file_path(document["id"])
            created = False
            try:
                with self.connection() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if reuse_existing:
                        existing = self._find_duplicate(connection, content)
                        if existing is not None:
                            return existing
                    with path.open("xb") as stream:
                        created = True
                        stream.write(content)
                    connection.execute(
                        "INSERT INTO documents VALUES (:id,:filename,:size_bytes,:status,:created_at,:page_count,:error)",
                        document,
                    )
            except Exception:
                if created:
                    path.unlink(missing_ok=True)
                raise
        return document

    def _find_duplicate(self, connection, content: bytes):
        digest = hashlib.sha256(content).hexdigest()
        candidates = connection.execute(
            "SELECT * FROM documents WHERE size_bytes=? ORDER BY created_at, id", (len(content),)
        )
        for candidate in candidates:
            try:
                with self.file_path(candidate["id"]).open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() == digest:
                        return dict(candidate)
            except FileNotFoundError:
                continue
        return None

    def list(self):
        with self.connection() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM documents ORDER BY created_at DESC, id")]

    def get(self, document_id: str):
        with self.connection() as connection:
            return dict(self._document(connection, document_id))

    @staticmethod
    def _document(connection, document_id: str):
        row = connection.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if row is None:
            raise DocumentMissing()
        return row

    def delete(self, document_id: str):
        with self.lock, self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._document(connection, document_id)
            path = self.file_path(document_id)
            path.unlink(missing_ok=True)
            connection.execute("DELETE FROM documents WHERE id=?", (document_id,))

    def delete_documents(self) -> int:
        with self.lock, self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("INSERT INTO pending_pdf_removals SELECT id FROM documents")
            deleted = connection.execute("DELETE FROM documents").rowcount
            connection.execute("DELETE FROM answers")
            connection.execute("UPDATE extraction_state SET generation=generation+1 WHERE id=1")
        self._remove_deleted_files()
        return deleted

    def _remove_deleted_files(self) -> None:
        with self.lock, self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for row in connection.execute("SELECT id FROM pending_pdf_removals"):
                self.file_path(row["id"]).unlink(missing_ok=True)
            connection.execute("DELETE FROM pending_pdf_removals")

    def result(self, document_id: str, kind: str):
        with self.lock, self.connection() as connection:
            connection.execute("BEGIN")
            self._document(connection, document_id)
            return self._result(connection, document_id, kind)

    @staticmethod
    def _result(connection, document_id: str, kind: str):
        row = connection.execute(
            "SELECT payload FROM results WHERE document_id=? AND kind=?", (document_id, kind)
        ).fetchone()
        return json.loads(row["payload"]) if row else None

    def extraction_generation(self) -> int:
        with self.connection() as connection:
            return self._extraction_generation(connection)

    @staticmethod
    def _extraction_generation(connection) -> int:
        return connection.execute("SELECT generation FROM extraction_state WHERE id=1").fetchone()[0]

    def clear_extractions(self, *, clear_answers: bool = False) -> int:
        with self.lock, self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            affected = connection.execute(
                "UPDATE documents SET status='awaiting_extraction',page_count=NULL,error=NULL "
                "WHERE status<>'awaiting_extraction' OR page_count IS NOT NULL OR error IS NOT NULL "
                "OR id IN (SELECT document_id FROM results WHERE kind IN ('extraction', 'artifact', 'matching'))"
            ).rowcount
            connection.execute("DELETE FROM results WHERE kind IN ('extraction', 'artifact', 'matching')")
            if clear_answers:
                connection.execute("DELETE FROM answers")
            connection.execute("UPDATE extraction_state SET generation=generation+1 WHERE id=1")
        return affected

    def save_extraction(
        self, document_id: str, payload: dict, *, artifact: dict | None = None, expected_generation: int | None = None,
    ):
        with self.lock, self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._document(connection, document_id)
            if expected_generation is not None and expected_generation != self._extraction_generation(connection):
                raise ExtractionReset("Extraction was cleared while this document was processing. Run extraction again.")
            connection.execute(
                "INSERT OR REPLACE INTO results VALUES (?, 'extraction', ?)",
                (document_id, json.dumps(payload)),
            )
            connection.execute(
                "DELETE FROM results WHERE document_id=? AND kind IN ('matching', 'artifact')", (document_id,)
            )
            if artifact is not None:
                connection.execute(
                    "INSERT INTO results VALUES (?, 'artifact', ?)",
                    (document_id, json.dumps(artifact, ensure_ascii=False, allow_nan=False)),
                )
            connection.execute(
                "UPDATE documents SET status='extracted',page_count=?,error=NULL WHERE id=?",
                (len(payload["pages"]), document_id),
            )

    @staticmethod
    def extraction_etag(payload: dict):
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        return '"' + hashlib.sha256(serialized).hexdigest() + '"'

    def save_matching(self, document_id: str, payload: dict, expected_etag: str):
        with self.lock, self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._document(connection, document_id)
            extraction = self._result(connection, document_id, "extraction")
            if extraction is None:
                raise ExtractionMissing()
            if self.extraction_etag(extraction) != expected_etag:
                raise ExtractionChanged()
            connection.execute(
                "INSERT OR REPLACE INTO results VALUES (?, 'matching', ?)",
                (document_id, json.dumps(payload)),
            )
            connection.execute("UPDATE documents SET status='matched' WHERE id=?", (document_id,))
