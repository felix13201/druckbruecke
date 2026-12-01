"""Auswertung von Treiber-Katalogdateien (.cat, PKCS#7): Wer hat signiert, WHQL oder Hersteller?

Die Signatur wird hier nur zur Anzeige ausgewertet. Die verbindliche Prüfung (Gültigkeit, Vertrauenskette)
übernimmt Windows auf dem Client (Get-AuthenticodeSignature, pnputil).
"""

from __future__ import annotations

import datetime as _dt

from cryptography import x509
from cryptography.hazmat.primitives.serialization import pkcs7
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

WHQL_EKU = x509.ObjectIdentifier("1.3.6.1.4.1.311.10.3.5")  # Windows Hardware Driver Verification
WHQL_SUBJECT = "Microsoft Windows Hardware Compatibility Publisher"


def _name(cert: x509.Certificate, oid) -> str:
    attrs = cert.subject.get_attributes_for_oid(oid)
    return str(attrs[0].value) if attrs else ""


def _is_ca(cert: x509.Certificate) -> bool:
    try:
        return bool(cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
    except x509.ExtensionNotFound:
        return False


def _ekus(cert: x509.Certificate) -> set:
    try:
        return set(cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value)
    except x509.ExtensionNotFound:
        return set()


def signer_info(data: bytes) -> dict:
    """Liefert {"kind": "whql"|"vendor"|"unknown", "publisher", "organization", "validUntil", "error"}."""
    try:
        certs = pkcs7.load_der_pkcs7_certificates(data)
    except Exception as exc:  # beschädigt oder kein PKCS#7
        return {"kind": "unknown", "publisher": "", "organization": "", "validUntil": None,
                "error": f"Katalog nicht lesbar: {exc.__class__.__name__}"}
    candidates = [c for c in certs if not _is_ca(c)]
    signer = None
    for cert in candidates:
        ekus = _ekus(cert)
        if WHQL_EKU in ekus or _name(cert, NameOID.COMMON_NAME) == WHQL_SUBJECT:
            signer = cert
            break
    if signer is None:
        for cert in candidates:
            if ExtendedKeyUsageOID.CODE_SIGNING in _ekus(cert):
                signer = cert
                break
    if signer is None and candidates:
        signer = candidates[0]
    if signer is None:
        return {"kind": "unknown", "publisher": "", "organization": "", "validUntil": None,
                "error": "Kein Signaturzertifikat gefunden"}
    cn = _name(signer, NameOID.COMMON_NAME)
    org = _name(signer, NameOID.ORGANIZATION_NAME)
    whql = cn == WHQL_SUBJECT or WHQL_EKU in _ekus(signer)
    try:
        valid_until = signer.not_valid_after_utc
    except AttributeError:  # ältere cryptography-Versionen
        valid_until = signer.not_valid_after.replace(tzinfo=_dt.timezone.utc)
    return {
        "kind": "whql" if whql else "vendor",
        "publisher": cn or org,
        "organization": org,
        "validUntil": valid_until.date().isoformat(),
        "error": None,
    }
