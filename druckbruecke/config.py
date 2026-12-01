"""Konfiguration aus Umgebungsvariablen (Präfix DRUCKBRUECKE_)."""

from __future__ import annotations

import ipaddress
import os
import secrets
import socket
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
    tls: str = "off"  # "off" (HTTP, z. B. hinter Reverse Proxy) | "auto" (eingebautes HTTPS)
    tls_names: tuple[str, ...] = ()  # zusätzliche Namen/IP-Adressen für das selbst erzeugte Zertifikat
    http_redirect_port: int = 0  # 0 = keine Weiterleitung von HTTP auf HTTPS

    @property
    def tls_dir(self) -> Path:
        return self.data_dir / "tls"

    @property
    def setup_code_file(self) -> Path:
        return self.data_dir / "einrichtungscode.txt"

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


class ConfigError(Exception):
    """Fehler in der Konfiguration, der den Start verhindert (verständliche Meldung statt Traceback)."""


def _int(name: str, default: int, minimum: int = 1, maximum: int | None = None) -> int:
    raw = _env(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        raise ConfigError(f"DRUCKBRUECKE_{name} muss eine ganze Zahl sein, nicht „{raw}“.") from None
    if value < minimum:
        raise ConfigError(f"DRUCKBRUECKE_{name} muss mindestens {minimum} sein.")
    if maximum is not None and value > maximum:
        raise ConfigError(f"DRUCKBRUECKE_{name} darf höchstens {maximum} sein.")
    return value


MIN_SECRET_LENGTH = 32


def _read_secret_file(path: Path) -> str:
    try:
        value = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        raise ConfigError(f"Die Schlüsseldatei {path} fehlt.") from None
    except PermissionError:
        raise ConfigError(
            f"Die Schlüsseldatei {path} ist für den Benutzer mit der UID {os.getuid()} nicht lesbar. "
            f"Im Docker-Betrieb auf dem Host: sudo chown 10001:10001 secret.key && sudo chmod 400 secret.key") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"Die Schlüsseldatei {path} lässt sich nicht lesen: {exc}") from None
    return value


def _check_secret(value: str, source: str) -> str:
    if len(value) < MIN_SECRET_LENGTH:
        raise ConfigError(f"Der Schlüssel aus {source} ist zu kurz (mindestens {MIN_SECRET_LENGTH} Zeichen). "
                          f"Erzeugen z. B. mit: openssl rand -base64 48")
    return value


def _load_secret(data_dir: Path) -> str:
    """Schlüssel für die Verschlüsselung gespeicherter SSH-Schlüssel.

    Bevorzugt aus DRUCKBRUECKE_SECRET_KEY (bzw. _SECRET_KEY_FILE, z. B. Docker-Secret). Sonst wird einmalig
    eine Datei im Datenverzeichnis erzeugt – dann unbedingt mitsichern.
    """
    value = _env("SECRET_KEY")
    if value:
        return _check_secret(value.strip(), "DRUCKBRUECKE_SECRET_KEY")
    file = _env("SECRET_KEY_FILE")
    if file:
        return _check_secret(_read_secret_file(Path(file)), file)
    path = data_dir / "secret.key"
    if path.exists():
        return _check_secret(_read_secret_file(path), str(path))
    key = secrets.token_urlsafe(48)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(key + "\n")
    return key


def default_gateway(route_file: str = "/proc/net/route") -> str | None:
    """IPv4-Standardgateway (Linux). Im Docker-Container ist das die Adresse, unter der der Host erscheint."""
    try:
        with open(route_file, encoding="ascii") as fh:
            next(fh, None)
            for line in fh:
                parts = line.split()
                if len(parts) > 3 and parts[1] == "00000000" and int(parts[3], 16) & 0x2:
                    return socket.inet_ntoa(bytes.fromhex(parts[2])[::-1])
    except (OSError, ValueError):
        return None
    return None


def forwarded_allow_ips(value: str | None, route_file: str = "/proc/net/route") -> str:
    """Vertrauenswürdige Reverse Proxys für uvicorn.

    Zusätzlich zu IP-Adressen und Netzen (CIDR) versteht die Liste das Wort „gateway“: das Standardgateway des
    Containers. Ein Reverse Proxy auf dem Docker-Host erscheint im Container mit genau dieser Adresse.
    """
    result = []
    for item in (value or "127.0.0.1").split(","):
        item = item.strip()
        if not item:
            continue
        if item.lower() == "gateway":
            gateway = default_gateway(route_file)
            if gateway is None:
                raise ConfigError("DRUCKBRUECKE_FORWARDED_ALLOW_IPS enthält „gateway“, es wurde aber kein "
                                  "Standardgateway gefunden.")
            item = gateway
        elif item != "*":
            try:
                ipaddress.ip_network(item, strict=False)
            except ValueError:
                raise ConfigError(f"DRUCKBRUECKE_FORWARDED_ALLOW_IPS: „{item}“ ist keine IP-Adresse und kein "
                                  f"Netz.") from None
        if item not in result:
            result.append(item)
    return ",".join(result) or "127.0.0.1"


def load_settings(data_dir: str | os.PathLike | None = None) -> Settings:
    base = Path(data_dir or _env("DATA_DIR") or "./data").expanduser().resolve()
    try:
        for sub in ("", "drivers", "build", "tmp"):
            (base / sub).mkdir(parents=True, exist_ok=True)
        probe = base / ".schreibtest"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as exc:
        raise ConfigError(f"Das Datenverzeichnis {base} ist nicht beschreibbar ({exc.strerror or exc}).") from None
    cookie_secure = (_env("COOKIE_SECURE", "auto") or "auto").strip().lower()
    if cookie_secure not in ("auto", "true", "false"):
        raise ConfigError(f"DRUCKBRUECKE_COOKIE_SECURE muss auto, true oder false sein, nicht „{cookie_secure}“.")
    tls = (_env("TLS", "off") or "off").strip().lower()
    if tls not in ("off", "auto"):
        raise ConfigError(f"DRUCKBRUECKE_TLS muss off oder auto sein, nicht „{tls}“.")
    tls_names = tuple(n.strip() for n in (_env("TLS_NAMES", "") or "").split(",") if n.strip())
    return Settings(
        data_dir=base,
        secret_key=_load_secret(base),
        cookie_secure=cookie_secure,
        session_idle_minutes=_int("SESSION_IDLE_MINUTES", 480),
        session_max_hours=_int("SESSION_MAX_HOURS", 72),
        max_upload_mb=_int("MAX_UPLOAD_MB", 2048),
        job_workers=_int("JOB_WORKERS", 4),
        tls=tls,
        tls_names=tls_names,
        http_redirect_port=_int("HTTP_REDIRECT_PORT", 0, minimum=0, maximum=65535) if tls == "auto" else 0,
    )
