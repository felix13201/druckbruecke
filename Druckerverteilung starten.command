#!/bin/bash
# Doppelklick im Finder startet die Druckerverteilung und öffnet den Browser.
cd "$(dirname "$0")" || exit 1
exec python3 druckerverteilung.py serve
