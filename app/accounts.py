import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from app import clinical_reviews
from app.storage import Store


SESSION_TTL = 24 * 60 * 60
PASSWORD_ITERATIONS = 600_000
LOGIN_WINDOW = 60
LOGIN_LIMIT = 12
PROFILE_FIELDS = ("name", "age", "sex", "date_of_birth")
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")


class UsernameTaken(Exception):
    pass


class InvalidCredentials(Exception):
    pass


class LoginThrottled(Exception):
    pass


@dataclass(frozen=True)
class Session:
    token: str = field(repr=False)
    user: dict
    profile: dict

    @property
    def csrf_token(self) -> str:
        return hashlib.sha256(b"mo-csrf\x00" + self.token.encode("ascii")).hexdigest()

    def response(self) -> dict:
        return {"user": self.user, "csrf_token": self.csrf_token}


def _token_hash(token: str | None) -> bytes | None:
    if token and TOKEN_PATTERN.fullmatch(token):
        return hashlib.sha256(token.encode("ascii")).digest()
    return None


def _password_hash(password: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def _session(token: str, row: sqlite3.Row) -> Session:
    profile = json.loads(row["profile"])
    return Session(token, {"id": row["id"], "username": row["username"], "name": profile["name"], "role": row["role"]}, profile)


class Accounts:
    def __init__(self, data_dir: Path):
        self.root = data_dir.resolve()
        self.workspaces = self.root / "accounts"
        self.database = self.root / "accounts.sqlite3"
        self.attempts: OrderedDict[str, deque[float]] = OrderedDict()
        self.attempt_lock = threading.Lock()

    @contextmanager
    def connection(self):
        if self.database.is_symlink():
            raise OSError("Account database path is unavailable.")
        connection = sqlite3.connect(self.database, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self):
        if self.workspaces.resolve() != self.workspaces:
            raise OSError("Account workspace path is unavailable.")
        self.workspaces.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            connection.executescript(
                "CREATE TABLE IF NOT EXISTS users ("
                "id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE, salt BLOB NOT NULL, password_hash BLOB NOT NULL, "
                "password_iterations INTEGER NOT NULL, profile TEXT NOT NULL, "
                "role TEXT NOT NULL DEFAULT 'patient' CHECK(role IN ('patient','doctor')));"
                "CREATE TABLE IF NOT EXISTS sessions ("
                "token_hash BLOB PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
                "expires_at INTEGER NOT NULL);"
                "CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);"
            )
            connection.execute("BEGIN IMMEDIATE")
            if "role" not in {column["name"] for column in connection.execute("PRAGMA table_info(users)")}:
                connection.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'patient' CHECK(role IN ('patient','doctor'))")
            clinical_reviews.initialize(connection, self.workspace)

    def workspace(self, account_id: str) -> Store:
        target = self.workspaces / account_id
        store = Store(target)
        if target.parent != self.workspaces or store.root != target:
            raise OSError("Account workspace path is unavailable.")
        store.initialize()
        return store

    def throttle(self, client_host: str) -> None:
        now = time.monotonic()
        with self.attempt_lock:
            attempts = self.attempts.pop(client_host, deque())
            self.attempts[client_host] = attempts
            if len(self.attempts) > 1024:
                self.attempts.popitem(last=False)
            while attempts and attempts[0] <= now - LOGIN_WINDOW:
                attempts.popleft()
            if len(attempts) >= LOGIN_LIMIT:
                raise LoginThrottled()
            attempts.append(now)

    def signup(self, username: str, name: str, password: str, previous_token: str | None, *, role: str = "patient") -> Session:
        user_id = str(uuid4())
        profile = {"name": name, "age": None, "sex": None, "date_of_birth": None, "manual_fields": ["name"]}
        salt = secrets.token_bytes(16)
        digest = _password_hash(password, salt, PASSWORD_ITERATIONS)
        with self.connection() as connection:
            inserted = connection.execute(
                "INSERT INTO users (id, username, salt, password_hash, password_iterations, profile, role) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(username) DO NOTHING",
                (user_id, username, salt, digest, PASSWORD_ITERATIONS, json.dumps(profile), role),
            )
            if inserted.rowcount != 1:
                raise UsernameTaken()
            token = self._issue_session(connection, user_id, previous_token)
        return Session(token, {"id": user_id, "username": username, "name": name, "role": role}, profile)

    def login(self, username: str, password: str, previous_token: str | None) -> Session:
        with self.connection() as connection:
            user = connection.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        salt, iterations, stored = (bytes(16), PASSWORD_ITERATIONS, bytes(32)) if user is None else (
            user["salt"], user["password_iterations"], user["password_hash"],
        )
        valid = secrets.compare_digest(_password_hash(password, salt, iterations), stored)
        if user is None or not valid:
            raise InvalidCredentials()
        with self.connection() as connection:
            token = self._issue_session(connection, user["id"], previous_token)
        return _session(token, user)

    @staticmethod
    def _issue_session(connection, user_id: str, previous_token: str | None) -> str:
        now = int(time.time())
        token = secrets.token_urlsafe(32)
        connection.execute("DELETE FROM sessions WHERE expires_at<=? OR token_hash=?", (now, _token_hash(previous_token)))
        connection.execute("INSERT INTO sessions VALUES (?, ?, ?)", (_token_hash(token), user_id, now + SESSION_TTL))
        return token

    def session(self, token: str | None) -> Session | None:
        hashed = _token_hash(token)
        if hashed is None:
            return None
        with self.connection() as connection:
            user = connection.execute(
                "SELECT u.id, u.username, u.profile, u.role FROM sessions s JOIN users u ON u.id=s.user_id "
                "WHERE s.token_hash=? AND s.expires_at>?",
                (hashed, int(time.time())),
            ).fetchone()
        return _session(token, user) if user else None

    def logout(self, session: Session) -> None:
        with self.connection() as connection:
            connection.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(session.token),))

    def update_profile(self, account_id: str, changes: dict) -> dict:
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT profile FROM users WHERE id=?", (account_id,)).fetchone()
            previous = json.loads(row["profile"])
            profile = {**previous, **changes}
            manual_fields = set(profile["manual_fields"]) | changes.keys()
            profile["manual_fields"] = [field for field in PROFILE_FIELDS if field in manual_fields]
            connection.execute("UPDATE users SET profile=? WHERE id=?", (json.dumps(profile), account_id))
            if profile != previous:
                clinical_reviews.revise(connection, account_id)
        return profile
