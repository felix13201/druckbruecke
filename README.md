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
- **Sicherheit**: Sitzungen mit CSRF-Schutz, Kontosperre nach Fehlversuchen, strenge Content-Security-Policy,
  verschlüsselt gespeicherte SSH-Schlüssel, nur eigene Pakete werden auf dem IServ verändert

---

## Installation (Docker)

Voraussetzung: ein Linux-Server oder eine VM im Firmennetz mit Docker und Docker Compose, der die IServ-Server per SSH
(Port 22) erreicht.

```bash
git clone https://github.com/felix13201/druckbruecke.git && cd druckbruecke
openssl rand -base64 48 > secret.key                                # einmalig – gut aufbewahren!
sudo chown 10001:10001 secret.key && sudo chmod 400 secret.key      # nur der Container-Benutzer darf lesen
docker compose up -d --build
docker compose logs druckbruecke | grep Einrichtungscode
```

`secret.key` verschlüsselt die gespeicherten SSH-Schlüssel. Ohne diese Datei lassen sich die Schlüssel nach einer
Wiederherstellung nicht mehr lesen – deshalb getrennt von den Daten sichern. Die Druckbrücke läuft im Container als
Benutzer mit der UID 10001 und muss die Datei lesen können; ist sie nicht lesbar, bricht der Start mit einem Hinweis
ab (`docker compose logs druckbruecke`). Unter Docker Desktop (Mac, Windows) genügt `chmod 600 secret.key`.

Der Container läuft mit schreibgeschütztem Dateisystem (beschreibbar nur `/data` und `/tmp`), ohne Zusatzrechte
(`cap_drop: ALL`, `no-new-privileges`) und mit begrenzten Protokolldateien.

Anschließend im Browser die Adresse der Druckbrücke öffnen, den **Einrichtungscode** aus dem Protokoll eingeben und
den ersten Administrator anlegen.

### HTTPS über einen Reverse Proxy

Die mitgelieferte `docker-compose.yml` bindet die Druckbrücke nur an `127.0.0.1:8080`. Davor gehört ein Reverse Proxy
mit TLS, z. B. Caddy auf demselben Server:

```
druckbruecke.firma.local {
    tls internal              # oder ein Zertifikat der Firmen-CA
    reverse_proxy 127.0.0.1:8080
}
```

Ebenso möglich: nginx, Traefik oder die WAF einer Sophos-Firewall. Ein Proxy auf demselben Host erscheint im Container
mit der Adresse des Docker-Gateways; die Vorgabe `DRUCKBRUECKE_FORWARDED_ALLOW_IPS: "gateway"` vertraut genau diesem.
Läuft der Proxy auf einem anderen Rechner, dessen IP-Adresse eintragen. Nur dann erkennt die Druckbrücke HTTPS (Cookies
mit `Secure`, HSTS) und die echte Client-IP für Protokoll und Anmeldeschutz.

Für einen ersten Test im internen Netz ohne Proxy in `docker-compose.yml` `ports: ["8080:8080"]` und
`DRUCKBRUECKE_FORWARDED_ALLOW_IPS: "127.0.0.1"` verwenden.

### Einstellungen (Umgebungsvariablen)

| Variable | Standard | Bedeutung |
|---|---|---|
| `DRUCKBRUECKE_DATA_DIR` | `/data` (Container) | Datenbank, Treiber, erzeugte Pakete |
| `DRUCKBRUECKE_SECRET_KEY` / `…_SECRET_KEY_FILE` | Datei im Datenverzeichnis | Schlüssel für gespeicherte SSH-Schlüssel |
| `DRUCKBRUECKE_HOST`, `DRUCKBRUECKE_PORT` | `0.0.0.0`, `8080` | Adresse des Webservers |
| `DRUCKBRUECKE_FORWARDED_ALLOW_IPS` | `127.0.0.1` (Compose: `gateway`) | Vertrauenswürdige Reverse Proxys: IP-Adressen, Netze (CIDR) oder `gateway` |
| `DRUCKBRUECKE_COOKIE_SECURE` | `auto` | `auto`, `true` oder `false` |
| `DRUCKBRUECKE_SESSION_IDLE_MINUTES` | `480` | Abmeldung nach Inaktivität |
| `DRUCKBRUECKE_SESSION_MAX_HOURS` | `72` | Maximale Sitzungsdauer |
| `DRUCKBRUECKE_MAX_UPLOAD_MB` | `2048` | Größte erlaubte Treiberdatei |
| `DRUCKBRUECKE_JOB_WORKERS` | `4` | Parallele Aufträge (je Standort immer nacheinander) |
| `TZ` | `UTC` (Compose: `Europe/Berlin`) | Zeitzone für Server- und Auftragsprotokolle |

Ungültige Werte (z. B. ein zu kurzer Schlüssel oder keine Zahl) verhindern den Start mit einer klaren Meldung.

### Ohne Docker

```bash
python3 -m venv .venv && .venv/bin/pip install .
DRUCKBRUECKE_DATA_DIR=/var/lib/druckbruecke .venv/bin/druckbruecke serve --host 0.0.0.0 --port 8080
```

Für EXE- und CAB-Treiber muss `7z` installiert sein (Debian: `p7zip-full`).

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

- Webanwendung nur über HTTPS (Reverse Proxy) und nur im internen Netz/VPN erreichbar machen – sie hat root-Zugriff auf
  die IServ-Server.
- Passwörter: scrypt; Sitzungen serverseitig, Cookie `HttpOnly` + `SameSite=Strict`, zusätzlich CSRF-Token;
  Konto-Sperre für 10 Minuten nach 5 Fehlversuchen, Begrenzung je IP-Adresse.
- Ersteinrichtung nur mit dem Einrichtungscode aus dem Server-Protokoll.
- SSH-Schlüssel verschlüsselt (Fernet, Schlüssel aus `secret.key`), privat nie angezeigt; Hostschlüssel fest geprüft.
- Auf dem IServ werden nur Pakete mit der Markierung `.druckbruecke` überschrieben oder gelöscht; alle Eingaben, die in
  Befehle einfließen, werden geprüft und maskiert.
- Content-Security-Policy ohne Inline-Skripte, Größenbegrenzung aller Anfragen, alle Änderungen im Protokoll.

---

## Betrieb

**Sicherung**: das Datenvolume (`/data`: Datenbank, Treiber) und – getrennt davon – `secret.key`. Für eine
konsistente Sicherung den Container kurz anhalten:

```bash
docker compose stop
docker run --rm --user 0 --entrypoint tar -v druckbruecke_druckbruecke-data:/data:ro -v "$PWD":/backup \
  druckbruecke:1.0.0 czf /backup/druckbruecke-daten-$(date +%F).tar.gz -C /data .
docker compose start
```

**Wiederherstellung** (mit derselben `secret.key`; `down -v` löscht die aktuellen Daten):

```bash
docker compose down -v
docker compose create          # leeres Volume und Container anlegen, noch nicht starten
docker run --rm --user 0 --entrypoint tar -v druckbruecke_druckbruecke-data:/data -v "$PWD":/backup \
  druckbruecke:1.0.0 xzf /backup/druckbruecke-daten-JJJJ-MM-TT.tar.gz -C /data
docker compose start
```

**Update**: `git pull && docker compose up -d --build`. Datenbank-Migrationen laufen beim Start automatisch.

**Kommandozeile** (im Container mit `docker compose exec druckbruecke …`):

```bash
druckbruecke create-admin <name>       # Administrator anlegen
druckbruecke reset-password <name>     # Passwort setzen, Sperre aufheben
druckbruecke scan <treiberordner>      # Modelle einer Treiber-INF anzeigen
```

**Aufräumen**: Beim Start werden abgelaufene Sitzungen, Aufträge älter als ein Jahr, Upload-Reste und verwaiste
Paketordner entfernt.

---

## Fehlersuche

| Meldung | Ursache / Abhilfe |
|---|---|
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
.venv/bin/pytest                                   # Tests (inkl. lokalem SSH-Testserver)
DRUCKBRUECKE_DATA_DIR=./data .venv/bin/druckbruecke serve
```

```
druckbruecke/
  app.py, cli.py           Webanwendung (FastAPI), Kommandozeile
  api/                     REST-API: Sitzung, Verwaltung, Standorte, Treiber, Drucker, Aufträge
  core.py, jobs.py         Abläufe (Hochladen, Zuweisen, Löschen) als Hintergrundaufträge
  auth.py, security.py     Anmeldung, Sitzungen, Rollen, Passwörter, Verschlüsselung, SSH-Schlüssel
  iserv.py                 SSH zum IServ (paramiko): Upload + chkdeploy, iservdeploy, Status
  library.py, inf.py, catalog.py   Treiberbibliothek, INF-Auswertung, Signatur
  builder.py, printers.py  Paketerzeugung (opsi-Format), Druckerdefinitionen
  client/                  PowerShell-Skripte für die Windows-Rechner
  web/                     Oberfläche (HTML/CSS/JavaScript-Module, ohne Build-Schritt)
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
