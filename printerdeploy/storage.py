"""Ablage der Anwendung: Einstellungen, Treiberbibliothek, Druckerdefinitionen, Paketstände."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import unicodedata

_lock = threading.RLock()

DEFAULT_CONFIG = {
    "server": {
        "host": "",
        "user": "root",
        "port": 22,
        "identityFile": "",
        "webUrl": "",
    },
    "prefixes": {
        "printer": "drucker-",
        "driver": "druckertreiber-",
    },
    "defaults": {
        "protocol": "RAW",
        "portNumber": 9100,
        "snmp": True,
        "snmpCommunity": "public",
        "paperSize": "A4",
        "duplex": "",
        "color": None,
    },
}


def default_data_dir() -> str:
    env = os.environ.get("DRUCKERVERTEILUNG_HOME")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Application Support", "Druckerverteilung")
    if os.name == "nt":
        return os.path.join(os.environ.get("APPDATA", home), "Druckerverteilung")
    return os.path.join(os.environ.get("XDG_DATA_HOME", os.path.join(home, ".local", "share")), "druckerverteilung")


def read_json(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default


def write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


_TRANSLIT = {"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"}


def ascii_text(text: str) -> str:
    """Umlaute umschreiben und alles Nicht-ASCII entfernen (für opsi-script-Dateien)."""
    text = "".join(_TRANSLIT.get(ch, ch) for ch in text or "")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[\x00-\x1f\x7f]", " ", text)


def slugify(text: str, max_len: int = 60) -> str:
    s = ascii_text(text).lower()
    s = re.sub(r"[^a-z0-9.]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-.")
    return s[:max_len].strip("-.")


PRODUCT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,127}$")


def valid_product_id(pid: str) -> bool:
    return bool(PRODUCT_ID_RE.match(pid or ""))


class Store:
    """Dateibasierte Ablage im Datenverzeichnis der Anwendung."""

    def __init__(self, data_dir: str | None = None):
        self.data_dir = data_dir or default_data_dir()
        os.makedirs(self.data_dir, exist_ok=True)
        os.makedirs(self.drivers_dir, exist_ok=True)
        os.makedirs(self.build_dir, exist_ok=True)

    # Pfade
    @property
    def drivers_dir(self) -> str:
        return os.path.join(self.data_dir, "drivers")

    @property
    def build_dir(self) -> str:
        return os.path.join(self.data_dir, "build")

    def _path(self, name: str) -> str:
        return os.path.join(self.data_dir, name)

    # Einstellungen
    def config(self) -> dict:
        with _lock:
            return _merge(DEFAULT_CONFIG, read_json(self._path("config.json"), {}))

    def save_config(self, cfg: dict) -> dict:
        with _lock:
            merged = _merge(self.config(), cfg)
            write_json(self._path("config.json"), merged)
            return merged

    # Drucker
    def printers(self) -> list[dict]:
        with _lock:
            return read_json(self._path("printers.json"), [])

    def save_printers(self, printers: list[dict]) -> None:
        with _lock:
            write_json(self._path("printers.json"), printers)

    def printer(self, pid: str) -> dict | None:
        return next((p for p in self.printers() if p.get("id") == pid), None)

    def upsert_printer(self, printer: dict) -> None:
        with _lock:
            items = [p for p in self.printers() if p.get("id") != printer["id"]]
            items.append(printer)
            items.sort(key=lambda p: p.get("name", "").lower())
            self.save_printers(items)

    def delete_printer(self, pid: str) -> None:
        with _lock:
            self.save_printers([p for p in self.printers() if p.get("id") != pid])

    # Paketstände (Paketversion je Produkt-ID)
    def packages(self) -> dict:
        with _lock:
            return read_json(self._path("packages.json"), {})

    def save_package_state(self, pid: str, state: dict) -> None:
        with _lock:
            data = self.packages()
            data[pid] = state
            write_json(self._path("packages.json"), data)
