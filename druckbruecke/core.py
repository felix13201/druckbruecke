"""Gemeinsame Dienste und Abläufe der Anwendung (unabhängig von HTTP)."""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

from .builder import BuildError, PackageBuilder
from .config import Settings
from .db import Database, dumps, now
from .iserv import IServClient, IServError
from .jobs import JobRunner
from .library import DriverLibrary
from .printers import from_row, port_name
from .security import SecretBox, new_setup_code

log = logging.getLogger("druckbruecke")


class NotFound(Exception):
    pass


class Conflict(Exception):
    def __init__(self, message: str, code: str = "conflict", **extra):
        super().__init__(message)
        self.code = code
        self.extra = extra


class JobError(Exception):
    """Erwarteter Fehler in einem Auftrag (ohne Stacktrace im Server-Log)."""
    expected = True


class Core:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.db = Database(settings.db_path)
        self.db.migrate()
        self.box = SecretBox(settings.secret_key)
        self.library = DriverLibrary(self.db, settings)
        self.builder = PackageBuilder(self.db, self.library, settings.build_dir)
        self.jobs = JobRunner(self.db, settings.job_workers)
        self.jobs.recover()
        self.housekeeping()
        self.setup_token: str | None = None
        if not self.db.scalar("SELECT COUNT(*) FROM users"):
            self.setup_token = self._load_setup_token()
            log.warning("Noch kein Benutzer vorhanden. Einrichtungscode für den ersten Administrator: %s",
                        self.setup_token)
        else:
            self.settings.setup_code_file.unlink(missing_ok=True)

    def _load_setup_token(self) -> str:
        """Einrichtungscode bis zur Ersteinrichtung gleich lassen (auch über Neustarts) und in einer Datei ablegen,
        damit Installer und `druckbruecke info` ihn anzeigen können."""
        path = self.settings.setup_code_file
        try:
            token = path.read_text(encoding="ascii").strip()
            if len(token) >= 12:
                return token
        except (OSError, UnicodeDecodeError):
            pass
        token = new_setup_code()
        path.unlink(missing_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(token + "\n")
        return token

    def finish_setup(self) -> None:
        self.setup_token = None
        self.settings.setup_code_file.unlink(missing_ok=True)

    def close(self) -> None:
        self.jobs.shutdown()

    JOB_RETENTION_DAYS = 365

    def housekeeping(self) -> None:
        """Aufräumen beim Start: abgelaufene Sitzungen, alte Aufträge, Upload-Reste, verwaiste Build-Ordner."""
        import datetime as _dt
        import time

        cutoff = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=self.JOB_RETENTION_DAYS)).isoformat(timespec="seconds")
        self.db.execute("DELETE FROM sessions WHERE expires_at < ?", (now(),))
        self.db.execute("DELETE FROM jobs WHERE created_at < ? AND status IN ('succeeded', 'failed')", (cutoff,))
        for path in self.settings.tmp_dir.iterdir():
            try:
                if time.time() - path.stat().st_mtime > 3600:
                    shutil.rmtree(path) if path.is_dir() else path.unlink()
            except OSError:
                pass
        wanted = {(str(r["site_id"]), r["product_id"]) for r in self.db.all("SELECT site_id, product_id FROM packages")}
        for site_dir in self.settings.build_dir.iterdir():
            if not site_dir.is_dir():
                continue
            for pkg in site_dir.iterdir():
                if (site_dir.name, pkg.name) not in wanted:
                    shutil.rmtree(pkg, ignore_errors=True)
            if not any(site_dir.iterdir()):
                site_dir.rmdir()

    # ------------------------------------------------------------------ Protokoll
    def audit(self, user: dict | None, action: str, target_type: str = "", target_id: str | int = "",
              summary: str = "", details: dict | None = None, ip: str = "") -> None:
        self.db.execute(
            "INSERT INTO audit_log (at, user_id, username, action, target_type, target_id, summary, details, ip) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (now(), user["id"] if user else None, user["username"] if user else "", action, target_type,
             str(target_id), summary, dumps(details) if details else None, ip))

    # ------------------------------------------------------------------ Standorte
    def site(self, site_id: int) -> dict:
        row = self.db.one("SELECT * FROM sites WHERE id = ?", (site_id,))
        if not row:
            raise NotFound("Standort nicht gefunden.")
        return row

    def site_client(self, site: dict) -> IServClient:
        if not site.get("ssh_key_id"):
            raise IServError("Für diesen Standort ist kein SSH-Schlüssel hinterlegt.")
        key = self.db.one("SELECT private_key_enc FROM ssh_keys WHERE id = ?", (site["ssh_key_id"],))
        if not key:
            raise IServError("Der SSH-Schlüssel des Standorts existiert nicht mehr.")
        return IServClient(site["host"], site["port"], site["ssh_user"], self.box.decrypt(key["private_key_enc"]),
                           site.get("host_key"))

    def record_check(self, site_id: int, ok: bool, info: dict) -> None:
        self.db.execute("UPDATE sites SET last_check_at = ?, last_check_ok = ?, last_check_info = ? WHERE id = ?",
                        (now(), 1 if ok else 0, dumps(info), site_id))

    # ------------------------------------------------------------------ Drucker
    def printer(self, printer_id: int) -> dict:
        row = self.db.one("SELECT * FROM printers WHERE id = ?", (printer_id,))
        if not row:
            raise NotFound("Drucker nicht gefunden.")
        return from_row(row)

    def printer_extra(self, p: dict) -> dict:
        """Abgeleitete Angaben für die Anzeige: Anschluss, Paket-IDs, Paketstände, Treiber."""
        extra = {"portName": port_name(p["protocol"], p["address"], p["portNumber"], p["lprQueue"])}
        try:
            info = self.builder.driver_info(p)
            extra["driverPackage"] = info["productId"]
            extra["driver"] = {k: info[k] for k in ("provider", "infName", "driverVersion", "driverDate", "signer")}
        except (KeyError, BuildError):
            extra["driverPackage"] = None
            extra["driver"] = None
        ids = [p["productId"]] + ([extra["driverPackage"]] if extra["driverPackage"] else [])
        rows = self.db.all(
            "SELECT product_id, kind, package_version, content_hash, built_at, uploaded_at, uploaded_hash "
            "FROM packages WHERE site_id = ? AND product_id IN (%s)" % ",".join("?" * len(ids)),
            (p["siteId"], *ids))
        extra["packages"] = {r["product_id"]: {
            "kind": r["kind"], "packageVersion": r["package_version"], "builtAt": r["built_at"],
            "uploadedAt": r["uploaded_at"],
            "uploadedCurrent": bool(r["uploaded_hash"]) and r["uploaded_hash"] == r["content_hash"],
        } for r in rows}
        return extra

    def site_product_ids(self, site_id: int) -> list[str]:
        ids: set[str] = set()
        for row in self.db.all("SELECT * FROM printers WHERE site_id = ?", (site_id,)):
            p = from_row(row)
            ids.add(p["productId"])
            try:
                ids.add(self.builder.driver_info(p)["productId"])
            except (KeyError, BuildError):
                pass
        return sorted(ids)

    # ------------------------------------------------------------------ Aufträge
    def _deploy_printers(self, site: dict, printer_ids: list[int], log) -> dict:
        """Baut die Pakete der Drucker, lädt alle geänderten in einem Rutsch hoch (ein chkdeploy)."""
        with self.site_client(site) as client:
            log(f"Verbunden mit {site['name']} ({site['host']}).")
            printers = [self.printer(pid) for pid in printer_ids]
            ids: set[str] = set()
            for p in printers:
                ids.add(p["productId"])
                ids.add(self.builder.driver_info(p)["productId"])
            markers = client.markers(sorted(ids))
            foreign = sorted(pid for pid, m in markers.items() if m.get("foreign"))
            if foreign:
                raise JobError(f"Auf dem IServ gibt es bereits ein fremdes Paket mit der ID {', '.join(foreign)}. "
                               "Bitte eine andere Paket-ID wählen.")
            todo: dict[str, dict] = {}
            built: dict[str, dict] = {}
            for p in printers:
                if len(printers) > 1:
                    log(f"— {p['name']}")
                for pkg in self.builder.build(p, server=markers, log=log)["packages"]:
                    built[pkg["productId"]] = pkg
                    if pkg["needsUpload"]:
                        todo[pkg["productId"]] = pkg
            for pkg in built.values():
                state = "wird hochgeladen" if pkg["productId"] in todo else "ist bereits aktuell"
                log(f"{pkg['productId']} (Paketversion {pkg['packageVersion']}) {state}.")
            if todo:
                client.upload([Path(pkg["path"]) for pkg in todo.values()], log)
            for pkg in built.values():
                self.db.execute(
                    "UPDATE packages SET uploaded_at = ?, uploaded_hash = ? WHERE site_id = ? AND product_id = ?",
                    (now(), pkg["contentHash"], site["id"], pkg["productId"]))
            log("Fertig. Die Pakete sind in der IServ-Softwareverteilung verfügbar."
                if todo else "Fertig. Alles war bereits aktuell.")
            return {"packages": [{k: v for k, v in pkg.items() if k != "path"} for pkg in built.values()],
                    "uploaded": sorted(todo)}

    def job_deploy(self, printer_id: int, user: dict) -> int:
        p = self.printer(printer_id)
        site = self.site(p["siteId"])
        return self.jobs.submit("deploy", f"Hochladen: {p['name']}",
                                lambda log: self._deploy_printers(site, [printer_id], log),
                                site_id=site["id"], printer_id=printer_id, user_id=user["id"])

    def job_deploy_site(self, site_id: int, user: dict) -> int:
        site = self.site(site_id)
        ids = [r["id"] for r in self.db.all("SELECT id FROM printers WHERE site_id = ? ORDER BY lower(name)", (site_id,))]
        if not ids:
            raise Conflict("An diesem Standort gibt es noch keine Drucker.", code="no_printers")
        return self.jobs.submit("deploy", f"Hochladen: alle Drucker von {site['name']} ({len(ids)})",
                                lambda log: self._deploy_printers(site, ids, log), site_id=site_id,
                                user_id=user["id"])

    def job_assign(self, printer_id: int, hosts: list[str], apply_now: bool, remove: bool, user: dict) -> int:
        p = self.printer(printer_id)
        site = self.site(p["siteId"])
        state = self.db.one("SELECT uploaded_hash FROM packages WHERE site_id = ? AND product_id = ?",
                            (site["id"], p["productId"]))
        if not remove and not (state and state["uploaded_hash"]):
            raise Conflict("Das Druckerpaket wurde noch nicht auf den IServ hochgeladen.", code="not_uploaded")

        def run(log):
            products = [p["productId"]]
            if not remove:
                # Treiberpaket ausdrücklich mit vormerken: IServ setzt eine zuvor fehlgeschlagene
                # Abhängigkeit nicht von selbst neu.
                products.insert(0, self.builder.driver_info(p)["productId"])
            with self.site_client(site) as client:
                verb = "Entferne" if remove else "Weise zu"
                log(f"{verb}: {', '.join(products)} → {', '.join(hosts)}")
                client.assign(hosts, products, apply_now=apply_now, remove=remove, log=log)
            log("Vorgemerkt. Die Rechner arbeiten den Auftrag beim nächsten Start bzw. sofort ab "
                "(„sofort anwenden“, nur eingeschaltete Rechner).")
            return {"hosts": hosts, "products": products, "remove": remove, "apply": apply_now}

        title = ("Entfernen: " if remove else "Zuweisen: ") + f"{p['name']} ({len(hosts)} Rechner)"
        return self.jobs.submit("unassign" if remove else "assign", title, run, site_id=site["id"],
                                printer_id=printer_id, params={"hosts": hosts, "apply": apply_now}, user_id=user["id"])

    def job_delete_printer(self, printer_id: int, user: dict, force: bool = False) -> int:
        p = self.printer(printer_id)
        site = self.site(p["siteId"])
        others = [from_row(r) for r in self.db.all("SELECT * FROM printers WHERE site_id = ? AND id != ?",
                                                    (site["id"], printer_id))]

        def run(log):
            try:
                driver_pkg = self.builder.driver_info(p)["productId"]
            except (KeyError, BuildError):
                driver_pkg = None
            still_needed = False
            for other in others:
                try:
                    if self.builder.driver_info(other)["productId"] == driver_pkg:
                        still_needed = True
                        break
                except (KeyError, BuildError):
                    continue
            delete_ids = [p["productId"]] + ([driver_pkg] if driver_pkg and not still_needed else [])
            with self.site_client(site) as client:
                states = [s for s in client.status([p["productId"]])
                          if s["status"] in ("installed", "installing") or s["action"]]
                if states and not force:
                    hosts = ", ".join(sorted({s["host"] for s in states}))
                    raise JobError(f"Der Drucker ist noch auf Rechnern installiert oder vorgemerkt ({hosts}). "
                                   "Bitte zuerst „Von Rechnern entfernen“ ausführen.")
                client.delete_packages(delete_ids, log)
            self.db.execute("DELETE FROM packages WHERE site_id = ? AND product_id IN (%s)"
                            % ",".join("?" * len(delete_ids)), (site["id"], *delete_ids))
            self.db.execute("DELETE FROM printers WHERE id = ?", (printer_id,))
            shutil.rmtree(self.settings.build_dir / str(site["id"]) / p["productId"], ignore_errors=True)
            log(f"Drucker „{p['name']}“ gelöscht.")
            return {"deleted": delete_ids}

        return self.jobs.submit("delete", f"Löschen: {p['name']}", run, site_id=site["id"], printer_id=printer_id,
                                user_id=user["id"])


def job_row(row: dict, with_log: bool = False) -> dict:
    out = {
        "id": row["id"], "kind": row["kind"], "title": row["title"], "status": row["status"],
        "siteId": row["site_id"], "printerId": row["printer_id"], "error": row["error"],
        "createdAt": row["created_at"], "startedAt": row["started_at"], "finishedAt": row["finished_at"],
        "createdBy": row.get("created_by_name") or "",
        "result": json.loads(row["result"]) if row.get("result") else None,
    }
    if with_log:
        out["log"] = row["log"]
    return out
