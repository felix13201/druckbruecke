"""Standorte (IServ-Server): Verwaltung, Verbindungsprüfung, Hostschlüssel, Rechner, Status."""

from __future__ import annotations

import json
import re
import sqlite3

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..auth import Principal, admin, current, get_core
from ..core import Core
from ..db import now
from ..iserv import SITE_HOST_RE, SSH_USER_RE, HostKeyUnknown, IServError, fetch_host_key
from ..security import ssh_fingerprint
from . import ApiError

router = APIRouter()
URL_RE = re.compile(r"^https?://[^\s/$.?#].[^\s]*$", re.IGNORECASE)


class SiteIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(22, ge=1, le=65535)
    sshUser: str = Field("root", max_length=32)
    sshKeyId: int | None = None
    webUrl: str = Field("", max_length=300)
    notes: str = Field("", max_length=4000)


class HostKeyIn(BaseModel):
    keyLine: str = Field(max_length=4000)


class ProbeIn(BaseModel):
    address: str = Field(max_length=253)
    port: int = Field(9100, ge=1, le=65535)


def site_out(row: dict, printer_count: int | None = None) -> dict:
    info = json.loads(row["last_check_info"]) if row.get("last_check_info") else None
    return {
        "id": row["id"], "name": row["name"], "host": row["host"], "port": row["port"], "sshUser": row["ssh_user"],
        "sshKeyId": row["ssh_key_id"], "hostKey": row["host_key"],
        "hostKeyFingerprint": ssh_fingerprint(row["host_key"]) if row["host_key"] else None,
        "webUrl": row["web_url"], "notes": row["notes"], "lastCheckAt": row["last_check_at"],
        "lastCheckOk": None if row["last_check_ok"] is None else bool(row["last_check_ok"]),
        "lastCheckInfo": info, "printerCount": printer_count, "createdAt": row["created_at"],
    }


def _validate(body: SiteIn, core: Core) -> dict:
    fields = {}
    if not SITE_HOST_RE.match(body.host.strip()):
        fields["host"] = "Hostname oder IP-Adresse ohne Protokoll und Pfad."
    if not SSH_USER_RE.match(body.sshUser.strip()):
        fields["sshUser"] = "Ungültiger Benutzername."
    if body.webUrl.strip() and not URL_RE.match(body.webUrl.strip()):
        fields["webUrl"] = "Bitte eine Adresse mit https:// angeben."
    if body.sshKeyId is not None and not core.db.one("SELECT id FROM ssh_keys WHERE id = ?", (body.sshKeyId,)):
        fields["sshKeyId"] = "Schlüssel nicht gefunden."
    if fields:
        raise ApiError("Bitte die markierten Felder prüfen.", fields=fields)
    return {"name": body.name.strip(), "host": body.host.strip(), "port": body.port, "ssh_user": body.sshUser.strip(),
            "ssh_key_id": body.sshKeyId, "web_url": body.webUrl.strip().rstrip("/"), "notes": body.notes.strip()}


@router.get("/sites")
def list_sites(principal: Principal = Depends(current), core: Core = Depends(get_core)):
    rows = core.db.all("SELECT s.*, (SELECT COUNT(*) FROM printers p WHERE p.site_id = s.id) AS printer_count "
                       "FROM sites s ORDER BY lower(s.name)")
    return {"sites": [site_out(r, r["printer_count"]) for r in rows]}


@router.post("/sites")
def create_site(body: SiteIn, principal: Principal = Depends(admin), core: Core = Depends(get_core)):
    data = _validate(body, core)
    if data["ssh_key_id"] is None:
        default = core.db.one("SELECT id FROM ssh_keys ORDER BY id LIMIT 1")
        data["ssh_key_id"] = default["id"] if default else None
    ts = now()
    try:
        site_id = core.db.execute(
            "INSERT INTO sites (name, host, port, ssh_user, ssh_key_id, web_url, notes, created_at, updated_at) "
            "VALUES (:name, :host, :port, :ssh_user, :ssh_key_id, :web_url, :notes, :ts, :ts)", {**data, "ts": ts})
    except sqlite3.IntegrityError:
        raise ApiError("Einen Standort mit diesem Namen gibt es bereits.", 409, {"name": "Bereits vergeben."})
    core.audit(principal.user, "site.create", "site", site_id, f"Standort {data['name']} ({data['host']}) angelegt",
               ip=principal.ip)
    return {"site": site_out(core.site(site_id), 0)}


@router.get("/sites/{site_id}")
def get_site(site_id: int, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    row = core.site(site_id)
    count = core.db.scalar("SELECT COUNT(*) FROM printers WHERE site_id = ?", (site_id,))
    return {"site": site_out(row, count)}


@router.put("/sites/{site_id}")
def update_site(site_id: int, body: SiteIn, principal: Principal = Depends(admin), core: Core = Depends(get_core)):
    old = core.site(site_id)
    data = _validate(body, core)
    reset_key = data["host"] != old["host"] or data["port"] != old["port"]
    try:
        core.db.execute(
            "UPDATE sites SET name = :name, host = :host, port = :port, ssh_user = :ssh_user, "
            "ssh_key_id = :ssh_key_id, web_url = :web_url, notes = :notes, updated_at = :ts"
            + (", host_key = NULL, last_check_ok = NULL" if reset_key else "") + " WHERE id = :id",
            {**data, "ts": now(), "id": site_id})
    except sqlite3.IntegrityError:
        raise ApiError("Einen Standort mit diesem Namen gibt es bereits.", 409, {"name": "Bereits vergeben."})
    core.audit(principal.user, "site.update", "site", site_id, f"Standort {data['name']} geändert"
               + (" (Hostschlüssel zurückgesetzt)" if reset_key else ""), ip=principal.ip)
    return get_site(site_id, principal, core)


@router.delete("/sites/{site_id}")
def delete_site(site_id: int, principal: Principal = Depends(admin), core: Core = Depends(get_core)):
    site = core.site(site_id)
    if core.db.scalar("SELECT COUNT(*) FROM printers WHERE site_id = ?", (site_id,)):
        raise ApiError("Der Standort hat noch Drucker. Bitte diese zuerst löschen.", 409)
    core.db.execute("DELETE FROM sites WHERE id = ?", (site_id,))
    core.audit(principal.user, "site.delete", "site", site_id, f"Standort {site['name']} gelöscht", ip=principal.ip)
    return {"ok": True}


@router.post("/sites/{site_id}/check")
def check_site(site_id: int, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    site = core.site(site_id)
    try:
        with core.site_client(site) as client:
            info = client.info()
    except HostKeyUnknown as exc:
        raise ApiError("Der Hostschlüssel dieses IServ muss einmalig bestätigt werden.", 409,
                       code="host_key_unknown", fields={"keyLine": exc.key_line, "fingerprint": exc.fingerprint})
    except IServError as exc:
        core.record_check(site_id, False, {"error": str(exc)})
        raise
    core.record_check(site_id, info["ready"], info)
    return {"site": site_out(core.site(site_id)), "info": info}


@router.get("/sites/{site_id}/host-key")
def peek_host_key(site_id: int, principal: Principal = Depends(admin), core: Core = Depends(get_core)):
    site = core.site(site_id)
    line = fetch_host_key(site["host"], site["port"])
    return {"keyLine": line, "fingerprint": ssh_fingerprint(line)}


@router.put("/sites/{site_id}/host-key")
def trust_host_key(site_id: int, body: HostKeyIn, principal: Principal = Depends(admin),
                   core: Core = Depends(get_core)):
    site = core.site(site_id)
    actual = fetch_host_key(site["host"], site["port"])
    if actual.split()[:2] != body.keyLine.split()[:2]:
        raise ApiError("Der Hostschlüssel hat sich zwischenzeitlich geändert. Bitte erneut prüfen.", 409)
    core.db.execute("UPDATE sites SET host_key = ?, updated_at = ? WHERE id = ?", (actual, now(), site_id))
    core.audit(principal.user, "site.hostkey", "site", site_id,
               f"Hostschlüssel von {site['name']} bestätigt ({ssh_fingerprint(actual)})", ip=principal.ip)
    return {"site": site_out(core.site(site_id))}


@router.delete("/sites/{site_id}/host-key")
def reset_host_key(site_id: int, principal: Principal = Depends(admin), core: Core = Depends(get_core)):
    site = core.site(site_id)
    core.db.execute("UPDATE sites SET host_key = NULL, updated_at = ? WHERE id = ?", (now(), site_id))
    core.audit(principal.user, "site.hostkey_reset", "site", site_id,
               f"Hostschlüssel von {site['name']} zurückgesetzt", ip=principal.ip)
    return {"site": site_out(core.site(site_id))}


@router.get("/sites/{site_id}/hosts")
def site_hosts(site_id: int, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    with core.site_client(core.site(site_id)) as client:
        return client.hosts()


@router.get("/sites/{site_id}/status")
def site_status(site_id: int, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    site = core.site(site_id)
    ids = core.site_product_ids(site_id)
    if not ids:
        return {"states": []}
    with core.site_client(site) as client:
        return {"states": client.status(ids)}


@router.post("/sites/{site_id}/probe")
def probe(site_id: int, body: ProbeIn, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    with core.site_client(core.site(site_id)) as client:
        result = client.probe(body.address.strip(), body.port)
    return {**result, "address": body.address.strip(), "port": body.port}


@router.post("/sites/{site_id}/deploy")
def deploy_all(site_id: int, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    site = core.site(site_id)
    job_id = core.job_deploy_site(site_id, principal.user)
    core.audit(principal.user, "site.deploy", "site", site_id, f"Hochladen aller Drucker von {site['name']} gestartet",
               {"job": job_id}, ip=principal.ip)
    return {"jobId": job_id}
