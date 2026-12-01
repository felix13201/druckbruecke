"""Kommandozeile: Server starten, Benutzer verwalten, Treiber auswerten."""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import sys

from . import APP_NAME, __version__


def _core():
    from .config import load_settings
    from .core import Core

    return Core(load_settings())


def cmd_serve(args) -> None:
    import uvicorn

    from .app import create_app
    from .config import forwarded_allow_ips

    proxies = forwarded_allow_ips(os.environ.get("DRUCKBRUECKE_FORWARDED_ALLOW_IPS"))
    logging.getLogger("druckbruecke").info("Vertrauenswürdige Reverse Proxys: %s", proxies)
    uvicorn.run(create_app(), host=args.host, port=args.port, proxy_headers=True, forwarded_allow_ips=proxies,
                log_level=args.log_level, access_log=args.access_log, server_header=False)


def _ask_password(username: str) -> str:
    from .security import password_problem

    while True:
        pw = getpass.getpass("Passwort: ")
        problem = password_problem(pw, username)
        if problem:
            print(problem)
            continue
        if getpass.getpass("Wiederholen: ") != pw:
            print("Die Eingaben stimmen nicht überein.")
            continue
        return pw


def cmd_create_admin(args) -> None:
    from .db import now
    from .security import hash_password

    core = _core()
    try:
        if core.db.one("SELECT id FROM users WHERE username = ?", (args.username,)):
            sys.exit(f"Den Benutzer {args.username} gibt es bereits.")
        pw = _ask_password(args.username)
        ts = now()
        uid = core.db.execute("INSERT INTO users (username, display_name, password_hash, role, created_at, updated_at) "
                              "VALUES (?, ?, ?, 'admin', ?, ?)", (args.username, args.name or "", hash_password(pw), ts, ts))
        core.audit(None, "user.create", "user", uid, f"Administrator {args.username} per Kommandozeile angelegt")
        print(f"Administrator {args.username} angelegt.")
    finally:
        core.close()


def cmd_reset_password(args) -> None:
    from .db import now
    from .security import hash_password

    core = _core()
    try:
        user = core.db.one("SELECT * FROM users WHERE username = ?", (args.username,))
        if not user:
            sys.exit(f"Den Benutzer {args.username} gibt es nicht.")
        pw = _ask_password(args.username)
        core.db.execute("UPDATE users SET password_hash = ?, failed_logins = 0, locked_until = NULL, active = 1, "
                        "updated_at = ? WHERE id = ?", (hash_password(pw), now(), user["id"]))
        core.db.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
        core.audit(None, "user.password_reset", "user", user["id"],
                   f"Passwort von {args.username} per Kommandozeile zurückgesetzt")
        print(f"Passwort von {args.username} gesetzt, Konto entsperrt.")
    finally:
        core.close()


def cmd_scan(args) -> None:
    from .inf import scan_directory

    infs, errors = scan_directory(args.path)
    for i in infs:
        print(f"{i.rel_path}  [{i.provider}, {i.driver_version}, {'/'.join(i.architectures) or '-'}"
              f"{', v4' if i.is_v4 else ''}]")
        for w in i.warnings:
            print(f"  ! {w}")
        for m in i.models:
            print(f"  - {m.manufacturer}: {m.name}")
    for e in errors:
        print(f"Fehler: {e}", file=sys.stderr)
    if not infs:
        print("Keine Druckertreiber gefunden.")


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="druckbruecke", description=f"{APP_NAME} {__version__}")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    sub = parser.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="Webserver starten (Standard)")
    s.add_argument("--host", default=os.environ.get("DRUCKBRUECKE_HOST", "127.0.0.1"))
    s.add_argument("--port", type=int, default=int(os.environ.get("DRUCKBRUECKE_PORT", "8080")))
    s.add_argument("--log-level", default="info")
    s.add_argument("--access-log", action="store_true")
    s.set_defaults(func=cmd_serve)
    a = sub.add_parser("create-admin", help="Administrator anlegen")
    a.add_argument("username")
    a.add_argument("--name", help="Anzeigename")
    a.set_defaults(func=cmd_create_admin)
    r = sub.add_parser("reset-password", help="Passwort setzen und Konto entsperren")
    r.add_argument("username")
    r.set_defaults(func=cmd_reset_password)
    sc = sub.add_parser("scan", help="Treiberordner nach Drucker-INFs und Modellen durchsuchen")
    sc.add_argument("path")
    sc.set_defaults(func=cmd_scan)
    args = parser.parse_args(argv)
    if not args.cmd:
        args = parser.parse_args(["serve", *(argv or [])])
    from .config import ConfigError

    try:
        args.func(args)
    except ConfigError as exc:
        print(f"{APP_NAME} kann nicht starten: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
