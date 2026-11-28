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


class Store:
    def __init__(self, directory: str):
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

    def create(self, document: dict, content: bytes):
        with self.lock:
            path = self.file_path(document["id"])
            created = False
            try:
                with path.open("xb") as stream:
                    created = True
                    stream.write(content)
                with self.connection() as connection:
                    connection.execute(
                        "INSERT INTO documents VALUES (:id,:filename,:size_bytes,:status,:created_at,:page_count,:error)",
                        document,
                    )
            except Exception:
                if created:
                    path.unlink(missing_ok=True)
                raise
        return document

    def list(self):
        with self.connection() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM documents ORDER BY created_at DESC, id")]

    def get(self, document_id: str):
        with self.connection() as connection:
            row = connection.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
            if row is None:
                raise DocumentMissing()
            return dict(row)

    def delete(self, document_id: str):
        with self.lock:
            self.get(document_id)
            path = self.file_path(document_id)
            with self.connection() as connection:
                path.unlink(missing_ok=True)
                connection.execute("DELETE FROM documents WHERE id=?", (document_id,))

    def result(self, document_id: str, kind: str):
        with self.lock:
            self.get(document_id)
            with self.connection() as connection:
                row = connection.execute(
                    "SELECT payload FROM results WHERE document_id=? AND kind=?", (document_id, kind)
                ).fetchone()
                return json.loads(row["payload"]) if row else None

    def save_extraction(self, document_id: str, payload: dict):
        with self.lock:
            self.get(document_id)
            with self.connection() as connection:
                connection.execute(
                    "INSERT OR REPLACE INTO results VALUES (?, 'extraction', ?)",
                    (document_id, json.dumps(payload)),
                )
                connection.execute("DELETE FROM results WHERE document_id=? AND kind='matching'", (document_id,))
                connection.execute(
                    "UPDATE documents SET status='extracted',page_count=?,error=NULL WHERE id=?",
                    (len(payload["pages"]), document_id),
                )

    @staticmethod
    def extraction_etag(payload: dict):
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        return '"' + hashlib.sha256(serialized).hexdigest() + '"'

    def save_matching(self, document_id: str, payload: dict, expected_etag: str):
        with self.lock:
            self.get(document_id)
            extraction = self.result(document_id, "extraction")
            if extraction is None:
                raise ExtractionMissing()
            if self.extraction_etag(extraction) != expected_etag:
                raise ExtractionChanged()
            with self.connection() as connection:
                connection.execute(
                    "INSERT OR REPLACE INTO results VALUES (?, 'matching', ?)",
                    (document_id, json.dumps(payload)),
                )
                connection.execute("UPDATE documents SET status='matched' WHERE id=?", (document_id,))
