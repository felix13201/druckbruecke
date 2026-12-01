"""Gemeinsame Test-Hilfen: App mit temporärem Datenverzeichnis, Anmeldung, Beispieltreiber, IServ-Attrappe."""

from __future__ import annotations

import io
import json
import logging
import os
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
logging.getLogger("druckbruecke").setLevel(logging.ERROR)

from fastapi.testclient import TestClient  # noqa: E402

from druckbruecke.app import create_app  # noqa: E402
from druckbruecke.config import load_settings  # noqa: E402

SAMPLE_INF = r'''; Beispieltreiber (synthetisch)
[Version]
Signature="$Windows NT$"
Provider=%MFG%
ClassGUID={4D36E979-E325-11CE-BFC1-08002BE10318}
Class=Printer
CatalogFile=muster.cat
DriverVer=03/15/2026,1.2.3.4

[Manufacturer]
%MFG%=Muster,NTamd64.10.0,NTx86   ; Kommentar
"Fremdmarke" = Fremd, NTamd64

[Muster.NTamd64.10.0]
"Muster Laser 100 PCL6" = M100, USBPRINT\MusterLaser100, \
                          WSDPRINT\MusterLaser100
%M200% = M200, USBPRINT\Muster200
"Muster Laser 100 PCL6" = M100, LPTENUM\Muster100

[Muster.NTx86]
"Muster Alt x86" = M100

[Fremd.NTamd64]
"Fremd; Drucker ""Spezial""" = M100

[SourceDisksNames.amd64]
1 = %Disk%,,,\amd64

[Strings]
MFG="Muster AG"
M200="Muster Farbe 200"
Disk="Muster Disk"

[Strings.0407]
M200="Muster Farbe 200 (Deutsch)"
'''

PASSWORD = "Sehr-geheimes-Passwort-1"


def utf16(text: str) -> bytes:
    return b"\xff\xfe" + text.replace("\n", "\r\n").encode("utf-16-le")


def make_driver_tree(root: Path) -> Path:
    (root / "x64" / "amd64").mkdir(parents=True)
    (root / "x64" / "muster.inf").write_bytes(utf16(SAMPLE_INF))
    (root / "x64" / "muster.cat").write_bytes(b"kein echtes PKCS7")
    (root / "x64" / "amd64" / "muster.dll").write_bytes(b"DLL")
    (root / "x64" / "scanner.inf").write_text("[Version]\nClass=Image\n")
    return root


def driver_zip_bytes(extra: bytes = b"") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Muster/x64/muster.inf", utf16(SAMPLE_INF))
        zf.writestr("Muster/x64/muster.cat", b"kein echtes PKCS7" + extra)
        zf.writestr("Muster/x64/amd64/muster.dll", b"DLL")
        zf.writestr("Muster/x64/scanner.inf", "[Version]\nClass=Image\n")
    return buf.getvalue()


class FakeIServ:
    """Attrappe für IServClient: zeichnet Aufrufe auf, liefert plausible Antworten."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.markers_data: dict = {}
        self.states: list[dict] = []
        self.uploaded: dict[str, dict] = {}
        self.fail_upload = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def info(self):
        self.calls.append(("info",))
        return {"hostname": "iserv.test", "iservDeploy": "26.10.13-1", "opsiClientAgent": "4.3", "installDir": True,
                "chkdeploy": True, "iservdeploy": True, "autoUpdate": True, "freeBytes": 10 ** 11, "ready": True}

    def hosts(self):
        return {"hosts": [{"name": "PC01", "room": "R101", "ip": "10.0.0.11", "deploy": True, "lastSeen": None},
                          {"name": "PC02", "room": "", "ip": "10.0.0.12", "deploy": False, "lastSeen": None}],
                "rooms": ["R101"]}

    def status(self, ids):
        self.calls.append(("status", tuple(ids)))
        return [s for s in self.states if s["product"] in ids]

    def markers(self, ids):
        self.calls.append(("markers", tuple(ids)))
        return {i: m for i, m in {**self.markers_data, **self.uploaded}.items() if i in ids}

    def upload(self, dirs, log):
        self.calls.append(("upload", tuple(d.name for d in dirs)))
        if self.fail_upload:
            from druckbruecke.iserv import IServError

            raise IServError("Hochladen fehlgeschlagen: Testfehler")
        for d in dirs:
            self.uploaded[d.name] = json.loads((d / ".druckbruecke").read_text(encoding="utf-8"))
        log("chkdeploy: Added product")
        return "ok"

    def assign(self, hosts, ids, apply_now, remove=False, log=lambda m: None):
        self.calls.append(("assign", tuple(hosts), tuple(ids), apply_now, remove))
        return "[OK]"

    def delete_packages(self, ids, log=lambda m: None):
        self.calls.append(("delete", tuple(ids)))
        return "ok"

    def probe(self, address, port):
        return {"reachable": address.endswith(".96")}


@pytest.fixture()
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DRUCKBRUECKE_SECRET_KEY", "test-secret-key-fuer-die-druckbruecke-tests")
    return load_settings(tmp_path / "data")


@pytest.fixture()
def app(settings):
    return create_app(settings)


@pytest.fixture()
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def fake_iserv(app, client, monkeypatch):
    fake = FakeIServ()
    monkeypatch.setattr(app.state.core, "site_client", lambda site: fake)
    return fake


class Api:
    """Kleine Hülle: merkt sich das CSRF-Token und prüft Statuscodes."""

    def __init__(self, client: TestClient):
        self.c = client
        self.csrf = None

    def _h(self, extra=None):
        h = {"X-CSRF-Token": self.csrf} if self.csrf else {}
        return {**h, **(extra or {})}

    def get(self, path, status=200):
        r = self.c.get(f"/api{path}")
        assert r.status_code == status, r.text
        return r.json()

    def post(self, path, body=None, status=200, headers=None):
        r = self.c.post(f"/api{path}", json=body if body is not None else {}, headers=self._h(headers))
        assert r.status_code == status, r.text
        return r.json()

    def put(self, path, body, status=200):
        r = self.c.put(f"/api{path}", json=body, headers=self._h())
        assert r.status_code == status, r.text
        return r.json()

    def patch(self, path, body, status=200):
        r = self.c.patch(f"/api{path}", json=body, headers=self._h())
        assert r.status_code == status, r.text
        return r.json()

    def delete(self, path, status=200):
        r = self.c.delete(f"/api{path}", headers=self._h())
        assert r.status_code == status, r.text
        return r.json()

    def upload(self, path, data: bytes, filename: str, status=200):
        r = self.c.post(f"/api{path}", content=data,
                        headers=self._h({"X-Filename": filename, "Content-Type": "application/octet-stream"}))
        assert r.status_code == status, r.text
        return r.json()


@pytest.fixture()
def api(client, app):
    a = Api(client)
    token = app.state.core.setup_token
    data = a.post("/setup", {"token": token, "username": "admin", "displayName": "Ada Admin", "password": PASSWORD})
    a.csrf = data["csrf"]
    return a


@pytest.fixture()
def world(api, fake_iserv):
    """Schlüssel, Standort mit bestätigtem Hostschlüssel, Treiber."""
    key = api.post("/ssh-keys", {"name": "Standard", "mode": "generate"})["key"]
    site = api.post("/sites", {"name": "Testschule", "host": "10.0.0.1"})["site"]
    core = api.c.app.state.core
    core.db.execute("UPDATE sites SET host_key = ? WHERE id = ?",
                    ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBaF5DphXtkqVE24TKL5uyfAvlE6KQrxIDoeFBNcilJI", site["id"]))
    driver = api.upload("/drivers/upload", driver_zip_bytes(), "Muster-Treiber.zip")["driver"]
    return {"key": key, "site": site, "driver": driver, "inf": driver["infs"][0], "iserv": fake_iserv}


def wait_job(api, job_id, timeout=10):
    import time

    deadline = time.time() + timeout
    while time.time() < deadline:
        job = api.get(f"/jobs/{job_id}")["job"]
        if job["status"] in ("succeeded", "failed"):
            return job
        time.sleep(0.05)
    raise AssertionError("Auftrag nicht rechtzeitig fertig")


@pytest.fixture()
def hp_dir():
    path = os.environ.get("HP_UPD_DIR")
    if not path or not Path(path).is_dir():
        pytest.skip("HP_UPD_DIR nicht gesetzt")
    return Path(path)
