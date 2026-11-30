# Druckerverteilung

Windows-Drucker mit **Herstellertreiber** über die **IServ-Softwareverteilung** bereitstellen, ohne IPP-Everywhere.
Der Ablauf entspricht dem Windows-Assistenten „Drucker hinzufügen“:

1. **Treiber** wählen (einmal importieren: entpackter Ordner oder ZIP von der Hersteller-Website)
2. **Modell** wählen (Hersteller links, Modelle rechts, mit Suche)
3. **IP-Adresse** und Druckername eingeben
4. **Verteilen**: Pakete auf den IServ hochladen und Rechnern zuweisen (oder Räumen über Zusammenstellungen)

Auf den Windows-Rechnern installiert die Softwareverteilung dann den Treiber in den Treiberspeicher, richtet einen
Standard-TCP/IP-Anschluss (RAW 9100 oder LPR, mit SNMP) ein und legt den Drucker an.

---

## Voraussetzungen

| Wo | Was |
|---|---|
| Admin-Rechner (macOS, Windows oder Linux) | Python 3.9 oder neuer (ohne Zusatzpakete), OpenSSH-Client (`ssh`), Browser |
| IServ | Modul Softwareverteilung (`iserv-deploy`), SSH-Zugang als `root` mit Schlüssel |
| Windows-Clients | in der Softwareverteilung (Tag „Softwareverteilung“, opsi-client-agent installiert), Windows 10/11 x64 |
| Treiber | Windows-x64-Treiber als INF (`Class=Printer`, `NTamd64`), **signiert** (Katalogdatei `.cat`) |

Treiber, die nur als EXE ausgeliefert werden, vorher entpacken (z. B. mit 7-Zip „Entpacken nach …“). Ist 7-Zip
installiert (`brew install sevenzip` bzw. 7-Zip für Windows), kann die Anwendung EXE/CAB-Pakete selbst entpacken.

## Starten

```bash
python3 druckerverteilung.py
```

Oder per Doppelklick: `Druckerverteilung starten.command` (macOS) bzw. `Druckerverteilung starten.bat` (Windows).
Der Browser öffnet sich mit `http://127.0.0.1:8765/…`. Die Anwendung ist nur von diesem Rechner aus erreichbar und
mit einem Sitzungsschlüssel geschützt. Beim ersten Start unter **Einstellungen** den IServ eintragen
(interne IP oder Hostname des IServ, Benutzer `root`, z. B. Schlüssel `~/.ssh/id_ed25519`) und **Verbindung testen**.

Daten (Treiberbibliothek, Druckerliste, erzeugte Pakete) liegen unter
`~/Library/Application Support/Druckerverteilung` (macOS), `%APPDATA%\Druckerverteilung` (Windows) bzw.
`~/.local/share/druckerverteilung` (Linux).

Nur Modelle einer Treiber-INF anzeigen (ohne Oberfläche):

```bash
python3 druckerverteilung.py scan ~/Downloads/HP_UPD_PCL6
```

## Was erzeugt wird

Je Drucker entstehen zwei gewöhnliche Softwarepakete (opsi-Format, `localboot`):

| Paket | Beispiel-ID | Inhalt |
|---|---|---|
| Treiberpaket | `druckertreiber-hp-hpcu360u` | Treiberordner der INF; nimmt den Treiber per `pnputil /add-driver` in den Windows-Treiberspeicher auf |
| Druckerpaket | `drucker-r101-farbdrucker` | `printer.json` (Name, Modell, IP, Anschluss, Voreinstellungen); installiert den Druckertreiber für das Modell, den TCP/IP-Anschluss und den Drucker |

Das Druckerpaket hängt per `[ProductDependency]` vom Treiberpaket ab. IServ setzt das Treiberpaket deshalb beim
Zuweisen **automatisch** mit und installiert es vorher. Mehrere Drucker mit demselben Treiber teilen sich ein
Treiberpaket. Der Treiber liegt also nur einmal auf dem Server.

Auf dem Client (als SYSTEM, 64-Bit-PowerShell, gestartet von opsi-script):

- Treiberpaket: Dateien nach `C:\opsi.org\tmp\<paket>` kopieren, Prüfsumme der INF prüfen, Signatur der
  Katalogdatei prüfen, `pnputil /add-driver` (mit 5-Minuten-Grenze).
  **Herstellersignierte Treiber** (z. B. HP, viele Kopierer-Treiber; nicht von Microsoft/WHQL signiert): Ist die
  Signatur gültig, wird das Zertifikat des Herstellers unter „Vertrauenswürdige Herausgeber“ (Computer) eingetragen,
  so wie es die Installer der Hersteller auch tun. Ohne diesen Eintrag fragt Windows „Möchten Sie diese
  Gerätesoftware installieren?“ auf dem Desktop des angemeldeten Benutzers, und die Installation bleibt hängen.
  Der Eintrag bleibt auch nach dem Entfernen bestehen.
- Druckerpaket: genau die verteilte Treiberversion (per SHA-256 der INF im Treiberspeicher gesucht) mit
  `Add-PrinterDriver` installieren, `Add-PrinterPort` (Name `IP_<adresse>`), `Add-Printer`, danach
  Papierformat/Duplex/Farbe per `Set-PrintConfiguration`
- Bei geändertem Namen wird der vorhandene Drucker umbenannt (Benutzereinstellungen bleiben). Bei geänderter IP wird
  der alte Anschluss entfernt, sobald ihn kein Drucker mehr nutzt.
- Entfernen: Drucker und unbenutzten Anschluss löschen. Der Treiber wird nur entfernt, wenn ihn kein Drucker mehr
  nutzt (auch nicht manuell angelegte).
- Protokoll: `C:\opsi.org\log\druckerverteilung_<paket>.log`. Es wird zusätzlich in das Softwareverteilungs-Protokoll
  des Rechners im IServ übernommen.
- Zeitgrenze: opsi-script wartet höchstens 30 Minuten (Treiber) bzw. 15 Minuten (Drucker) auf PowerShell. Als
  erfolgreich gilt ein Lauf nur, wenn das Skript am Ende die Datei `ergebnis.ok` geschrieben hat, sonst meldet IServ
  „fehlgeschlagen“ statt dauerhaft „installing“.

Pakete der Druckerverteilung tragen die Datei `.druckerverteilung`. Die Anwendung überschreibt auf dem IServ nur
Pakete mit dieser Markierung. Fremde Pakete gleicher ID werden nie angetastet.

---

## Anleitung: Einspielen in IServ

### A) Mit der Anwendung (empfohlen)

1. Drucker anlegen (Schritte 1–3), dann in Schritt 4 **Auf IServ hochladen**.
   Die Anwendung kopiert beide Pakete nach `/srv/deploy/install/<paket-id>/` und führt `chkdeploy` aus.
   Unveränderte Pakete (z. B. ein bereits vorhandenes Treiberpaket) werden übersprungen.
2. **Rechner zuweisen**: **Rechner laden**, Rechner (oder per Raumfilter alle Rechner eines Raums) anhaken,
   **Zuweisen**. Das entspricht `iservdeploy <rechner> -i <treiberpaket> -i <druckerpaket>`. Das Treiberpaket wird
   ausdrücklich mit vorgemerkt, weil IServ eine fehlgeschlagene Abhängigkeit nicht von selbst erneut vormerkt. Die Installation läuft beim nächsten
   Start bzw. der nächsten Anmeldung des Rechners, mit „sofort anwenden“ bei eingeschalteten Rechnern direkt.
3. **Räume dauerhaft versorgen**: In der IServ-Verwaltung unter **Netzwerk › Softwarepakete** eine
   **Zusammenstellung** anlegen (z. B. „Drucker Raum 101“), das Druckerpaket aufnehmen und die Zusammenstellung dem
   Raum zuweisen. So bekommen auch später in den Raum aufgenommene Rechner den Drucker.
4. **Kontrolle**: **Status** in der Anwendung zeigt je Rechner „installiert“, „fehlgeschlagen“ oder
   „vorgemerkt“. Details stehen im Protokoll des Rechners in der IServ-Softwareverteilung.

### B) Von Hand (z. B. ohne SSH vom Admin-Rechner)

1. In der Anwendung **Nur lokal erzeugen**. Die Paketordner liegen im Datenverzeichnis unter `build/`.
2. Beide Ordner auf den IServ kopieren und übernehmen (als root):
   ```bash
   cd ~/Library/"Application Support"/Druckerverteilung/build
   tar -czf - druckertreiber-hp-hpcu360u drucker-r101-farbdrucker | ssh root@iserv 'tar -xzf - -C /srv/deploy/install --no-same-owner && chkdeploy'
   ```
   `chkdeploy` meldet „Added product …“ bzw. „Updated product …“.
3. Zuweisen wie unter A), in der Weboberfläche (Netzwerk › Softwarepakete) oder auf dem IServ mit
   `iservdeploy PC01 PC02 -i drucker-r101-farbdrucker`.

### Änderungen und Aktualisierungen

- **IP, Name, Standort oder Voreinstellungen ändern**: Drucker links auswählen, in Schritt 3 ändern, erneut
  **Auf IServ hochladen**. Die Paketversion steigt automatisch. IServ installiert geänderte Pakete auf allen
  Rechnern neu, auf denen sie schon installiert sind (sofern in IServ die automatischen Updates der
  Softwareverteilung aktiv sind).
- **Neue Treiberversion**: neuen Treiber importieren, beim Drucker in Schritt 1 und 2 auswählen, hochladen. Hat die
  INF denselben Namen, behält das Treiberpaket seine ID und wird als neue Version verteilt.
- **Drucker entfernen**: in Schritt 4 Rechner auswählen und **Vom Rechner entfernen** (entspricht
  `iservdeploy <rechner> -r <paket>`), bei Zusammenstellungen das Paket dort herausnehmen und entfernen. Erst danach
  den Drucker aus der Liste der Anwendung und ggf. den Paketordner auf dem IServ löschen.

### Fehlersuche

| Meldung | Ursache / Abhilfe |
|---|---|
| `pnputil meldet Fehler …` | Treiber unsigniert oder unvollständig importiert (fehlende CAB/DLL). Komplettes Treiberpaket des Herstellers importieren. |
| `Signatur der Katalogdatei ist nicht gueltig` | Katalog (`.cat`) fehlt, passt nicht zu den Dateien oder das Zertifikat ist nicht vertrauenswürdig. Originalpaket des Herstellers verwenden. |
| Status bleibt lange auf „installing“ | Lauf auf dem Rechner hängt (z. B. Dialog auf dem Desktop des angemeldeten Benutzers). Rechner neu starten; danach Pakete erneut zuweisen. IServ setzt hängende Pakete beim nächsten abgeschlossenen Lauf auf „fehlgeschlagen“. |
| `Treiber … ist nicht im Treiberspeicher` | Treiberpaket nicht installiert oder fehlgeschlagen. Status des Treiberpakets prüfen. |
| `Druckertreiber konnte nicht installiert werden` | Modellname passt nicht zur Windows-Sprache bzw. INF. Modell erneut wählen; bei lokalisierten INFs probiert das Skript den deutschen und den neutralen Namen. |
| Paket erscheint nicht im IServ | `chkdeploy` auf dem IServ ausführen und Ausgabe prüfen (z. B. Fehler in `control`). |

---

## Projektaufbau

```
druckerverteilung.py          Start (Oberfläche) und "scan"
printerdeploy/inf.py          INF-Auswertung (Hersteller, Modelle, Version, Architektur, Katalog)
printerdeploy/library.py      Treiberbibliothek (Import Ordner/ZIP/7-Zip, Prüfsummen)
printerdeploy/builder.py      Paketerzeugung (control, install.ins, remove.ins, JSON, Paketversionen)
printerdeploy/iserv.py        SSH: Upload + chkdeploy, iservdeploy, Rechner/Räume/Status lesen
printerdeploy/server.py       lokaler Webserver + JSON-API
printerdeploy/web/            Oberfläche (HTML/CSS/JS, ohne externe Abhängigkeiten)
printerdeploy/client/         PowerShell-Skripte für die Windows-Clients
tests/                        python3 -m unittest discover -s tests
```

## Getestet

Ende 2026 auf einem IServ-Testsystem (iserv-deploy 26.10.13, opsi-client-agent 4.3.15.4, opsi-script 4.12.18.8) mit
einem Windows-11-Pro-Client (25H2) und HP Universal Printing PCL 6 8.2.0 (herstellersigniert) an einem
HP-Multifunktionsgerät: Treiberpaket in 7 s, Druckerpaket in 23 s installiert. Entfernen des Druckerpakets entfernt
Drucker und Anschluss. Entfernen des Treiberpakets lässt den Treiber stehen, solange ihn ein anderer Drucker nutzt.

## Grenzen der ersten Version / Ausblick

- Nur Windows x64. macOS (PPD/`lpadmin`) und ARM64 folgen später.
- Standarddrucker je Benutzer wird nicht gesetzt (läuft als SYSTEM).
- Herstellerspezifische Treibervoreinstellungen (z. B. Heften, PIN-Druck) lassen sich noch nicht exportieren und
  mitverteilen. Über SNMP erkennen viele Treiber die installierten Optionen aber selbst.
- Zusammenstellungen für Räume werden in der IServ-Weboberfläche angelegt, nicht in der Anwendung.
