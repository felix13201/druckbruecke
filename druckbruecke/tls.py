"""Eingebautes HTTPS: Zertifikat erzeugen, eigenes Zertifikat prüfen und im laufenden Betrieb wechseln.

Ohne eigenes Zertifikat erzeugt die Druckbrücke ein selbst signiertes. Browser warnen dann einmal; ein Zertifikat
der Firmen-CA (PEM oder PFX) kann in der Oberfläche hochgeladen werden und gilt sofort für neue Verbindungen.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import logging
import os
import socket
import ssl
import tempfile
import threading
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

log = logging.getLogger("druckbruecke")

SELF_SIGNED_ORG = "Druckbrücke (selbst erzeugt)"
SELF_SIGNED_DAYS = 825  # Obergrenze, die Apple-Geräte für Serverzertifikate akzeptieren
RENEW_BEFORE_DAYS = 30


class TlsError(Exception):
    """Ungültiges oder unpassendes Zertifikat (Meldung für den Benutzer)."""


def local_names(extra: tuple[str, ...] | list[str] = ()) -> tuple[list[str], list[str]]:
    """Namen und IP-Adressen, unter denen dieser Server vermutlich erreichbar ist."""
    dns: list[str] = []
    ips: list[str] = []

    def add(value: str) -> None:
        value = value.strip().rstrip(".")
        if not value:
            return
        try:
            ip = str(ipaddress.ip_address(value.strip("[]")))
        except ValueError:
            if value.lower() not in (d.lower() for d in dns):
                dns.append(value)
        else:
            if ip not in ips:
                ips.append(ip)

    for name in extra:
        add(name)
    host = socket.gethostname()
    add(host)
    try:
        fqdn = socket.getfqdn()
        if "." in fqdn and fqdn != "localhost":
            add(fqdn)
    except OSError:
        pass
    # Primäre Adresse ermitteln, ohne Pakete zu senden (UDP-connect legt nur die Route fest)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            add(s.getsockname()[0])
    except OSError:
        pass
    add("localhost")
    add("127.0.0.1")
    return dns, ips


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def generate_self_signed(dns: list[str], ips: list[str], days: int = SELF_SIGNED_DAYS) -> tuple[bytes, bytes]:
    key = ec.generate_private_key(ec.SECP256R1())
    common = (dns[0] if dns else (ips[0] if ips else "druckbruecke"))[:64]
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, SELF_SIGNED_ORG)])
    san = [x509.DNSName(d) for d in dns] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
    start = _now() - dt.timedelta(days=1)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(start)
        .not_valid_after(start + dt.timedelta(days=days))
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                     data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                     crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    return cert.public_bytes(serialization.Encoding.PEM), key_pem


def _spki(public_key) -> bytes:
    return public_key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def _check_key(key) -> None:
    if isinstance(key, rsa.RSAPrivateKey):
        if key.key_size < 2048:
            raise TlsError("Der RSA-Schlüssel ist zu kurz (mindestens 2048 Bit).")
    elif not isinstance(key, ec.EllipticCurvePrivateKey):
        raise TlsError("Nur RSA- und ECDSA-Schlüssel werden von allen Browsern unterstützt.")


def _order_chain(leaf: x509.Certificate, others: list[x509.Certificate]) -> list[x509.Certificate]:
    """Zwischenzertifikate in die Reihenfolge Blatt → Aussteller bringen; Stammzertifikate weglassen."""
    chain = [leaf]
    pool = [c for c in others if c.subject != c.issuer]
    while pool:
        nxt = next((c for c in pool if c.subject == chain[-1].issuer), None)
        if nxt is None:
            break
        chain.append(nxt)
        pool.remove(nxt)
    return chain


def validate_pair(cert_pem: bytes, key_pem: bytes, key_password: str | None = None) -> tuple[bytes, bytes]:
    """Zertifikat(skette) und Schlüssel im PEM-Format prüfen; liefert bereinigte PEM-Daten."""
    try:
        certs = x509.load_pem_x509_certificates(cert_pem)
    except ValueError:
        raise TlsError("Die Zertifikatsdatei ist kein Zertifikat im PEM-Format (-----BEGIN CERTIFICATE-----).") from None
    try:
        key = serialization.load_pem_private_key(key_pem, password=key_password.encode() if key_password else None)
    except TypeError:
        raise TlsError("Der private Schlüssel ist mit einem Kennwort geschützt. Bitte das Kennwort angeben.") from None
    except ValueError:
        raise TlsError("Der private Schlüssel ist ungültig, das Kennwort falsch oder die Datei ist kein Schlüssel "
                       "im PEM-Format.") from None
    return _finish(key, certs)


def validate_pfx(data: bytes, password: str | None) -> tuple[bytes, bytes]:
    """PFX/PKCS#12-Datei (z. B. aus der Windows-Zertifizierungsstelle) prüfen und in PEM umwandeln."""
    try:
        key, cert, extra = pkcs12.load_key_and_certificates(data, password.encode() if password else None)
    except ValueError:
        raise TlsError("Die PFX-Datei lässt sich nicht öffnen – Kennwort falsch oder Datei beschädigt.") from None
    if key is None or cert is None:
        raise TlsError("Die PFX-Datei enthält kein Zertifikat mit privatem Schlüssel.")
    return _finish(key, [cert, *(extra or [])])


def _finish(key, certs: list[x509.Certificate]) -> tuple[bytes, bytes]:
    _check_key(key)
    spki = _spki(key.public_key())
    leaf = next((c for c in certs if _spki(c.public_key()) == spki), None)
    if leaf is None:
        raise TlsError("Zertifikat und privater Schlüssel passen nicht zusammen.")
    if leaf.not_valid_after_utc <= _now():
        raise TlsError(f"Das Zertifikat ist am {leaf.not_valid_after_utc:%d.%m.%Y} abgelaufen.")
    chain = _order_chain(leaf, [c for c in certs if c is not leaf])
    cert_out = b"".join(c.public_bytes(serialization.Encoding.PEM) for c in chain)
    key_out = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    # Gegenprobe mit OpenSSL, wie es der Webserver tut
    with tempfile.TemporaryDirectory() as tmp:
        c, k = Path(tmp) / "c.pem", Path(tmp) / "k.pem"
        c.write_bytes(cert_out)
        k.write_bytes(key_out)
        try:
            ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(c, k)
        except ssl.SSLError as exc:
            raise TlsError(f"Das Zertifikat wird vom Webserver nicht akzeptiert: {exc.reason or exc}") from None
    return cert_out, key_out


def describe(cert_pem: bytes) -> dict:
    certs = x509.load_pem_x509_certificates(cert_pem)
    leaf = certs[0]
    try:
        san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        names = [str(v) for v in san.get_values_for_type(x509.DNSName)] + \
                [str(v) for v in san.get_values_for_type(x509.IPAddress)]
    except x509.ExtensionNotFound:
        names = []

    def first(n: x509.Name, oid) -> str:
        attrs = n.get_attributes_for_oid(oid)
        return str(attrs[0].value) if attrs else ""

    org = first(leaf.subject, NameOID.ORGANIZATION_NAME)
    self_signed = leaf.subject == leaf.issuer
    days_left = (leaf.not_valid_after_utc - _now()).days
    fp = leaf.fingerprint(hashes.SHA256()).hex().upper()
    return {
        "selfSigned": self_signed,
        "generated": self_signed and org == SELF_SIGNED_ORG,
        "subject": first(leaf.subject, NameOID.COMMON_NAME) or leaf.subject.rfc4514_string(),
        "issuer": first(leaf.issuer, NameOID.COMMON_NAME) or leaf.issuer.rfc4514_string(),
        "names": names,
        "notBefore": leaf.not_valid_before_utc.isoformat(timespec="seconds"),
        "notAfter": leaf.not_valid_after_utc.isoformat(timespec="seconds"),
        "daysLeft": days_left,
        "fingerprint": ":".join(fp[i:i + 2] for i in range(0, len(fp), 2)),
        "chainLength": len(certs),
    }


class TlsManager:
    """Verwaltet Zertifikat und Schlüssel im Datenverzeichnis (tls/cert.pem, tls/key.pem)."""

    def __init__(self, directory: Path, extra_names: tuple[str, ...] | list[str] = ()):
        self.directory = Path(directory)
        self.extra_names = tuple(extra_names)
        self.cert_path = self.directory / "cert.pem"
        self.key_path = self.directory / "key.pem"
        self._context: ssl.SSLContext | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ Dateien
    def _write(self, cert_pem: bytes, key_pem: bytes) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        for target, data, mode in ((self.key_path, key_pem, 0o600), (self.cert_path, cert_pem, 0o644)):
            fd, tmp = tempfile.mkstemp(dir=self.directory, prefix=".neu-")
            try:
                os.fchmod(fd, mode)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, target)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise

    def ensure(self) -> None:
        """Beim Start: Zertifikat erzeugen, falls keins da ist; ein selbst erzeugtes vor Ablauf erneuern."""
        if self.cert_path.exists() and self.key_path.exists():
            try:
                info = describe(self.cert_path.read_bytes())
                ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(self.cert_path, self.key_path)
            except Exception as exc:  # noqa: BLE001 – jede Art von Defekt führt zum selben Ausweg
                log.error("Zertifikat unbrauchbar (%s) – wird beiseitegelegt und durch ein selbst erzeugtes ersetzt.",
                          exc)
                for path in (self.cert_path, self.key_path):
                    path.replace(path.with_name(path.name + ".defekt"))
            else:
                if not (info["generated"] and info["daysLeft"] < RENEW_BEFORE_DAYS):
                    return
                log.info("Selbst erzeugtes Zertifikat läuft bald ab – wird erneuert.")
        self.regenerate(reload=False)

    def regenerate(self, reload: bool = True) -> dict:
        dns, ips = local_names(self.extra_names)
        cert_pem, key_pem = generate_self_signed(dns, ips)
        with self._lock:
            self._write(cert_pem, key_pem)
            if reload:
                self._reload()
        log.info("Selbst signiertes Zertifikat erzeugt für %s", ", ".join(dns + ips))
        return self.info()

    def install(self, cert_pem: bytes, key_pem: bytes) -> dict:
        backup = (self.cert_path.read_bytes(), self.key_path.read_bytes()) if self.cert_path.exists() else None
        with self._lock:
            self._write(cert_pem, key_pem)
            try:
                self._reload()
            except Exception:
                if backup:
                    self._write(*backup)
                    self._reload()
                raise
        return self.info()

    def info(self) -> dict:
        return describe(self.cert_path.read_bytes())

    def certificate_pem(self) -> bytes:
        return self.cert_path.read_bytes()

    # ------------------------------------------------------------------ Webserver
    def _make_context(self) -> ssl.SSLContext:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.set_alpn_protocols(["http/1.1"])
        ctx.load_cert_chain(self.cert_path, self.key_path)
        return ctx

    def attach(self, context: ssl.SSLContext) -> None:
        """An den SSL-Kontext des Webservers hängen: Neue Zertifikate gelten ohne Neustart.

        Jede Verbindung bekommt im Handshake den aktuellen Kontext (sni_callback wird von OpenSSL auch ohne
        Servernamen aufgerufen). Ein bloßes erneutes load_cert_chain genügt nicht: Bei anderem Schlüsseltyp
        (RSA statt ECDSA) behielte OpenSSL beide Zertifikate und lieferte weiter das alte aus.
        """
        self._context = self._make_context()

        def select(sslobj, server_name, _ctx):
            sslobj.context = self._context

        context.sni_callback = select

    def _reload(self) -> None:
        if self._context is not None:
            self._context = self._make_context()
