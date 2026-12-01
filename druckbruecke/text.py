"""Hilfsfunktionen für Texte und Bezeichner."""

from __future__ import annotations

import re
import unicodedata

_TRANSLIT = {"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"}

PRODUCT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,127}$")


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


def valid_product_id(pid: str) -> bool:
    return bool(PRODUCT_ID_RE.match(pid or ""))


def clean_prefix(value: str) -> str:
    """Präfix für Paket-IDs: Kleinbuchstaben, Ziffern, Bindestrich; endet auf '-' (oder leer)."""
    s = slugify(value or "", 30)
    return f"{s}-" if s else ""
