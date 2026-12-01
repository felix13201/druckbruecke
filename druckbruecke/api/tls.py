"""HTTPS-Zertifikat: anzeigen, eigenes hochladen (PEM oder PFX), selbst erzeugtes erneuern."""

from __future__ import annotations

import base64
import binascii
from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..auth import Principal, admin, get_core
from ..core import Core
from ..tls import TlsManager, validate_pair, validate_pfx
from . import ApiError

router = APIRouter()


class CertificateIn(BaseModel):
    format: Literal["pem", "pfx"]
    certificate: str = Field("", max_length=200_000)  # PEM-Text (Zertifikat samt Zwischenzertifikaten)
    privateKey: str = Field("", max_length=50_000)  # PEM-Text
    pfx: str = Field("", max_length=400_000)  # Base64
    password: str = Field("", max_length=300)


def _manager(request: Request) -> TlsManager:
    tls = request.app.state.tls
    if tls is None:
        raise ApiError("HTTPS wird nicht von der Druckbrücke selbst bereitgestellt, sondern von einem Reverse Proxy. "
                       "Das Zertifikat wird dort verwaltet.", 409, code="tls_external")
    return tls


@router.get("/tls")
def tls_status(request: Request, principal: Principal = Depends(admin)):
    tls = request.app.state.tls
    if tls is None:
        return {"mode": "external", "certificate": None}
    return {"mode": "builtin", "certificate": tls.info()}


@router.post("/tls")
def upload_certificate(body: CertificateIn, request: Request, principal: Principal = Depends(admin),
                       core: Core = Depends(get_core)):
    tls = _manager(request)
    if body.format == "pfx":
        try:
            data = base64.b64decode(body.pfx, validate=True)
        except (binascii.Error, ValueError):
            raise ApiError("Die PFX-Datei konnte nicht gelesen werden.", fields={"pfx": "Ungültige Datei."})
        if not data:
            raise ApiError("Bitte eine PFX-Datei auswählen.", fields={"pfx": "Fehlt."})
        cert_pem, key_pem = validate_pfx(data, body.password or None)
    else:
        if not body.certificate.strip() or not body.privateKey.strip():
            raise ApiError("Bitte Zertifikat und privaten Schlüssel angeben.",
                           fields={k: "Fehlt." for k, v in (("certificate", body.certificate),
                                                            ("privateKey", body.privateKey)) if not v.strip()})
        cert_pem, key_pem = validate_pair(body.certificate.encode("utf-8"), body.privateKey.encode("utf-8"),
                                          body.password or None)
    info = tls.install(cert_pem, key_pem)
    core.audit(principal.user, "tls.upload", "tls", "",
               f"HTTPS-Zertifikat für {info['subject']} hinterlegt (gültig bis {info['notAfter'][:10]})",
               {"fingerprint": info["fingerprint"], "issuer": info["issuer"]}, ip=principal.ip)
    return {"mode": "builtin", "certificate": info}


@router.post("/tls/self-signed")
def regenerate(request: Request, principal: Principal = Depends(admin), core: Core = Depends(get_core)):
    tls = _manager(request)
    info = tls.regenerate()
    core.audit(principal.user, "tls.self_signed", "tls", "", "Selbst signiertes HTTPS-Zertifikat neu erzeugt",
               {"fingerprint": info["fingerprint"]}, ip=principal.ip)
    return {"mode": "builtin", "certificate": info}


@router.get("/tls/certificate.pem")
def download_certificate(request: Request, principal: Principal = Depends(admin)):
    tls = _manager(request)
    return Response(tls.certificate_pem(), media_type="application/x-pem-file",
                    headers={"Content-Disposition": 'attachment; filename="druckbruecke.pem"'})
