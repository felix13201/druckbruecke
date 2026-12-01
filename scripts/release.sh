#!/usr/bin/env bash
# Release bauen: dist/ enthält danach alles, was als Release-Dateien veröffentlicht wird.
#
#   scripts/release.sh            → dist/druckbruecke-<version>-py3-none-any.whl, install.sh, proxmox.sh,
#                                   latest.txt (Prüfsumme + Dateiname des Pakets), SHA256SUMS
#
# Die Installer laden von BASE_URL (Standard: neuestes GitHub-Release) zuerst latest.txt und dann das Paket.
set -euo pipefail
cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python3}"

rm -rf dist build ./*.egg-info
"$PYTHON" -m pip wheel --quiet --no-deps --wheel-dir dist .
rm -rf build ./*.egg-info
cp installer/install.sh installer/proxmox.sh dist/
chmod 0755 dist/install.sh dist/proxmox.sh

"$PYTHON" - <<'PY'
import hashlib
from pathlib import Path

dist = Path("dist")
wheels = sorted(dist.glob("druckbruecke-*.whl"))
assert len(wheels) == 1, wheels
sums = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(dist.iterdir()) if f.is_file()}
(dist / "latest.txt").write_text(f"{sums[wheels[0].name]}  {wheels[0].name}\n")
(dist / "SHA256SUMS").write_text("".join(f"{h}  {n}\n" for n, h in sums.items()))
print(f"Release {wheels[0].name.split('-')[1]} in dist/:")
for f in sorted(dist.iterdir()):
    print(f"  {f.name:42} {f.stat().st_size:>10,} Bytes")
PY
