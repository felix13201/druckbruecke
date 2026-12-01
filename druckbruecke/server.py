"""Webserver starten: uvicorn, optional mit eingebautem HTTPS und Weiterleitung von HTTP auf HTTPS."""

from __future__ import annotations

import asyncio
import logging
import re
import ssl

import uvicorn

from .config import Settings
from .tls import TlsManager

log = logging.getLogger("druckbruecke")

_HOST_RE = re.compile(r"^(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]{1,253})(:\d{1,5})?$")
_PATH_RE = re.compile(r"^/[\x21-\x7e]{0,2000}$")


def redirect_target(request_head: bytes, https_port: int) -> str | None:
    """Ziel-URL für eine HTTP-Anfrage; None bei unbrauchbarer Anfrage."""
    try:
        text = request_head.decode("latin-1")
    except UnicodeDecodeError:  # pragma: no cover – latin-1 dekodiert alles
        return None
    lines = text.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3 or not parts[2].startswith("HTTP/"):
        return None
    path = parts[1] if _PATH_RE.match(parts[1]) else "/"
    host = ""
    for line in lines[1:]:
        if line.lower().startswith("host:"):
            host = line[5:].strip()
            break
    if not _HOST_RE.match(host):
        return None
    if host.startswith("["):
        hostname = host[: host.index("]") + 1]
    else:
        hostname = host.split(":")[0]
    port = "" if https_port == 443 else f":{https_port}"
    return f"https://{hostname}{port}{path}"


async def _handle_redirect(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, https_port: int) -> None:
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10)
        target = redirect_target(head, https_port)
        if target:
            writer.write(f"HTTP/1.1 301 Moved Permanently\r\nLocation: {target}\r\nContent-Length: 0\r\n"
                         f"Cache-Control: no-store\r\nConnection: close\r\n\r\n".encode("latin-1"))
        else:
            writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
    except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
        pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (ConnectionError, OSError):
            pass


async def _serve(server: uvicorn.Server, host: str, redirect_port: int, https_port: int) -> None:
    redirect = None
    if redirect_port:
        try:
            redirect = await asyncio.start_server(
                lambda r, w: _handle_redirect(r, w, https_port), host=host, port=redirect_port, limit=16384)
            log.info("HTTP-Anfragen an Port %s werden auf HTTPS weitergeleitet.", redirect_port)
        except OSError as exc:
            log.warning("Weiterleitung von HTTP (Port %s) nicht möglich: %s", redirect_port, exc.strerror or exc)
    try:
        await server.serve()
    finally:
        if redirect is not None:
            redirect.close()
            await redirect.wait_closed()


def run(settings: Settings, host: str, port: int, forwarded_allow_ips: str, log_level: str = "info",
        access_log: bool = False) -> None:
    from .app import create_app

    tls = None
    ssl_args = {}
    if settings.tls == "auto":
        tls = TlsManager(settings.tls_dir, settings.tls_names)
        tls.ensure()
        ssl_args = {"ssl_certfile": str(tls.cert_path), "ssl_keyfile": str(tls.key_path)}
    app = create_app(settings, tls=tls)
    config = uvicorn.Config(app, host=host, port=port, proxy_headers=True, forwarded_allow_ips=forwarded_allow_ips,
                            log_level=log_level, access_log=access_log, server_header=False, **ssl_args)
    config.load()
    if tls is not None and config.ssl is not None:
        config.ssl.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.attach(config.ssl)
    server = uvicorn.Server(config)
    asyncio.run(_serve(server, host, settings.http_redirect_port if tls else 0, port))
