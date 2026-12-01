"""Echter SSH-Test gegen einen lokalen paramiko-Server: Hostschlüssel, Anmeldung, Ausführung, stdin-Streaming."""

from __future__ import annotations

import io
import os
import socket
import subprocess
import threading
from pathlib import Path

import paramiko
import pytest

from druckbruecke.iserv import HostKeyMismatch, HostKeyUnknown, IServClient, IServError
from druckbruecke.security import generate_ed25519


class _Server(paramiko.ServerInterface):
    def __init__(self, allowed: paramiko.PKey):
        self.allowed = allowed
        self.command = None
        self.event = threading.Event()

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def get_allowed_auths(self, username):
        return "publickey"

    def check_auth_publickey(self, username, key):
        ok = username == "root" and key.get_base64() == self.allowed.get_base64()
        return paramiko.AUTH_SUCCESSFUL if ok else paramiko.AUTH_FAILED

    def check_channel_exec_request(self, channel, command):
        self.command = command.decode()
        self.event.set()
        return True


def _handle(conn: socket.socket, host_key: paramiko.PKey, client_key: paramiko.PKey):
    t = paramiko.Transport(conn)
    t.add_server_key(host_key)
    server = _Server(client_key)
    try:
        t.start_server(server=server)
    except (paramiko.SSHException, EOFError, OSError):
        # Client hat die Verbindung beendet (z. B. abgelehnte Anmeldung oder unbekannter Hostschlüssel)
        return
    chan = t.accept(10)
    if chan is None:
        t.close()
        return
    server.event.wait(10)
    proc = subprocess.Popen(["/bin/sh", "-c", server.command], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)

    def pump_in():
        while True:
            data = chan.recv(65536)
            if not data:
                break
            proc.stdin.write(data)
        proc.stdin.close()

    threading.Thread(target=pump_in, daemon=True).start()
    out, err = proc.stdout.read(), proc.stderr.read()
    proc.wait()
    chan.sendall(out)
    chan.sendall_stderr(err)
    chan.send_exit_status(proc.returncode)
    chan.close()
    t.close()


@pytest.fixture()
def ssh_server():
    host_key = paramiko.Ed25519Key.from_private_key(io.StringIO(generate_ed25519("host")[0]))
    private, public = generate_ed25519("client")
    client_key = paramiko.Ed25519Key.from_private_key(io.StringIO(private))
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)
    port = sock.getsockname()[1]
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            try:
                conn, _ = sock.accept()
            except OSError:
                break
            threading.Thread(target=_handle, args=(conn, host_key, client_key), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    yield {"port": port, "host_line": f"{host_key.get_name()} {host_key.get_base64()}", "private": private}
    stop.set()
    sock.close()


def test_unknown_and_mismatching_host_key(ssh_server):
    with pytest.raises(HostKeyUnknown) as exc:
        with IServClient("127.0.0.1", ssh_server["port"], "root", ssh_server["private"], None):
            pass
    assert exc.value.key_line.split()[1] == ssh_server["host_line"].split()[1]
    other = generate_ed25519("x")[1]
    with pytest.raises(HostKeyMismatch):
        with IServClient("127.0.0.1", ssh_server["port"], "root", ssh_server["private"], other):
            pass


def test_auth_rejected(ssh_server):
    stranger = generate_ed25519("fremd")[0]
    with pytest.raises(IServError) as exc:
        with IServClient("127.0.0.1", ssh_server["port"], "root", stranger, ssh_server["host_line"]):
            pass
    assert "authorized_keys" in str(exc.value)


def test_run_output_exit_code_and_stdin(ssh_server, tmp_path: Path):
    payload = tmp_path / "gross.bin"
    payload.write_bytes(os.urandom(3 * 1024 * 1024))
    lines = []
    with IServClient("127.0.0.1", ssh_server["port"], "root", ssh_server["private"], ssh_server["host_line"]) as c:
        code, out, err = c.run("echo hallo; echo fehler >&2; exit 3")
        assert (code, out.strip(), err.strip()) == (3, "hallo", "fehler")
    with IServClient("127.0.0.1", ssh_server["port"], "root", ssh_server["private"], ssh_server["host_line"]) as c:
        code, out, _ = c.run("wc -c", stdin_path=payload, on_line=lines.append)
        assert code == 0 and int(out.split()[0]) == 3 * 1024 * 1024
        assert lines and lines[0].strip() == str(3 * 1024 * 1024)
