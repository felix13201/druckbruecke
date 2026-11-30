"""Verbindung zum IServ per SSH (System-OpenSSH): Pakete hochladen, chkdeploy, Zuweisung, Status."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import tarfile
import tempfile

from .builder import MARKER_FILE
from .storage import valid_product_id

INSTALL_DIR = "/srv/deploy/install"
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?$")


class IServError(Exception):
    pass


class IServ:
    def __init__(self, server_cfg: dict):
        self.host = (server_cfg.get("host") or "").strip()
        self.user = (server_cfg.get("user") or "root").strip()
        self.port = int(server_cfg.get("port") or 22)
        self.identity = os.path.expanduser((server_cfg.get("identityFile") or "").strip())
        if not self.host:
            raise IServError("Bitte in den Einstellungen den IServ (Hostname oder IP) eintragen.")
        if not re.match(r"^[A-Za-z0-9.\-:\[\]]+$", self.host) or not re.match(r"^[a-z_][a-z0-9_.-]*$", self.user):
            raise IServError("Ungültiger Hostname oder Benutzer.")

    def _ssh_base(self) -> list[str]:
        cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=30",
               "-p", str(self.port)]
        if self.identity:
            cmd += ["-i", self.identity, "-o", "IdentitiesOnly=yes"]
        return cmd + [f"{self.user}@{self.host}"]

    def run(self, script: str, stdin=None, timeout: int = 300) -> subprocess.CompletedProcess:
        """Führt ein Bash-Skript auf dem IServ aus (als Argument, damit stdin für Daten frei bleibt)."""
        cmd = self._ssh_base() + ["bash -c " + shlex.quote(script)]
        try:
            return subprocess.run(cmd, stdin=stdin if stdin is not None else subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        except FileNotFoundError:
            raise IServError("Das Programm 'ssh' wurde nicht gefunden (OpenSSH-Client installieren).")
        except subprocess.TimeoutExpired:
            raise IServError("Zeitüberschreitung bei der SSH-Verbindung.")

    def _check(self, proc: subprocess.CompletedProcess, what: str) -> str:
        out = proc.stdout.decode("utf-8", "replace")
        err = proc.stderr.decode("utf-8", "replace")
        if proc.returncode != 0:
            msg = (err.strip() or out.strip() or f"Exit-Code {proc.returncode}")
            if proc.returncode == 255:
                msg = "SSH-Verbindung fehlgeschlagen: " + msg
            raise IServError(f"{what}: {msg}")
        return out

    def _psql(self, sql: str) -> list[list[str]]:
        script = "psql -U postgres iserv -X -q -At -F $'\\t' -c " + shlex.quote(sql)
        out = self._check(self.run(script, timeout=60), "Datenbankabfrage")
        return [line.split("\t") for line in out.splitlines() if line.strip()]

    # ------------------------------------------------------------------ Abfragen
    def test(self) -> dict:
        script = (
            "set -e; hostname -f; "
            "dpkg-query -W -f='${Version}\\n' iserv-deploy 2>/dev/null || echo fehlt; "
            "dpkg-query -W -f='${Version}\\n' winst-opsi-client-agent 2>/dev/null || echo fehlt; "
            f"test -d {INSTALL_DIR} && echo ok || echo fehlt; "
            "command -v chkdeploy >/dev/null && echo ok || echo fehlt"
        )
        lines = self._check(self.run(script, timeout=30), "Verbindungstest").splitlines()
        while len(lines) < 5:
            lines.append("")
        return {
            "hostname": lines[0],
            "iservDeploy": lines[1],
            "opsiClientAgent": lines[2],
            "installDir": lines[3] == "ok",
            "chkdeploy": lines[4] == "ok",
        }

    def hosts(self) -> dict:
        rows = self._psql(
            "select x.name, coalesce(x.room, ''), coalesce(host(x.ip), ''), "
            "case when d.id is null then 'f' else 't' end, coalesce(to_char(d.lastseen, 'YYYY-MM-DD HH24:MI'), '') "
            "from hosts x left join deploy_host d on d.host_id = x.id order by lower(x.name)"
        )
        hosts = [{"name": r[0], "room": r[1], "ip": r[2], "deploy": r[3] == "t", "lastSeen": r[4]} for r in rows if len(r) >= 5]
        rooms = [r[0] for r in self._psql("select name from rooms order by lower(name)") if r]
        return {"hosts": hosts, "rooms": rooms}

    def status(self, product_ids: list[str]) -> list[dict]:
        ids = [p for p in product_ids if valid_product_id(p)]
        if not ids:
            return []
        in_list = ",".join("'" + p + "'" for p in ids)
        rows = self._psql(
            "select s.host, s.product, coalesce(s.status, ''), coalesce(s.action, ''), coalesce(s.version, ''), "
            "coalesce(s.release, ''), coalesce(to_char(s.status_since, 'YYYY-MM-DD HH24:MI'), ''), "
            "coalesce(s.status_message, '') "
            f"from deploy_state s where s.product in ({in_list}) order by s.product, lower(s.host)"
        )
        keys = ["host", "product", "status", "action", "version", "release", "since", "message"]
        return [dict(zip(keys, r + [""] * (8 - len(r)))) for r in rows]

    def server_markers(self, product_ids: list[str]) -> dict:
        """Liest die Druckerverteilungs-Markierung bereits hochgeladener Pakete."""
        ids = [p for p in product_ids if valid_product_id(p)]
        if not ids:
            return {}
        script = "for id in " + " ".join(shlex.quote(i) for i in ids) + "; do " \
                 f"f={INSTALL_DIR}/$id/{MARKER_FILE}; " \
                 "if [ -f \"$f\" ]; then printf '%s\\t' \"$id\"; tr -d '\\n' < \"$f\"; echo; " \
                 f"elif [ -e {INSTALL_DIR}/$id ]; then printf '%s\\tFREMD\\n' \"$id\"; fi; done"
        out = self._check(self.run(script, timeout=60), "Paketstand lesen")
        result = {}
        for line in out.splitlines():
            pid, _, data = line.partition("\t")
            if data == "FREMD":
                result[pid] = {"foreign": True}
                continue
            try:
                result[pid] = json.loads(data)
            except ValueError:
                result[pid] = {"foreign": False}
        return result

    # ------------------------------------------------------------------ Änderungen
    def upload(self, package_dirs: list[str]) -> str:
        """Lädt Paketordner nach /srv/deploy/install hoch (ersetzt nur eigene Pakete) und startet chkdeploy."""
        if not package_dirs:
            return "Keine Pakete hochzuladen."
        for d in package_dirs:
            if not valid_product_id(os.path.basename(d)):
                raise IServError(f"Ungültige Paket-ID: {os.path.basename(d)}")

        def owner_root(ti: tarfile.TarInfo) -> tarfile.TarInfo:
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = "root"
            ti.mode = 0o755 if ti.isdir() else 0o644
            return ti

        script = f"""set -eu
umask 022
D={INSTALL_DIR}
T=$(mktemp -d /srv/deploy/.druckerverteilung-upload.XXXXXX)
trap 'rm -rf "$T"' EXIT
tar -xzf - -C "$T" --no-same-owner --no-same-permissions
for src in "$T"/*; do
  id=$(basename "$src")
  case "$id" in ''|*[!a-z0-9.-]*) echo "Ungueltige Paket-ID: $id" >&2; exit 2;; esac
  if [ ! -f "$src/control" ] || [ ! -f "$src/{MARKER_FILE}" ]; then echo "Unvollstaendiges Paket: $id" >&2; exit 2; fi
  if [ -e "$D/$id" ] && [ ! -f "$D/$id/{MARKER_FILE}" ]; then
    echo "$D/$id existiert bereits und stammt nicht aus der Druckerverteilung - wird nicht ueberschrieben." >&2; exit 3
  fi
done
for src in "$T"/*; do
  id=$(basename "$src")
  chmod -R u=rwX,go=rX "$src"
  if [ -e "$D/$id" ]; then mv "$D/$id" "$T/.alt-$id"; fi
  mv "$src" "$D/$id"
  echo "Eingespielt: $D/$id"
done
echo "--- chkdeploy"
chkdeploy 2>&1
"""
        with tempfile.TemporaryFile() as tmp:
            with tarfile.open(fileobj=tmp, mode="w:gz") as tar:
                for d in package_dirs:
                    tar.add(d, arcname=os.path.basename(d), filter=owner_root)
            tmp.seek(0)
            proc = self.run(script, stdin=tmp, timeout=1800)
        return self._check(proc, "Hochladen")

    def assign(self, hosts: list[str], product_ids: list[str], apply_now: bool = False, remove: bool = False) -> str:
        for h in hosts:
            if not HOST_RE.match(h):
                raise IServError(f"Ungültiger Rechnername: {h}")
        for p in product_ids:
            if not valid_product_id(p):
                raise IServError(f"Ungültige Paket-ID: {p}")
        if not hosts or not product_ids:
            raise IServError("Bitte mindestens einen Rechner auswählen.")
        flag = "-r" if remove else "-i"
        args = [shlex.quote(h) for h in hosts]
        for p in product_ids:
            args += [flag, shlex.quote(p)]
        if apply_now:
            args.append("-a")
        return self._check(self.run("iservdeploy -n " + " ".join(args), timeout=300), "Zuweisen")
