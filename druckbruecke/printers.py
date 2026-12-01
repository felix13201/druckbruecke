"""Druckerdefinitionen: Normalisierung, Prüfung, Umwandlung zwischen API- und Datenbankform."""

from __future__ import annotations

import ipaddress
import re

from .text import slugify, valid_product_id

PAPER_SIZES = ["", "A4", "A3", "A5", "Letter", "Legal"]
DUPLEX_MODES = ["", "OneSided", "TwoSidedLongEdge", "TwoSidedShortEdge"]
PROTOCOLS = ["RAW", "LPR"]

HOSTNAME_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?"
                         r"(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?)*$")
LPR_QUEUE_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
COMMUNITY_RE = re.compile(r"^[\x21-\x7e]{1,64}$")
PRINTER_NAME_BAD = re.compile(r"[\\,\x00-\x1f\x7f]")

DEFAULTS = {
    "protocol": "RAW",
    "portNumber": 9100,
    "snmp": True,
    "snmpCommunity": "public",
    "paperSize": "A4",
    "duplex": "",
    "color": None,
}

_FIELDS = [  # (API-Name, Spalte)
    ("id", "id"), ("siteId", "site_id"), ("productId", "product_id"), ("name", "name"),
    ("location", "location"), ("comment", "comment"), ("driverId", "driver_id"), ("infPath", "inf_path"),
    ("model", "model"), ("address", "address"), ("protocol", "protocol"), ("portNumber", "port_number"),
    ("lprQueue", "lpr_queue"), ("lprByteCounting", "lpr_byte_counting"), ("snmp", "snmp"),
    ("snmpCommunity", "snmp_community"), ("paperSize", "paper_size"), ("duplex", "duplex"), ("color", "color"),
    ("createdAt", "created_at"), ("updatedAt", "updated_at"),
]
BOOL_FIELDS = {"lprByteCounting", "snmp"}


def from_row(row: dict) -> dict:
    p = {api: row[col] for api, col in _FIELDS if col in row}
    for key in BOOL_FIELDS:
        p[key] = bool(p.get(key))
    if p.get("color") is not None:
        p["color"] = bool(p["color"])
    return p


def to_columns(p: dict) -> dict:
    cols = {}
    for api, col in _FIELDS:
        if api in ("id", "createdAt", "updatedAt") or api not in p:
            continue
        value = p[api]
        if api in BOOL_FIELDS:
            value = 1 if value else 0
        elif api == "color" and value is not None:
            value = 1 if value else 0
        cols[col] = value
    return cols


def port_name(protocol: str, address: str, port_number: int, lpr_queue: str) -> str:
    if protocol == "LPR":
        return f"LPR_{address}_{lpr_queue}"
    if int(port_number) != 9100:
        return f"IP_{address}_{int(port_number)}"
    return f"IP_{address}"


def product_id_for(prefix: str, name: str) -> str:
    return (prefix + slugify(name, 60)).strip("-.")


def valid_address(address: str) -> bool:
    try:
        ipaddress.IPv4Address(address)
        return True
    except ValueError:
        pass
    if re.match(r"^[0-9.]+$", address or ""):
        return False
    return bool(HOSTNAME_RE.match(address or ""))


def normalize(data: dict, defaults: dict | None = None) -> dict:
    d = {**DEFAULTS, **(defaults or {})}

    def text(key: str) -> str:
        return " ".join(str(data.get(key) or "").split())

    color = data.get("color", d["color"])
    if color in ("", "default", None):
        color = None
    elif isinstance(color, str):
        color = color.lower() in ("true", "1", "color", "farbe")
    else:
        color = bool(color)
    try:
        port_number = int(data.get("portNumber") or d["portNumber"])
    except (TypeError, ValueError):
        port_number = -1

    def pick(key: str):
        value = data.get(key)
        return d[key] if value is None else value
    return {
        "siteId": data.get("siteId"),
        "productId": str(data.get("productId") or "").strip().lower(),
        "name": text("name"),
        "location": text("location"),
        "comment": text("comment"),
        "driverId": str(data.get("driverId") or ""),
        "infPath": str(data.get("infPath") or ""),
        "model": str(data.get("model") or ""),
        "address": str(data.get("address") or "").strip(),
        "protocol": str(pick("protocol")).upper(),
        "portNumber": port_number,
        "lprQueue": str(data.get("lprQueue") or "").strip(),
        "lprByteCounting": bool(data.get("lprByteCounting", False)),
        "snmp": bool(pick("snmp")),
        "snmpCommunity": str(pick("snmpCommunity")).strip() or "public",
        "paperSize": str(pick("paperSize")),
        "duplex": str(pick("duplex")),
        "color": color,
    }


def validate(p: dict, inf_meta: dict | None) -> dict[str, str]:
    """Gibt Fehler je Feld zurück (leer = gültig)."""
    errors: dict[str, str] = {}
    if not p["name"]:
        errors["name"] = "Bitte einen Druckernamen angeben."
    elif len(p["name"]) > 200 or PRINTER_NAME_BAD.search(p["name"]):
        errors["name"] = "Der Name darf kein \\ und kein Komma enthalten (höchstens 200 Zeichen)."
    if not valid_product_id(p["productId"]):
        errors["productId"] = "Nur a–z, 0–9, Punkt und Bindestrich; muss mit Buchstabe oder Ziffer beginnen."
    if not valid_address(p["address"]):
        errors["address"] = "Bitte eine gültige IPv4-Adresse oder einen Hostnamen angeben."
    if p["protocol"] not in PROTOCOLS:
        errors["protocol"] = "Protokoll muss RAW oder LPR sein."
    if p["protocol"] == "RAW" and not (1 <= p["portNumber"] <= 65535):
        errors["portNumber"] = "Portnummer zwischen 1 und 65535."
    if p["protocol"] == "LPR" and not LPR_QUEUE_RE.match(p["lprQueue"]):
        errors["lprQueue"] = "Bitte eine Warteschlange angeben (Buchstaben, Ziffern, _ . -)."
    if p["snmp"] and not COMMUNITY_RE.match(p["snmpCommunity"]):
        errors["snmpCommunity"] = "Ungültiger SNMP-Community-Name."
    if p["paperSize"] not in PAPER_SIZES:
        errors["paperSize"] = "Unbekanntes Papierformat."
    if p["duplex"] not in DUPLEX_MODES:
        errors["duplex"] = "Unbekannte Duplex-Einstellung."
    if inf_meta is None:
        errors["driver"] = "Bitte Treiber und Modell auswählen."
    elif not any(m["name"] == p["model"] for m in inf_meta.get("models", [])):
        errors["model"] = "Dieses Modell gibt es im gewählten Treiber nicht."
    return errors
