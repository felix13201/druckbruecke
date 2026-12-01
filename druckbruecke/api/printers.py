"""Drucker: anlegen, ändern, kopieren, verteilen, zuweisen, Status, löschen."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..auth import Principal, current, get_core
from ..builder import BuildError
from ..core import Core
from ..db import now
from ..iserv import HOST_RE
from ..printers import from_row, normalize, product_id_for, to_columns, validate
from ..text import valid_product_id
from . import ApiError
from .admin import read_settings

router = APIRouter()


class PrinterIn(BaseModel):
    siteId: int
    productId: str = Field("", max_length=128)
    name: str = Field(max_length=200)
    location: str = Field("", max_length=200)
    comment: str = Field("", max_length=500)
    driverId: str = Field(max_length=100)
    infPath: str = Field(max_length=500)
    model: str = Field(max_length=300)
    address: str = Field(max_length=253)
    # Nicht gesendete Felder übernehmen die Voreinstellungen (Verwaltung › Einstellungen)
    protocol: str | None = None
    portNumber: int | None = None
    lprQueue: str = Field("", max_length=64)
    lprByteCounting: bool = False
    snmp: bool | None = None
    snmpCommunity: str | None = Field(None, max_length=64)
    paperSize: str | None = None
    duplex: str | None = None
    color: bool | None = None


class SuggestIn(BaseModel):
    siteId: int
    name: str = Field(max_length=200)


class DuplicateIn(BaseModel):
    siteId: int
    name: str = Field("", max_length=200)


class AssignIn(BaseModel):
    hosts: list[str] = Field(min_length=1, max_length=2000)
    apply: bool = False


def _defaults(core: Core) -> dict:
    s = read_settings(core)
    return {k: s[k] for k in ("protocol", "portNumber", "snmp", "snmpCommunity", "paperSize", "duplex", "color")}


def _inf_meta(core: Core, p: dict) -> dict | None:
    try:
        return core.library.inf(p["driverId"], p["infPath"])
    except KeyError:
        return None


def _unique_product_id(core: Core, site_id: int, base: str, exclude: int | None = None) -> str:
    candidate, n = base, 2
    while core.db.scalar("SELECT COUNT(*) FROM printers WHERE site_id = ? AND product_id = ? AND id != ?",
                         (site_id, candidate, exclude or 0)):
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def _check(core: Core, p: dict, printer_id: int | None = None) -> None:
    core.site(p["siteId"])
    errors = validate(p, _inf_meta(core, p))
    prefix = read_settings(core)["driverPrefix"]
    if p["productId"].startswith(prefix) and prefix:
        errors["productId"] = f"Die Paket-ID darf nicht mit dem Treiberpräfix „{prefix}“ beginnen."
    if core.db.scalar("SELECT COUNT(*) FROM printers WHERE site_id = ? AND product_id = ? AND id != ?",
                      (p["siteId"], p["productId"], printer_id or 0)):
        errors["productId"] = "Diese Paket-ID ist an diesem Standort bereits vergeben."
    if core.db.scalar("SELECT COUNT(*) FROM printers WHERE site_id = ? AND lower(name) = lower(?) AND id != ?",
                      (p["siteId"], p["name"], printer_id or 0)):
        errors["name"] = "Einen Drucker mit diesem Namen gibt es an diesem Standort bereits."
    if errors:
        raise ApiError("Bitte die markierten Felder prüfen.", fields=errors)


def _detail(core: Core, printer_id: int) -> dict:
    p = core.printer(printer_id)
    site = core.site(p["siteId"])
    return {**p, **core.printer_extra(p), "siteName": site["name"]}


@router.get("/printers")
def list_printers(siteId: int | None = None, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    sql = ("SELECT p.*, s.name AS site_name, "
           "(SELECT pk.package_version FROM packages pk WHERE pk.site_id = p.site_id AND pk.product_id = p.product_id) AS pv, "
           "(SELECT pk.uploaded_hash IS NOT NULL AND pk.uploaded_hash = pk.content_hash FROM packages pk "
           " WHERE pk.site_id = p.site_id AND pk.product_id = p.product_id) AS up "
           "FROM printers p JOIN sites s ON s.id = p.site_id")
    params: tuple = ()
    if siteId:
        sql += " WHERE p.site_id = ?"
        params = (siteId,)
    sql += " ORDER BY lower(s.name), lower(p.name)"
    out = []
    for row in core.db.all(sql, params):
        p = from_row(row)
        p.update({"siteName": row["site_name"], "packageVersion": row["pv"], "uploadedCurrent": bool(row["up"])})
        out.append(p)
    return {"printers": out}


@router.post("/printers/suggest-id")
def suggest_id(body: SuggestIn, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    base = product_id_for(read_settings(core)["printerPrefix"], body.name) or read_settings(core)["printerPrefix"].strip("-")
    return {"productId": _unique_product_id(core, body.siteId, base)}


@router.post("/printers")
def create_printer(body: PrinterIn, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    p = normalize(body.model_dump(exclude_unset=True), _defaults(core))
    if not p["productId"]:
        p["productId"] = _unique_product_id(core, p["siteId"],
                                            product_id_for(read_settings(core)["printerPrefix"], p["name"]))
    _check(core, p)
    ts = now()
    cols = to_columns(p)
    cols.update({"created_at": ts, "updated_at": ts, "created_by": principal.user["id"],
                 "updated_by": principal.user["id"]})
    try:
        printer_id = core.db.execute(
            f"INSERT INTO printers ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", cols)
    except sqlite3.IntegrityError:
        raise ApiError("Name oder Paket-ID sind an diesem Standort bereits vergeben.", 409)
    core.audit(principal.user, "printer.create", "printer", printer_id,
               f"Drucker {p['name']} ({p['address']}) angelegt", {"model": p["model"]}, ip=principal.ip)
    return {"printer": _detail(core, printer_id)}


@router.get("/printers/{printer_id}")
def get_printer(printer_id: int, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    return {"printer": _detail(core, printer_id)}


@router.put("/printers/{printer_id}")
def update_printer(printer_id: int, body: PrinterIn, principal: Principal = Depends(current),
                   core: Core = Depends(get_core)):
    old = core.printer(printer_id)
    p = normalize(body.model_dump(exclude_unset=True), _defaults(core))
    built = core.db.scalar("SELECT COUNT(*) FROM packages WHERE site_id = ? AND product_id = ?",
                           (old["siteId"], old["productId"]))
    if p["siteId"] != old["siteId"]:
        raise ApiError("Der Standort eines Druckers kann nicht geändert werden. Bitte „Kopieren“ verwenden.")
    if not p["productId"]:
        p["productId"] = old["productId"]
    if built and p["productId"] != old["productId"]:
        raise ApiError("Die Paket-ID kann nach dem ersten Hochladen nicht mehr geändert werden.",
                       fields={"productId": "Bereits verwendet."})
    _check(core, p, printer_id)
    cols = to_columns(p)
    cols.update({"updated_at": now(), "updated_by": principal.user["id"], "id": printer_id})
    assignments = ", ".join(f"{c} = :{c}" for c in cols if c != "id")
    core.db.execute(f"UPDATE printers SET {assignments} WHERE id = :id", cols)
    changed = sorted(k for k in p if k in old and p[k] != old[k])
    core.audit(principal.user, "printer.update", "printer", printer_id,
               f"Drucker {p['name']} geändert", {"fields": changed}, ip=principal.ip)
    return {"printer": _detail(core, printer_id)}


@router.post("/printers/{printer_id}/duplicate")
def duplicate_printer(printer_id: int, body: DuplicateIn, principal: Principal = Depends(current),
                      core: Core = Depends(get_core)):
    src = core.printer(printer_id)
    core.site(body.siteId)
    name = body.name.strip() or src["name"]
    if body.siteId == src["siteId"] and name.lower() == src["name"].lower():
        name = f"{src['name']} (Kopie)"
    p = {**src, "siteId": body.siteId, "name": name}
    p["productId"] = _unique_product_id(core, body.siteId, product_id_for(read_settings(core)["printerPrefix"], name))
    _check(core, p)
    ts = now()
    cols = to_columns(p)
    cols.update({"created_at": ts, "updated_at": ts, "created_by": principal.user["id"],
                 "updated_by": principal.user["id"]})
    new_id = core.db.execute(f"INSERT INTO printers ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})",
                             cols)
    core.audit(principal.user, "printer.duplicate", "printer", new_id,
               f"Drucker {src['name']} kopiert als {name}", {"source": printer_id}, ip=principal.ip)
    return {"printer": _detail(core, new_id)}


@router.post("/printers/{printer_id}/deploy")
def deploy(printer_id: int, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    p = core.printer(printer_id)
    job_id = core.job_deploy(printer_id, principal.user)
    core.audit(principal.user, "printer.deploy", "printer", printer_id, f"Hochladen von {p['name']} gestartet",
               {"job": job_id}, ip=principal.ip)
    return {"jobId": job_id}


def _assign(core: Core, principal: Principal, printer_id: int, body: AssignIn, remove: bool) -> dict:
    p = core.printer(printer_id)
    hosts = sorted({h.strip() for h in body.hosts if h.strip()})
    bad = [h for h in hosts if not HOST_RE.match(h)]
    if bad or not hosts:
        raise ApiError(f"Ungültige Rechnernamen: {', '.join(bad) or '–'}")
    job_id = core.job_assign(printer_id, hosts, body.apply, remove, principal.user)
    action = "printer.unassign" if remove else "printer.assign"
    verb = "entfernt von" if remove else "zugewiesen an"
    core.audit(principal.user, action, "printer", printer_id, f"{p['name']} {verb} {len(hosts)} Rechner(n)",
               {"hosts": hosts, "apply": body.apply, "job": job_id}, ip=principal.ip)
    return {"jobId": job_id}


@router.post("/printers/{printer_id}/assign")
def assign(printer_id: int, body: AssignIn, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    return _assign(core, principal, printer_id, body, remove=False)


@router.post("/printers/{printer_id}/unassign")
def unassign(printer_id: int, body: AssignIn, principal: Principal = Depends(current),
             core: Core = Depends(get_core)):
    return _assign(core, principal, printer_id, body, remove=True)


@router.get("/printers/{printer_id}/status")
def printer_status(printer_id: int, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    p = core.printer(printer_id)
    ids = [p["productId"]]
    extra = core.printer_extra(p)
    if extra["driverPackage"]:
        ids.append(extra["driverPackage"])
    with core.site_client(core.site(p["siteId"])) as client:
        return {"states": client.status(ids), "printerPackage": p["productId"],
                "driverPackage": extra["driverPackage"]}


@router.delete("/printers/{printer_id}")
def delete_printer(printer_id: int, force: bool = False, principal: Principal = Depends(current),
                   core: Core = Depends(get_core)):
    p = core.printer(printer_id)
    uploaded = core.db.scalar("SELECT COUNT(*) FROM packages WHERE site_id = ? AND uploaded_at IS NOT NULL "
                              "AND product_id = ?", (p["siteId"], p["productId"]))
    if not uploaded:
        core.db.execute("DELETE FROM packages WHERE site_id = ? AND product_id = ?", (p["siteId"], p["productId"]))
        core.db.execute("DELETE FROM printers WHERE id = ?", (printer_id,))
        core.audit(principal.user, "printer.delete", "printer", printer_id, f"Drucker {p['name']} gelöscht",
                   ip=principal.ip)
        return {"deleted": True}
    job_id = core.job_delete_printer(printer_id, principal.user, force=force)
    core.audit(principal.user, "printer.delete", "printer", printer_id,
               f"Löschen von {p['name']} (inkl. Paket auf dem IServ) gestartet", {"job": job_id}, ip=principal.ip)
    return {"jobId": job_id}


@router.get("/printers/{printer_id}/packages.zip")
def download_packages(printer_id: int, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    """Pakete lokal erzeugen und als ZIP liefern (für das Einspielen von Hand)."""
    p = core.printer(printer_id)
    try:
        result = core.builder.build(p)
    except BuildError as exc:
        raise ApiError(str(exc))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for pkg in result["packages"]:
            root = Path(pkg["path"])
            for f in sorted(root.rglob("*")):
                if f.is_file():
                    zf.write(f, f"{root.name}/{f.relative_to(root).as_posix()}")
    buf.seek(0)
    core.audit(principal.user, "printer.download", "printer", printer_id, f"Pakete von {p['name']} heruntergeladen",
               ip=principal.ip)
    filename = f"{p['productId']}.zip" if valid_product_id(p["productId"]) else "pakete.zip"
    return StreamingResponse(buf, media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})
