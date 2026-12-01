"""SQLite-Datenhaltung mit einfachen, versionierten Migrationen."""

from __future__ import annotations

import datetime as _dt
import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

MIGRATIONS: list[str] = [
    # 1: Grundschema
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        display_name TEXT NOT NULL DEFAULT '',
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('admin', 'technician')),
        active INTEGER NOT NULL DEFAULT 1,
        must_change_password INTEGER NOT NULL DEFAULT 0,
        failed_logins INTEGER NOT NULL DEFAULT 0,
        locked_until TEXT,
        last_login_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE sessions (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        csrf_token TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        user_agent TEXT,
        ip TEXT
    );
    CREATE INDEX sessions_user ON sessions(user_id);
    CREATE TABLE ssh_keys (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        key_type TEXT NOT NULL,
        public_key TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        private_key_enc TEXT NOT NULL,
        created_at TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL
    );
    CREATE TABLE sites (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        host TEXT NOT NULL,
        port INTEGER NOT NULL DEFAULT 22,
        ssh_user TEXT NOT NULL DEFAULT 'root',
        ssh_key_id INTEGER REFERENCES ssh_keys(id) ON DELETE RESTRICT,
        host_key TEXT,
        web_url TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '',
        last_check_at TEXT,
        last_check_ok INTEGER,
        last_check_info TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE drivers (
        id TEXT PRIMARY KEY,
        label TEXT NOT NULL,
        source_name TEXT NOT NULL DEFAULT '',
        provider TEXT NOT NULL DEFAULT '',
        model_count INTEGER NOT NULL DEFAULT 0,
        size_bytes INTEGER NOT NULL DEFAULT 0,
        meta TEXT NOT NULL,
        imported_at TEXT NOT NULL,
        imported_by INTEGER REFERENCES users(id) ON DELETE SET NULL
    );
    CREATE TABLE printers (
        id INTEGER PRIMARY KEY,
        site_id INTEGER NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
        product_id TEXT NOT NULL,
        name TEXT NOT NULL,
        location TEXT NOT NULL DEFAULT '',
        comment TEXT NOT NULL DEFAULT '',
        driver_id TEXT NOT NULL REFERENCES drivers(id) ON DELETE RESTRICT,
        inf_path TEXT NOT NULL,
        model TEXT NOT NULL,
        address TEXT NOT NULL,
        protocol TEXT NOT NULL DEFAULT 'RAW',
        port_number INTEGER NOT NULL DEFAULT 9100,
        lpr_queue TEXT NOT NULL DEFAULT '',
        lpr_byte_counting INTEGER NOT NULL DEFAULT 0,
        snmp INTEGER NOT NULL DEFAULT 1,
        snmp_community TEXT NOT NULL DEFAULT 'public',
        paper_size TEXT NOT NULL DEFAULT 'A4',
        duplex TEXT NOT NULL DEFAULT '',
        color INTEGER,
        created_at TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        updated_at TEXT NOT NULL,
        updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        UNIQUE (site_id, product_id),
        UNIQUE (site_id, name)
    );
    CREATE TABLE packages (
        site_id INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
        product_id TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('driver', 'printer')),
        package_version INTEGER NOT NULL,
        content_hash TEXT NOT NULL,
        built_at TEXT,
        uploaded_at TEXT,
        uploaded_hash TEXT,
        PRIMARY KEY (site_id, product_id)
    );
    CREATE TABLE jobs (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,
        title TEXT NOT NULL,
        site_id INTEGER REFERENCES sites(id) ON DELETE SET NULL,
        printer_id INTEGER REFERENCES printers(id) ON DELETE SET NULL,
        status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
        params TEXT NOT NULL DEFAULT '{}',
        result TEXT,
        log TEXT NOT NULL DEFAULT '',
        error TEXT,
        created_at TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        started_at TEXT,
        finished_at TEXT
    );
    CREATE INDEX jobs_created ON jobs(created_at);
    CREATE TABLE audit_log (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        user_id INTEGER,
        username TEXT NOT NULL DEFAULT '',
        action TEXT NOT NULL,
        target_type TEXT NOT NULL DEFAULT '',
        target_id TEXT NOT NULL DEFAULT '',
        summary TEXT NOT NULL DEFAULT '',
        details TEXT,
        ip TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX audit_at ON audit_log(at);
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
]


def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Database:
    """Kleine Hülle um sqlite3: eine Verbindung je Aufruf, WAL-Modus, Fremdschlüssel aktiv."""

    def __init__(self, path: Path | str):
        self.path = str(path)
        self._write_lock = threading.RLock()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Schreibtransaktion (serialisiert innerhalb des Prozesses, IMMEDIATE gegen Sperrkonflikte)."""
        with self._write_lock, self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    # Bequeme Lesezugriffe
    def all(self, sql: str, params: tuple | dict = ()) -> list[dict]:
        with self.connection() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | dict = ()) -> dict | None:
        with self.connection() as conn:
            row = conn.execute(sql, params).fetchone()
            return dict(row) if row else None

    def scalar(self, sql: str, params: tuple | dict = ()) -> Any:
        with self.connection() as conn:
            row = conn.execute(sql, params).fetchone()
            return row[0] if row else None

    def execute(self, sql: str, params: tuple | dict = ()) -> int:
        """Einzelne Schreibanweisung; gibt lastrowid zurück."""
        with self.transaction() as conn:
            return conn.execute(sql, params).lastrowid

    def migrate(self) -> None:
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            row = conn.execute("SELECT version FROM schema_version").fetchone()
            current = row[0] if row else 0
            if row is None:
                conn.execute("INSERT INTO schema_version (version) VALUES (0)")
        for index, script in enumerate(MIGRATIONS, start=1):
            if index <= current:
                continue
            with self._write_lock, self.connection() as conn:
                conn.executescript("BEGIN;" + script + f"; UPDATE schema_version SET version = {index}; COMMIT;")

    # Einstellungen (Schlüssel/Wert, JSON)
    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM settings WHERE key = ?", (key,))
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, dumps(value)),
        )
