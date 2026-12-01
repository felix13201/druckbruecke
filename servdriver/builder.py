"""Erzeugt IServ-Softwareverteilungspakete (opsi-Format) für Treiber und Drucker.

Je Drucker zwei gewöhnliche localboot-Produkte unter /srv/deploy/install/<id>:

Treiberpaket  <präfix><hersteller>-<inf>   Treiberdateien -> Windows-Treiberspeicher (pnputil)
Druckerpaket  <präfix><druckername>        Druckertreiber (Modell), TCP/IP-Anschluss, Drucker;
                                            hängt per [ProductDependency] vom Treiberpaket ab.

Die Paketversion steigt nur, wenn sich der Inhalt ändert. IServ installiert geänderte Pakete dann
auf allen Rechnern neu, auf denen sie installiert sind.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from typing import Callable

from . import APP_NAME, APP_SLUG, __version__
from .db import Database, now
from .library import DriverLibrary, sha256_file
from .pngicon import logo
from .printers import port_name, validate
from .text import ascii_text, slugify, valid_product_id

MARKER_FILE = f".{APP_SLUG}"
RESULT_FLAG = "ergebnis.ok"  # schreibt das PowerShell-Skript nur bei Erfolg
CLIENT_SRC = Path(__file__).resolve().parent / "client"
CLIENT_COMMON = ["PrinterDeploy.psm1"]
DEFAULT_PREFIXES = {"printer": "drucker-", "driver": "druckertreiber-"}


class BuildError(Exception):
    pass


def driver_product_id(prefix: str, provider: str, inf_name: str) -> str:
    stem = os.path.splitext(inf_name)[0]
    parts = [slugify(provider, 24), slugify(stem, 40)]
    return (prefix + "-".join(p for p in parts if p)).strip("-.")


def _control(fields: list[tuple[str, str]], dependencies: list[str] = ()) -> str:
    """control-Datei (UTF-8 ohne BOM, LF) nach den Regeln des IServ-Parsers."""
    lines = ["[Product]"]
    for key, value in fields:
        value = " ".join(str(value).replace("\r", " ").replace("\n", " ").split())
        lines.append(f"{key}: {value}")
    for dep in dependencies:
        lines += ["", "[ProductDependency]", "action: setup", f"requiredProduct: {dep}",
                  "requiredStatus: installed", "requirementType: before"]
    return "\n".join(lines) + "\n"


def _ins(kind: str, message: str, bitmap_label: str, script: str, config: str, copy_driver: bool,
         fatal_text: str, timeout: int = 900) -> str:
    """opsi-script-Datei (nur ASCII). Kopiert die Dateien lokal und startet 64-Bit-PowerShell.

    Erfolg = Erfolgsdatei vorhanden (nicht nur Exit-Code 0): Läuft PowerShell in die Zeitgrenze,
    ist der Exit-Code nicht verlässlich, die Erfolgsdatei fehlt dann aber sicher.
    """
    work = r"%opsiTmpDir%\%installingProdName%"
    log = rf"%opsiLogDir%\{APP_SLUG}_%installingProdName%.log"
    copy_lines = [f'delete -sf "{work}\\"', f'copy -s "%ScriptPath%\\client\\*.*" "{work}\\"']
    if copy_driver:
        copy_lines.append(f'copy -s "%ScriptPath%\\driver\\*.*" "{work}\\driver\\"')
    label = ascii_text(bitmap_label).replace('"', "'")[:60]
    text = f"""; Erzeugt von {ascii_text(APP_NAME)} {__version__} ({kind}) - bitte nicht von Hand bearbeiten.
[Initial]
Message={ascii_text(message)}
DefVar $ExitCode$

[Actions]
ShowBitmap "%ScriptPath%\\logo.png" "{label}"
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
    text.encode("ascii")  # opsi-script-Dateien bleiben ASCII
    return text


def _version_string(v: str) -> str:
    v = re.sub(r"[^0-9A-Za-z.]+", ".", v or "").strip(".")
    return v or "1.0"


def _hash_payload(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _client_files(names: list[str]) -> dict[str, bytes]:
    return {n: (CLIENT_SRC / n).read_bytes() for n in CLIENT_COMMON + names}


def _link_or_copy_tree(src: Path, dst: Path) -> None:
    def copy(s, d):
        try:
            os.link(s, d)
        except OSError:
            shutil.copy2(s, d)

    shutil.copytree(src, dst, copy_function=copy)


class PackageBuilder:
    def __init__(self, db: Database, library: DriverLibrary, build_dir: Path):
        self.db = db
        self.library = library
        self.build_dir = build_dir

    def prefixes(self) -> dict:
        return {**DEFAULT_PREFIXES, **(self.db.get_setting("prefixes", {}) or {})}

    # ------------------------------------------------------------------ Treiberangaben
    def driver_info(self, printer: dict) -> dict:
        inf_meta = self.library.inf(printer["driverId"], printer["infPath"])
        files_dir = self.library.files_dir(printer["driverId"])
        bundle_rel = self.library.bundle_root(printer["driverId"], printer["infPath"])
        inf_in_bundle = os.path.relpath(printer["infPath"], bundle_rel or ".").replace("/", "\\")
        model = next((m for m in inf_meta["models"] if m["name"] == printer["model"]), None)
        if model is None:
            raise BuildError("Das Modell gibt es im gewählten Treiber nicht.")
        names = [model["name"]]
        if model.get("nameDe") and model["nameDe"] != model["name"]:
            names.insert(0, model["nameDe"])
        catalog = self.library.catalog_file(printer["driverId"], printer["infPath"])
        catalog_in_bundle = None
        if catalog:
            catalog_rel = catalog.relative_to(files_dir).as_posix()
            catalog_in_bundle = os.path.relpath(catalog_rel, bundle_rel or ".").replace("/", "\\")
        return {
            "productId": driver_product_id(self.prefixes()["driver"], inf_meta["provider"], inf_meta["infName"]),
            "driverId": printer["driverId"],
            "infRel": printer["infPath"],
            "bundleRel": bundle_rel,
            "bundleDir": files_dir / bundle_rel if bundle_rel else files_dir,
            "infInBundle": inf_in_bundle,
            "catalogInBundle": catalog_in_bundle,
            "infName": inf_meta["infName"],
            "infSha256": sha256_file(files_dir / printer["infPath"]),
            "provider": inf_meta["provider"],
            "driverVersion": inf_meta["driverVersion"],
            "driverDate": inf_meta["driverDate"],
            "modelNames": names,
            "modelCount": inf_meta["modelCount"],
            "sampleModels": [m["name"] for m in inf_meta["models"][:3]],
            "signer": inf_meta.get("signer"),
        }

    # ------------------------------------------------------------------ Paketstände
    def _package_version(self, site_id: int, pid: str, kind: str, content_hash: str,
                         server: dict | None) -> tuple[int, bool]:
        """Liefert (packageVersion, Upload nötig) und speichert den Stand."""
        state = self.db.one("SELECT * FROM packages WHERE site_id = ? AND product_id = ?", (site_id, pid))
        if server and server.get("contentHash") == content_hash:
            pv, needs_upload = int(server.get("packageVersion") or 1), False
        else:
            if state and state["content_hash"] == content_hash:
                pv = int(state["package_version"])
            else:
                pv = int(state["package_version"]) + 1 if state else 1
            if server and int(server.get("packageVersion") or 0) >= pv:
                pv = int(server["packageVersion"]) + 1
            needs_upload = True
        self.db.execute(
            "INSERT INTO packages (site_id, product_id, kind, package_version, content_hash, built_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(site_id, product_id) DO UPDATE SET kind = excluded.kind, "
            "package_version = excluded.package_version, content_hash = excluded.content_hash, "
            "built_at = excluded.built_at",
            (site_id, pid, kind, pv, content_hash, now()))
        return pv, needs_upload

    def _write_package(self, site_id: int, pid: str, files: dict[str, bytes], marker: dict,
                       tree: tuple[Path, str] | None = None) -> Path:
        target = self.build_dir / str(site_id) / pid
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        for rel, content in files.items():
            path = target.joinpath(*rel.split("/"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        if tree:
            _link_or_copy_tree(tree[0], target / tree[1])
        (target / MARKER_FILE).write_text(json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8")
        return target

    # ------------------------------------------------------------------ Treiberpaket
    def build_driver(self, site_id: int, info: dict, server: dict | None = None) -> dict:
        pid = info["productId"]
        if not valid_product_id(pid):
            raise BuildError(f"Ungültige Treiberpaket-ID: {pid}")
        name = f"Druckertreiber: {info['provider']} {info['infName']}"
        if info["driverVersion"]:
            name += f" ({info['driverVersion']})"
        driver_json = {
            "schema": 1, "productId": pid, "packageVersion": None, "toolVersion": __version__,
            "infName": info["infName"], "infPath": "driver\\" + info["infInBundle"],
            "catalogPath": ("driver\\" + info["catalogInBundle"]) if info["catalogInBundle"] else None,
            "infSha256": info["infSha256"], "provider": info["provider"],
            "driverVersion": info["driverVersion"], "driverDate": info["driverDate"],
        }
        install = _ins("Treiber", f"Installiere {name}", name, "Install-Driver.ps1", "driver.json", True,
                       "Druckertreiber konnte nicht installiert werden", timeout=1800)
        remove = _ins("Treiber", f"Entferne {name}", name, "Remove-Driver.ps1", "driver.json", False,
                      "Druckertreiber konnte nicht entfernt werden")
        scripts = _client_files(["Install-Driver.ps1", "Remove-Driver.ps1"])
        models = ", ".join(info["sampleModels"])
        fields = [
            ("type", "localboot"), ("id", pid), ("name", name),
            ("description", f"Herstellertreiber für {info['modelCount']} Modell(e), z. B. {models}"),
            ("advice", f"Erstellt mit {APP_NAME}. Wird automatisch mit den zugehörigen Druckerpaketen installiert."),
            ("version", _version_string(info["driverVersion"])),
        ]
        content_hash = _hash_payload({
            "kind": "driver", "control": fields, "json": driver_json, "ins": [install, remove],
            "scripts": {k: hashlib.sha256(v).hexdigest() for k, v in scripts.items()},
            "bundle": self.library.bundle_hash(info["driverId"], info["bundleRel"]),
        })
        pv, needs_upload = self._package_version(site_id, pid, "driver", content_hash, server)
        driver_json["packageVersion"] = pv
        files = {
            "control": _control(fields + [("packageVersion", str(pv)), ("setupScript", "install.ins"),
                                          ("uninstallScript", "remove.ins")]).encode("utf-8"),
            "install.ins": install.encode("ascii"),
            "remove.ins": remove.encode("ascii"),
            "logo.png": logo("driver"),
            "client/driver.json": json.dumps(driver_json, ensure_ascii=False, indent=2).encode("utf-8"),
            **{f"client/{k}": v for k, v in scripts.items()},
        }
        marker = {"tool": APP_NAME, "toolVersion": __version__, "kind": "driver", "productId": pid,
                  "packageVersion": pv, "contentHash": content_hash, "builtAt": now()}
        path = self._write_package(site_id, pid, files, marker, tree=(info["bundleDir"], "driver"))
        return {"productId": pid, "kind": "driver", "name": name, "path": str(path), "packageVersion": pv,
                "needsUpload": needs_upload, "contentHash": content_hash}

    # ------------------------------------------------------------------ Druckerpaket
    def build(self, printer: dict, server: dict | None = None,
              log: Callable[[str], None] = lambda _m: None) -> dict:
        """Baut Treiber- und Druckerpaket. server: {productId: Markierung vom IServ}."""
        server = server or {}
        site_id = int(printer["siteId"])
        try:
            inf_meta = self.library.inf(printer["driverId"], printer["infPath"])
        except KeyError:
            inf_meta = None
        errors = validate(printer, inf_meta)
        if errors:
            raise BuildError(" ".join(errors.values()))
        info = self.driver_info(printer)
        if info["productId"] == printer["productId"]:
            raise BuildError("Die Paket-ID des Druckers ist identisch mit der des Treiberpakets.")
        log(f"Baue Treiberpaket {info['productId']} …")
        driver_pkg = self.build_driver(site_id, info, server.get(info["productId"]))

        pid = printer["productId"]
        log(f"Baue Druckerpaket {pid} …")
        pname = port_name(printer["protocol"], printer["address"], printer["portNumber"], printer["lprQueue"])
        printer_json = {
            "schema": 1, "productId": pid, "packageVersion": None, "toolVersion": __version__,
            "printer": {"name": printer["name"], "location": printer["location"], "comment": printer["comment"]},
            "port": {
                "name": pname, "protocol": printer["protocol"], "address": printer["address"],
                "portNumber": printer["portNumber"], "lprQueue": printer["lprQueue"],
                "lprByteCounting": printer["lprByteCounting"], "snmp": printer["snmp"],
                "snmpCommunity": printer["snmpCommunity"],
            },
            "driver": {"productId": info["productId"], "names": info["modelNames"], "infName": info["infName"],
                       "infSha256": info["infSha256"]},
            "defaults": {"paperSize": printer["paperSize"] or None, "duplex": printer["duplex"] or None,
                         "color": printer["color"]},
        }
        proto = f"RAW {printer['portNumber']}" if printer["protocol"] == "RAW" else f"LPR {printer['lprQueue']}"
        desc = f"{printer['model']} an {printer['address']} ({proto})"
        if printer["location"]:
            desc += f", Standort: {printer['location']}"
        name = f"Drucker: {printer['name']}"
        install = _ins("Drucker", f"Richte Drucker {printer['name']} ein", printer["name"], "Install-Printer.ps1",
                       "printer.json", False, "Drucker konnte nicht eingerichtet werden")
        remove = _ins("Drucker", f"Entferne Drucker {printer['name']}", printer["name"], "Remove-Printer.ps1",
                      "printer.json", False, "Drucker konnte nicht entfernt werden")
        scripts = _client_files(["Install-Printer.ps1", "Remove-Printer.ps1"])
        fields = [
            ("type", "localboot"), ("id", pid), ("name", name), ("description", desc),
            ("advice", f"Erstellt mit {APP_NAME}. Änderungen bitte nur dort vornehmen."),
            ("version", "1.0"),
        ]
        content_hash = _hash_payload({
            "kind": "printer", "control": fields, "dependency": info["productId"], "json": printer_json,
            "ins": [install, remove], "scripts": {k: hashlib.sha256(v).hexdigest() for k, v in scripts.items()},
        })
        pv, needs_upload = self._package_version(site_id, pid, "printer", content_hash, server.get(pid))
        printer_json["packageVersion"] = pv
        files = {
            "control": _control(fields + [("packageVersion", str(pv)), ("setupScript", "install.ins"),
                                          ("uninstallScript", "remove.ins")],
                                dependencies=[info["productId"]]).encode("utf-8"),
            "install.ins": install.encode("ascii"),
            "remove.ins": remove.encode("ascii"),
            "logo.png": logo("printer"),
            "client/printer.json": json.dumps(printer_json, ensure_ascii=False, indent=2).encode("utf-8"),
            **{f"client/{k}": v for k, v in scripts.items()},
        }
        marker = {"tool": APP_NAME, "toolVersion": __version__, "kind": "printer", "productId": pid,
                  "packageVersion": pv, "contentHash": content_hash, "driverPackage": info["productId"],
                  "builtAt": now()}
        path = self._write_package(site_id, pid, files, marker)
        printer_pkg = {"productId": pid, "kind": "printer", "name": name, "path": str(path), "packageVersion": pv,
                       "needsUpload": needs_upload, "contentHash": content_hash}
        return {"packages": [driver_pkg, printer_pkg], "driverPackage": driver_pkg["productId"],
                "printerPackage": pid}
