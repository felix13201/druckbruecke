"""Konfiguration: verständliche Fehler statt Traceback beim Start."""

from __future__ import annotations

import os

import pytest

from druckbruecke import cli
from druckbruecke.config import ConfigError, load_settings

GOOD_KEY = "x" * 64


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("DRUCKBRUECKE_"):
            monkeypatch.delenv(name)


def test_creates_secret_file_once(tmp_path):
    first = load_settings(tmp_path)
    assert (tmp_path / "secret.key").stat().st_mode & 0o777 == 0o600
    assert load_settings(tmp_path).secret_key == first.secret_key


@pytest.mark.skipif(os.geteuid() == 0, reason="root darf jede Datei lesen")
def test_unreadable_secret_file_explains_fix(tmp_path, monkeypatch):
    secret = tmp_path / "secret.key"
    secret.write_text(GOOD_KEY)
    secret.chmod(0)
    monkeypatch.setenv("DRUCKBRUECKE_SECRET_KEY_FILE", str(secret))
    with pytest.raises(ConfigError, match="chown 10001:10001"):
        load_settings(tmp_path / "data")


def test_missing_and_short_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("DRUCKBRUECKE_SECRET_KEY_FILE", str(tmp_path / "fehlt.key"))
    with pytest.raises(ConfigError, match="fehlt"):
        load_settings(tmp_path / "data")
    monkeypatch.delenv("DRUCKBRUECKE_SECRET_KEY_FILE")
    monkeypatch.setenv("DRUCKBRUECKE_SECRET_KEY", "zu-kurz")
    with pytest.raises(ConfigError, match="zu kurz"):
        load_settings(tmp_path / "data")


@pytest.mark.parametrize("name, value, message", [
    ("MAX_UPLOAD_MB", "viel", "ganze Zahl"),
    ("JOB_WORKERS", "0", "mindestens 1"),
    ("COOKIE_SECURE", "vielleicht", "auto, true oder false"),
    ("TLS", "ja", "off oder auto"),
])
def test_invalid_values(tmp_path, monkeypatch, name, value, message):
    monkeypatch.setenv("DRUCKBRUECKE_SECRET_KEY", GOOD_KEY)
    monkeypatch.setenv(f"DRUCKBRUECKE_{name}", value)
    with pytest.raises(ConfigError, match=message):
        load_settings(tmp_path)


def test_cli_reports_config_error_without_traceback(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DRUCKBRUECKE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DRUCKBRUECKE_SECRET_KEY", "zu-kurz")
    with pytest.raises(SystemExit) as exc:
        cli.main(["serve"])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "kann nicht starten" in err and "Traceback" not in err


ROUTES = ("Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
          "eth0\t00000000\t010017AC\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"
          "eth0\t000017AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n")


def test_forwarded_allow_ips_resolves_gateway(tmp_path):
    from druckbruecke.config import default_gateway, forwarded_allow_ips

    routes = tmp_path / "route"
    routes.write_text(ROUTES)
    assert default_gateway(str(routes)) == "172.23.0.1"
    assert forwarded_allow_ips("127.0.0.1, gateway", str(routes)) == "127.0.0.1,172.23.0.1"
    assert forwarded_allow_ips("10.0.0.0/8", str(routes)) == "10.0.0.0/8"
    assert forwarded_allow_ips(None, str(routes)) == "127.0.0.1"
    with pytest.raises(ConfigError, match="kein Standardgateway"):
        forwarded_allow_ips("gateway", str(tmp_path / "fehlt"))
    with pytest.raises(ConfigError, match="keine IP-Adresse"):
        forwarded_allow_ips("proxy.firma.local", str(routes))


def test_tls_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DRUCKBRUECKE_SECRET_KEY", GOOD_KEY)
    assert load_settings(tmp_path).tls == "off"
    monkeypatch.setenv("DRUCKBRUECKE_TLS", "auto")
    monkeypatch.setenv("DRUCKBRUECKE_TLS_NAMES", "druck.schule.local, 10.0.0.5")
    monkeypatch.setenv("DRUCKBRUECKE_HTTP_REDIRECT_PORT", "80")
    s = load_settings(tmp_path)
    assert (s.tls, s.tls_names, s.http_redirect_port) == ("auto", ("druck.schule.local", "10.0.0.5"), 80)
    monkeypatch.setenv("DRUCKBRUECKE_HTTP_REDIRECT_PORT", "70000")
    with pytest.raises(ConfigError, match="höchstens 65535"):
        load_settings(tmp_path)
