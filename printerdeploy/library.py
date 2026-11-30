"""Treiberbibliothek: Herstellertreiber importieren (Ordner, ZIP, per 7-Zip auch EXE/CAB) und auswerten."""

from __future__ import annotations

import datetime as _dt
import hashlib
import os
import shutil
import subprocess
import tempfile
import uuid
import zipfile

from .inf import PrinterInf, parse_printer_inf, scan_directory
from .storage import Store, read_json, slugify, write_json

SEVEN_ZIP_NAMES = ("7zz", "7z", "7za")
SEVEN_ZIP_SUFFIXES = (".exe", ".cab", ".7z", ".msi", ".rar")


class ImportError_(Exception):
    pass


def find_7zip() -> str | None:
    for name in SEVEN_ZIP_NAMES:
        path = shutil.which(name)
        if path:
            return path
    for candidate in (r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe"):
        if os.path.exists(candidate):
            return candidate
    return None


def _safe_extract_zip(zip_path: str, target: str) -> None:
    target_abs = os.path.abspath(target)
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/"):
                raise ImportError_(f"Unsicherer Pfad im ZIP: {info.filename}")
            dest = os.path.abspath(os.path.join(target_abs, name))
            if not dest.startswith(target_abs + os.sep) and dest != target_abs:
                raise ImportError_(f"Unsicherer Pfad im ZIP: {info.filename}")
            if info.is_dir():
                os.makedirs(dest, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with zf.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)


def _extract_7zip(archive: str, target: str) -> None:
    exe = find_7zip()
    if not exe:
        raise ImportError_(
            "Für EXE-/CAB-Treiberpakete wird 7-Zip benötigt (macOS: 'brew install sevenzip'). "
            "Alternativ das Paket vorher entpacken und den Ordner importieren."
        )
    proc = subprocess.run(
        [exe, "x", "-y", f"-o{target}", archive],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=600,
    )
    if proc.returncode != 0:
        raise ImportError_(f"7-Zip konnte {os.path.basename(archive)} nicht entpacken:\n{proc.stdout[-2000:]}")
    # Unsichere Pfade (absolute oder ..) erzeugt 7-Zip nicht außerhalb von -o; Symlinks entfernen
    for dirpath, dirnames, filenames in os.walk(target):
        for n in dirnames + filenames:
            p = os.path.join(dirpath, n)
            if os.path.islink(p):
                os.unlink(p)


def _copy_tree(src: str, dst: str) -> None:
    shutil.copytree(src, dst, symlinks=False, ignore=shutil.ignore_patterns(".DS_Store", "__MACOSX", "Thumbs.db"))


def hash_tree(root: str) -> str:
    """SHA-256 über relative Pfade und Inhalte aller Dateien (stabil sortiert)."""
    h = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            h.update(rel.encode("utf-8") + b"\0")
            with open(full, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
            h.update(b"\0")
    return h.hexdigest()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


class DriverLibrary:
    def __init__(self, store: Store):
        self.store = store

    # Lesen
    def entry_dir(self, lib_id: str) -> str:
        if not lib_id or "/" in lib_id or "\\" in lib_id or lib_id.startswith("."):
            raise KeyError(lib_id)
        return os.path.join(self.store.drivers_dir, lib_id)

    def files_dir(self, lib_id: str) -> str:
        return os.path.join(self.entry_dir(lib_id), "files")

    def meta(self, lib_id: str) -> dict:
        meta = read_json(os.path.join(self.entry_dir(lib_id), "meta.json"), None)
        if meta is None:
            raise KeyError(lib_id)
        return meta

    def list(self) -> list[dict]:
        out = []
        for name in sorted(os.listdir(self.store.drivers_dir)):
            try:
                meta = self.meta(name)
            except KeyError:
                continue
            summary = {k: v for k, v in meta.items() if k not in ("infs", "bundleHashes")}
            summary["infs"] = [{k: v for k, v in i.items() if k != "models"} for i in meta.get("infs", [])]
            out.append(summary)
        out.sort(key=lambda m: m.get("importedAt", ""), reverse=True)
        return out

    def inf(self, lib_id: str, rel_path: str) -> dict:
        for i in self.meta(lib_id).get("infs", []):
            if i["relPath"] == rel_path:
                return i
        raise KeyError(f"{lib_id}:{rel_path}")

    def parse_inf(self, lib_id: str, rel_path: str) -> PrinterInf:
        root = self.files_dir(lib_id)
        full = os.path.normpath(os.path.join(root, rel_path))
        if not full.startswith(os.path.abspath(root) + os.sep):
            raise KeyError(rel_path)
        return parse_printer_inf(full, root=root)

    # Importieren
    def import_path(self, source: str, label: str | None = None) -> dict:
        source = os.path.abspath(os.path.expanduser(source.strip().strip('"').strip("'")))
        if not os.path.exists(source):
            raise ImportError_(f"Pfad nicht gefunden: {source}")
        base_name = os.path.basename(source.rstrip(os.sep)) or "treiber"
        lib_id = f"{slugify(os.path.splitext(base_name)[0], 40) or 'treiber'}-{uuid.uuid4().hex[:6]}"
        entry = self.entry_dir(lib_id)
        files = os.path.join(entry, "files")
        os.makedirs(entry)
        try:
            if os.path.isdir(source):
                _copy_tree(source, files)
            elif zipfile.is_zipfile(source):
                os.makedirs(files)
                _safe_extract_zip(source, files)
            elif source.lower().endswith(SEVEN_ZIP_SUFFIXES):
                os.makedirs(files)
                _extract_7zip(source, files)
            elif source.lower().endswith(".inf"):
                _copy_tree(os.path.dirname(source), files)
            else:
                raise ImportError_("Bitte einen Treiberordner, eine ZIP-Datei oder eine INF-Datei angeben.")
            return self._index(lib_id, label or base_name, source)
        except BaseException:
            shutil.rmtree(entry, ignore_errors=True)
            raise

    def import_upload(self, filename: str, data_stream, length: int) -> dict:
        """Import einer hochgeladenen Datei (ZIP/EXE) aus dem Browser."""
        suffix = os.path.splitext(filename)[1].lower() or ".zip"
        with tempfile.TemporaryDirectory(prefix="druckerverteilung-") as tmp:
            path = os.path.join(tmp, os.path.basename(filename) or f"upload{suffix}")
            remaining = length
            with open(path, "wb") as out:
                while remaining > 0:
                    chunk = data_stream.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        break
                    out.write(chunk)
                    remaining -= len(chunk)
            if remaining:
                raise ImportError_("Upload unvollständig.")
            return self.import_path(path, label=filename)

    def _index(self, lib_id: str, label: str, source: str) -> dict:
        root = self.files_dir(lib_id)
        infs, errors = scan_directory(root)
        infs = [i for i in infs if i.models]
        if not infs:
            raise ImportError_(
                "Keine Druckertreiber für Windows x64 gefunden (INF mit Class=Printer und NTamd64-Modellen). "
                "Ist das Paket noch verpackt (EXE)? Dann zuerst entpacken."
                + (f"\nFehler: {'; '.join(errors[:5])}" if errors else "")
            )
        meta = {
            "id": lib_id,
            "label": label,
            "source": source,
            "importedAt": _dt.datetime.now().isoformat(timespec="seconds"),
            "provider": infs[0].provider,
            "modelCount": sum(len(i.models) for i in infs),
            "infs": [i.to_dict() for i in infs],
            "errors": errors,
            "bundleHashes": {},
        }
        write_json(os.path.join(self.entry_dir(lib_id), "meta.json"), meta)
        return {k: v for k, v in meta.items() if k != "bundleHashes"}

    def delete(self, lib_id: str) -> None:
        shutil.rmtree(self.entry_dir(lib_id))

    # Bündel (Ordner, der ins Treiberpaket kommt)
    def bundle_root(self, lib_id: str, rel_path: str) -> str:
        """Relativer Ordner (zur Importwurzel), der alle Dateien der INF enthält."""
        parsed = self.parse_inf(lib_id, rel_path)
        inf_dir = os.path.dirname(rel_path)
        ups = 0
        for d in parsed.source_dirs:
            parts = d.split("/")
            n = 0
            while n < len(parts) and parts[n] == "..":
                n += 1
            ups = max(ups, n)
        parts = [p for p in inf_dir.split("/") if p]
        if ups > len(parts):
            ups = len(parts)
        return "/".join(parts[: len(parts) - ups])

    def bundle_hash(self, lib_id: str, root_rel: str) -> str:
        meta_path = os.path.join(self.entry_dir(lib_id), "meta.json")
        meta = read_json(meta_path, {})
        cached = meta.get("bundleHashes", {}).get(root_rel)
        if cached:
            return cached
        digest = hash_tree(os.path.join(self.files_dir(lib_id), root_rel))
        meta.setdefault("bundleHashes", {})[root_rel] = digest
        write_json(meta_path, meta)
        return digest
