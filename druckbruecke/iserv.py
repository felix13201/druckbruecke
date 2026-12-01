"""SSH-Verbindung zu einem IServ (paramiko): Pakete hochladen, chkdeploy, Zuweisung, Status, Erreichbarkeit.

Sicherheit: Der Hostschlüssel jedes IServ wird beim ersten Kontakt bestätigt und danach fest geprüft
(kein "trust on every use"). Private Schlüssel liegen nur im Speicher.
"""

from __future__ import annotations

import base64
import io
import json
import re
import shlex
import socket
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Callable

import paramiko

from .builder import MARKER_FILE
from .printers import valid_address
from .security import ssh_fingerprint
from .text import valid_product_id

INSTALL_DIR = "/srv/deploy/install"
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?$")
SITE_HOST_RE = re.compile(r"^[A-Za-z0-9.\-:]+$")
SSH_USER_RE = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}$")


class IServError(Exception):
    pass


class HostKeyUnknown(IServError):
    def __init__(self, key_line: str):
        self.key_line = key_line
        self.fingerprint = ssh_fingerprint(key_line)
        super().__init__(f"Der Hostschlüssel des IServ ist noch nicht bestätigt ({self.fingerprint}).")


class HostKeyMismatch(IServError):
    def __init__(self, expected: str, actual: str):
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"WARNUNG: Der Hostschlüssel des IServ hat sich geändert (erwartet {ssh_fingerprint(expected)}, "
            f"erhalten {ssh_fingerprint(actual)}). Verbindung abgebrochen. Wurde der Server neu installiert, "
            "den Hostschlüssel beim Standort zurücksetzen und neu bestätigen.")


def _key_line(key: paramiko.PKey) -> str:
    return f"{key.get_name()} {key.get_base64()}"


def fetch_host_key(host: str, port: int, timeout: float = 10) -> str:
    """Holt den Hostschlüssel (ohne Anmeldung) als OpenSSH-Zeile."""
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        raise IServError(f"{host}:{port} ist nicht erreichbar ({exc.strerror or exc}).")
    transport = paramiko.Transport(sock)
    try:
        transport.start_client(timeout=timeout)
        return _key_line(transport.get_remote_server_key())
    except paramiko.SSHException as exc:
        raise IServError(f"SSH-Aushandlung mit {host} fehlgeschlagen: {exc}")
    finally:
        transport.close()


def _load_pkey(private_pem: str) -> paramiko.PKey:
    errors = []
    for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            return cls.from_private_key(io.StringIO(private_pem))
        except (paramiko.SSHException, ValueError) as exc:
            errors.append(str(exc))
    raise IServError("Der gespeicherte SSH-Schlüssel kann nicht geladen werden.")


def _host_key_obj(line: str) -> paramiko.PKey:
    key_type, blob = line.split()[:2]
    return paramiko.PKey.from_type_string(key_type, base64.b64decode(blob))


class _RejectUnknown(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):
        raise HostKeyUnknown(_key_line(key))


class IServClient:
    """Eine SSH-Sitzung zu einem IServ. Verwendung: ``with IServClient(...) as c: c.test()``."""

    def __init__(self, host: str, port: int, user: str, private_key_pem: str, host_key: str | None,
                 timeout: float = 15):
        if not SITE_HOST_RE.match(host or "") or not SSH_USER_RE.match(user or ""):
            raise IServError("Ungültiger Hostname oder SSH-Benutzer.")
        self.host, self.port, self.user = host, int(port), user
        self._pkey = _load_pkey(private_key_pem)
        self._host_key = host_key
        self._timeout = timeout
        self._client: paramiko.SSHClient | None = None

    def __enter__(self) -> "IServClient":
        client = paramiko.SSHClient()
        entry = self.host if self.port == 22 else f"[{self.host}]:{self.port}"
        if self._host_key:
            key = _host_key_obj(self._host_key)
            client.get_host_keys().add(entry, key.get_name(), key)
        # Unbekannter Hostschlüssel: vor jeder Anmeldung abbrechen und zur Bestätigung vorlegen
        client.set_missing_host_key_policy(_RejectUnknown())
        try:
            client.connect(self.host, port=self.port, username=self.user, pkey=self._pkey, timeout=self._timeout,
                           banner_timeout=self._timeout, auth_timeout=self._timeout, allow_agent=False,
                           look_for_keys=False)
        except paramiko.BadHostKeyException as exc:
            client.close()
            raise HostKeyMismatch(self._host_key or "", _key_line(exc.key))
        except paramiko.AuthenticationException:
            client.close()
            raise IServError(f"Anmeldung als {self.user}@{self.host} abgelehnt. Ist der öffentliche Schlüssel "
                             "der Druckbrücke in /root/.ssh/authorized_keys auf dem IServ eingetragen?")
        except (paramiko.SSHException, OSError) as exc:
            client.close()
            raise IServError(f"SSH-Verbindung zu {self.host}:{self.port} fehlgeschlagen: {exc}")
        except IServError:
            client.close()
            raise
        transport = client.get_transport()
        if transport:
            transport.set_keepalive(30)
        self._client = client
        return self

    def __exit__(self, *exc) -> None:
        if self._client:
            self._client.close()
            self._client = None

    # ------------------------------------------------------------------ Ausführung
    def run(self, script: str, stdin_path: Path | None = None, timeout: float = 300,
            on_line: Callable[[str], None] | None = None) -> tuple[int, str, str]:
        assert self._client, "nicht verbunden"
        transport = self._client.get_transport()
        chan = transport.open_session(timeout=self._timeout)
        chan.settimeout(1.0)
        chan.exec_command("bash -c " + shlex.quote(script))
        out, err, pending = bytearray(), bytearray(), bytearray()
        deadline = time.monotonic() + timeout

        def drain() -> None:
            while chan.recv_ready():
                data = chan.recv(65536)
                out.extend(data)
                if on_line:
                    pending.extend(data)
                    while b"\n" in pending:
                        line, _, rest = bytes(pending).partition(b"\n")
                        pending[:] = rest
                        text = line.decode("utf-8", "replace").rstrip()
                        if text.strip():
                            on_line(text)
            while chan.recv_stderr_ready():
                err.extend(chan.recv_stderr(65536))

        if stdin_path is not None:
            with open(stdin_path, "rb") as fh:
                for chunk in iter(lambda: fh.read(256 * 1024), b""):
                    view = memoryview(chunk)
                    while view:
                        if time.monotonic() > deadline:
                            chan.close()
                            raise IServError("Zeitüberschreitung beim Hochladen.")
                        try:
                            sent = chan.send(view)
                        except socket.timeout:
                            sent = 0
                        view = view[sent:]
                        drain()
        chan.shutdown_write()
        while not chan.exit_status_ready() or chan.recv_ready() or chan.recv_stderr_ready():
            if time.monotonic() > deadline:
                chan.close()
                raise IServError("Zeitüberschreitung bei der Ausführung auf dem IServ.")
            drain()
            if not chan.recv_ready() and not chan.recv_stderr_ready():
                time.sleep(0.05)
        drain()
        if on_line and pending:
            on_line(bytes(pending).decode("utf-8", "replace"))
        code = chan.recv_exit_status()
        chan.close()
        return code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    def _check(self, result: tuple[int, str, str], what: str) -> str:
        code, out, err = result
        if code != 0:
            raise IServError(f"{what} fehlgeschlagen: {(err.strip() or out.strip() or f'Exit-Code {code}')[-1500:]}")
        return out

    def _psql(self, sql: str) -> list[list[str]]:
        script = "psql -U postgres iserv -X -q -At -F $'\\t' -c " + shlex.quote(sql)
        out = self._check(self.run(script, timeout=60), "Datenbankabfrage")
        return [line.split("\t") for line in out.splitlines() if line.strip()]

    # ------------------------------------------------------------------ Abfragen
    def info(self) -> dict:
        script = (
            "hostname -f; "
            "dpkg-query -W -f='${Version}\\n' iserv-deploy 2>/dev/null || echo; "
            "dpkg-query -W -f='${Version}\\n' winst-opsi-client-agent 2>/dev/null || echo; "
            f"test -d {INSTALL_DIR} && echo ok || echo fehlt; "
            "command -v chkdeploy >/dev/null && echo ok || echo fehlt; "
            "command -v iservdeploy >/dev/null && echo ok || echo fehlt; "
            ". /usr/lib/iserv/cfg 2>/dev/null; echo \"${DeployAutoUpdate:-}\"; "
            "df -P /srv/deploy 2>/dev/null | awk 'NR==2 {print $4}'"
        )
        lines = self._check(self.run(script, timeout=30), "Verbindungstest").splitlines() + [""] * 8
        free_kb = int(lines[7]) if lines[7].strip().isdigit() else None
        return {
            "hostname": lines[0].strip(),
            "iservDeploy": lines[1].strip(),
            "opsiClientAgent": lines[2].strip(),
            "installDir": lines[3].strip() == "ok",
            "chkdeploy": lines[4].strip() == "ok",
            "iservdeploy": lines[5].strip() == "ok",
            "autoUpdate": lines[6].strip() not in ("", "0"),
            "freeBytes": free_kb * 1024 if free_kb is not None else None,
            "ready": bool(lines[1].strip()) and lines[3].strip() == "ok" and lines[4].strip() == "ok",
        }

    def hosts(self) -> dict:
        rows = self._psql(
            "select x.name, coalesce(x.room, ''), coalesce(host(x.ip), ''), "
            "case when d.id is null then 'f' else 't' end, "
            "coalesce(to_char(d.lastseen at time zone 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'), '') "
            "from hosts x left join deploy_host d on d.host_id = x.id order by lower(x.name)")
        hosts = [{"name": r[0], "room": r[1], "ip": r[2], "deploy": r[3] == "t", "lastSeen": r[4] or None}
                 for r in rows if len(r) >= 5]
        rooms = [r[0] for r in self._psql("select name from rooms order by lower(name)") if r]
        return {"hosts": hosts, "rooms": rooms}

    def status(self, product_ids: list[str]) -> list[dict]:
        ids = sorted({p for p in product_ids if valid_product_id(p)})
        if not ids:
            return []
        in_list = ",".join("'" + p + "'" for p in ids)
        rows = self._psql(
            "select s.host, s.product, coalesce(s.status, ''), coalesce(s.status_reason, ''), "
            "coalesce(s.action, ''), coalesce(s.version, ''), coalesce(s.release, ''), "
            "coalesce(to_char(s.status_since at time zone 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'), ''), "
            "coalesce(replace(replace(s.status_message, E'\\t', ' '), E'\\n', ' '), '') "
            f"from deploy_state s where s.product in ({in_list}) order by lower(s.host), s.product")
        keys = ["host", "product", "status", "reason", "action", "version", "release", "since", "message"]
        return [dict(zip(keys, r + [""] * (len(keys) - len(r)))) for r in rows]

    def markers(self, product_ids: list[str]) -> dict:
        """Liest die Markierung bereits hochgeladener Pakete. {"id": {...}} bzw. {"foreign": True}."""
        ids = [p for p in product_ids if valid_product_id(p)]
        if not ids:
            return {}
        script = ("for id in " + " ".join(shlex.quote(i) for i in ids) + "; do "
                  f"f={INSTALL_DIR}/$id/{MARKER_FILE}; "
                  "if [ -f \"$f\" ]; then printf '%s\\t' \"$id\"; tr -d '\\n' < \"$f\"; echo; "
                  f"elif [ -e {INSTALL_DIR}/$id ]; then printf '%s\\tFREMD\\n' \"$id\"; fi; done")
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
                result[pid] = {}
        return result

    def probe(self, address: str, port: int) -> dict:
        """Prüft vom IServ aus, ob der Drucker auf dem Port erreichbar ist (der IServ steht im Schulnetz)."""
        if not valid_address(address) or not (1 <= int(port) <= 65535):
            raise IServError("Ungültige Adresse oder Portnummer.")
        script = (f"if timeout 4 bash -c {shlex.quote(f'</dev/tcp/{address}/{int(port)}')} 2>/dev/null; "
                  "then echo offen; else echo zu; fi")
        out = self._check(self.run(script, timeout=20), "Erreichbarkeitstest").strip()
        return {"reachable": out.endswith("offen")}

    # ------------------------------------------------------------------ Änderungen
    def upload(self, package_dirs: list[Path], log: Callable[[str], None]) -> str:
        """Lädt Paketordner nach /srv/deploy/install (ersetzt nur eigene Pakete) und startet chkdeploy."""
        for d in package_dirs:
            if not valid_product_id(d.name):
                raise IServError(f"Ungültige Paket-ID: {d.name}")

        def owner_root(ti: tarfile.TarInfo) -> tarfile.TarInfo:
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = "root"
            ti.mode = 0o755 if ti.isdir() else 0o644
            return ti

        script = f"""set -eu
umask 022
D={INSTALL_DIR}
T=$(mktemp -d /srv/deploy/.druckbruecke-upload.XXXXXX)
trap 'rm -rf "$T"' EXIT
tar -xzf - -C "$T" --no-same-owner --no-same-permissions
for src in "$T"/*; do
  id=$(basename "$src")
  case "$id" in ''|*[!a-z0-9.-]*) echo "Ungueltige Paket-ID: $id" >&2; exit 2;; esac
  if [ ! -f "$src/control" ] || [ ! -f "$src/{MARKER_FILE}" ]; then echo "Unvollstaendiges Paket: $id" >&2; exit 2; fi
  if [ -e "$D/$id" ] && [ ! -f "$D/$id/{MARKER_FILE}" ]; then
    echo "$D/$id existiert bereits und stammt nicht aus der Druckbruecke - wird nicht ueberschrieben." >&2; exit 3
  fi
done
for src in "$T"/*; do
  id=$(basename "$src")
  chmod -R u=rwX,go=rX "$src"
  if [ -e "$D/$id" ]; then mv "$D/$id" "$T/.alt-$id"; fi
  mv "$src" "$D/$id"
  echo "Eingespielt: $D/$id"
done
echo "chkdeploy:"
chkdeploy 2>&1
"""
        with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            with tarfile.open(tmp_path, mode="w:gz", compresslevel=6) as tar:
                for d in package_dirs:
                    tar.add(str(d), arcname=d.name, filter=owner_root)
            size_mb = tmp_path.stat().st_size / 1024 / 1024
            log(f"Übertrage {len(package_dirs)} Paket(e), {size_mb:.1f} MB …")
            result = self.run(script, stdin_path=tmp_path, timeout=3600, on_line=log)
        finally:
            tmp_path.unlink(missing_ok=True)
        return self._check(result, "Hochladen")

    def assign(self, hosts: list[str], product_ids: list[str], apply_now: bool, remove: bool = False,
               log: Callable[[str], None] = lambda _m: None) -> str:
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
        return self._check(self.run("iservdeploy -n " + " ".join(args) + " 2>&1", timeout=600, on_line=log),
                           "Zuweisen")

    def delete_packages(self, product_ids: list[str], log: Callable[[str], None] = lambda _m: None) -> str:
        """Löscht eigene Paketordner (nur mit Markierung) und gleicht mit chkdeploy ab."""
        ids = [p for p in product_ids if valid_product_id(p)]
        if not ids:
            return ""
        script = ("set -eu; for id in " + " ".join(shlex.quote(i) for i in ids) + "; do "
                  f"d={INSTALL_DIR}/$id; if [ -d \"$d\" ]; then "
                  f"if [ -f \"$d/{MARKER_FILE}\" ]; then rm -rf -- \"$d\"; echo \"Gelöscht: $d\"; "
                  "else echo \"Übersprungen (nicht aus der Druckbruecke): $d\"; fi; fi; done; "
                  "echo 'chkdeploy:'; chkdeploy 2>&1")
        return self._check(self.run(script, timeout=600, on_line=log), "Paket löschen")
