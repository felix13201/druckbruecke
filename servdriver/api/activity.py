"""Aufträge, Protokoll und Übersicht."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query, Request

from ..auth import Principal, current, get_core
from ..core import Core, job_row
from . import ApiError

router = APIRouter()

JOB_SELECT = ("SELECT j.*, coalesce(nullif(u.display_name, ''), u.username) AS created_by_name "
              "FROM jobs j LEFT JOIN users u ON u.id = j.created_by")


@router.get("/jobs")
def list_jobs(limit: int = Query(50, ge=1, le=500), printerId: int | None = None, siteId: int | None = None,
              principal: Principal = Depends(current), core: Core = Depends(get_core)):
    where, params = [], []
    if printerId:
        where.append("j.printer_id = ?")
        params.append(printerId)
    if siteId:
        where.append("j.site_id = ?")
        params.append(siteId)
    sql = JOB_SELECT + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY j.id DESC LIMIT ?"
    rows = core.db.all(sql, (*params, limit))
    return {"jobs": [job_row(r) for r in rows]}


@router.get("/jobs/{job_id}")
def get_job(job_id: int, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    row = core.db.one(JOB_SELECT + " WHERE j.id = ?", (job_id,))
    if not row:
        raise ApiError("Auftrag nicht gefunden.", 404)
    return {"job": job_row(row, with_log=True)}


@router.get("/audit")
def audit_log(limit: int = Query(100, ge=1, le=1000), before: int | None = None, q: str = "",
              principal: Principal = Depends(current), core: Core = Depends(get_core)):
    where, params = [], []
    if before:
        where.append("id < ?")
        params.append(before)
    if q.strip():
        where.append("(summary LIKE ? OR username LIKE ? OR action LIKE ?)")
        like = f"%{q.strip()}%"
        params += [like, like, like]
    sql = "SELECT * FROM audit_log" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?"
    rows = core.db.all(sql, (*params, limit))
    return {"entries": [{
        "id": r["id"], "at": r["at"], "username": r["username"], "action": r["action"],
        "targetType": r["target_type"], "targetId": r["target_id"], "summary": r["summary"],
        "details": json.loads(r["details"]) if r["details"] else None, "ip": r["ip"],
    } for r in rows]}


@router.get("/dashboard")
def dashboard(request: Request, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    db = core.db
    certificate = None
    tls = request.app.state.tls
    if tls is not None and principal.user["role"] == "admin":
        try:
            info = tls.info()
            certificate = {"generated": info["generated"], "daysLeft": info["daysLeft"]}
        except Exception:  # noqa: BLE001 – Hinweis ist optional
            certificate = None
    counts = {
        "sites": db.scalar("SELECT COUNT(*) FROM sites"),
        "printers": db.scalar("SELECT COUNT(*) FROM printers"),
        "drivers": db.scalar("SELECT COUNT(*) FROM drivers"),
        "jobsRunning": db.scalar("SELECT COUNT(*) FROM jobs WHERE status IN ('queued', 'running')"),
        "jobsFailed24h": db.scalar("SELECT COUNT(*) FROM jobs WHERE status = 'failed' "
                                   "AND created_at > strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now', '-1 day')"),
        "notUploaded": db.scalar(
            "SELECT COUNT(*) FROM printers p LEFT JOIN packages pk ON pk.site_id = p.site_id "
            "AND pk.product_id = p.product_id WHERE pk.uploaded_hash IS NULL OR pk.uploaded_hash != pk.content_hash"),
    }
    sites = db.all("SELECT id, name, host, last_check_at, last_check_ok, "
                   "(SELECT COUNT(*) FROM printers p WHERE p.site_id = sites.id) AS printers FROM sites "
                   "ORDER BY lower(name)")
    jobs = db.all(JOB_SELECT + " ORDER BY j.id DESC LIMIT 8")
    audit = db.all("SELECT id, at, username, summary FROM audit_log ORDER BY id DESC LIMIT 8")
    return {
        "counts": counts,
        "sites": [{"id": s["id"], "name": s["name"], "host": s["host"], "lastCheckAt": s["last_check_at"],
                   "lastCheckOk": None if s["last_check_ok"] is None else bool(s["last_check_ok"]),
                   "printerCount": s["printers"]} for s in sites],
        "jobs": [job_row(j) for j in jobs],
        "audit": audit,
        "certificate": certificate,
        "setupHints": {
            "noKeys": not db.scalar("SELECT COUNT(*) FROM ssh_keys"),
            "noSites": not counts["sites"],
            "noDrivers": not counts["drivers"],
        },
    }
