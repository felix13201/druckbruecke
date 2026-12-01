"""Hintergrundaufträge mit Live-Protokoll. Aufträge für denselben Standort laufen nacheinander."""

from __future__ import annotations

import logging
import threading
import time
import traceback
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .db import Database, dumps, now

logger = logging.getLogger("druckbruecke.jobs")

JobFunction = Callable[[Callable[[str], None]], Any]


class _JobLog:
    """Sammelt Protokollzeilen und schreibt sie gebündelt in die Datenbank."""

    def __init__(self, db: Database, job_id: int):
        self.db = db
        self.job_id = job_id
        self.buffer: list[str] = []
        self.last_flush = time.monotonic()
        self.lock = threading.Lock()

    def __call__(self, line: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        with self.lock:
            for part in str(line).rstrip("\n").split("\n"):
                self.buffer.append(f"[{stamp}] {part}")
            if time.monotonic() - self.last_flush > 0.5:
                self._flush()

    def _flush(self) -> None:
        if self.buffer:
            text = "\n".join(self.buffer) + "\n"
            self.buffer.clear()
            self.db.execute("UPDATE jobs SET log = log || ? WHERE id = ?", (text, self.job_id))
        self.last_flush = time.monotonic()

    def flush(self) -> None:
        with self.lock:
            self._flush()


class JobRunner:
    def __init__(self, db: Database, workers: int = 4):
        self.db = db
        self._executor = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="job")
        self._site_locks: dict[int, threading.Lock] = defaultdict(threading.Lock)
        self._locks_guard = threading.Lock()

    def recover(self) -> None:
        """Nach einem Neustart: abgebrochene Aufträge als fehlgeschlagen markieren."""
        self.db.execute(
            "UPDATE jobs SET status = 'failed', error = 'Abgebrochen durch Neustart der Druckbrücke', "
            "finished_at = ? WHERE status IN ('queued', 'running')", (now(),))

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _site_lock(self, site_id: int | None) -> threading.Lock | None:
        if site_id is None:
            return None
        with self._locks_guard:
            return self._site_locks[site_id]

    def submit(self, kind: str, title: str, fn: JobFunction, *, site_id: int | None = None,
               printer_id: int | None = None, params: dict | None = None, user_id: int | None = None) -> int:
        job_id = self.db.execute(
            "INSERT INTO jobs (kind, title, site_id, printer_id, status, params, created_at, created_by) "
            "VALUES (?, ?, ?, ?, 'queued', ?, ?, ?)",
            (kind, title, site_id, printer_id, dumps(params or {}), now(), user_id))
        self._executor.submit(self._run, job_id, fn, site_id)
        return job_id

    def _run(self, job_id: int, fn: JobFunction, site_id: int | None) -> None:
        log = _JobLog(self.db, job_id)
        lock = self._site_lock(site_id)
        if lock and not lock.acquire(blocking=False):
            log("Warte auf einen anderen Auftrag für diesen Standort …")
            log.flush()
            lock.acquire()
        try:
            self.db.execute("UPDATE jobs SET status = 'running', started_at = ? WHERE id = ?", (now(), job_id))
            try:
                result = fn(log)
                log.flush()
                self.db.execute("UPDATE jobs SET status = 'succeeded', result = ?, finished_at = ? WHERE id = ?",
                                (dumps(result) if result is not None else None, now(), job_id))
            except Exception as exc:  # Auftrag scheitert, Server läuft weiter
                message = str(exc) or exc.__class__.__name__
                log(f"FEHLER: {message}")
                log.flush()
                if not getattr(exc, "expected", False):
                    logger.warning("Auftrag %s fehlgeschlagen: %s\n%s", job_id, message, traceback.format_exc())
                self.db.execute("UPDATE jobs SET status = 'failed', error = ?, finished_at = ? WHERE id = ?",
                                (message[:2000], now(), job_id))
        finally:
            if lock:
                lock.release()
