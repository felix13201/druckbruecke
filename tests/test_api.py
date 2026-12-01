"""API-Abläufe: Anmeldung, Rollen, Standorte, Treiber, Drucker, Aufträge."""

import json
import zipfile
import io

from conftest import PASSWORD, Api, driver_zip_bytes, wait_job


# --------------------------------------------------------------------------- Anmeldung und Sicherheit

def test_setup_requires_token_and_only_once(client, app):
    a = Api(client)
    assert a.get("/session")["setupRequired"] is True
    r = a.post("/setup", {"token": "falsch", "username": "admin", "password": PASSWORD}, status=403)
    assert r["fields"]["token"]
    a.post("/setup", {"token": app.state.core.setup_token, "username": "admin", "password": PASSWORD})
    assert a.get("/session")["setupRequired"] is False
    a.post("/setup", {"token": "egal", "username": "zwei", "password": PASSWORD}, status=409)


def test_login_logout_and_csrf(client, api):
    api.post("/logout")
    api.get("/dashboard", status=401)
    data = api.post("/login", {"username": "admin", "password": PASSWORD})
    api.csrf = data["csrf"]
    assert api.get("/session")["user"]["role"] == "admin"
    good = api.csrf
    api.csrf = None
    r = api.post("/ssh-keys", {"name": "x"}, status=403)
    assert r["code"] == "csrf"
    api.csrf = good
    cookie = [c for c in client.cookies.jar if c.name == "druckbruecke_session"][0]
    assert cookie.has_nonstandard_attr("HttpOnly") or cookie._rest.get("HttpOnly") is not None


def test_lockout_after_failed_logins(client, api):
    api.post("/logout")
    for _ in range(5):
        api.post("/login", {"username": "admin", "password": "falsch-falsch"}, status=401)
    r = api.post("/login", {"username": "admin", "password": PASSWORD}, status=423)
    assert r["code"] == "locked"
    entries = api.c.app.state.core.db.all("SELECT action FROM audit_log")
    assert any(e["action"] == "login.locked" for e in entries)


def test_unknown_user_same_message(client, api):
    api.post("/logout")
    a = api.post("/login", {"username": "gibtsnicht", "password": "irgendwas-1"}, status=401)
    b = api.post("/login", {"username": "admin", "password": "irgendwas-1"}, status=401)
    assert a["error"] == b["error"]


def test_security_headers(client):
    r = client.get("/")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert client.get("/assets/js/main.js").headers["cache-control"] == "no-cache"
    assert client.get("/api/session").headers["cache-control"] == "no-store"
    assert client.get("/healthz").json()["status"] == "ok"


def test_roles_and_forced_password_change(client, api):
    api.post("/users", {"username": "tina", "displayName": "Tina Technik", "role": "technician", "password": "Start-Passwort-9"})
    api.post("/logout")
    tech = Api(client)
    tech.csrf = tech.post("/login", {"username": "tina", "password": "Start-Passwort-9"})["csrf"]
    r = tech.get("/dashboard", status=403)
    assert r["code"] == "password_change_required"
    res = tech.post("/me/password", {"currentPassword": "Start-Passwort-9", "newPassword": "Eigenes-Passwort-7"})
    tech.csrf = res["csrf"]
    tech.get("/dashboard")
    tech.get("/users", status=403)
    tech.post("/sites", {"name": "X", "host": "1.2.3.4"}, status=403)
    tech.get("/sites")


def test_last_admin_cannot_be_demoted(api):
    me = api.get("/session")["user"]
    r = api.patch(f"/users/{me['id']}", {"role": "technician"}, status=409)
    assert "Administrator" in r["error"]


# --------------------------------------------------------------------------- Standorte

def test_site_validation_and_host_key_flow(api, fake_iserv, monkeypatch, app):
    api.post("/ssh-keys", {"name": "Standard", "mode": "generate"})
    r = api.post("/sites", {"name": "Schule", "host": "http://falsch/"}, status=400)
    assert "host" in r["fields"]
    site = api.post("/sites", {"name": "Schule", "host": "10.0.0.1"})["site"]
    assert site["sshKeyId"] and site["hostKey"] is None
    api.post("/sites", {"name": "schule", "host": "10.0.0.2"}, status=409)

    # Ohne Attrappe: echter Client meldet unbekannten Hostschlüssel
    from druckbruecke import api as api_pkg  # noqa: F401
    from druckbruecke.api import sites as sites_mod
    from druckbruecke.iserv import HostKeyUnknown

    line = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBaF5DphXtkqVE24TKL5uyfAvlE6KQrxIDoeFBNcilJI"

    def unknown(site):
        class C:
            def __enter__(self):
                raise HostKeyUnknown(line)

            def __exit__(self, *a):
                return False
        return C()

    monkeypatch.setattr(app.state.core, "site_client", unknown)
    r = api.post(f"/sites/{site['id']}/check", status=409)
    assert r["code"] == "host_key_unknown" and r["fields"]["fingerprint"].startswith("SHA256:")
    monkeypatch.setattr(sites_mod, "fetch_host_key", lambda host, port: line)
    api.put(f"/sites/{site['id']}/host-key", {"keyLine": line})
    assert api.get(f"/sites/{site['id']}")["site"]["hostKeyFingerprint"].startswith("SHA256:")
    monkeypatch.setattr(app.state.core, "site_client", lambda s: fake_iserv)
    info = api.post(f"/sites/{site['id']}/check")["info"]
    assert info["ready"] and api.get(f"/sites/{site['id']}")["site"]["lastCheckOk"] is True
    # Adresse ändern setzt den Hostschlüssel zurück
    updated = api.put(f"/sites/{site['id']}", {"name": "Schule", "host": "10.0.0.9", "sshKeyId": site["sshKeyId"]})["site"]
    assert updated["hostKey"] is None
    assert api.post(f"/sites/{site['id']}/probe", {"address": "10.0.0.96", "port": 9100})["reachable"] is True


# --------------------------------------------------------------------------- Treiber

def test_driver_upload_dedup_and_zip_slip(api):
    d = api.upload("/drivers/upload", driver_zip_bytes(), "Muster.zip")["driver"]
    assert d["modelCount"] == 3 and d["provider"] == "Muster AG"
    assert d["infs"][0]["signer"]["kind"] == "unknown"
    r = api.upload("/drivers/upload", driver_zip_bytes(), "Nochmal.zip", status=400)
    assert "bereits" in r["error"]
    evil = io.BytesIO()
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("../../boese.inf", "x")
    r = api.upload("/drivers/upload", evil.getvalue(), "boese.zip", status=400)
    assert "Unsicherer Pfad" in r["error"]
    r = api.upload("/drivers/upload", b"kein zip", "x.txt", status=400)
    listing = api.get("/drivers")["drivers"]
    assert len(listing) == 1
    api.patch(f"/drivers/{d['id']}", {"label": "Muster Universal"})
    assert api.get(f"/drivers/{d['id']}")["driver"]["label"] == "Muster Universal"


# --------------------------------------------------------------------------- Drucker

def printer_body(world, **kw):
    body = {"siteId": world["site"]["id"], "name": "R101 Farbe", "driverId": world["driver"]["id"],
            "infPath": world["inf"]["relPath"], "model": "Muster Farbe 200", "address": "10.0.1.50", "location": "Raum 101"}
    body.update(kw)
    return body


def test_printer_validation(api, world):
    r = api.post("/printers", printer_body(world, address="300.1.1.1", name="A,B", model="Gibt es nicht"), status=400)
    assert {"address", "name", "model"} <= set(r["fields"])
    p = api.post("/printers", printer_body(world))["printer"]
    assert p["productId"] == "drucker-r101-farbe"
    assert p["portName"] == "IP_10.0.1.50" and p["driverPackage"] == "druckertreiber-muster-ag-muster"
    r = api.post("/printers", printer_body(world), status=400)
    assert "name" in r["fields"]
    r = api.post("/printers", printer_body(world, name="Anderer", productId="druckertreiber-x"), status=400)
    assert "productId" in r["fields"]
    sug = api.post("/printers/suggest-id", {"siteId": world["site"]["id"], "name": "R101 Farbe"})
    assert sug["productId"] == "drucker-r101-farbe-2"


def test_deploy_assign_and_versions(api, world):
    iserv = world["iserv"]
    p = api.post("/printers", printer_body(world))["printer"]
    api.post(f"/printers/{p['id']}/assign", {"hosts": ["PC01"]}, status=409)  # noch nicht hochgeladen
    job = wait_job(api, api.post(f"/printers/{p['id']}/deploy")["jobId"])
    assert job["status"] == "succeeded", job
    assert ("upload", ("druckertreiber-muster-ag-muster", "drucker-r101-farbe")) in iserv.calls
    detail = api.get(f"/printers/{p['id']}")["printer"]
    assert all(v["uploadedCurrent"] for v in detail["packages"].values())

    # Unverändert erneut hochladen: nichts zu übertragen
    iserv.calls.clear()
    job = wait_job(api, api.post(f"/printers/{p['id']}/deploy")["jobId"])
    assert job["status"] == "succeeded" and not [c for c in iserv.calls if c[0] == "upload"]

    # Adresse ändern: nur Druckerpaket neu, Paketversion 2
    api.put(f"/printers/{p['id']}", printer_body(world, address="10.0.1.51"))
    job = wait_job(api, api.post(f"/printers/{p['id']}/deploy")["jobId"])
    assert ("upload", ("drucker-r101-farbe",)) in iserv.calls
    assert iserv.uploaded["drucker-r101-farbe"]["packageVersion"] == 2

    # Zuweisen: Treiberpaket ausdrücklich mit
    job = wait_job(api, api.post(f"/printers/{p['id']}/assign", {"hosts": ["PC01"], "apply": True})["jobId"])
    assert job["status"] == "succeeded"
    assert ("assign", ("PC01",), ("druckertreiber-muster-ag-muster", "drucker-r101-farbe"), True, False) in iserv.calls
    job = wait_job(api, api.post(f"/printers/{p['id']}/unassign", {"hosts": ["PC01"]})["jobId"])
    assert ("assign", ("PC01",), ("drucker-r101-farbe",), False, True) in iserv.calls
    api.post(f"/printers/{p['id']}/assign", {"hosts": ["PC 01; rm -rf /"]}, status=400)


def test_foreign_package_is_never_overwritten(api, world):
    world["iserv"].markers_data["drucker-r101-farbe"] = {"foreign": True}
    p = api.post("/printers", printer_body(world))["printer"]
    job = wait_job(api, api.post(f"/printers/{p['id']}/deploy")["jobId"])
    assert job["status"] == "failed" and "fremdes Paket" in job["error"]
    assert not [c for c in world["iserv"].calls if c[0] == "upload"]


def test_failed_upload_is_reported(api, world):
    world["iserv"].fail_upload = True
    p = api.post("/printers", printer_body(world))["printer"]
    job = wait_job(api, api.post(f"/printers/{p['id']}/deploy")["jobId"])
    assert job["status"] == "failed" and "Testfehler" in job["error"]
    assert "FEHLER" in api.get(f"/jobs/{job['id']}")["job"]["log"]
    assert not api.get(f"/printers/{p['id']}")["printer"]["packages"]["drucker-r101-farbe"]["uploadedCurrent"]


def test_delete_printer(api, world):
    iserv = world["iserv"]
    p1 = api.post("/printers", printer_body(world))["printer"]
    p2 = api.post("/printers", printer_body(world, name="R102 Farbe", address="10.0.1.52"))["printer"]
    # nicht hochgeladen → sofort gelöscht
    assert api.delete(f"/printers/{p2['id']}")["deleted"] is True
    wait_job(api, api.post(f"/printers/{p1['id']}/deploy")["jobId"])
    # noch installiert → Löschen scheitert
    iserv.states = [{"host": "PC01", "product": "drucker-r101-farbe", "status": "installed", "action": "", "reason": ""}]
    job = wait_job(api, api.delete(f"/printers/{p1['id']}")["jobId"])
    assert job["status"] == "failed" and "PC01" in job["error"]
    iserv.states = []
    job = wait_job(api, api.delete(f"/printers/{p1['id']}")["jobId"])
    assert job["status"] == "succeeded"
    assert ("delete", ("drucker-r101-farbe", "druckertreiber-muster-ag-muster")) in iserv.calls
    api.get(f"/printers/{p1['id']}", status=404)


def test_driver_package_kept_while_other_printer_uses_it(api, world):
    iserv = world["iserv"]
    p1 = api.post("/printers", printer_body(world))["printer"]
    api.post("/printers", printer_body(world, name="R102", address="10.0.1.52"))
    wait_job(api, api.post(f"/printers/{p1['id']}/deploy")["jobId"])
    wait_job(api, api.delete(f"/printers/{p1['id']}")["jobId"])
    assert ("delete", ("drucker-r101-farbe",)) in iserv.calls


def test_duplicate_to_other_site_and_zip_download(api, world, client):
    site2 = api.post("/sites", {"name": "Zweite Schule", "host": "10.0.0.2"})["site"]
    p = api.post("/printers", printer_body(world))["printer"]
    copy = api.post(f"/printers/{p['id']}/duplicate", {"siteId": site2["id"], "name": ""})["printer"]
    assert copy["siteId"] == site2["id"] and copy["name"] == "R101 Farbe" and copy["productId"] == "drucker-r101-farbe"
    same = api.post(f"/printers/{p['id']}/duplicate", {"siteId": world["site"]["id"], "name": ""})["printer"]
    assert same["name"] == "R101 Farbe (Kopie)"
    r = client.get(f"/api/printers/{p['id']}/packages.zip")
    assert r.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert "drucker-r101-farbe/control" in names and "druckertreiber-muster-ag-muster/driver/muster.inf" in names


def test_audit_and_dashboard(api, world):
    api.post("/printers", printer_body(world))
    entries = api.get("/audit?q=R101")["entries"]
    assert entries and entries[0]["action"] == "printer.create"
    dash = api.get("/dashboard")
    assert dash["counts"]["printers"] == 1 and dash["counts"]["notUploaded"] == 1


def test_settings_prefixes(api, world):
    s = api.put("/settings", {"printerPrefix": "Schule Drucker", "driverPrefix": "treiber", "paperSize": "A3"})
    assert s["printerPrefix"] == "schule-drucker-" and s["driverPrefix"] == "treiber-"
    api.put("/settings", {"printerPrefix": "x", "driverPrefix": "x"}, status=400)
    p = api.post("/printers", printer_body(world))["printer"]
    assert p["productId"] == "schule-drucker-r101-farbe" and p["paperSize"] == "A3"
    assert p["driverPackage"] == "treiber-muster-ag-muster"


def test_request_size_limits(client, api, monkeypatch):
    r = client.post("/api/login", content=b"{" + b" " * (2 * 1024 * 1024) + b"}", headers={"Content-Type": "application/json"})
    assert r.status_code == 413 and r.json()["code"] == "too_large"

    def chunks():
        for _ in range(3):
            yield b" " * (600 * 1024)

    r = client.post("/api/login", content=chunks(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413
    # Treiber-Upload darf größer als 1 MiB sein
    big = driver_zip_bytes(extra=b"x" * (2 * 1024 * 1024))
    r = client.post("/api/drivers/upload", content=big,
                    headers={"X-CSRF-Token": api.csrf, "X-Filename": "gross.zip", "Content-Type": "application/octet-stream"})
    assert r.status_code == 200, r.text


def test_deploy_all_printers_of_site(api, world):
    iserv = world["iserv"]
    site_id = world["site"]["id"]
    api.post(f"/sites/{site_id}/deploy", status=409)
    api.post("/printers", printer_body(world))
    api.post("/printers", printer_body(world, name="R102", address="10.0.1.52"))
    job = wait_job(api, api.post(f"/sites/{site_id}/deploy")["jobId"])
    assert job["status"] == "succeeded", job
    uploads = [c for c in iserv.calls if c[0] == "upload"]
    assert len(uploads) == 1 and sorted(uploads[0][1]) == ["drucker-r101-farbe", "drucker-r102", "druckertreiber-muster-ag-muster"]
    iserv.calls.clear()
    job = wait_job(api, api.post(f"/sites/{site_id}/deploy")["jobId"])
    assert job["result"]["uploaded"] == [] and not [c for c in iserv.calls if c[0] == "upload"]
