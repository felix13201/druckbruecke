"""Erzeugt IServ-Softwareverteilungspakete (opsi-Format) für Treiber und Drucker.

Paketaufbau (beide Pakete sind gewöhnliche localboot-Produkte unter /srv/deploy/install/<id>):

Treiberpaket  <prefix><hersteller>-<inf>    Treiberdateien -> Windows-Treiberspeicher (pnputil)
Druckerpaket  <prefix><druckername>         Druckertreiber (Modell), TCP/IP-Anschluss, Drucker;
                                             hängt per [ProductDependency] vom Treiberpaket ab.

Die Paketversion (packageVersion) wird nur erhöht, wenn sich der Inhalt ändert. IServ installiert
geänderte Pakete dann automatisch auf allen Rechnern neu, auf denen sie bereits installiert sind.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import ipaddress
import json
import os
import re
import shutil

from . import __version__, APP_NAME
from .library import DriverLibrary, sha256_file
from .pngicon import logo
from .storage import Store, ascii_text, slugify, valid_product_id

MARKER_FILE = ".druckerverteilung"
CLIENT_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "client")
CLIENT_COMMON = ["PrinterDeploy.psm1"]

PAPER_SIZES = ["", "A4", "A3", "A5", "Letter", "Legal"]
DUPLEX_MODES = ["", "OneSided", "TwoSidedLongEdge", "TwoSidedShortEdge"]
PROTOCOLS = ["RAW", "LPR"]

HOSTNAME_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?)*$")
LPR_QUEUE_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
COMMUNITY_RE = re.compile(r"^[\x21-\x7e]{1,64}$")
PRINTER_NAME_BAD = re.compile(r"[\\,\x00-\x1f\x7f]")


class BuildError(Exception):
    pass


# ---------------------------------------------------------------------------
# Benennung und Prüfung
# ---------------------------------------------------------------------------

def port_name(protocol: str, address: str, port_number: int, lpr_queue: str) -> str:
    if protocol == "LPR":
        return f"LPR_{address}_{lpr_queue}"
    if int(port_number) != 9100:
        return f"IP_{address}_{int(port_number)}"
    return f"IP_{address}"


def printer_product_id(prefix: str, name: str) -> str:
    return (prefix + slugify(name, 60)).strip("-.")


def driver_product_id(prefix: str, provider: str, inf_name: str) -> str:
    stem = os.path.splitext(inf_name)[0]
    parts = [slugify(provider, 24), slugify(stem, 40)]
    return (prefix + "-".join(p for p in parts if p)).strip("-.")


def valid_address(address: str) -> bool:
    try:
        ipaddress.IPv4Address(address)
        return True
    except ValueError:
        pass
    if re.match(r"^[0-9.]+$", address or ""):
        return False  # sieht aus wie eine (ungültige) IP-Adresse
    return bool(HOSTNAME_RE.match(address or ""))


def normalize_printer(data: dict, cfg: dict) -> dict:
    """Füllt Standardwerte auf und vereinheitlicht Typen."""
    d = cfg.get("defaults", {})
    p = {
        "id": (data.get("id") or "").strip(),
        "name": " ".join((data.get("name") or "").split()),
        "location": (data.get("location") or "").strip(),
        "comment": (data.get("comment") or "").strip(),
        "driver": {
            "libId": (data.get("driver") or {}).get("libId", ""),
            "inf": (data.get("driver") or {}).get("inf", ""),
            "model": (data.get("driver") or {}).get("model", ""),
        },
        "address": (data.get("address") or "").strip(),
        "protocol": (data.get("protocol") or d.get("protocol") or "RAW").upper(),
        "portNumber": data.get("portNumber", d.get("portNumber", 9100)),
        "lprQueue": (data.get("lprQueue") or "").strip(),
        "lprByteCounting": bool(data.get("lprByteCounting", False)),
        "snmp": bool(data.get("snmp", d.get("snmp", True))),
        "snmpCommunity": (data.get("snmpCommunity") or d.get("snmpCommunity") or "public").strip(),
        "paperSize": data.get("paperSize", d.get("paperSize", "A4")) or "",
        "duplex": data.get("duplex", d.get("duplex", "")) or "",
        "color": data.get("color", d.get("color")),
    }
    try:
        p["portNumber"] = int(p["portNumber"] or 9100)
    except (TypeError, ValueError):
        p["portNumber"] = -1
    if p["color"] in ("", "default", None):
        p["color"] = None
    elif isinstance(p["color"], str):
        p["color"] = p["color"].lower() in ("true", "1", "farbe", "color")
    if not p["id"] and p["name"]:
        p["id"] = printer_product_id(cfg["prefixes"]["printer"], p["name"])
    for key in ("createdAt", "updatedAt"):
        if data.get(key):
            p[key] = data[key]
    return p


def validate_printer(p: dict, library: DriverLibrary) -> list[str]:
    errors = []
    if not p["name"]:
        errors.append("Bitte einen Druckernamen angeben.")
    elif len(p["name"]) > 200 or PRINTER_NAME_BAD.search(p["name"]):
        errors.append("Der Druckername darf kein \\ und kein Komma enthalten (max. 200 Zeichen).")
    if not valid_product_id(p["id"]):
        errors.append("Die Paket-ID darf nur a–z, 0–9, Punkt und Bindestrich enthalten.")
    if not valid_address(p["address"]):
        errors.append("Bitte eine gültige IPv4-Adresse oder einen Hostnamen angeben.")
    if p["protocol"] not in PROTOCOLS:
        errors.append("Protokoll muss RAW oder LPR sein.")
    if p["protocol"] == "RAW" and not (1 <= p["portNumber"] <= 65535):
        errors.append("Portnummer muss zwischen 1 und 65535 liegen.")
    if p["protocol"] == "LPR" and not LPR_QUEUE_RE.match(p["lprQueue"]):
        errors.append("Bitte einen LPR-Warteschlangennamen angeben (Buchstaben, Ziffern, _ . -).")
    if p["snmp"] and not COMMUNITY_RE.match(p["snmpCommunity"]):
        errors.append("Ungültiger SNMP-Community-Name.")
    if p["paperSize"] not in PAPER_SIZES:
        errors.append("Unbekanntes Papierformat.")
    if p["duplex"] not in DUPLEX_MODES:
        errors.append("Unbekannte Duplex-Einstellung.")
    drv = p["driver"]
    try:
        inf = library.inf(drv["libId"], drv["inf"])
        if not any(m["name"] == drv["model"] for m in inf.get("models", [])):
            errors.append("Das gewählte Modell gibt es in diesem Treiber nicht.")
    except KeyError:
        errors.append("Bitte Treiber und Modell auswählen.")
    return errors


# ---------------------------------------------------------------------------
# Dateiinhalte
# ---------------------------------------------------------------------------

def _control(fields: list[tuple[str, str]], dependencies: list[str] = ()) -> str:
    lines = ["[Product]"]
    for key, value in fields:
        value = " ".join(str(value).replace("\r", " ").replace("\n", " ").split())
        lines.append(f"{key}: {value}")
    for dep in dependencies:
        lines += [
            "",
            "[ProductDependency]",
            "action: setup",
            f"requiredProduct: {dep}",
            "requiredStatus: installed",
            "requirementType: before",
        ]
    return "\n".join(lines) + "\n"


RESULT_FLAG = "ergebnis.ok"  # schreibt das PowerShell-Skript nur bei Erfolg


def _ins(kind: str, message: str, bitmap_label: str, script: str, config: str, copy_driver: bool, fatal_text: str,
         timeout: int = 900) -> str:
    """opsi-script-Datei (nur ASCII). Kopiert die Dateien lokal und startet 64-Bit-PowerShell.

    Erfolg = Erfolgsdatei vorhanden (nicht nur Exit-Code 0): Läuft PowerShell in die Zeitgrenze,
    ist der Exit-Code nicht verlässlich, die Erfolgsdatei fehlt aber sicher.
    """
    work = r"%opsiTmpDir%\%installingProdName%"
    log = r"%opsiLogDir%\druckerverteilung_%installingProdName%.log"
    copy_lines = [
        f'delete -sf "{work}\\"',
        f'copy -s "%ScriptPath%\\client\\*.*" "{work}\\"',
    ]
    if copy_driver:
        copy_lines.append(f'copy -s "%ScriptPath%\\driver\\*.*" "{work}\\driver\\"')
    text = f"""; Erzeugt von {APP_NAME} {__version__} ({kind}) - bitte nicht von Hand bearbeiten.
[Initial]
Message={ascii_text(message)}
DefVar $ExitCode$

[Actions]
ShowBitmap "%ScriptPath%\\logo.png" "{ascii_text(bitmap_label).replace('"', "'")[:60]}"
Files_Stage
WinBatch_Run /64Bit /TimeOutSeconds {int(timeout)}
Set $ExitCode$ = GetLastExitCode
comment "PowerShell-Exit-Code: " + $ExitCode$
IncludeLog "{log}" "500"
if FileExists("{work}\\{RESULT_FLAG}")
  Files_Cleanup
else
  Files_Cleanup
  LogError "{ascii_text(fatal_text)} (Exit-Code " + $ExitCode$ + ", Zeitgrenze {int(timeout)} s), Details siehe Protokoll oben"
  isFatalError
endif

[Files_Stage]
{chr(10).join(copy_lines)}

[WinBatch_Run]
"%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{work}\\{script}" -ConfigPath "{work}\\{config}" -LogPath "{log}"

[Files_Cleanup]
delete -sf "{work}\\"
"""
    text.encode("ascii")  # Absicherung: opsi-script-Dateien bleiben ASCII
    return text


def _version_string(v: str) -> str:
    v = re.sub(r"[^0-9A-Za-z.]+", ".", v or "").strip(".")
    return v or "1.0"


def _hash_payload(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _client_files(names: list[str]) -> dict[str, bytes]:
    out = {}
    for n in CLIENT_COMMON + names:
        with open(os.path.join(CLIENT_SRC, n), "rb") as fh:
            out[n] = fh.read()
    return out


def _link_or_copy_tree(src: str, dst: str) -> None:
    def copy(s, d):
        try:
            os.link(s, d)
        except OSError:
            shutil.copy2(s, d)

    shutil.copytree(src, dst, copy_function=copy)


# ---------------------------------------------------------------------------
# Builder
# ---------------------------------------------------------------------------

class Builder:
    def __init__(self, store: Store, library: DriverLibrary):
        self.store = store
        self.library = library

    def driver_info(self, printer: dict) -> dict:
        cfg = self.store.config()
        drv = printer["driver"]
        inf_meta = self.library.inf(drv["libId"], drv["inf"])
        files_dir = self.library.files_dir(drv["libId"])
        bundle_rel = self.library.bundle_root(drv["libId"], drv["inf"])
        inf_in_bundle = os.path.relpath(drv["inf"], bundle_rel or ".").replace("/", "\\")
        model = next(m for m in inf_meta["models"] if m["name"] == drv["model"])
        names = [model["name"]]
        if model.get("nameDe") and model["nameDe"] != model["name"]:
            names.insert(0, model["nameDe"])
        # Katalogdatei (Signatur) mit der tatsächlichen Schreibweise im Treiberordner
        catalog_in_bundle = None
        if inf_meta.get("catalog"):
            inf_dir_abs = os.path.join(files_dir, os.path.dirname(drv["inf"]))
            match = next((f for f in os.listdir(inf_dir_abs) if f.lower() == inf_meta["catalog"].lower()), None)
            if match:
                rel = os.path.relpath(os.path.join(os.path.dirname(drv["inf"]), match), bundle_rel or ".")
                catalog_in_bundle = rel.replace("/", "\\")
        return {
            "productId": driver_product_id(cfg["prefixes"]["driver"], inf_meta["provider"], inf_meta["infName"]),
            "libId": drv["libId"],
            "infRel": drv["inf"],
            "bundleRel": bundle_rel,
            "bundleDir": os.path.join(files_dir, bundle_rel) if bundle_rel else files_dir,
            "infInBundle": inf_in_bundle,
            "catalogInBundle": catalog_in_bundle,
            "infName": inf_meta["infName"],
            "infSha256": sha256_file(os.path.join(files_dir, drv["inf"])),
            "provider": inf_meta["provider"],
            "driverVersion": inf_meta["driverVersion"],
            "driverDate": inf_meta["driverDate"],
            "modelNames": names,
            "modelCount": inf_meta["modelCount"],
            "sampleModels": [m["name"] for m in inf_meta["models"][:3]],
        }

    def _package_version(self, pid: str, content_hash: str, server: dict | None) -> tuple[int, bool]:
        """Liefert (packageVersion, upload_nötig)."""
        state = self.store.packages().get(pid)
        if server and server.get("contentHash") == content_hash:
            pv = int(server.get("packageVersion") or 1)
            needs_upload = False
        else:
            if state and state.get("contentHash") == content_hash:
                pv = int(state["packageVersion"])
            else:
                pv = int(state["packageVersion"]) + 1 if state else 1
            if server and int(server.get("packageVersion") or 0) >= pv:
                pv = int(server["packageVersion"]) + 1
            needs_upload = True
        self.store.save_package_state(pid, {
            "packageVersion": pv,
            "contentHash": content_hash,
            "builtAt": _dt.datetime.now().isoformat(timespec="seconds"),
        })
        return pv, needs_upload

    def _write_package(self, pid: str, files: dict[str, bytes], marker: dict, tree: tuple[str, str] | None = None) -> str:
        target = os.path.join(self.store.build_dir, pid)
        if os.path.exists(target):
            shutil.rmtree(target)
        os.makedirs(target)
        for rel, content in files.items():
            path = os.path.join(target, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(content)
        if tree:
            _link_or_copy_tree(tree[0], os.path.join(target, tree[1]))
        with open(os.path.join(target, MARKER_FILE), "w", encoding="utf-8") as fh:
            json.dump(marker, fh, ensure_ascii=False, indent=2)
        return target

    def build_driver(self, info: dict, server: dict | None = None) -> dict:
        pid = info["productId"]
        if not valid_product_id(pid):
            raise BuildError(f"Ungültige Treiberpaket-ID: {pid}")
        name = f"Druckertreiber: {info['provider']} {info['infName']}"
        if info["driverVersion"]:
            name += f" ({info['driverVersion']})"
        driver_json = {
            "schema": 1,
            "productId": pid,
            "packageVersion": None,
            "toolVersion": __version__,
            "infName": info["infName"],
            "infPath": "driver\\" + info["infInBundle"],
            "catalogPath": ("driver\\" + info["catalogInBundle"]) if info["catalogInBundle"] else None,
            "infSha256": info["infSha256"],
            "provider": info["provider"],
            "driverVersion": info["driverVersion"],
            "driverDate": info["driverDate"],
        }
        install = _ins("Treiber", f"Installiere {name}", name, "Install-Driver.ps1", "driver.json", True,
                       "Druckertreiber konnte nicht installiert werden", timeout=1800)
        remove = _ins("Treiber", f"Entferne {name}", name, "Remove-Driver.ps1", "driver.json", False,
                      "Druckertreiber konnte nicht entfernt werden")
        scripts = _client_files(["Install-Driver.ps1", "Remove-Driver.ps1"])
        fields_base = [
            ("type", "localboot"),
            ("id", pid),
            ("name", name),
            ("description", f"Herstellertreiber für {info['modelCount']} Modell(e), z. B. {', '.join(info['sampleModels'])}"),
            ("advice", f"Erstellt mit {APP_NAME}. Wird automatisch mit den zugehörigen Druckerpaketen installiert."),
            ("version", _version_string(info["driverVersion"])),
        ]
        content_hash = _hash_payload({
            "kind": "driver",
            "control": fields_base,
            "json": driver_json,
            "ins": [install, remove],
            "scripts": {k: hashlib.sha256(v).hexdigest() for k, v in scripts.items()},
            "bundle": self.library.bundle_hash(info["libId"], info["bundleRel"]),
        })
        pv, needs_upload = self._package_version(pid, content_hash, server)
        driver_json["packageVersion"] = pv
        control = _control(fields_base + [
            ("packageVersion", str(pv)),
            ("setupScript", "install.ins"),
            ("uninstallScript", "remove.ins"),
        ])
        files = {
            "control": control.encode("utf-8"),
            "install.ins": install.encode("ascii"),
            "remove.ins": remove.encode("ascii"),
            "logo.png": logo("driver"),
            "client/driver.json": json.dumps(driver_json, ensure_ascii=False, indent=2).encode("utf-8"),
        }
        files.update({f"client/{k}": v for k, v in scripts.items()})
        marker = {"tool": APP_NAME, "toolVersion": __version__, "kind": "driver", "productId": pid,
                  "packageVersion": pv, "contentHash": content_hash,
                  "builtAt": _dt.datetime.now().isoformat(timespec="seconds")}
        path = self._write_package(pid, files, marker, tree=(info["bundleDir"], "driver"))
        return {"productId": pid, "kind": "driver", "name": name, "path": path,
                "packageVersion": pv, "needsUpload": needs_upload}

    def build_printer(self, printer: dict, server: dict | None = None) -> dict:
        """Baut Treiber- und Druckerpaket. server: {productId: {packageVersion, contentHash}} vom IServ."""
        server = server or {}
        errors = validate_printer(printer, self.library)
        if errors:
            raise BuildError(" ".join(errors))
        info = self.driver_info(printer)
        if info["productId"] == printer["id"]:
            raise BuildError("Paket-ID des Druckers ist identisch mit der des Treiberpakets.")
        driver_pkg = self.build_driver(info, server.get(info["productId"]))

        pid = printer["id"]
        pname = port_name(printer["protocol"], printer["address"], printer["portNumber"], printer["lprQueue"])
        printer_json = {
            "schema": 1,
            "productId": pid,
            "packageVersion": None,
            "toolVersion": __version__,
            "printer": {"name": printer["name"], "location": printer["location"], "comment": printer["comment"]},
            "port": {
                "name": pname,
                "protocol": printer["protocol"],
                "address": printer["address"],
                "portNumber": printer["portNumber"],
                "lprQueue": printer["lprQueue"],
                "lprByteCounting": printer["lprByteCounting"],
                "snmp": printer["snmp"],
                "snmpCommunity": printer["snmpCommunity"],
            },
            "driver": {
                "productId": info["productId"],
                "names": info["modelNames"],
                "infName": info["infName"],
                "infSha256": info["infSha256"],
            },
            "defaults": {
                "paperSize": printer["paperSize"] or None,
                "duplex": printer["duplex"] or None,
                "color": printer["color"],
            },
        }
        proto = f"RAW {printer['portNumber']}" if printer["protocol"] == "RAW" else f"LPR {printer['lprQueue']}"
        desc = f"{printer['driver']['model']} an {printer['address']} ({proto})"
        if printer["location"]:
            desc += f", Standort: {printer['location']}"
        name = f"Drucker: {printer['name']}"
        install = _ins("Drucker", f"Richte Drucker {printer['name']} ein", printer["name"], "Install-Printer.ps1",
                       "printer.json", False, "Drucker konnte nicht eingerichtet werden")
        remove = _ins("Drucker", f"Entferne Drucker {printer['name']}", printer["name"], "Remove-Printer.ps1",
                      "printer.json", False, "Drucker konnte nicht entfernt werden")
        scripts = _client_files(["Install-Printer.ps1", "Remove-Printer.ps1"])
        fields_base = [
            ("type", "localboot"),
            ("id", pid),
            ("name", name),
            ("description", desc),
            ("advice", f"Erstellt mit {APP_NAME}. Änderungen bitte nur in der Anwendung vornehmen."),
            ("version", "1.0"),
        ]
        content_hash = _hash_payload({
            "kind": "printer",
            "control": fields_base,
            "dependency": info["productId"],
            "json": printer_json,
            "ins": [install, remove],
            "scripts": {k: hashlib.sha256(v).hexdigest() for k, v in scripts.items()},
        })
        pv, needs_upload = self._package_version(pid, content_hash, server.get(pid))
        printer_json["packageVersion"] = pv
        control = _control(fields_base + [
            ("packageVersion", str(pv)),
            ("setupScript", "install.ins"),
            ("uninstallScript", "remove.ins"),
        ], dependencies=[info["productId"]])
        files = {
            "control": control.encode("utf-8"),
            "install.ins": install.encode("ascii"),
            "remove.ins": remove.encode("ascii"),
            "logo.png": logo("printer"),
            "client/printer.json": json.dumps(printer_json, ensure_ascii=False, indent=2).encode("utf-8"),
        }
        files.update({f"client/{k}": v for k, v in scripts.items()})
        marker = {"tool": APP_NAME, "toolVersion": __version__, "kind": "printer", "productId": pid,
                  "packageVersion": pv, "contentHash": content_hash, "driverPackage": info["productId"],
                  "builtAt": _dt.datetime.now().isoformat(timespec="seconds")}
        path = self._write_package(pid, files, marker)
        printer_pkg = {"productId": pid, "kind": "printer", "name": name, "path": path,
                       "packageVersion": pv, "needsUpload": needs_upload}
        return {"packages": [driver_pkg, printer_pkg], "driverPackage": driver_pkg["productId"],
                "printerPackage": pid}
