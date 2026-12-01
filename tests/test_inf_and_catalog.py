from pathlib import Path

from druckbruecke.catalog import signer_info
from druckbruecke.inf import decode_inf_bytes, parse_printer_inf, scan_directory

from conftest import make_driver_tree


def test_decode_variants():
    assert decode_inf_bytes("ä".encode("utf-8")) == "ä"
    assert decode_inf_bytes(b"\xe4") == "ä"
    assert decode_inf_bytes(b"\xff\xfe" + "x=ä".encode("utf-16-le")) == "x=ä"
    assert decode_inf_bytes("[Version]".encode("utf-16-le")) == "[Version]"


def test_parse_models(tmp_path):
    root = make_driver_tree(tmp_path)
    inf = parse_printer_inf(str(root / "x64" / "muster.inf"), root=str(root))
    assert inf.is_printer
    assert inf.provider == "Muster AG"
    assert inf.driver_version == "1.2.3.4"
    assert inf.rel_path == "x64/muster.inf"
    assert inf.catalog_present
    assert inf.architectures == ["x64", "x86"]
    names = [m.name for m in inf.models]
    assert names == ['Fremd; Drucker "Spezial"', "Muster Farbe 200", "Muster Laser 100 PCL6"]
    laser = next(m for m in inf.models if m.name == "Muster Laser 100 PCL6")
    assert laser.hardware_ids == ["USBPRINT\\MusterLaser100", "WSDPRINT\\MusterLaser100", "LPTENUM\\Muster100"]
    farbe = next(m for m in inf.models if m.name == "Muster Farbe 200")
    assert farbe.driver_names() == ["Muster Farbe 200 (Deutsch)", "Muster Farbe 200"]
    assert "Muster Alt x86" not in names
    assert inf.source_dirs == ["amd64"]


def test_scan_skips_non_printer(tmp_path):
    infs, errors = scan_directory(str(make_driver_tree(tmp_path)))
    assert [i.inf_name for i in infs] == ["muster.inf"]
    assert errors == []


def test_signer_info_handles_garbage():
    info = signer_info(b"kein pkcs7")
    assert info["kind"] == "unknown" and info["error"]


def test_real_hp_driver(hp_dir: Path):
    infs, _ = scan_directory(str(hp_dir))
    names = [m.name for i in infs for m in i.models]
    assert "HP Universal Printing PCL 6 (v8.2.0)" in names
    signer = signer_info((hp_dir / "hpcu360u.cat").read_bytes())
    assert signer["kind"] == "vendor" and signer["publisher"] == "HP Inc."
