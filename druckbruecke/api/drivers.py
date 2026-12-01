"""Treiberbibliothek: hochladen, ansehen, umbenennen, löschen."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..auth import Principal, current, get_core
from ..core import Core
from ..library import find_7zip
from . import ApiError

router = APIRouter()


class DriverPatch(BaseModel):
    label: str = Field(min_length=1, max_length=120)


@router.get("/drivers")
def list_drivers(principal: Principal = Depends(current), core: Core = Depends(get_core)):
    return {"drivers": core.library.list(), "sevenZip": bool(find_7zip())}


@router.post("/drivers/upload")
async def upload_driver(request: Request, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    filename = Path(unquote(request.headers.get("x-filename") or "treiber.zip")).name
    limit = core.settings.max_upload_mb * 1024 * 1024
    length = int(request.headers.get("content-length") or 0)
    if length > limit:
        raise ApiError(f"Die Datei ist größer als {core.settings.max_upload_mb} MB.", 413)
    fd, tmp_name = tempfile.mkstemp(prefix="upload-", suffix=Path(filename).suffix, dir=core.settings.tmp_dir)
    received = 0
    try:
        with os.fdopen(fd, "wb") as out:
            async for chunk in request.stream():
                received += len(chunk)
                if received > limit:
                    raise ApiError(f"Die Datei ist größer als {core.settings.max_upload_mb} MB.", 413)
                out.write(chunk)
        if received == 0:
            raise ApiError("Leere Datei.")
        # Entpacken und Auswerten blockiert – im Thread-Pool ausführen
        from starlette.concurrency import run_in_threadpool

        driver = await run_in_threadpool(core.library.import_archive, Path(tmp_name), filename, principal.user["id"])
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
    core.audit(principal.user, "driver.import", "driver", driver["id"],
               f"Treiber {driver['label']} importiert ({driver['modelCount']} Modelle)", ip=principal.ip)
    return {"driver": driver}


@router.get("/drivers/{driver_id}")
def get_driver(driver_id: str, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    try:
        driver = core.library.get(driver_id)
    except KeyError:
        raise ApiError("Treiber nicht gefunden.", 404)
    rows = core.db.all("SELECT p.id, p.name, p.model, s.name AS site FROM printers p JOIN sites s ON s.id = p.site_id "
                       "WHERE p.driver_id = ? ORDER BY lower(s.name), lower(p.name)", (driver_id,))
    driver["printers"] = rows
    return {"driver": driver}


@router.patch("/drivers/{driver_id}")
def rename_driver(driver_id: str, body: DriverPatch, principal: Principal = Depends(current),
                  core: Core = Depends(get_core)):
    try:
        core.library.rename(driver_id, body.label.strip())
    except KeyError:
        raise ApiError("Treiber nicht gefunden.", 404)
    core.audit(principal.user, "driver.rename", "driver", driver_id, f"Treiber umbenannt in {body.label.strip()}",
               ip=principal.ip)
    return {"driver": core.library.get(driver_id)}


@router.delete("/drivers/{driver_id}")
def delete_driver(driver_id: str, principal: Principal = Depends(current), core: Core = Depends(get_core)):
    try:
        label = core.library.get(driver_id)["label"]
        core.library.delete(driver_id)
    except KeyError:
        raise ApiError("Treiber nicht gefunden.", 404)
    core.audit(principal.user, "driver.delete", "driver", driver_id, f"Treiber {label} gelöscht", ip=principal.ip)
    return {"ok": True}
