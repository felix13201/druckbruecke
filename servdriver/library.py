"""Zentrale Treiberbibliothek: Herstellerpakete importieren (ZIP, per 7-Zip auch EXE/CAB/7z) und auswerten."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import uuid
import zipfile
from pathlib import Path

from .catalog import signer_info
from .config import Settings
from .db import Database, dumps, now
from .inf import parse_printer_inf, scan_directory
from .text import slugify

ARCHIVE_SUFFIXES = (".zip", ".exe", ".cab", ".7z", ".msi", ".rar")


class LibraryError(Exception):
    pass


def find_7zip() -> str | None:
    for name in ("7zz", "7z", "7za"):
        path = shutil.which(name)
        if path:
            return path
    return None


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def hash_tree(root: Path) -> str:
    """SHA-256 über relative Pfade und Inhalte aller Dateien (stabil sortiert)."""
    h = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            full = Path(dirpath) / fn
            h.update(full.relative_to(root).as_posix().encode("utf-8") + b"\0")
            with open(full, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
            h.update(b"\0")
    return h.hexdigest()


def tree_size(root: Path) -> int:
    return sum(f.stat().st_size for f in root.rglob("*") if f.is_file())


def _safe_extract_zip(zip_path: Path, target: Path) -> None:
    target_abs = target.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        total = sum(i.file_size for i in zf.infolist())
        if total > 8 * 1024 ** 3:
            raise LibraryError("Das Archiv ist entpackt größer als 8 GB.")
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            parts = [p for p in name.split("/") if p]
            if name.startswith("/") or ".." in parts or (parts and ":" in parts[0]):
                raise LibraryError(f"Unsicherer Pfad im Archiv: {info.filename}")
            dest = (target_abs / "/".join(parts)).resolve()
            if dest != target_abs and target_abs not in dest.parents:
                raise LibraryError(f"Unsicherer Pfad im Archiv: {info.filename}")
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)


def _extract_7zip(archive: Path, target: Path) -> None:
    exe = find_7zip()
    if not exe:
        raise LibraryError("Für EXE-, CAB- und 7z-Pakete wird 7-Zip auf dem Server benötigt. "
                           "Alternativ das Paket vorher entpacken und als ZIP hochladen.")
    proc = subprocess.run([exe, "x", "-y", f"-o{target}", str(archive)],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900)
    if proc.returncode != 0:
        raise LibraryError(f"7-Zip konnte {archive.name} nicht entpacken.")
    for path in list(target.rglob("*")):
        if path.is_symlink():
            path.unlink()


class DriverLibrary:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings

    # -------------------------------------------------------------- Pfade
    def entry_dir(self, driver_id: str) -> Path:
        if not driver_id or "/" in driver_id or "\\" in driver_id or driver_id.startswith("."):
            raise KeyError(driver_id)
        return self.settings.drivers_dir / driver_id

    def files_dir(self, driver_id: str) -> Path:
        return self.entry_dir(driver_id) / "files"

    # -------------------------------------------------------------- Lesen
    def _row(self, driver_id: str) -> dict:
        row = self.db.one("SELECT * FROM drivers WHERE id = ?", (driver_id,))
        if not row:
            raise KeyError(driver_id)
        return row

    def get(self, driver_id: str) -> dict:
        row = self._row(driver_id)
        meta = _loads(row["meta"])
        return {
            "id": row["id"],
            "label": row["label"],
            "sourceName": row["source_name"],
            "provider": row["provider"],
            "modelCount": row["model_count"],
            "sizeBytes": row["size_bytes"],
            "importedAt": row["imported_at"],
            "importedBy": row["imported_by"],
            "infs": meta.get("infs", []),
            "errors": meta.get("errors", []),
            "treeHash": meta.get("treeHash"),
        }

    def list(self) -> list[dict]:
        rows = self.db.all(
            "SELECT d.*, u.display_name AS importer, u.username AS importer_login, "
            "(SELECT COUNT(*) FROM printers p WHERE p.driver_id = d.id) AS printer_count "
            "FROM drivers d LEFT JOIN users u ON u.id = d.imported_by ORDER BY d.imported_at DESC")
        out = []
        for row in rows:
            meta = _loads(row["meta"])
            out.append({
                "id": row["id"],
                "label": row["label"],
                "sourceName": row["source_name"],
                "provider": row["provider"],
                "modelCount": row["model_count"],
                "sizeBytes": row["size_bytes"],
                "importedAt": row["imported_at"],
                "importedBy": row["importer"] or row["importer_login"] or "",
                "printerCount": row["printer_count"],
                "infs": [{k: v for k, v in i.items() if k != "models"} for i in meta.get("infs", [])],
            })
        return out

    def inf(self, driver_id: str, rel_path: str) -> dict:
        for item in self.get(driver_id)["infs"]:
            if item["relPath"] == rel_path:
                return item
        raise KeyError(f"{driver_id}:{rel_path}")

    # -------------------------------------------------------------- Import
    def import_archive(self, archive: Path, original_name: str, user_id: int | None) -> dict:
        name = Path(original_name).name or "treiber.zip"
        lower = name.lower()
        if not lower.endswith(ARCHIVE_SUFFIXES):
            raise LibraryError("Bitte ein Treiberpaket als ZIP, EXE, CAB oder 7z hochladen.")
        driver_id = f"{slugify(Path(name).stem, 40) or 'treiber'}-{uuid.uuid4().hex[:8]}"
        entry = self.entry_dir(driver_id)
        files = entry / "files"
        files.mkdir(parents=True)
        try:
            if zipfile.is_zipfile(archive):
                _safe_extract_zip(archive, files)
            else:
                _extract_7zip(archive, files)
            infs, errors = scan_directory(str(files))
            infs = [i for i in infs if i.models]
            if not infs:
                hint = " Enthält das Paket nur einen Installer, zuerst entpacken." if lower.endswith(".exe") else ""
                raise LibraryError("Keine Druckertreiber für Windows x64 gefunden (INF mit Class=Printer und "
                                   "NTamd64-Modellen)." + hint)
            tree = hash_tree(files)
            dup = self.db.one("SELECT id, label FROM drivers WHERE json_extract(meta, '$.treeHash') = ?", (tree,))
            if dup:
                raise LibraryError(f"Dieser Treiber ist bereits als „{dup['label']}“ in der Bibliothek.")
            inf_dicts = []
            for inf in infs:
                d = inf.to_dict()
                d["signer"] = None
                if inf.catalog and inf.catalog_present:
                    cat = _find_ci(Path(inf.path).parent, inf.catalog)
                    if cat:
                        d["signer"] = signer_info(cat.read_bytes())
                inf_dicts.append(d)
            meta = {"infs": inf_dicts, "errors": errors[:20], "treeHash": tree, "bundleHashes": {}}
            provider = infs[0].provider
            label = Path(name).stem
            self.db.execute(
                "INSERT INTO drivers (id, label, source_name, provider, model_count, size_bytes, meta, imported_at, "
                "imported_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (driver_id, label, name, provider, sum(len(i.models) for i in infs), tree_size(files), dumps(meta),
                 now(), user_id))
            return self.get(driver_id)
        except BaseException:
            shutil.rmtree(entry, ignore_errors=True)
            raise

    def rename(self, driver_id: str, label: str) -> None:
        self._row(driver_id)
        self.db.execute("UPDATE drivers SET label = ? WHERE id = ?", (label, driver_id))

    def delete(self, driver_id: str) -> None:
        self._row(driver_id)
        if self.db.scalar("SELECT COUNT(*) FROM printers WHERE driver_id = ?", (driver_id,)):
            raise LibraryError("Der Treiber wird noch von Druckern verwendet.")
        self.db.execute("DELETE FROM drivers WHERE id = ?", (driver_id,))
        shutil.rmtree(self.entry_dir(driver_id), ignore_errors=True)

    # -------------------------------------------------------------- Bündel für das Treiberpaket
    def inf_file(self, driver_id: str, rel_path: str) -> Path:
        root = self.files_dir(driver_id).resolve()
        full = (root / rel_path).resolve()
        if root not in full.parents:
            raise KeyError(rel_path)
        return full

    def bundle_root(self, driver_id: str, rel_path: str) -> str:
        """Relativer Ordner (zur Importwurzel), der alle Dateien der INF enthält."""
        parsed = parse_printer_inf(str(self.inf_file(driver_id, rel_path)), root=str(self.files_dir(driver_id)))
        parts = [p for p in os.path.dirname(rel_path).split("/") if p]
        ups = 0
        for d in parsed.source_dirs:
            segs = d.split("/")
            n = 0
            while n < len(segs) and segs[n] == "..":
                n += 1
            ups = max(ups, n)
        ups = min(ups, len(parts))
        return "/".join(parts[: len(parts) - ups])

    def bundle_hash(self, driver_id: str, root_rel: str) -> str:
        row = self._row(driver_id)
        meta = _loads(row["meta"])
        cached = meta.get("bundleHashes", {}).get(root_rel)
        if cached:
            return cached
        digest = hash_tree(self.files_dir(driver_id) / root_rel)
        meta.setdefault("bundleHashes", {})[root_rel] = digest
        self.db.execute("UPDATE drivers SET meta = ? WHERE id = ?", (dumps(meta), driver_id))
        return digest

    def catalog_file(self, driver_id: str, rel_path: str) -> Path | None:
        info = self.inf(driver_id, rel_path)
        if not info.get("catalog"):
            return None
        return _find_ci(self.inf_file(driver_id, rel_path).parent, info["catalog"])


def _find_ci(directory: Path, name: str) -> Path | None:
    try:
        for entry in directory.iterdir():
            if entry.name.lower() == name.lower():
                return entry
    except OSError:
        return None
    return None


def _loads(text: str) -> dict:
    import json

    return json.loads(text or "{}")
