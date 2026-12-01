"""Auswertung von Windows-Treiber-INF-Dateien (Druckerklasse).

Liest Hersteller, Modelle, Version und Architektur so aus, wie es der Windows-Assistent
"Drucker hinzufügen" bei "Datenträger..." tut: [Version] -> [Manufacturer] -> Modellabschnitte
mit Plattform-Dekoration (NTamd64 ...). Zeichenketten-Tokens (%Name%) werden über [Strings]
aufgelöst; deutsche Varianten ([Strings.0407]) werden zusätzlich berücksichtigt.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

PRINTER_CLASS_GUID = "{4d36e979-e325-11ce-bfc1-08002be10318}"
GERMAN_LANGID = "0407"

ARCH_LABELS = {"amd64": "x64", "x86": "x86", "arm64": "ARM64", "ia64": "IA64"}


def decode_inf_bytes(data: bytes) -> str:
    """INF-Dateien sind UTF-16 (meist mit BOM), UTF-8 oder ANSI (cp1252)."""
    if data.startswith(b"\xff\xfe"):
        return data[2:].decode("utf-16-le", errors="replace")
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", errors="replace")
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    head = data[:400]
    if head and head.count(b"\x00") > len(head) // 4:
        # UTF-16 ohne BOM: Nullbytes an ungeraden (LE) bzw. geraden (BE) Positionen
        odd_nulls = head[1::2].count(b"\x00")
        even_nulls = head[0::2].count(b"\x00")
        return data.decode("utf-16-le" if odd_nulls >= even_nulls else "utf-16-be", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _strip_comment(line: str) -> str:
    """Entfernt ;-Kommentare außerhalb von Anführungszeichen."""
    in_quote = False
    for i, ch in enumerate(line):
        if ch == '"':
            in_quote = not in_quote
        elif ch == ";" and not in_quote:
            return line[:i]
    return line


def _split_fields(value: str) -> list[str]:
    """Teilt eine Werteliste an Kommas außerhalb von Anführungszeichen."""
    fields, cur, in_quote = [], [], False
    for ch in value:
        if ch == '"':
            in_quote = not in_quote
            cur.append(ch)
        elif ch == "," and not in_quote:
            fields.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    fields.append("".join(cur).strip())
    return fields


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        value = value[1:-1].replace('""', '"')
    return value


@dataclass
class InfLine:
    key: str | None  # None bei Zeilen ohne "="
    value: str


class InfFile:
    """Abschnitte und Einträge einer INF-Datei (Abschnittsnamen ohne Groß-/Kleinschreibung)."""

    def __init__(self, text: str):
        self.sections: dict[str, list[InfLine]] = {}
        self.section_names: dict[str, str] = {}
        self._parse(text)

    @classmethod
    def from_path(cls, path: str) -> "InfFile":
        with open(path, "rb") as fh:
            return cls(decode_inf_bytes(fh.read()))

    def _parse(self, text: str) -> None:
        current: list[InfLine] | None = None
        pending = ""
        for raw in text.splitlines():
            line = _strip_comment(raw).rstrip()
            if pending:
                line = pending + line.lstrip()
                pending = ""
            if line.endswith("\\"):
                pending = line[:-1]
                continue
            stripped = line.strip()
            if not stripped:
                continue
            m = re.match(r"^\[(.+?)\]\s*$", stripped)
            if m:
                name = m.group(1).strip()
                key = name.lower()
                self.section_names.setdefault(key, name)
                current = self.sections.setdefault(key, [])
                continue
            if current is None:
                continue
            k, sep, v = _partition_entry(stripped)
            if sep:
                current.append(InfLine(k.strip(), v.strip()))
            else:
                current.append(InfLine(None, stripped))

    def section(self, name: str) -> list[InfLine]:
        return self.sections.get(name.lower(), [])

    def has_section(self, name: str) -> bool:
        return name.lower() in self.sections

    def first_value(self, section: str, key: str) -> str | None:
        for entry in self.section(section):
            if entry.key is not None and entry.key.lower() == key.lower():
                return entry.value
        return None

    def strings(self, langid: str | None = None) -> dict[str, str]:
        """Tokens aus [Strings], optional überlagert mit [Strings.<langid>]."""
        table: dict[str, str] = {}
        for entry in self.section("Strings"):
            if entry.key is not None:
                table[_unquote(entry.key).lower()] = _unquote(entry.value)
        if langid:
            for entry in self.section(f"Strings.{langid}"):
                if entry.key is not None:
                    table[_unquote(entry.key).lower()] = _unquote(entry.value)
        return table


def _partition_entry(line: str) -> tuple[str, str, str]:
    """Teilt "key = value" am ersten "=" außerhalb von Anführungszeichen."""
    in_quote = False
    for i, ch in enumerate(line):
        if ch == '"':
            in_quote = not in_quote
        elif ch == "=" and not in_quote:
            return line[:i], "=", line[i + 1:]
    return line, "", ""


def expand_tokens(value: str, table: dict[str, str]) -> str:
    def repl(m: re.Match) -> str:
        token = m.group(1)
        if token == "":
            return "%"
        return table.get(token.lower(), m.group(0))

    return _unquote(re.sub(r"%([^%]*)%", repl, value.strip()))


@dataclass
class PrinterModel:
    name: str  # Modellname = Windows-Treibername (neutral, [Strings])
    manufacturer: str
    install_section: str
    hardware_ids: list[str] = field(default_factory=list)
    name_de: str | None = None  # abweichender Name aus [Strings.0407]

    def driver_names(self) -> list[str]:
        """Mögliche Treibernamen in der Reihenfolge, in der Windows sie versucht."""
        names = [self.name_de] if self.name_de and self.name_de != self.name else []
        return names + [self.name]


@dataclass
class PrinterInf:
    path: str  # absoluter Pfad
    rel_path: str  # relativ zur Importwurzel (mit "/")
    provider: str
    driver_date: str
    driver_version: str
    class_name: str
    is_printer: bool
    is_v4: bool
    catalog: str | None
    catalog_present: bool
    architectures: list[str]
    models: list[PrinterModel]
    source_dirs: list[str]  # relative Pfade aus [SourceDisksNames*]
    warnings: list[str] = field(default_factory=list)

    @property
    def inf_name(self) -> str:
        return os.path.basename(self.path)

    def x64_models(self) -> list[PrinterModel]:
        return self.models

    def to_dict(self, with_models: bool = True) -> dict:
        d = {
            "relPath": self.rel_path,
            "infName": self.inf_name,
            "provider": self.provider,
            "driverDate": self.driver_date,
            "driverVersion": self.driver_version,
            "className": self.class_name,
            "isV4": self.is_v4,
            "catalog": self.catalog,
            "catalogPresent": self.catalog_present,
            "architectures": self.architectures,
            "modelCount": len(self.models),
            "manufacturers": sorted({m.manufacturer for m in self.models}),
            "warnings": self.warnings,
        }
        if with_models:
            d["models"] = [
                {
                    "name": m.name,
                    "nameDe": m.name_de,
                    "manufacturer": m.manufacturer,
                    "hardwareIds": m.hardware_ids[:5],
                }
                for m in self.models
            ]
        return d


_ARCH_RE = re.compile(r"^nt(amd64|x86|arm64|ia64)(\..*)?$", re.IGNORECASE)


def parse_printer_inf(path: str, root: str | None = None, arch: str = "amd64") -> PrinterInf:
    """Wertet eine INF-Datei aus. Modelle werden für die gewünschte Architektur (Standard x64) gelistet."""
    inf = InfFile.from_path(path)
    neutral = inf.strings()
    german = inf.strings(GERMAN_LANGID)
    warnings: list[str] = []

    class_name = _unquote(inf.first_value("Version", "Class") or "")
    class_guid = _unquote(inf.first_value("Version", "ClassGUID") or "").lower()
    is_printer = class_name.lower() == "printer" or class_guid == PRINTER_CLASS_GUID
    provider = expand_tokens(inf.first_value("Version", "Provider") or "", neutral)
    driver_ver = inf.first_value("Version", "DriverVer") or ""
    parts = [p.strip() for p in driver_ver.split(",")]
    driver_date = parts[0] if parts and parts[0] else ""
    driver_version = parts[1] if len(parts) > 1 else ""
    class_ver = _unquote(inf.first_value("Version", "ClassVer") or "")
    is_v4 = class_ver.startswith("4")

    catalog = None
    for key in (f"CatalogFile.NT{arch}", "CatalogFile.NT", "CatalogFile"):
        val = inf.first_value("Version", key)
        if val:
            catalog = _unquote(val)
            break
    inf_dir = os.path.dirname(path)
    catalog_present = bool(catalog) and _exists_ci(inf_dir, catalog)

    architectures: set[str] = set()
    models: dict[str, PrinterModel] = {}
    for entry in inf.section("Manufacturer"):
        if entry.key is None:
            # Form ohne "=": nur Abschnittsname
            mfg_name = expand_tokens(entry.value, neutral)
            fields = [entry.value]
        else:
            mfg_name = expand_tokens(entry.key, neutral)
            fields = _split_fields(entry.value)
        base = _unquote(fields[0]) if fields else ""
        decorations = [_unquote(f) for f in fields[1:] if f.strip()]
        if not base:
            continue
        model_sections: list[str] = []
        if decorations:
            for deco in decorations:
                m = _ARCH_RE.match(deco)
                if m:
                    architectures.add(m.group(1).lower())
                    if m.group(1).lower() == arch:
                        model_sections.append(f"{base}.{deco}")
                elif deco.lower() == "nt":
                    architectures.add("x86")
        else:
            # Undekoriert: unter x64-Windows nicht nutzbar (nur x86)
            architectures.add("x86")
        for sec in model_sections:
            if not inf.has_section(sec):
                warnings.append(f"Modellabschnitt [{sec}] fehlt")
                continue
            for line in inf.section(sec):
                if line.key is None:
                    continue
                name = expand_tokens(line.key, neutral)
                name_de = expand_tokens(line.key, german)
                vals = _split_fields(line.value)
                install = vals[0] if vals else ""
                hwids = [v for v in (_unquote(x) for x in vals[1:]) if v]
                if not name or name in models:
                    if name in models:
                        for h in hwids:
                            if h not in models[name].hardware_ids:
                                models[name].hardware_ids.append(h)
                    continue
                models[name] = PrinterModel(
                    name=name,
                    manufacturer=mfg_name,
                    install_section=install,
                    hardware_ids=hwids,
                    name_de=name_de if name_de != name else None,
                )

    source_dirs: list[str] = []
    for key, name in inf.section_names.items():
        if key == "sourcedisksnames" or key.startswith("sourcedisksnames."):
            if "." in key and not key.endswith(arch) and key != "sourcedisksnames":
                continue
            for line in inf.section(name):
                if line.key is None:
                    continue
                vals = _split_fields(line.value)
                if len(vals) >= 4 and _unquote(vals[3]):
                    sub = _unquote(vals[3]).replace("\\", "/").strip("/")
                    if sub and sub not in source_dirs:
                        source_dirs.append(sub)

    if is_printer and not models:
        warnings.append("Keine Modelle für x64 (NTamd64) gefunden")
    if is_printer and not catalog:
        warnings.append("Keine Katalogdatei angegeben – Treiber ist vermutlich nicht signiert")
    elif is_printer and not catalog_present:
        warnings.append(f"Katalogdatei {catalog} fehlt im Treiberordner")

    root = root or inf_dir
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    return PrinterInf(
        path=os.path.abspath(path),
        rel_path=rel,
        provider=provider,
        driver_date=driver_date,
        driver_version=driver_version,
        class_name=class_name,
        is_printer=is_printer,
        is_v4=is_v4,
        catalog=catalog,
        catalog_present=catalog_present,
        architectures=sorted(ARCH_LABELS.get(a, a) for a in architectures),
        models=sorted(models.values(), key=lambda m: (m.manufacturer.lower(), m.name.lower())),
        source_dirs=source_dirs,
        warnings=warnings,
    )


def _exists_ci(directory: str, name: str) -> bool:
    """Dateiprüfung ohne Groß-/Kleinschreibung (Windows-Treiber auf macOS/Linux)."""
    try:
        entries = os.listdir(directory)
    except OSError:
        return False
    lname = name.lower()
    return any(e.lower() == lname for e in entries)


def scan_directory(root: str, arch: str = "amd64") -> tuple[list[PrinterInf], list[str]]:
    """Sucht rekursiv alle Drucker-INFs. Gibt (Drucker-INFs, Fehlermeldungen) zurück."""
    results: list[PrinterInf] = []
    errors: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            if not fn.lower().endswith(".inf"):
                continue
            full = os.path.join(dirpath, fn)
            try:
                parsed = parse_printer_inf(full, root=root, arch=arch)
            except Exception as exc:  # defekte INF nicht den ganzen Import abbrechen lassen
                errors.append(f"{os.path.relpath(full, root)}: {exc}")
                continue
            if parsed.is_printer:
                results.append(parsed)
    return results, errors
