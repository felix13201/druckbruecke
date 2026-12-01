"""Paketerzeugung: control-Datei nach IServ-Regeln, opsi-script, JSON, Paketversionen."""

import json
import re
from pathlib import Path

from druckbruecke.builder import PackageBuilder, driver_product_id
from druckbruecke.printers import normalize, port_name, product_id_for, valid_address
from druckbruecke.text import slugify

from conftest import driver_zip_bytes


def parse_control_like_iserv(text: str) -> list[dict]:
    """Nachbau der Zeilenregeln aus IServ DeployBackendBundle Manager::readControlFile."""
    assert not text.startswith("﻿"), "BOM nicht erlaubt"
    assert "\r" not in text, "control muss LF-Zeilenenden haben"
    sections, current = [], None
    for i, line in enumerate(text.split("\n")):
        if re.match(r"^\s*$|^\s*;", line):
            continue
        m = re.match(r"^\[(.+)\]$", line)
        if m:
            current = {"_section": m.group(1)}
            sections.append(current)
            continue
        m = re.match(r"^([^:]+)\s*:\s*(.*)$", line)
        assert current is not None and m, f"Parse-Fehler in Zeile {i + 1}: {line!r}"
        current[m.group(1)] = m.group(2)
    return sections


def test_naming():
    assert port_name("RAW", "10.0.1.50", 9100, "") == "IP_10.0.1.50"
    assert port_name("RAW", "10.0.1.50", 9101, "") == "IP_10.0.1.50_9101"
    assert port_name("LPR", "drucker1", 515, "lp") == "LPR_drucker1_lp"
    assert slugify("Lehrerzimmer Süd / Kopierer") == "lehrerzimmer-sued-kopierer"
    assert product_id_for("drucker-", "R 101 (Farbe)") == "drucker-r-101-farbe"
    assert driver_product_id("druckertreiber-", "HP Inc.", "hpcu360u.inf") == "druckertreiber-hp-inc-hpcu360u"
    assert valid_address("10.0.0.1") and valid_address("drucker-1.schule.local")
    assert not valid_address("10.0.0.300") and not valid_address("a b") and not valid_address("")


def _setup(api, world):
    core = api.c.app.state.core
    body = {"siteId": world["site"]["id"], "productId": "drucker-r101", "name": "R101 Süd", "driverId": world["driver"]["id"],
            "infPath": world["inf"]["relPath"], "model": "Muster Farbe 200", "address": "10.0.1.50", "location": "Raum 101 – Süd"}
    p = normalize(body)
    return core.builder, p


def test_build_packages_match_iserv_rules(api, world):
    builder, p = _setup(api, world)
    result = builder.build(p)
    drv, prn = result["packages"]
    assert drv["productId"] == "druckertreiber-muster-ag-muster" and prn["productId"] == "drucker-r101"

    d = Path(drv["path"])
    for rel in ("control", "install.ins", "remove.ins", "logo.png", ".druckbruecke", "client/driver.json",
                "client/Install-Driver.ps1", "client/PrinterDeploy.psm1", "driver/muster.inf", "driver/muster.cat",
                "driver/amd64/muster.dll"):
        assert (d / rel).is_file(), rel
    control = parse_control_like_iserv((d / "control").read_text(encoding="utf-8"))
    assert control[0]["id"] == drv["productId"] and control[0]["version"] == "1.2.3.4"
    assert control[0]["packageVersion"] == "1"
    dj = json.loads((d / "client" / "driver.json").read_text(encoding="utf-8"))
    assert dj["infPath"] == "driver\\muster.inf" and dj["catalogPath"] == "driver\\muster.cat"
    assert len(dj["infSha256"]) == 64

    p_dir = Path(prn["path"])
    product, dep = parse_control_like_iserv((p_dir / "control").read_text(encoding="utf-8"))
    assert product["name"] == "Drucker: R101 Süd" and product["setupScript"] == "install.ins"
    assert dep == {"_section": "ProductDependency", "action": "setup", "requiredProduct": drv["productId"],
                   "requiredStatus": "installed", "requirementType": "before"}
    pj = json.loads((p_dir / "client" / "printer.json").read_text(encoding="utf-8"))
    assert pj["driver"]["names"] == ["Muster Farbe 200 (Deutsch)", "Muster Farbe 200"]
    assert pj["port"]["name"] == "IP_10.0.1.50" and pj["printer"]["location"] == "Raum 101 – Süd"
    assert pj["defaults"] == {"paperSize": "A4", "duplex": None, "color": None}
    assert not (p_dir / "driver").exists()
    ins = (p_dir / "install.ins").read_bytes()
    ins.decode("ascii")
    assert b"WinBatch_Run /64Bit /TimeOutSeconds 900" in ins and b"ergebnis.ok" in ins and b"IncludeLog" in ins
    assert b"/TimeOutSeconds 1800" in (d / "install.ins").read_bytes()


def test_package_version_only_changes_with_content(api, world):
    builder, p = _setup(api, world)
    first = builder.build(p)
    again = builder.build(p)
    assert [x["packageVersion"] for x in again["packages"]] == [1, 1]
    changed = builder.build({**p, "address": "10.0.1.51"})
    assert [x["packageVersion"] for x in changed["packages"]] == [1, 2]
    server = {first["printerPackage"]: {"packageVersion": 7, "contentHash": "anders"}}
    bumped = builder.build({**p, "address": "10.0.1.52"}, server=server)
    assert bumped["packages"][1]["packageVersion"] == 8
    marker = json.loads((Path(bumped["packages"][1]["path"]) / ".druckbruecke").read_text())
    same = builder.build({**p, "address": "10.0.1.52"}, server={first["printerPackage"]: marker})
    assert same["packages"][1]["needsUpload"] is False


def test_client_scripts_are_ascii():
    folder = Path(__file__).resolve().parents[1] / "druckbruecke" / "client"
    for path in folder.iterdir():
        path.read_bytes().decode("ascii")
