"""Konfiguration aus Umgebungsvariablen (Präfix DRUCKBRUECKE_)."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path


def _env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(f"DRUCKBRUECKE_{name}", default)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    secret_key: str
    cookie_secure: str  # "auto" | "true" | "false"
    session_idle_minutes: int
    session_max_hours: int
    max_upload_mb: int
    job_workers: int

    @property
    def db_path(self) -> Path:
        return self.data_dir / "druckbruecke.sqlite3"

    @property
    def drivers_dir(self) -> Path:
        return self.data_dir / "drivers"

    @property
    def build_dir(self) -> Path:
        return self.data_dir / "build"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"


def _load_secret(data_dir: Path) -> str:
    """Schlüssel für die Verschlüsselung gespeicherter SSH-Schlüssel.

    Bevorzugt aus DRUCKBRUECKE_SECRET_KEY (bzw. _SECRET_KEY_FILE, z. B. Docker-Secret). Sonst wird einmalig
    eine Datei im Datenverzeichnis erzeugt – dann unbedingt mitsichern.
    """
    value = _env("SECRET_KEY")
    if value:
        return value.strip()
    file = _env("SECRET_KEY_FILE")
    if file:
        return Path(file).read_text(encoding="utf-8").strip()
    path = data_dir / "secret.key"
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    key = secrets.token_urlsafe(48)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(key + "\n")
    return key


def load_settings(data_dir: str | os.PathLike | None = None) -> Settings:
    base = Path(data_dir or _env("DATA_DIR") or "./data").expanduser().resolve()
    for sub in ("", "drivers", "build", "tmp"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    return Settings(
        data_dir=base,
        secret_key=_load_secret(base),
        cookie_secure=(_env("COOKIE_SECURE", "auto") or "auto").lower(),
        session_idle_minutes=int(_env("SESSION_IDLE_MINUTES", "480")),
        session_max_hours=int(_env("SESSION_MAX_HOURS", "72")),
        max_upload_mb=int(_env("MAX_UPLOAD_MB", "2048")),
        job_workers=int(_env("JOB_WORKERS", "4")),
    )
