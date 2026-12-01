# Druckbrücke

**Windows-Drucker mit Herstellertreiber über die IServ-Softwareverteilung bereitstellen – zentral, nachvollziehbar, ohne IPP Everywhere.**

Die Druckbrücke ist eine Webanwendung für Systembetreuer, die mehrere Schulen mit IServ betreuen. Ein Drucker
entsteht in vier Schritten – wie im Windows-Assistenten „Drucker hinzufügen“:

1. **Treiber** wählen – einmal hochgeladen, steht er allen Standorten zur Verfügung
2. **Modell** wählen – Hersteller links, Modelle rechts, mit Suche
3. **IP-Adresse** und Druckername eintragen – Erreichbarkeit lässt sich direkt aus dem Schulnetz prüfen
4. **Verteilen** – Pakete auf den IServ hochladen und Rechnern zuweisen (Räume über IServ-Zusammenstellungen)

Auf den Windows-Rechnern installiert die IServ-Softwareverteilung dann den Herstellertreiber, einen
Standard-TCP/IP-Anschluss (RAW 9100 oder LPR, mit SNMP für die automatische Erkennung von Duplex, Fächern, Finisher)
und den Drucker – mit allen Funktionen des Herstellertreibers.

---

## Funktionen

- **Mehrere Schulen**: beliebig viele IServ-Server („Standorte“), Zugriff per SSH mit eigenem Schlüssel, Hostschlüssel
  wird einmalig bestätigt und danach fest geprüft
- **Treiberbibliothek**: Upload als ZIP, EXE, CAB oder 7z (Drag & Drop); Modelle, Version, Architektur und
  **Signatur** (WHQL oder herstellersigniert) werden automatisch erkannt; doppelte Treiber werden abgewiesen
- **Drucker-Assistent** mit Prüfung aller Angaben, Voreinstellungen (Papier, Duplex, Farbe), Kopieren auf andere Standorte
- **Verteilung**: Live-Status je Rechner (installiert, vorgemerkt, fehlgeschlagen), Zuweisen und Entfernen für ausgewählte
  Rechner oder ganze Räume, „sofort anwenden“, Hochladen einzelner oder aller Drucker eines Standorts
- **Saubere Versionierung**: Pakete werden nur bei inhaltlichen Änderungen neu verteilt; IServ installiert geänderte
  Pakete automatisch auf allen Rechnern neu, auf denen sie bereits installiert sind
- **Aufträge mit Live-Protokoll** für alle Vorgänge am IServ
- **Benutzer und Rollen** (Administrator, Techniker), **Protokoll** aller Änderungen (wer, wann, was, von wo)
- **Sicherheit**: eingebautes HTTPS (eigenes Firmenzertifikat per Upload), Sitzungen mit CSRF-Schutz, Kontosperre nach
  Fehlversuchen, strenge Content-Security-Policy, verschlüsselt gespeicherte SSH-Schlüssel, nur eigene Pakete werden auf
  dem IServ verändert
- **Einfache Installation**: ein Befehl auf dem Proxmox-Host legt Container und Druckbrücke an; Updates mit Sicherung
  und automatischer Rückkehr zur vorherigen Version

---

## Installation

Die Druckbrücke läuft auf einem eigenen kleinen Server im Firmennetz – am einfachsten als Container auf einem
Proxmox-VE-Host. Er muss die IServ-Server per SSH (Port 22) und für die Installation das Internet erreichen.

### Proxmox VE (empfohlen)

In der Shell des Proxmox-Hosts (Weboberfläche › Knoten › *Shell*):

```bash
bash -c "$(curl -fsSL https://github.com/felix13201/druckbruecke/releases/latest/download/proxmox.sh)"
```

Ein Dialog führt durch die Einrichtung:

- **Standard** – Debian-13-Container (unprivilegiert) mit 2 Kernen, 2 GB RAM, 8 GB Festplatte, DHCP an `vmbr0`,
  startet mit dem Host
- **Erweitert** – Container-ID, Name, Ressourcen, Speicher, Netzwerkbrücke, feste IP-Adresse, VLAN und Root-Passwort

Nach etwa zwei Minuten zeigt das Skript die **Adresse** und den **Einrichtungscode**. Beides steht auch in den Notizen
des Containers. Ohne Root-Passwort meldet die Proxmox-Konsole des Containers automatisch an.

### Debian- oder Ubuntu-Server

Auf einem Server oder einer VM mit **Debian 12/13** oder **Ubuntu 24.04**, als root:

```bash
bash -c "$(curl -fsSL https://github.com/felix13201/druckbruecke/releases/latest/download/install.sh)"
```

Fehlt `curl`, vorher `apt install curl`. Der Dialog fragt nur nach dem HTTPS-Port (Standard 443) und ob `http://` auf
HTTPS weiterleiten soll. Für automatisierte Installationen: `… install.sh)" install.sh --unattended`
(weitere Optionen: `--port N`, `--no-redirect`, `--help`).

### Nach der Installation

1. Die angezeigte Adresse im Browser öffnen, z. B. `https://192.168.10.50`. Der Browser warnt einmal, weil das
   Zertifikat selbst erzeugt ist – das ist erwartet. Wer sichergehen will, vergleicht den Fingerabdruck mit der
   Ausgabe von `druckbruecke info` auf dem Server.
2. **Einrichtungscode** eingeben und den ersten Administrator anlegen.
3. Optional ein Zertifikat der Firmen-CA hinterlegen: *Verwaltung › HTTPS-Zertifikat* – als PFX-Datei (z. B. aus der
   Windows-Zertifizierungsstelle) oder als PEM-Dateien. Es gilt sofort, ohne Neustart.

### Betrieb

| Aufgabe | Befehl (im Container bzw. auf dem Server) |
|---|---|
| Adresse, Einrichtungscode, Zertifikat anzeigen | `druckbruecke info` |
| Auf die neueste Version aktualisieren | `druckbruecke-update` (vom Proxmox-Host: `pct exec <ID> -- druckbruecke-update`) |
| Status und Protokoll | `systemctl status druckbruecke`, `journalctl -u druckbruecke` |
| Administrator anlegen, Passwort zurücksetzen | `druckbruecke create-admin <name>`, `druckbruecke reset-password <name>` |
| Entfernen (Daten bleiben) | `bash -c "$(curl -fsSL …/install.sh)" install.sh --uninstall` |
| Vollständig entfernen | dasselbe mit `--uninstall --purge` |

- **Updates** sichern vorher die Daten nach `/var/backups/druckbruecke` (die letzten drei bleiben). Startet die neue
  Version nicht, stellt das Update automatisch die vorherige Version samt Daten wieder her.
- **Daten**: `/var/lib/druckbruecke` – Datenbank, Treiber, Zertifikat und der Schlüssel `secret.key`, mit dem die
  SSH-Schlüssel verschlüsselt sind. Auf Proxmox sichert ein normales Container-Backup (vzdump) alles.
- **Einstellungen**: `/etc/druckbruecke/druckbruecke.env` (Umgebungsvariablen, siehe unten), danach
  `systemctl restart druckbruecke`.
- Der Dienst läuft als eigener Benutzer mit systemd-Härtung (schreibgeschütztes System außer dem Datenverzeichnis,
  keine Zusatzrechte außer dem Öffnen der Ports 80/443).

### Alternative: Docker

Für Server, auf denen ohnehin Docker läuft. HTTPS stellt hier ein Reverse Proxy bereit.

```bash
git clone https://github.com/felix13201/druckbruecke.git && cd druckbruecke
openssl rand -base64 48 > secret.key                                # einmalig – gut aufbewahren!
sudo chown 10001:10001 secret.key && sudo chmod 400 secret.key      # nur der Container-Benutzer darf lesen
docker compose up -d --build
docker compose logs druckbruecke | grep Einrichtungscode
```

Der Container läuft als Benutzer mit der UID 10001, mit schreibgeschütztem Dateisystem (beschreibbar nur `/data` und
`/tmp`), ohne Zusatzrechte und mit begrenzten Protokolldateien. Unter Docker Desktop (Mac, Windows) genügt
`chmod 600 secret.key`.

Die `docker-compose.yml` bindet die Druckbrücke nur an `127.0.0.1:8080`. Davor gehört ein Reverse Proxy mit TLS, z. B.
Caddy auf demselben Server:

```
druckbruecke.firma.local {
    tls internal              # oder ein Zertifikat der Firmen-CA
    reverse_proxy 127.0.0.1:8080
}
```

Ein Proxy auf demselben Host erscheint im Container mit der Adresse des Docker-Gateways; die Vorgabe
`DRUCKBRUECKE_FORWARDED_ALLOW_IPS: "gateway"` vertraut genau diesem. Läuft der Proxy auf einem anderen Rechner, dessen
IP-Adresse eintragen. Nur dann erkennt die Druckbrücke HTTPS (Cookies mit `Secure`, HSTS) und die echte Client-IP.

**Sicherung** (Container kurz anhalten; `secret.key` getrennt aufbewahren):

```bash
docker compose stop
docker run --rm --user 0 --entrypoint tar -v druckbruecke_druckbruecke-data:/data:ro -v "$PWD":/backup \
  druckbruecke czf /backup/druckbruecke-daten-$(date +%F).tar.gz -C /data .
docker compose start
```

**Wiederherstellung** (mit derselben `secret.key`; `down -v` löscht die aktuellen Daten):

```bash
docker compose down -v
docker compose create          # leeres Volume und Container anlegen, noch nicht starten
docker run --rm --user 0 --entrypoint tar -v druckbruecke_druckbruecke-data:/data -v "$PWD":/backup \
  druckbruecke xzf /backup/druckbruecke-daten-JJJJ-MM-TT.tar.gz -C /data
docker compose start
```

**Update**: `git pull && docker compose up -d --build`. Befehle im Container: `docker compose exec druckbruecke
druckbruecke info` usw.

### Einstellungen (Umgebungsvariablen)

| Variable | Standard | Bedeutung |
|---|---|---|
| `DRUCKBRUECKE_DATA_DIR` | `/var/lib/druckbruecke` (Installer), `/data` (Docker) | Datenbank, Treiber, Zertifikat, Pakete |
| `DRUCKBRUECKE_HOST`, `DRUCKBRUECKE_PORT` | `0.0.0.0`, `443` (Installer) bzw. `8080` | Adresse des Webservers |
| `DRUCKBRUECKE_TLS` | `auto` (Installer), `off` (Docker) | `auto` = eingebautes HTTPS, `off` = HTTP hinter Reverse Proxy |
| `DRUCKBRUECKE_HTTP_REDIRECT_PORT` | `80` (Installer), `0` | Port, der `http://` auf HTTPS weiterleitet (`0` = aus) |
| `DRUCKBRUECKE_TLS_NAMES` | – | Zusätzliche Namen/IP-Adressen für das selbst erzeugte Zertifikat (kommagetrennt) |
| `DRUCKBRUECKE_SECRET_KEY` / `…_SECRET_KEY_FILE` | Datei `secret.key` im Datenverzeichnis | Schlüssel für gespeicherte SSH-Schlüssel |
| `DRUCKBRUECKE_FORWARDED_ALLOW_IPS` | `127.0.0.1` (Docker: `gateway`) | Vertrauenswürdige Reverse Proxys: IP-Adressen, Netze (CIDR) oder `gateway` |
| `DRUCKBRUECKE_COOKIE_SECURE` | `auto` | `auto`, `true` oder `false` |
| `DRUCKBRUECKE_SESSION_IDLE_MINUTES` | `480` | Abmeldung nach Inaktivität |
| `DRUCKBRUECKE_SESSION_MAX_HOURS` | `72` | Maximale Sitzungsdauer |
| `DRUCKBRUECKE_MAX_UPLOAD_MB` | `2048` | Größte erlaubte Treiberdatei |
| `DRUCKBRUECKE_JOB_WORKERS` | `4` | Parallele Aufträge (je Standort immer nacheinander) |
| `TZ` | Systemzeitzone (Docker: `Europe/Berlin`) | Zeitzone für Server- und Auftragsprotokolle |

Ungültige Werte (z. B. ein zu kurzer Schlüssel oder keine Zahl) verhindern den Start mit einer klaren Meldung.

---

## IServ anbinden

1. **SSH-Schlüssel erzeugen**: *Verwaltung › SSH-Schlüssel › Schlüssel erzeugen*.
2. **Schlüssel auf dem IServ eintragen** (einmalig je IServ, als root). Der fertige Befehl mit Schlüssel steht beim
   Anlegen des Standorts zum Kopieren bereit:
   ```bash
   echo 'ssh-ed25519 AAAA… druckbruecke-Standard' >> /root/.ssh/authorized_keys
   ```
3. **Standort anlegen**: *Standorte › Standort hinzufügen* – interne Adresse des IServ, optional die Adresse der
   IServ-Weboberfläche (für Direktlinks).
4. **Verbindung prüfen** und den **Hostschlüssel bestätigen**. Den angezeigten Fingerabdruck auf dem IServ vergleichen:
   `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`. Ändert sich der Schlüssel später, verweigert die Druckbrücke
   die Verbindung (Schutz gegen untergeschobene Server).

Die Prüfung zeigt außerdem die Version der Softwareverteilung, ob automatische Updates aktiv sind und den freien Platz.

Voraussetzungen am IServ: Modul Softwareverteilung (`iserv-deploy`), Windows-Rechner mit dem Tag „Softwareverteilung“
(opsi-client-agent installiert), Windows 10/11 x64.

---

## Bedienung

### Treiber hochladen

*Treiber* – Paket des Herstellers per Drag & Drop hochladen, z. B. „Universal Print Driver“ als ZIP. Die Druckbrücke
sucht alle Drucker-INF-Dateien (`Class=Printer`, x64) und zeigt Hersteller, Version, Modelle und Signatur:

- **WHQL** – von Microsoft signiert
- **Herstellersigniert** – z. B. HP, Kyocera, Canon. Bei der Installation trägt die Druckbrücke den Hersteller als
  „Vertrauenswürdigen Herausgeber“ ein (wie die Installer der Hersteller), sonst würde Windows nachfragen
- **Unsigniert** – kann Windows nicht unbeaufsichtigt installieren

### Drucker anlegen und verteilen

1. *Drucker › Neuer Drucker*: Standort und Treiber, dann Modell, dann Name, IP-Adresse, ggf. Anschluss und
   Voreinstellungen. **Prüfen** testet die Erreichbarkeit vom IServ aus – also aus dem Schulnetz.
2. **Speichern und hochladen**: Es entstehen zwei Pakete in `/srv/deploy/install` – ein Treiberpaket (von allen Druckern
   mit diesem Treiber gemeinsam genutzt) und das Druckerpaket. `chkdeploy` übernimmt sie in die Softwareverteilung.
3. **Verteilung**: Rechner auswählen (Filter nach Raum, Status) und **Zuweisen**. Mit „sofort anwenden“ installieren
   eingeschaltete Rechner direkt, sonst beim nächsten Start.
4. **Ganze Räume dauerhaft**: In der IServ-Verwaltung (*Netzwerk › Softwarepakete › Zusammenstellungen*) eine
   Zusammenstellung mit dem Druckerpaket anlegen und dem Raum zuweisen – dann bekommen auch später hinzukommende
   Rechner den Drucker. Die Druckbrücke verlinkt die Seite direkt.

### Ändern, aktualisieren, entfernen

- **IP, Name, Voreinstellungen ändern**: *Bearbeiten*, danach *Erneut hochladen*. Die Paketversion steigt, IServ
  installiert den Drucker auf allen betroffenen Rechnern neu (bei aktiven automatischen Updates). Der Drucker wird
  umbenannt, ein nicht mehr genutzter alter Anschluss entfernt.
- **Neue Treiberversion**: Treiber hochladen, beim Drucker unter *Bearbeiten* auswählen, dann auf der Standortseite
  **Alle hochladen** – alle geänderten Pakete gehen in einem Durchgang auf den IServ.
- **Kopieren**: gleicher Drucker für einen anderen Raum oder eine andere Schule.
- **Von Rechnern entfernen**: unter *Verteilung* Rechner auswählen, *Entfernen*.
- **Löschen**: entfernt Druckerpaket (und ein nicht mehr benötigtes Treiberpaket) vom IServ – erst möglich, wenn der
  Drucker auf keinem Rechner mehr installiert ist.
- **ZIP**: Pakete zum Einspielen von Hand herunterladen (in `/srv/deploy/install` entpacken, dann `chkdeploy`).

### Rollen

| | Administrator | Techniker |
|---|---|---|
| Treiber hochladen, Drucker anlegen, verteilen, zuweisen | ✓ | ✓ |
| Verbindung prüfen, Status ansehen, Protokoll lesen | ✓ | ✓ |
| Standorte und Hostschlüssel verwalten | ✓ | – |
| SSH-Schlüssel, Benutzer, Einstellungen | ✓ | – |

---

## Was auf den Windows-Rechnern passiert

opsi-script startet als SYSTEM eine 64-Bit-PowerShell (Windows PowerShell 5.1), die Dateien liegen dabei lokal in
`C:\opsi.org\tmp\<paket>`.

**Treiberpaket**
1. Prüfsumme der INF prüfen, Signatur der Katalogdatei prüfen (`Get-AuthenticodeSignature`)
2. Bei herstellersignierten Treibern: Herausgeber unter *Vertrauenswürdige Herausgeber* (Computer) eintragen
3. `pnputil /add-driver` (höchstens 5 Minuten) – Treiber im Windows-Treiberspeicher

**Druckerpaket**
1. Genau die verteilte Treiberversion im Treiberspeicher suchen (SHA-256 der INF) und für das Modell installieren
2. Standard-TCP/IP-Anschluss `IP_<adresse>` anlegen oder angleichen
3. Drucker anlegen oder angleichen (bei geändertem Namen umbenennen), Papierformat, Duplex und Farbe setzen

**Entfernen**: Drucker und unbenutzten Anschluss löschen. Ein Treiber wird nur entfernt, wenn ihn kein Drucker mehr
nutzt – auch keiner, der von Hand angelegt wurde.

**Protokoll**: `C:\opsi.org\log\druckbruecke_<paket>.log`, zusätzlich im Softwareverteilungs-Protokoll des Rechners im
IServ. opsi-script wartet höchstens 30 bzw. 15 Minuten; als erfolgreich gilt ein Lauf nur, wenn das Skript zum Schluss
die Erfolgsdatei geschrieben hat – Hänger erscheinen in IServ als „fehlgeschlagen“.

---

## Sicherheit

- Die Druckbrücke nur im internen Netz/VPN erreichbar machen – sie hat root-Zugriff auf die IServ-Server.
- HTTPS eingebaut (TLS 1.2 und neuer; selbst erzeugtes Zertifikat oder eigenes per Upload) oder über einen Reverse
  Proxy (Docker); `http://` leitet auf HTTPS weiter.
- Passwörter: scrypt; Sitzungen serverseitig, Cookie `HttpOnly` + `SameSite=Strict`, zusätzlich CSRF-Token;
  Konto-Sperre für 10 Minuten nach 5 Fehlversuchen, Begrenzung je IP-Adresse.
- Ersteinrichtung nur mit dem Einrichtungscode, den nur sieht, wer Zugriff auf den Server hat (Installer,
  `druckbruecke info`, Server-Protokoll).
- SSH-Schlüssel verschlüsselt (Fernet, Schlüssel aus `secret.key`), privat nie angezeigt; Hostschlüssel fest geprüft.
- Dienst mit eigenem Benutzer und systemd-Härtung bzw. Container ohne Zusatzrechte mit schreibgeschütztem Dateisystem.
- Auf dem IServ werden nur Pakete mit der Markierung `.druckbruecke` überschrieben oder gelöscht; alle Eingaben, die in
  Befehle einfließen, werden geprüft und maskiert.
- Content-Security-Policy ohne Inline-Skripte, Größenbegrenzung aller Anfragen, alle Änderungen im Protokoll.

---

## Weitere Befehle

```bash
druckbruecke scan <treiberordner>      # Modelle einer Treiber-INF anzeigen
druckbruecke --help                    # alle Befehle
```

**Aufräumen**: Beim Start werden abgelaufene Sitzungen, Aufträge älter als ein Jahr, Upload-Reste und verwaiste
Paketordner entfernt.

---

## Fehlersuche

| Meldung | Ursache / Abhilfe |
|---|---|
| Browser: „Verbindung ist nicht privat“ | Erwartet beim selbst erzeugten Zertifikat. Fingerabdruck mit `druckbruecke info` vergleichen; dauerhaft: Firmenzertifikat unter *Verwaltung › HTTPS-Zertifikat* hochladen |
| Installer: „Programm konnte nicht eingerichtet werden“ | Kein Zugriff auf pypi.org/github.com – Firewall oder Proxy prüfen (`export https_proxy=http://proxy:3128` vor dem Aufruf) |
| Proxmox: „Container hat kein Netzwerk“ | DHCP im Netz der Brücke? Bei fester IP Gateway und VLAN prüfen; Container bleibt zur Fehlersuche erhalten |
| Installer: „Port 443 ist bereits belegt“ | Anderer Webserver auf dem System – mit `--port 8443` installieren oder den anderen Dienst beenden |
| Container startet nicht: „Schlüsseldatei … nicht lesbar“ | `sudo chown 10001:10001 secret.key && sudo chmod 400 secret.key`, dann `docker compose up -d` |
| Protokoll zeigt nur die Adresse des Docker-Gateways, Cookie ohne `Secure` | Reverse Proxy läuft nicht auf dem Docker-Host – seine IP in `DRUCKBRUECKE_FORWARDED_ALLOW_IPS` eintragen |
| Anmeldung als root abgelehnt | Öffentlichen Schlüssel der Druckbrücke in `/root/.ssh/authorized_keys` auf dem IServ eintragen |
| Hostschlüssel hat sich geändert | IServ neu installiert? Fingerabdruck prüfen, beim Standort *Zurücksetzen* und neu bestätigen |
| `pnputil` meldet Fehler | Treiber unvollständig (fehlende CAB/DLL) oder unsigniert – komplettes Herstellerpaket verwenden |
| Signatur der Katalogdatei ist nicht gültig | Katalog passt nicht zu den Dateien oder Zertifikat abgelaufen/widerrufen |
| Treiber ist nicht im Treiberspeicher | Treiberpaket auf dem Rechner fehlgeschlagen – Status des Treiberpakets prüfen |
| Status bleibt lange auf „Läuft“ | Lauf auf dem Rechner hängt – Rechner neu starten, Pakete erneut zuweisen |
| Fremdes Paket mit dieser ID | Auf dem IServ gibt es ein gleichnamiges Paket, das nicht aus der Druckbrücke stammt – andere Paket-ID wählen |

---

## Entwicklung

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest                                   # Tests (inkl. lokalem SSH-Testserver und TLS)
DRUCKBRUECKE_DATA_DIR=./data .venv/bin/druckbruecke serve
DRUCKBRUECKE_DATA_DIR=./data DRUCKBRUECKE_TLS=auto .venv/bin/druckbruecke serve --port 8443   # mit HTTPS
```

### Release veröffentlichen

```bash
scripts/release.sh                                 # dist/: Programmpaket, install.sh, proxmox.sh, latest.txt, SHA256SUMS
gh release create v1.1.0 dist/* --title "Druckbrücke 1.1.0" --notes "…"
```

Die Installer laden `latest.txt` und das Programmpaket von
`https://github.com/felix13201/druckbruecke/releases/latest/download` und prüfen die SHA-256-Prüfsumme. Das funktioniert
nur, wenn die Release-Dateien öffentlich abrufbar sind (öffentliches Repository oder eigenes öffentliches
Release-Repository). Ein anderer Ort lässt sich in `BASE_URL` am Anfang beider Skripte eintragen oder beim Aufruf mit
`DRUCKBRUECKE_BASE_URL=…` setzen.

```
druckbruecke/
  app.py, cli.py           Webanwendung (FastAPI), Kommandozeile
  server.py, tls.py        Webserver mit eingebautem HTTPS, HTTP-Weiterleitung, Zertifikate
  api/                     REST-API: Sitzung, Verwaltung, Standorte, Treiber, Drucker, Aufträge
  core.py, jobs.py         Abläufe (Hochladen, Zuweisen, Löschen) als Hintergrundaufträge
  auth.py, security.py     Anmeldung, Sitzungen, Rollen, Passwörter, Verschlüsselung, SSH-Schlüssel
  iserv.py                 SSH zum IServ (paramiko): Upload + chkdeploy, iservdeploy, Status
  library.py, inf.py, catalog.py   Treiberbibliothek, INF-Auswertung, Signatur
  builder.py, printers.py  Paketerzeugung (opsi-Format), Druckerdefinitionen
  client/                  PowerShell-Skripte für die Windows-Rechner
  web/                     Oberfläche (HTML/CSS/JavaScript-Module, ohne Build-Schritt)
installer/                 install.sh (Debian/Ubuntu), proxmox.sh (Container auf Proxmox VE)
scripts/release.sh         Release-Dateien bauen
tests/                     pytest
```

## Grenzen und Ausblick

- Nur Windows x64; macOS (PPD/`lpadmin`) und ARM64 folgen später.
- Standarddrucker je Benutzer wird nicht gesetzt (Installation läuft als SYSTEM).
- Herstellerspezifische Treibervoreinstellungen (z. B. PIN-Druck, Heften) lassen sich noch nicht mitverteilen; viele
  Treiber erkennen installierte Optionen per SNMP selbst.
- Zusammenstellungen für Räume werden in der IServ-Weboberfläche gepflegt (dafür gibt es keine IServ-Schnittstelle).

Getestet mit iserv-deploy 26.10, opsi-client-agent 4.3.15, opsi-script 4.12.18, Windows 11 Pro 25H2 und
HP Universal Printing PCL 6 8.2 (herstellersigniert).
