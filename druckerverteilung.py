#!/usr/bin/env python3
"""Druckerverteilung – Windows-Drucker mit Herstellertreiber über die IServ-Softwareverteilung bereitstellen.

Start:   python3 druckerverteilung.py            (öffnet die Oberfläche im Browser)
Weitere: python3 druckerverteilung.py scan <Treiberordner>   (Modelle einer Treiber-INF auflisten)
"""

import argparse
import os
import sys

if sys.version_info < (3, 9):
    sys.exit("Druckerverteilung benötigt Python 3.9 oder neuer.")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from printerdeploy import __version__  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(prog="druckerverteilung", description="Drucker über die IServ-Softwareverteilung bereitstellen")
    parser.add_argument("--version", action="version", version=f"Druckerverteilung {__version__}")
    sub = parser.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="Oberfläche starten (Standard)")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-browser", action="store_true", help="Browser nicht automatisch öffnen")
    s.add_argument("--data-dir", help="Datenverzeichnis (Standard: Benutzerprofil)")
    sc = sub.add_parser("scan", help="Treiberordner nach Drucker-INFs und Modellen durchsuchen")
    sc.add_argument("path")
    args = parser.parse_args()

    if args.cmd == "scan":
        from printerdeploy.inf import scan_directory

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
        return

    from printerdeploy.server import serve

    serve(port=getattr(args, "port", 8765), open_browser=not getattr(args, "no_browser", False),
          data_dir=getattr(args, "data_dir", None))


if __name__ == "__main__":
    main()
