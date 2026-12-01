#!/usr/bin/env bash
# Druckbrücke – Installation, Update und Deinstallation auf Debian 12/13 oder Ubuntu 24.04
#
#   bash -c "$(curl -fsSL https://github.com/felix13201/druckbruecke/releases/latest/download/install.sh)"
#
# Optionen:
#   --unattended        ohne Rückfragen mit Standardwerten
#   --update            vorhandene Installation aktualisieren (Standard, wenn bereits installiert)
#   --uninstall         Programm entfernen, Daten behalten (mit --purge auch alle Daten löschen)
#   --port N            HTTPS-Port (Standard 443)
#   --no-redirect       keine Weiterleitung von HTTP (Port 80) auf HTTPS
#   --source PFAD|URL   Programmpaket (.whl) statt des neuesten Release
#   --force             auch installieren, wenn die Version schon aktuell ist
set -Eeuo pipefail
export LC_ALL=C.UTF-8

BASE_URL="${DRUCKBRUECKE_BASE_URL:-https://github.com/felix13201/druckbruecke/releases/latest/download}"
APP_NAME="Druckbrücke"
APP_DIR=/opt/druckbruecke
DATA_DIR=/var/lib/druckbruecke
CONF_DIR=/etc/druckbruecke
ENV_FILE=$CONF_DIR/druckbruecke.env
INSTALLER_CONF=$CONF_DIR/installer.conf
UNIT_FILE=/etc/systemd/system/druckbruecke.service
BACKUP_DIR=/var/backups/druckbruecke
LOG_FILE=/var/log/druckbruecke-installer.log
SVC_USER=druckbruecke
TITLE="Druckbrücke"

UNATTENDED=0 MODE="" PURGE=0 FORCE=0 SOURCE="" PORT="" REDIRECT=""
WORK="" CURRENT_VERSION="" NEW_VERSION="" WHEEL="" NEW_DIR="" PREV_TARGET=""

# ---------------------------------------------------------------- Ausgabe
if [ -t 1 ]; then
  B=$'\e[1m' G=$'\e[32m' R=$'\e[31m' Y=$'\e[33m' D=$'\e[2m' N=$'\e[0m' CL=$'\r\e[K'
else
  B="" G="" R="" Y="" D="" N="" CL=""
fi
CURRENT_STEP=""
step() { CURRENT_STEP="$1"; if [ -n "$CL" ]; then printf '  %s⏳%s %s …' "$Y" "$N" "$1"; else printf '  … %s\n' "$1"; fi; }
ok() { printf '%s  %s✓%s %s\n' "$CL" "$G" "$N" "${1:-$CURRENT_STEP}"; CURRENT_STEP=""; }
warn() { printf '%s  %s!%s %s\n' "$CL" "$Y" "$N" "$1"; }
die() { printf '%s  %s✗ %s%s\n' "$CL" "$R" "$1" "$N" >&2; exit 1; }
run() { echo "+ $*" >>"$LOG_FILE"; "$@" >>"$LOG_FILE" 2>&1; }

on_error() {
  local code=$? line=$1
  trap - ERR
  # In Unter-Shells (z. B. $(…)) nur den Code weitergeben – gemeldet wird einmal in der Haupt-Shell
  if [ "$BASH_SUBSHELL" -gt 0 ]; then exit "$code"; fi
  printf '%s  %s✗ Fehler%s%s (Zeile %s, Code %s)%s\n' "$CL" "$R" "${CURRENT_STEP:+ bei: $CURRENT_STEP}" "$N" "$line" "$code" "" >&2
  if [ -f "$LOG_FILE" ]; then
    printf '\n  %sLetzte Zeilen aus %s:%s\n' "$D" "$LOG_FILE" "$N" >&2
    tail -n 15 "$LOG_FILE" | sed 's/^/    /' >&2
  fi
  exit "$code"
}
trap 'on_error $LINENO' ERR
cleanup() { if [ -n "$WORK" ]; then rm -rf "$WORK"; fi; }
trap cleanup EXIT

interactive() { [ "$UNATTENDED" = 0 ] && [ -t 0 ] && [ -t 1 ] && command -v whiptail >/dev/null; }
ask_yesno() { whiptail --title "$TITLE – $1" --yes-button "${3:-Ja}" --no-button "${4:-Abbrechen}" --yesno "$2" "${5:-14}" 72; }
msgbox() { whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --msgbox "$1" "${2:-16}" 76; }

# ---------------------------------------------------------------- Prüfungen
usage() {
  cat <<'TEXT'
Druckbrücke – Installation, Update und Deinstallation (Debian 12/13, Ubuntu 24.04)

  --unattended        ohne Rückfragen mit Standardwerten
  --update            vorhandene Installation aktualisieren
  --uninstall         Programm entfernen, Daten behalten (mit --purge auch alle Daten löschen)
  --port N            HTTPS-Port (Standard 443)
  --no-redirect       keine Weiterleitung von HTTP (Port 80) auf HTTPS
  --source PFAD|URL   Programmpaket (.whl) statt des neuesten Release
  --force             auch installieren, wenn die Version schon aktuell ist
TEXT
  exit 0
}

parse_args() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --unattended|-y) UNATTENDED=1 ;;
      --update) MODE=update ;;
      --uninstall) MODE=uninstall ;;
      --purge) PURGE=1 ;;
      --force) FORCE=1 ;;
      --port) PORT="${2:?--port braucht eine Zahl}"; shift ;;
      --no-redirect) REDIRECT=0 ;;
      --source) SOURCE="${2:?--source braucht eine Datei oder URL}"; shift ;;
      -h|--help) usage ;;
      *) die "Unbekannte Option: $1 (Hilfe: --help)" ;;
    esac
    shift
  done
  if [ -n "$PORT" ] && ! [[ "$PORT" =~ ^[0-9]+$ && "$PORT" -ge 1 && "$PORT" -le 65535 ]]; then
    die "Ungültiger Port: $PORT"
  fi
}

check_system() {
  [ "$(id -u)" = 0 ] || die "Bitte als root ausführen (z. B. mit sudo)."
  [ -d /run/systemd/system ] || die "Dieses System läuft nicht mit systemd – die Druckbrücke braucht systemd."
  # shellcheck disable=SC1091
  . /etc/os-release
  case "${ID:-}:${VERSION_ID:-}" in
    debian:12|debian:13|ubuntu:24.04|ubuntu:24.10|ubuntu:25.*|ubuntu:26.*) ;;
    debian:*|ubuntu:*) warn "${PRETTY_NAME:-$ID} ist nicht getestet – unterstützt sind Debian 12/13 und Ubuntu 24.04." ;;
    *) die "Nicht unterstützt: ${PRETTY_NAME:-unbekanntes System}. Bitte Debian 12/13 oder Ubuntu 24.04 verwenden." ;;
  esac
  mkdir -p "$(dirname "$LOG_FILE")"
  : >>"$LOG_FILE"
  chmod 600 "$LOG_FILE"
  echo "===== $(date -Is) install.sh $* =====" >>"$LOG_FILE"
}

port_in_use() { ss -H -ltn "sport = :$1" 2>/dev/null | grep -q .; }

installed_version() {
  if [ -x "$APP_DIR/current/bin/druckbruecke" ]; then
    "$APP_DIR/current/bin/druckbruecke" --version 2>/dev/null | awk '{print $NF}'
  fi
}

env_value() { [ -f "$ENV_FILE" ] && sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1; }

# ---------------------------------------------------------------- Programmpaket
fetch() { curl -fsSL --retry 3 --connect-timeout 15 "$1" -o "$2"; }

resolve_package() {
  WORK=$(mktemp -d /tmp/druckbruecke-install.XXXXXX)
  if [ -n "$SOURCE" ]; then
    local name
    name=$(basename "${SOURCE%%\?*}")
    [[ "$name" == druckbruecke-*.whl ]] || die "--source muss auf ein Paket druckbruecke-<version>-….whl zeigen."
    if [[ "$SOURCE" =~ ^https?:// ]]; then fetch "$SOURCE" "$WORK/$name"; else cp "$SOURCE" "$WORK/$name"; fi
    WHEEL="$WORK/$name"
  else
    fetch "$BASE_URL/latest.txt" "$WORK/latest.txt" || die "Die Versionsliste unter $BASE_URL ist nicht erreichbar."
    local sum name
    read -r sum name <"$WORK/latest.txt"
    [[ "$name" == druckbruecke-*.whl && "$sum" =~ ^[0-9a-f]{64}$ ]] || die "Die Versionsliste ist ungültig."
    fetch "$BASE_URL/$name" "$WORK/$name" || die "Das Programmpaket $name konnte nicht geladen werden."
    (cd "$WORK" && echo "$sum  $name" | sha256sum -c --quiet -) >>"$LOG_FILE" 2>&1 \
      || die "Prüfsumme des Programmpakets stimmt nicht – Download beschädigt oder manipuliert."
    WHEEL="$WORK/$name"
  fi
  NEW_VERSION=$(basename "$WHEEL" | cut -d- -f2)
}

# ---------------------------------------------------------------- Dialoge
dialogs_install() {
  interactive || return 0
  ask_yesno "Installation" "Die $APP_NAME $NEW_VERSION wird auf diesem Server installiert.

Sie läuft als eigener Dienst mit HTTPS. Danach richtest du alles Weitere im Browser ein.

Fortfahren?" "Installieren" "Abbrechen" || { echo "Abgebrochen."; exit 0; }
  local choice
  choice=$(whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --menu "Einstellungen" 13 72 2 \
    "Standard" "HTTPS auf Port ${PORT:-443}, HTTP leitet automatisch weiter" \
    "Erweitert" "Port und Weiterleitung selbst festlegen" 3>&1 1>&2 2>&3) || { echo "Abgebrochen."; exit 0; }
  if [ "$choice" = "Erweitert" ]; then
    PORT=$(whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --inputbox "HTTPS-Port der Druckbrücke:" 9 60 "${PORT:-443}" 3>&1 1>&2 2>&3) || exit 0
    [[ "$PORT" =~ ^[0-9]+$ && "$PORT" -ge 1 && "$PORT" -le 65535 ]] || die "Ungültiger Port: $PORT"
    if whiptail --title "$TITLE" --yes-button "Ja" --no-button "Nein" --yesno "Aufrufe über http:// (Port 80) automatisch auf HTTPS weiterleiten?" 9 72; then
      REDIRECT=1
    else
      REDIRECT=0
    fi
  fi
}

dialogs_update() {
  interactive || return 0
  local text="Installiert ist die $APP_NAME $CURRENT_VERSION, verfügbar ist $NEW_VERSION.

Vor dem Update wird eine Sicherung der Daten angelegt. Schlägt das Update fehl, wird der vorherige Stand automatisch wiederhergestellt.

Jetzt aktualisieren?"
  [ "$CURRENT_VERSION" = "$NEW_VERSION" ] && text="Die $APP_NAME $CURRENT_VERSION ist bereits aktuell.

Trotzdem neu installieren?"
  ask_yesno "Update" "$text" "Aktualisieren" "Abbrechen" || { echo "Abgebrochen."; exit 0; }
  FORCE=1
}

# ---------------------------------------------------------------- Bausteine
install_packages() {
  step "Systempakete installieren"
  export DEBIAN_FRONTEND=noninteractive
  run apt-get update
  run apt-get install -y --no-install-recommends python3 python3-venv ca-certificates curl iproute2 whiptail
  if ! command -v 7zz >/dev/null && ! command -v 7z >/dev/null; then
    run apt-get install -y --no-install-recommends 7zip || run apt-get install -y --no-install-recommends p7zip-full
  fi
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
    || die "Python $(python3 -V 2>&1 | awk '{print $2}') ist zu alt – benötigt wird mindestens 3.11."
  ok "Systempakete installiert ($(python3 -V 2>&1))"
}

create_user_and_dirs() {
  if ! id "$SVC_USER" >/dev/null 2>&1; then
    run useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin --user-group "$SVC_USER"
  fi
  install -d -m 0755 "$APP_DIR" "$CONF_DIR"
  install -d -m 0750 -o "$SVC_USER" -g "$SVC_USER" "$DATA_DIR"
  install -d -m 0700 "$BACKUP_DIR"
}

write_config() {
  if [ ! -f "$ENV_FILE" ]; then
    cat >"$ENV_FILE" <<EOF
# Druckbrücke – Einstellungen (nach Änderungen: systemctl restart druckbruecke)
DRUCKBRUECKE_DATA_DIR=$DATA_DIR
DRUCKBRUECKE_HOST=0.0.0.0
DRUCKBRUECKE_PORT=${PORT:-443}
DRUCKBRUECKE_TLS=auto
DRUCKBRUECKE_HTTP_REDIRECT_PORT=$([ "${REDIRECT:-1}" = 1 ] && echo 80 || echo 0)
DRUCKBRUECKE_FORWARDED_ALLOW_IPS=127.0.0.1
EOF
  else
    # Bei Updates nur gewünschte Änderungen übernehmen, sonst Einstellungen unverändert lassen
    [ -n "$PORT" ] && sed -i "s/^DRUCKBRUECKE_PORT=.*/DRUCKBRUECKE_PORT=$PORT/" "$ENV_FILE"
    [ "$REDIRECT" = 0 ] && sed -i "s/^DRUCKBRUECKE_HTTP_REDIRECT_PORT=.*/DRUCKBRUECKE_HTTP_REDIRECT_PORT=0/" "$ENV_FILE"
    true
  fi
  chown "root:$SVC_USER" "$ENV_FILE"
  chmod 0640 "$ENV_FILE"
  printf 'BASE_URL=%q\n' "$BASE_URL" >"$INSTALLER_CONF"
}

# Jede Version liegt in einem eigenen Ordner unter versions/; "current" zeigt auf die aktive.
# Ein Update ist damit ein atomarer Wechsel des Verweises, ein Rollback der Wechsel zurück.
build_venv() {
  step "Programm $NEW_VERSION einrichten (lädt Python-Bibliotheken)"
  install -d -m 0755 "$APP_DIR/versions"
  NEW_DIR="$APP_DIR/versions/$NEW_VERSION-$(date +%Y%m%d%H%M%S)"
  run python3 -m venv "$NEW_DIR"
  if ! run "$NEW_DIR/bin/pip" install --no-cache-dir --disable-pip-version-check "$WHEEL" \
      || ! "$NEW_DIR/bin/druckbruecke" --version >>"$LOG_FILE" 2>&1; then
    rm -rf "$NEW_DIR"
    die "Das Programm konnte nicht eingerichtet werden (Internetzugang zu pypi.org nötig). Details: $LOG_FILE"
  fi
  ok "Programm $NEW_VERSION eingerichtet"
}

activate_version() {
  ln -sfn "versions/$(basename "$1")" "$APP_DIR/current.neu"
  mv -T "$APP_DIR/current.neu" "$APP_DIR/current"
}

prune_versions() {
  # aktive und vorherige Version behalten, ältere löschen
  local keep_a keep_b dir
  keep_a=$(basename "$(readlink "$APP_DIR/current")")
  keep_b=$(basename "${PREV_TARGET:-none}")
  for dir in "$APP_DIR"/versions/*/; do
    dir=${dir%/}
    case "$(basename "$dir")" in "$keep_a"|"$keep_b") ;; *) rm -rf "$dir" ;; esac
  done
}

write_service() {
  cat >"$UNIT_FILE" <<EOF
[Unit]
Description=Druckbrücke – Drucker für die IServ-Softwareverteilung
Documentation=https://github.com/felix13201/druckbruecke
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$SVC_USER
Group=$SVC_USER
EnvironmentFile=$ENV_FILE
ExecStart=$APP_DIR/current/bin/druckbruecke serve
Restart=on-failure
RestartSec=3
TimeoutStopSec=20
UMask=0077
# Ports unter 1024 ohne root
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=yes
# Härtung
ProtectSystem=strict
ReadWritePaths=$DATA_DIR
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
RestrictSUIDSGID=yes
LockPersonality=yes

[Install]
WantedBy=multi-user.target
EOF

  cat >/usr/local/bin/druckbruecke <<EOF
#!/bin/sh
# Druckbrücke-Befehle mit der Konfiguration und als Benutzer des Dienstes ausführen
set -a; . $ENV_FILE; set +a
if [ "\$(id -u)" = 0 ]; then exec runuser -u $SVC_USER -- $APP_DIR/current/bin/druckbruecke "\$@"; fi
exec $APP_DIR/current/bin/druckbruecke "\$@"
EOF
  cat >/usr/local/bin/druckbruecke-update <<EOF
#!/bin/sh
# Druckbrücke auf die neueste Version aktualisieren (vorher wird gesichert)
set -e
. $INSTALLER_CONF
exec bash -c "\$(curl -fsSL "\$BASE_URL/install.sh")" druckbruecke-update --update "\$@"
EOF
  chmod 0755 /usr/local/bin/druckbruecke /usr/local/bin/druckbruecke-update

  if [ -d /etc/update-motd.d ]; then
    cat >/etc/update-motd.d/60-druckbruecke <<'EOF'
#!/bin/sh
. /etc/druckbruecke/druckbruecke.env 2>/dev/null || exit 0
ip=$(hostname -I 2>/dev/null | awk '{print $1}')
port=""; [ "${DRUCKBRUECKE_PORT:-443}" = 443 ] || port=":$DRUCKBRUECKE_PORT"
state=$(systemctl is-active druckbruecke 2>/dev/null)
printf '\n  Druckbrücke (%s):  https://%s%s\n' "$state" "${ip:-<server>}" "$port"
printf '  Infos und Einrichtungscode: druckbruecke info  ·  Update: druckbruecke-update\n\n'
EOF
    chmod 0755 /etc/update-motd.d/60-druckbruecke
  fi
  systemctl daemon-reload
}

health_url() {
  local port tls
  port=$(env_value DRUCKBRUECKE_PORT); tls=$(env_value DRUCKBRUECKE_TLS)
  if [ "$tls" = auto ]; then echo "https://127.0.0.1:${port:-443}/healthz"; else echo "http://127.0.0.1:${port:-8080}/healthz"; fi
}

wait_healthy() {
  local url i
  url=$(health_url)
  for i in $(seq 1 60); do
    if curl -fsk --max-time 3 "$url" >/dev/null 2>&1; then return 0; fi
    # Startet der Dienst wiederholt neu, ist er defekt – nicht bis zum Zeitlimit warten
    if [ "$(systemctl show -p NRestarts --value druckbruecke 2>/dev/null || echo 0)" -ge 3 ]; then return 1; fi
    # Härtung in Containern ohne Namespaces (z. B. LXC ohne nesting) nicht möglich → abschwächen und neu starten
    if [ "$i" -ge 3 ] && [ "$(systemctl show -p ExecMainStatus --value druckbruecke)" = 226 ] && [ ! -f "$UNIT_FILE.d/container.conf" ]; then
      warn "Dateisystem-Härtung ist in diesem Container nicht möglich – sie wird für den Dienst abgeschaltet."
      mkdir -p "$UNIT_FILE.d"
      printf '[Service]\nProtectSystem=no\nProtectHome=no\nPrivateTmp=no\nPrivateDevices=no\nProtectKernelTunables=no\nProtectKernelModules=no\nProtectControlGroups=no\n' >"$UNIT_FILE.d/container.conf"
      systemctl daemon-reload
      systemctl restart druckbruecke
    fi
    sleep 1
  done
  return 1
}

backup_data() {
  local file
  file="$BACKUP_DIR/druckbruecke-${CURRENT_VERSION:-alt}-$(date +%Y%m%d-%H%M%S).tar.gz"
  tar -C "$DATA_DIR" --exclude=./build --exclude=./tmp -czf "$file" . 2>>"$LOG_FILE"
  chmod 600 "$file"
  # Nur die letzten drei Sicherungen behalten
  find "$BACKUP_DIR" -maxdepth 1 -name 'druckbruecke-*.tar.gz' -printf '%T@ %p\n' | sort -rn | tail -n +4 | cut -d' ' -f2- | xargs -r rm -f
  echo "$file"
}

# ---------------------------------------------------------------- Abläufe
do_install() {
  dialogs_install
  install_packages
  local port="${PORT:-443}"
  if port_in_use "$port"; then
    die "Port $port ist bereits belegt ($(ss -H -ltnp "sport = :$port" | sed -n 's/.*users:((\"\([^\"]*\).*/\1/p' | head -n1)). Anderen Port mit --port wählen."
  fi
  if [ "${REDIRECT:-1}" = 1 ] && port_in_use 80; then
    warn "Port 80 ist belegt – die Weiterleitung von http:// wird nicht eingerichtet."
    REDIRECT=0
  fi
  step "Benutzer, Ordner und Einstellungen anlegen"
  create_user_and_dirs
  write_config
  ok
  build_venv
  activate_version "$NEW_DIR"
  prune_versions
  step "Dienst einrichten und starten"
  write_service
  run systemctl enable --now druckbruecke
  wait_healthy || die "Der Dienst startet nicht. Details: journalctl -u druckbruecke -n 50"
  ok "Dienst läuft"
  summary "installiert"
}

do_update() {
  dialogs_update
  if [ "$CURRENT_VERSION" = "$NEW_VERSION" ] && [ "$FORCE" = 0 ]; then
    ok "Die $APP_NAME $CURRENT_VERSION ist bereits aktuell."
    exit 0
  fi
  install_packages
  create_user_and_dirs
  write_config
  build_venv
  step "Dienst anhalten und Daten sichern"
  systemctl stop druckbruecke
  local backup
  backup=$(backup_data)
  ok "Daten gesichert: $backup"
  step "Auf $NEW_VERSION umstellen"
  PREV_TARGET=$(readlink "$APP_DIR/current")
  activate_version "$NEW_DIR"
  write_service
  systemctl start druckbruecke
  if ! wait_healthy; then
    warn "Die neue Version startet nicht – der vorherige Stand wird wiederhergestellt."
    systemctl stop druckbruecke || true
    activate_version "$APP_DIR/$PREV_TARGET"
    find "$DATA_DIR" -mindepth 1 -maxdepth 1 ! -name build ! -name tmp -exec rm -rf {} +
    tar -C "$DATA_DIR" -xzf "$backup"
    systemctl start druckbruecke
    wait_healthy || true
    rm -rf "$NEW_DIR"
    die "Update fehlgeschlagen, Version $CURRENT_VERSION wiederhergestellt. Details: journalctl -u druckbruecke -n 50"
  fi
  prune_versions
  ok "Auf $NEW_VERSION aktualisiert"
  summary "aktualisiert"
}

do_uninstall() {
  if interactive; then
    local text="Die $APP_NAME wird entfernt. Daten, Einstellungen und Sicherungen bleiben erhalten (Neuinstallation übernimmt sie)."
    [ "$PURGE" = 1 ] && text="Die $APP_NAME wird vollständig entfernt – einschließlich ALLER Daten, Zertifikate und Sicherungen. Das lässt sich nicht rückgängig machen."
    ask_yesno "Deinstallation" "$text

Fortfahren?" "Entfernen" "Abbrechen" || { echo "Abgebrochen."; exit 0; }
  elif [ "$UNATTENDED" = 0 ]; then
    die "Deinstallation ohne Terminal nur mit --unattended."
  fi
  step "Druckbrücke entfernen"
  systemctl disable --now druckbruecke >>"$LOG_FILE" 2>&1 || true
  rm -rf "$UNIT_FILE" "$UNIT_FILE.d" /usr/local/bin/druckbruecke /usr/local/bin/druckbruecke-update \
    /etc/update-motd.d/60-druckbruecke "$APP_DIR"
  systemctl daemon-reload
  if [ "$PURGE" = 1 ]; then
    rm -rf "$DATA_DIR" "$CONF_DIR" "$BACKUP_DIR"
    userdel "$SVC_USER" >>"$LOG_FILE" 2>&1 || true
    ok "Druckbrücke samt allen Daten entfernt"
  else
    ok "Druckbrücke entfernt – Daten liegen weiter in $DATA_DIR"
  fi
}

summary() {
  local ip port url code
  ip=$(hostname -I 2>/dev/null | awk '{print $1}')
  port=$(env_value DRUCKBRUECKE_PORT)
  url="https://${ip:-$(hostname)}$([ "${port:-443}" = 443 ] || echo ":$port")"
  code=$(/usr/local/bin/druckbruecke setup-code 2>/dev/null || true)
  echo
  printf '  %s%s %s wurde %s.%s\n\n' "$B" "$G" "$APP_NAME $NEW_VERSION" "$1" "$N"
  printf '  Im Browser öffnen:   %s%s%s\n' "$B" "$url" "$N"
  [ -n "$code" ] && printf '  Einrichtungscode:    %s%s%s\n' "$B" "$code" "$N"
  if [ "$1" = installiert ]; then
    printf '\n  %sDer Browser warnt beim ersten Aufruf, weil das Zertifikat selbst erzeugt ist.\n' "$D"
    printf '  Ein Zertifikat eurer Firmen-CA lässt sich später unter Verwaltung › HTTPS-Zertifikat hochladen.%s\n' "$N"
  fi
  echo
  printf '  Infos:    druckbruecke info\n  Status:   systemctl status druckbruecke\n  Update:   druckbruecke-update\n\n'
  if interactive; then
    local hint="Später zeigt druckbruecke info Adresse und Code erneut an."
    [ "$1" = installiert ] && hint="Der Browser warnt beim ersten Aufruf, weil das Zertifikat selbst erzeugt ist – das ist erwartet.

$hint"
    msgbox "Die $APP_NAME $NEW_VERSION wurde $1.

Im Browser öffnen:  $url
${code:+Einrichtungscode:   $code
}
$hint" 17 || true
  fi
}

main() {
  parse_args "$@"
  check_system "$@"
  CURRENT_VERSION=$(installed_version || true)
  if [ -z "$MODE" ]; then
    if [ -n "$CURRENT_VERSION" ]; then MODE=update; else MODE=install; fi
  fi
  if [ "$MODE" = update ] && [ -z "$CURRENT_VERSION" ]; then MODE=install; fi
  local label
  case "$MODE" in install) label=Installation ;; update) label=Update ;; *) label=Deinstallation ;; esac
  printf '\n  %s%s – %s%s\n\n' "$B" "$APP_NAME" "$label" "$N"
  if [ "$MODE" = uninstall ]; then do_uninstall; return; fi
  if ! command -v curl >/dev/null; then
    step "curl installieren"; run apt-get update; run apt-get install -y --no-install-recommends curl ca-certificates; ok
  fi
  if [ "$UNATTENDED" = 0 ] && [ -t 0 ] && ! command -v whiptail >/dev/null; then
    run apt-get install -y --no-install-recommends whiptail || true
  fi
  step "Neueste Version ermitteln"
  resolve_package
  ok "Version $NEW_VERSION bereit"
  if [ "$MODE" = update ]; then do_update; else do_install; fi
}

main "$@"
