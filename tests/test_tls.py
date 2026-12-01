"""Eingebautes HTTPS: Zertifikate erzeugen, prüfen, wechseln; Weiterleitung von HTTP; Einrichtungscode."""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import socket
import ssl
import threading

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient

from druckbruecke import cli
from druckbruecke.app import create_app
from druckbruecke.core import Core
from druckbruecke.server import _handle_redirect, redirect_target
from druckbruecke.tls import TlsError, TlsManager, describe, generate_self_signed, validate_pair, validate_pfx

from conftest import PASSWORD, Api


# ------------------------------------------------------------------ Hilfen: kleine Firmen-CA
def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _ca():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(_name("Firmen-CA")).issuer_name(_name("Firmen-CA"))
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    return key, cert


def _leaf(ca_key, ca_cert, cn="druck.firma.local", days=365, key=None):
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(_name(cn)).issuer_name(ca_cert.subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=2)).not_valid_after(now + dt.timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(cn)]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    return key, cert


def _pem(obj):
    if isinstance(obj, x509.Certificate):
        return obj.public_bytes(serialization.Encoding.PEM)
    return obj.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


# ------------------------------------------------------------------ Erzeugen und Erneuern
def test_self_signed_certificate(tmp_path):
    mgr = TlsManager(tmp_path / "tls", ["druck.schule.local", "10.1.2.3"])
    mgr.ensure()
    info = mgr.info()
    assert info["generated"] and info["selfSigned"]
    assert "druck.schule.local" in info["names"] and "10.1.2.3" in info["names"]
    assert 800 <= info["daysLeft"] <= 825
    assert (mgr.key_path.stat().st_mode & 0o777) == 0o600
    before = mgr.cert_path.read_bytes()
    mgr.ensure()  # vorhandenes Zertifikat bleibt
    assert mgr.cert_path.read_bytes() == before


def test_generated_certificate_is_renewed_before_expiry(tmp_path):
    mgr = TlsManager(tmp_path / "tls")
    cert, key = generate_self_signed(["alt"], [], days=10)
    mgr._write(cert, key)
    mgr.ensure()
    assert describe(mgr.cert_path.read_bytes())["daysLeft"] > 800


def test_broken_certificate_is_set_aside(tmp_path):
    mgr = TlsManager(tmp_path / "tls")
    mgr.directory.mkdir()
    mgr.cert_path.write_text("kaputt")
    mgr.key_path.write_text("kaputt")
    mgr.ensure()
    assert (mgr.directory / "cert.pem.defekt").exists()
    assert mgr.info()["generated"]


# ------------------------------------------------------------------ Eigene Zertifikate
def test_pem_chain_is_validated_and_ordered():
    ca_key, ca = _ca()
    key, leaf = _leaf(ca_key, ca)
    cert_pem, key_pem = validate_pair(_pem(ca) + _pem(leaf), _pem(key))  # falsche Reihenfolge, mit Stamm-CA
    chain = x509.load_pem_x509_certificates(cert_pem)
    assert [c.subject for c in chain] == [leaf.subject]  # Stamm-CA wird nicht mitgeschickt
    info = describe(cert_pem)
    assert info["subject"] == "druck.firma.local" and info["issuer"] == "Firmen-CA" and not info["selfSigned"]


def test_invalid_pairs_are_rejected():
    ca_key, ca = _ca()
    key, leaf = _leaf(ca_key, ca)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(TlsError, match="passen nicht"):
        validate_pair(_pem(leaf), _pem(other))
    old_key, expired = _leaf(ca_key, ca, days=-1)
    with pytest.raises(TlsError, match="abgelaufen"):
        validate_pair(_pem(expired), _pem(old_key))
    with pytest.raises(TlsError, match="PEM"):
        validate_pair(b"kein zertifikat", _pem(key))
    encrypted = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.BestAvailableEncryption(b"geheim"))
    with pytest.raises(TlsError, match="Kennwort"):
        validate_pair(_pem(leaf), encrypted)
    assert validate_pair(_pem(leaf), encrypted, "geheim")[0].startswith(b"-----BEGIN CERTIFICATE-----")
    small = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    _, small_leaf = _leaf(ca_key, ca, key=small)
    with pytest.raises(TlsError, match="2048"):
        validate_pair(_pem(small_leaf), _pem(small))


def test_pfx_import():
    ca_key, ca = _ca()
    key, leaf = _leaf(ca_key, ca)
    pfx = pkcs12.serialize_key_and_certificates(b"druck", key, leaf, [ca],
                                                serialization.BestAvailableEncryption(b"pfx-kennwort"))
    cert_pem, key_pem = validate_pfx(pfx, "pfx-kennwort")
    assert describe(cert_pem)["subject"] == "druck.firma.local"
    with pytest.raises(TlsError, match="Kennwort"):
        validate_pfx(pfx, "falsch")


def _serve_once(context: ssl.SSLContext) -> bytes:
    """TLS-Handshake gegen den Kontext; liefert das Serverzertifikat (DER)."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def accept():
        conn, _ = srv.accept()
        try:
            with context.wrap_socket(conn, server_side=True):
                pass
        except (ssl.SSLError, OSError):
            pass

    t = threading.Thread(target=accept, daemon=True)
    t.start()
    client = ssl.create_default_context()
    client.check_hostname = False
    client.verify_mode = ssl.CERT_NONE
    with socket.create_connection(("127.0.0.1", port)) as raw, client.wrap_socket(raw) as tls:
        der = tls.getpeercert(binary_form=True)
    t.join(5)
    srv.close()
    return der


def test_certificate_change_applies_without_restart(tmp_path):
    mgr = TlsManager(tmp_path / "tls")
    mgr.ensure()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(mgr.cert_path, mgr.key_path)
    mgr.attach(context)
    first = _serve_once(context)
    ca_key, ca = _ca()
    key, leaf = _leaf(ca_key, ca)
    mgr.install(*validate_pair(_pem(leaf), _pem(key)))
    second = _serve_once(context)
    assert first != second
    assert x509.load_der_x509_certificate(second).subject == leaf.subject


# ------------------------------------------------------------------ API
@pytest.fixture()
def tls_api(settings):
    mgr = TlsManager(settings.tls_dir)
    mgr.ensure()
    app = create_app(settings, tls=mgr)
    with TestClient(app) as client:
        a = Api(client)
        a.csrf = a.post("/setup", {"token": app.state.core.setup_token, "username": "admin",
                                   "password": PASSWORD})["csrf"]
        yield a


def test_tls_api(tls_api):
    status = tls_api.get("/tls")
    assert status["mode"] == "builtin" and status["certificate"]["generated"]
    ca_key, ca = _ca()
    key, leaf = _leaf(ca_key, ca)
    r = tls_api.post("/tls", {"format": "pem", "certificate": _pem(leaf).decode(), "privateKey": _pem(key).decode()})
    assert r["certificate"]["issuer"] == "Firmen-CA"
    bad = tls_api.post("/tls", {"format": "pem", "certificate": _pem(leaf).decode(),
                                "privateKey": _pem(ec.generate_private_key(ec.SECP256R1())).decode()}, status=400)
    assert "passen nicht" in bad["error"]
    pfx = pkcs12.serialize_key_and_certificates(b"x", key, leaf, None, serialization.BestAvailableEncryption(b"pw"))
    r = tls_api.post("/tls", {"format": "pfx", "pfx": base64.b64encode(pfx).decode(), "password": "pw"})
    assert r["certificate"]["subject"] == "druck.firma.local"
    r = tls_api.post("/tls/self-signed")
    assert r["certificate"]["generated"]
    pem = tls_api.c.get("/api/tls/certificate.pem")
    assert pem.status_code == 200 and pem.content.startswith(b"-----BEGIN CERTIFICATE-----")
    entries = tls_api.get("/audit")["entries"]
    assert {"tls.upload", "tls.self_signed"} <= {e["action"] for e in entries}


def test_dashboard_certificate_notice(tls_api):
    assert tls_api.get("/dashboard")["certificate"] == {"generated": True, "daysLeft": tls_api.get("/tls")["certificate"]["daysLeft"]}


def test_tls_api_without_builtin_https(api):
    assert api.get("/tls") == {"mode": "external", "certificate": None}
    assert api.get("/dashboard")["certificate"] is None
    api.post("/tls/self-signed", status=409)


# ------------------------------------------------------------------ Weiterleitung HTTP → HTTPS
@pytest.mark.parametrize("head, port, expected", [
    (b"GET / HTTP/1.1\r\nHost: druck.local\r\n\r\n", 443, "https://druck.local/"),
    (b"GET /#/drucker HTTP/1.1\r\nHost: 10.0.0.5:80\r\n\r\n", 443, "https://10.0.0.5/#/drucker"),
    (b"GET /x?a=1 HTTP/1.1\r\nhost: [fe80::1]:80\r\n\r\n", 8443, "https://[fe80::1]:8443/x?a=1"),
    (b"GET / HTTP/1.1\r\nHost: evil.com\r\nX: y\r\n\r\n", 443, "https://evil.com/"),
    (b"GET / HTTP/1.1\r\nHost: a b\r\n\r\n", 443, None),
    (b"GET / HTTP/1.1\r\n\r\n", 443, None),
    (b"Unsinn\r\n\r\n", 443, None),
])
def test_redirect_target(head, port, expected):
    assert redirect_target(head, port) == expected


def test_redirect_server():
    async def scenario():
        server = await asyncio.start_server(lambda r, w: _handle_redirect(r, w, 443), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET /konto HTTP/1.1\r\nHost: druckbruecke\r\n\r\n")
        await writer.drain()
        data = await reader.read()
        writer.close()
        server.close()
        await server.wait_closed()
        return data

    data = asyncio.run(scenario())
    assert data.startswith(b"HTTP/1.1 301") and b"Location: https://druckbruecke/konto\r\n" in data


# ------------------------------------------------------------------ Einrichtungscode
def test_setup_code_survives_restart_and_is_removed_after_setup(settings, capsys, monkeypatch):
    core = Core(settings)
    code = core.setup_token
    core.close()
    assert len(code) == 19 and code.count("-") == 3
    assert settings.setup_code_file.read_text().strip() == code
    core = Core(settings)
    assert core.setup_token == code  # gleich nach Neustart
    core.close()

    monkeypatch.setenv("DRUCKBRUECKE_DATA_DIR", str(settings.data_dir))
    cli.main(["setup-code"])
    assert capsys.readouterr().out.strip() == code
    cli.main(["info"])
    assert code in capsys.readouterr().out

    app = create_app(settings)
    with TestClient(app) as client:
        a = Api(client)
        a.post("/setup", {"token": code.lower().replace("-", " "), "username": "admin", "password": PASSWORD})
    assert not settings.setup_code_file.exists()
    with pytest.raises(SystemExit):
        cli.main(["setup-code"])


def test_fingerprint_matches_browser_format(tmp_path):
    mgr = TlsManager(tmp_path / "tls")
    mgr.ensure()
    der = x509.load_pem_x509_certificate(mgr.cert_path.read_bytes()).public_bytes(serialization.Encoding.DER)
    expected = hashlib.sha256(der).hexdigest().upper()
    assert mgr.info()["fingerprint"].replace(":", "") == expected
