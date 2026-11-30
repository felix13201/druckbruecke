"""Tests für INF-Auswertung und Paketerzeugung.  Start: python3 -m unittest discover -s tests"""

import json
import os
import re
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from printerdeploy.builder import BuildError, Builder, normalize_printer, port_name, validate_printer  # noqa: E402
from printerdeploy.inf import decode_inf_bytes, parse_printer_inf, scan_directory  # noqa: E402
from printerdeploy.library import DriverLibrary  # noqa: E402
from printerdeploy.storage import Store, slugify  # noqa: E402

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


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def load_json(path):
    return json.loads(read_text(path))


def write_utf16(path, text):
    with open(path, "wb") as fh:
        fh.write(b"\xff\xfe" + text.replace("\n", "\r\n").encode("utf-16-le"))


def make_driver(root):
    os.makedirs(os.path.join(root, "x64", "amd64"))
    write_utf16(os.path.join(root, "x64", "muster.inf"), SAMPLE_INF)
    with open(os.path.join(root, "x64", "muster.cat"), "wb") as fh:
        fh.write(b"CAT")
    with open(os.path.join(root, "x64", "amd64", "muster.dll"), "wb") as fh:
        fh.write(b"DLL")
    with open(os.path.join(root, "x64", "scanner.inf"), "w") as fh:
        fh.write("[Version]\nClass=Image\n")
    return root


def parse_control_like_iserv(text):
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


class InfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        make_driver(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_decode_variants(self):
        self.assertEqual(decode_inf_bytes("ä".encode("utf-8")), "ä")
        self.assertEqual(decode_inf_bytes(b"\xe4"), "ä")
        self.assertEqual(decode_inf_bytes(b"\xff\xfe" + "x=ä".encode("utf-16-le")), "x=ä")
        self.assertEqual(decode_inf_bytes("[Version]".encode("utf-16-le")), "[Version]")

    def test_parse_models(self):
        inf = parse_printer_inf(os.path.join(self.tmp, "x64", "muster.inf"), root=self.tmp)
        self.assertTrue(inf.is_printer)
        self.assertEqual(inf.provider, "Muster AG")
        self.assertEqual(inf.driver_version, "1.2.3.4")
        self.assertEqual(inf.rel_path, "x64/muster.inf")
        self.assertTrue(inf.catalog_present)
        self.assertEqual(inf.architectures, ["x64", "x86"])
        names = [m.name for m in inf.models]
        self.assertEqual(names, ['Fremd; Drucker "Spezial"', "Muster Farbe 200", "Muster Laser 100 PCL6"])
        laser = next(m for m in inf.models if m.name == "Muster Laser 100 PCL6")
        self.assertEqual(laser.hardware_ids, ["USBPRINT\\MusterLaser100", "WSDPRINT\\MusterLaser100", "LPTENUM\\Muster100"])
        farbe = next(m for m in inf.models if m.name == "Muster Farbe 200")
        self.assertEqual(farbe.name_de, "Muster Farbe 200 (Deutsch)")
        self.assertEqual(farbe.driver_names(), ["Muster Farbe 200 (Deutsch)", "Muster Farbe 200"])
        self.assertNotIn("Muster Alt x86", names)
        self.assertEqual(inf.source_dirs, ["amd64"])

    def test_scan_skips_non_printer(self):
        infs, errors = scan_directory(self.tmp)
        self.assertEqual([i.inf_name for i in infs], ["muster.inf"])
        self.assertEqual(errors, [])

    def test_real_hp_upd_if_available(self):
        path = os.environ.get("HP_UPD_DIR")
        if not path or not os.path.isdir(path):
            self.skipTest("HP_UPD_DIR nicht gesetzt")
        infs, _ = scan_directory(path)
        names = [m.name for i in infs for m in i.models]
        self.assertIn("HP Universal Printing PCL 6 (v8.2.0)", names)


class BuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.tmp, "data"))
        self.lib = DriverLibrary(self.store)
        self.builder = Builder(self.store, self.lib)
        src = make_driver(os.path.join(self.tmp, "src"))
        self.meta = self.lib.import_path(src)
        self.cfg = self.store.config()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def printer(self, **kw):
        data = {
            "name": "R101 Muster Farbe",
            "address": "10.0.1.50",
            "location": "Raum 101 – Süd",
            "driver": {"libId": self.meta["id"], "inf": "x64/muster.inf", "model": "Muster Farbe 200"},
        }
        data.update(kw)
        return normalize_printer(data, self.cfg)

    def test_ids_and_port(self):
        p = self.printer()
        self.assertEqual(p["id"], "drucker-r101-muster-farbe")
        self.assertEqual(port_name("RAW", "10.0.1.50", 9100, ""), "IP_10.0.1.50")
        self.assertEqual(port_name("RAW", "10.0.1.50", 9101, ""), "IP_10.0.1.50_9101")
        self.assertEqual(port_name("LPR", "drucker1", 515, "lp"), "LPR_drucker1_lp")
        self.assertEqual(slugify("Lehrerzimmer Süd / Kopierer"), "lehrerzimmer-sued-kopierer")

    def test_validation(self):
        self.assertEqual(validate_printer(self.printer(), self.lib), [])
        self.assertTrue(validate_printer(self.printer(address="10.0.1.300"), self.lib))
        self.assertTrue(validate_printer(self.printer(name="A,B"), self.lib))
        self.assertTrue(validate_printer(self.printer(protocol="LPR", lprQueue=""), self.lib))
        bad_model = self.printer()
        bad_model["driver"]["model"] = "Gibt es nicht"
        self.assertTrue(validate_printer(bad_model, self.lib))
        self.assertEqual(validate_printer(self.printer(address="drucker-r101.schule.local"), self.lib), [])

    def test_build_packages(self):
        res = self.builder.build_printer(self.printer())
        drv, prn = res["packages"]
        self.assertEqual(drv["productId"], "druckertreiber-muster-ag-muster")
        self.assertEqual(prn["productId"], "drucker-r101-muster-farbe")

        # Treiberpaket
        d = drv["path"]
        for rel in ("control", "install.ins", "remove.ins", "logo.png", ".druckerverteilung",
                    "client/driver.json", "client/Install-Driver.ps1", "client/PrinterDeploy.psm1",
                    "driver/muster.inf", "driver/muster.cat", "driver/amd64/muster.dll"):
            self.assertTrue(os.path.isfile(os.path.join(d, rel)), rel)
        self.assertFalse(os.path.exists(os.path.join(d, "driver", "scanner.inf.bak")))
        control = parse_control_like_iserv(read_text(os.path.join(d, "control")))
        self.assertEqual(control[0]["id"], "druckertreiber-muster-ag-muster")
        self.assertEqual(control[0]["version"], "1.2.3.4")
        self.assertEqual(control[0]["packageVersion"], "1")
        dj = load_json(os.path.join(d, "client", "driver.json"))
        self.assertEqual(dj["infPath"], "driver\\muster.inf")
        self.assertEqual(dj["catalogPath"], "driver\\muster.cat")
        self.assertEqual(len(dj["infSha256"]), 64)

        # Druckerpaket
        p = prn["path"]
        control = parse_control_like_iserv(read_text(os.path.join(p, "control")))
        product, dep = control
        self.assertEqual(product["_section"], "Product")
        self.assertEqual(product["name"], "Drucker: R101 Muster Farbe")
        self.assertEqual(product["setupScript"], "install.ins")
        self.assertEqual(dep["_section"], "ProductDependency")
        self.assertEqual(dep["requiredProduct"], "druckertreiber-muster-ag-muster")
        self.assertEqual(dep["requiredStatus"], "installed")
        self.assertEqual(dep["requirementType"], "before")
        pj = load_json(os.path.join(p, "client", "printer.json"))
        self.assertEqual(pj["driver"]["names"], ["Muster Farbe 200 (Deutsch)", "Muster Farbe 200"])
        self.assertEqual(pj["port"]["name"], "IP_10.0.1.50")
        self.assertEqual(pj["printer"]["location"], "Raum 101 – Süd")
        self.assertEqual(pj["defaults"], {"paperSize": "A4", "duplex": None, "color": None})
        self.assertFalse(os.path.exists(os.path.join(p, "driver")))
        ins = read_bytes(os.path.join(p, "install.ins"))
        ins.decode("ascii")
        self.assertIn(b"Install-Printer.ps1", ins)
        self.assertIn(b"IncludeLog", ins)
        self.assertIn(b"WinBatch_Run /64Bit /TimeOutSeconds 900", ins)
        self.assertIn(b"ergebnis.ok", ins)
        drv_ins = read_bytes(os.path.join(d, "install.ins"))
        self.assertIn(b"/TimeOutSeconds 1800", drv_ins)

    def test_package_version_only_changes_with_content(self):
        p = self.printer()
        first = self.builder.build_printer(p)
        again = self.builder.build_printer(p)
        self.assertEqual([x["packageVersion"] for x in again["packages"]], [1, 1])
        changed = self.builder.build_printer(self.printer(address="10.0.1.51"))
        self.assertEqual([x["packageVersion"] for x in changed["packages"]], [1, 2])
        # Server hat bereits neuere Version mit anderem Inhalt -> darüber hinaus erhöhen
        server = {first["printerPackage"]: {"packageVersion": 7, "contentHash": "anders"}}
        bumped = self.builder.build_printer(self.printer(address="10.0.1.52"), server=server)
        self.assertEqual(bumped["packages"][1]["packageVersion"], 8)
        # Server ist identisch -> kein Upload nötig
        marker = load_json(os.path.join(bumped["packages"][1]["path"], ".druckerverteilung"))
        same = self.builder.build_printer(self.printer(address="10.0.1.52"),
                                          server={first["printerPackage"]: marker})
        self.assertFalse(same["packages"][1]["needsUpload"])

    def test_invalid_printer_raises(self):
        with self.assertRaises(BuildError):
            self.builder.build_printer(self.printer(address=""))


class ClientScriptTests(unittest.TestCase):
    def test_scripts_are_ascii(self):
        folder = os.path.join(ROOT, "printerdeploy", "client")
        for name in os.listdir(folder):
            with open(os.path.join(folder, name), "rb") as fh:
                fh.read().decode("ascii")  # PowerShell 5.1 liest Skripte ohne BOM als ANSI


if __name__ == "__main__":
    unittest.main()
