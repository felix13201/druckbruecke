@echo off
rem Doppelklick startet die Druckerverteilung und oeffnet den Browser (Python 3.9+ erforderlich).
cd /d "%~dp0"
where py >nul 2>nul && (py -3 druckerverteilung.py serve) || (python druckerverteilung.py serve)
pause
