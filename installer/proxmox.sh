#!/usr/bin/env bash
# Druckbrücke – auf einem Proxmox-VE-Host einen Container anlegen und die Druckbrücke darin installieren
#
#   bash -c "$(curl -fsSL https://github.com/felix13201/druckbruecke/releases/latest/download/proxmox.sh)"
#
# Ohne Optionen führt ein Dialog durch die Einrichtung. Für Automatisierung:
#   --unattended  --ctid N  --hostname NAME  --cores N  --memory MB  --disk GB  --storage NAME
#   --bridge vmbrX  --ip dhcp|CIDR  --gateway IP  --vlan N
# Deutsche Anführungszeichen in Meldungen sind gewollt:
# shellcheck disable=SC1111
set -Eeuo pipefail
export LC_ALL=C.UTF-8

BASE_URL="${DRUCKBRUECKE_BASE_URL:-https://github.com/felix13201/druckbruecke/releases/latest/download}"
TITLE="Druckbrücke für Proxmox VE"

UNATTENDED=0
CTID="" HN="druckbruecke" CORES=2 MEMORY=2048 SWAP=512 DISK=8 STORAGE="" TSTORAGE="" BRIDGE="" IP="dhcp" GW="" VLAN=""
PASSWORD="" TEMPLATE="" CREATED=0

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
die() { printf '%s  %s✗ %s%s\n' "$CL" "$R" "$1" "$N" >&2; offer_cleanup; exit 1; }
LOG_FILE=$(mktemp /tmp/druckbruecke-proxmox.XXXXXX.log)
run() { echo "+ $*" >>"$LOG_FILE"; "$@" >>"$LOG_FILE" 2>&1; }

interactive() { [ "$UNATTENDED" = 0 ] && [ -t 0 ] && [ -t 1 ]; }

on_error() {
  local code=$? line=$1
  trap - ERR
  # In Unter-Shells (z. B. $(…)) nur den Code weitergeben – gemeldet wird einmal in der Haupt-Shell
  if [ "$BASH_SUBSHELL" -gt 0 ]; then exit "$code"; fi
  printf '%s  %s✗ Fehler%s (Zeile %s, Code %s)%s\n' "$CL" "$R" "${CURRENT_STEP:+ bei: $CURRENT_STEP}" "$line" "$code" "$N" >&2
  printf '\n  %sLetzte Zeilen aus %s:%s\n' "$D" "$LOG_FILE" "$N" >&2
  tail -n 15 "$LOG_FILE" | sed 's/^/    /' >&2
  offer_cleanup
  exit "$code"
}

# Nach einem Fehler: angelegten Container auf Wunsch löschen, sonst für die Fehlersuche stehen lassen
offer_cleanup() {
  trap - ERR
  if [ "$CREATED" = 1 ]; then
    CREATED=0
    if interactive && whiptail --title "$TITLE" --yes-button "Löschen" --no-button "Behalten" --yesno "Die Installation ist fehlgeschlagen.

Den angelegten Container $CTID wieder löschen?" 10 64; then
      pct stop "$CTID" >>"$LOG_FILE" 2>&1 || true
      pct destroy "$CTID" >>"$LOG_FILE" 2>&1 && printf '  Container %s gelöscht.\n' "$CTID"
    else
      printf '\n  Der Container %s bleibt zur Fehlersuche bestehen. Entfernen mit: pct stop %s && pct destroy %s\n' \
        "$CTID" "$CTID" "$CTID" >&2
    fi
  fi
}
trap 'on_error $LINENO' ERR

# ---------------------------------------------------------------- Optionen und Prüfungen
parse_args() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --unattended|-y) UNATTENDED=1 ;;
      --ctid) CTID="${2:?}"; shift ;;
      --hostname) HN="${2:?}"; shift ;;
      --cores) CORES="${2:?}"; shift ;;
      --memory) MEMORY="${2:?}"; shift ;;
      --disk) DISK="${2:?}"; shift ;;
      --storage) STORAGE="${2:?}"; shift ;;
      --bridge) BRIDGE="${2:?}"; shift ;;
      --ip) IP="${2:?}"; shift ;;
      --gateway) GW="${2:?}"; shift ;;
      --vlan) VLAN="${2:?}"; shift ;;
      -h|--help) printf '%s\n' "Optionen: --unattended --ctid N --hostname NAME --cores N --memory MB --disk GB" \
                   "          --storage NAME --bridge vmbrX --ip dhcp|CIDR --gateway IP --vlan N"; exit 0 ;;
      *) die "Unbekannte Option: $1" ;;
    esac
    shift
  done
}

check_host() {
  [ "$(id -u)" = 0 ] || die "Bitte als root in der Shell des Proxmox-Hosts ausführen."
  local cmd
  for cmd in pct pveam pvesm pvesh pveversion whiptail; do
    command -v "$cmd" >/dev/null || die "„$cmd“ fehlt – dieses Skript läuft nur auf einem Proxmox-VE-Host."
  done
  local version
  version=$(pveversion | sed -n 's#^pve-manager/\([0-9]*\).*#\1#p')
  if [ -n "$version" ] && [ "$version" -lt 8 ]; then
    die "Proxmox VE $version ist zu alt – benötigt wird Version 8 oder neuer."
  fi
  echo "===== $(date -Is) proxmox.sh $(pveversion) =====" >>"$LOG_FILE"
}

valid_hostname() { [[ "$1" =~ ^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$ ]]; }
valid_cidr() { [[ "$1" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}/([0-9]|[12][0-9]|3[0-2])$ ]]; }
valid_ip() { [[ "$1" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; }
is_number() { [[ "$1" =~ ^[0-9]+$ ]]; }
id_in_use() { compgen -G "/etc/pve/nodes/*/qemu-server/$1.conf" >/dev/null || compgen -G "/etc/pve/nodes/*/lxc/$1.conf" >/dev/null; }

storages() { pvesm status --content "$1" --enabled 1 2>/dev/null | awk 'NR>1 && $3=="active" {print $1, $6}'; }
# Brücken für Gäste (vmbrX, SDN-VNets); fwbr… legt die Proxmox-Firewall intern je VM-Netzwerkkarte an
bridges() { ip -o link show type bridge 2>/dev/null | awk -F': ' '{print $2}' | cut -d@ -f1 | grep -v '^fwbr' | sort -V || true; }
human_kib() { awk -v k="$1" 'BEGIN { if (k > 1048576) printf "%.0f GB frei", k/1048576; else printf "%.0f MB frei", k/1024 }'; }

defaults() {
  [ -n "$CTID" ] || CTID=$(pvesh get /cluster/nextid)
  if [ -z "$BRIDGE" ]; then
    BRIDGE=$(bridges | grep -x vmbr0 || bridges | head -n1)
    [ -n "$BRIDGE" ] || BRIDGE=vmbr0
  fi
  if [ -z "$TSTORAGE" ]; then
    TSTORAGE=$(storages vztmpl | awk '$1=="local" {print $1}')
    [ -n "$TSTORAGE" ] || TSTORAGE=$(storages vztmpl | awk 'NR==1 {print $1}')
    [ -n "$TSTORAGE" ] || die "Kein Speicher für Container-Vorlagen (Inhalt „vztmpl“) gefunden."
  fi
}

choose_storage() {
  [ -n "$STORAGE" ] && return 0
  local list count
  list=$(storages rootdir)
  [ -n "$list" ] || die "Kein Speicher für Container (Inhalt „rootdir“) gefunden."
  count=$(echo "$list" | wc -l)
  if [ "$count" = 1 ] || ! interactive; then
    # bevorzugt local-lvm / local-zfs, sonst der erste
    STORAGE=$(echo "$list" | awk '$1=="local-lvm" || $1=="local-zfs" {print $1; exit}')
    [ -n "$STORAGE" ] || STORAGE=$(echo "$list" | awk 'NR==1 {print $1}')
    return 0
  fi
  local items=() name avail
  while read -r name avail; do items+=("$name" "$(human_kib "$avail")"); done <<<"$list"
  STORAGE=$(whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --menu "Auf welchem Speicher soll der Container liegen?" 16 64 6 "${items[@]}" \
    3>&1 1>&2 2>&3) || abort
}

abort() { echo "  Abgebrochen."; exit 0; }

input() { # input "Frage" "Vorgabe" → Ausgabe
  whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --inputbox "$1" 10 68 "$2" 3>&1 1>&2 2>&3 || abort
}

advanced() {
  local v
  while :; do
    v=$(input "Container-ID:" "$CTID")
    if ! is_number "$v" || [ "$v" -lt 100 ]; then whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --msgbox "Bitte eine Zahl ab 100 angeben." 8 50; continue; fi
    if id_in_use "$v"; then whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --msgbox "Die ID $v ist bereits vergeben." 8 50; continue; fi
    CTID=$v; break
  done
  while :; do
    v=$(input "Hostname des Containers:" "$HN")
    valid_hostname "$v" && { HN=$v; break; }
    whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --msgbox "Nur Buchstaben, Ziffern und Bindestriche (höchstens 63 Zeichen)." 8 60
  done
  v=$(input "CPU-Kerne:" "$CORES"); is_number "$v" && [ "$v" -ge 1 ] && CORES=$v
  v=$(input "Arbeitsspeicher in MB (mindestens 1024):" "$MEMORY"); is_number "$v" && [ "$v" -ge 1024 ] && MEMORY=$v
  v=$(input "Festplatte in GB (Treiber brauchen Platz, mindestens 4):" "$DISK"); is_number "$v" && [ "$v" -ge 4 ] && DISK=$v
  STORAGE=""
  choose_storage
  local items=() b
  while read -r b; do [ -n "$b" ] && items+=("$b" ""); done < <(bridges)
  if [ "${#items[@]}" -gt 2 ]; then
    BRIDGE=$(whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --default-item "$BRIDGE" --menu "Netzwerkbrücke:" 15 50 6 "${items[@]}" 3>&1 1>&2 2>&3) || abort
  fi
  while :; do
    v=$(input "IP-Adresse mit Präfix (z. B. 192.168.10.50/24) oder dhcp:" "$IP")
    if [ "$v" = dhcp ] || valid_cidr "$v"; then IP=$v; break; fi
    whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --msgbox "Bitte „dhcp“ oder eine Adresse wie 192.168.10.50/24 angeben." 8 64
  done
  if [ "$IP" != dhcp ]; then
    while :; do
      v=$(input "Gateway:" "${GW:-$(echo "$IP" | cut -d/ -f1 | awk -F. '{print $1"."$2"."$3".1"}')}")
      valid_ip "$v" && { GW=$v; break; }
    done
  fi
  v=$(input "VLAN-Tag (leer lassen ohne VLAN):" "$VLAN")
  if [ -z "$v" ] || { is_number "$v" && [ "$v" -ge 1 ] && [ "$v" -le 4094 ]; }; then VLAN=$v; fi
  local p1 p2
  while :; do
    p1=$(whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --passwordbox "Root-Passwort für den Container.

Leer lassen: Anmeldung nur über die Proxmox-Konsole (automatisch angemeldet)." 12 68 3>&1 1>&2 2>&3) || abort
    [ -z "$p1" ] && { PASSWORD=""; break; }
    if [ "${#p1}" -lt 8 ]; then whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --msgbox "Mindestens 8 Zeichen." 8 40; continue; fi
    p2=$(whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --passwordbox "Passwort wiederholen:" 9 60 3>&1 1>&2 2>&3) || abort
    [ "$p1" = "$p2" ] && { PASSWORD=$p1; break; }
    whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --msgbox "Die Eingaben stimmen nicht überein." 8 50
  done
}

summary_text() {
  printf 'Container-ID:   %s\nHostname:       %s\nCPU / RAM:      %s Kerne / %s MB\nFestplatte:     %s GB auf %s\nNetzwerk:       %s, %s%s%s\nAnmeldung:      %s' \
    "$CTID" "$HN" "$CORES" "$MEMORY" "$DISK" "$STORAGE" "$BRIDGE" "$IP" \
    "${GW:+, Gateway $GW}" "${VLAN:+, VLAN $VLAN}" "$([ -n "$PASSWORD" ] && echo "Root-Passwort" || echo "Proxmox-Konsole")"
}

dialogs() {
  interactive || return 0
  whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --yes-button "Weiter" --no-button "Abbrechen" --yesno "Dieses Skript legt einen Debian-Container an und installiert darin die Druckbrücke:
Windows-Drucker mit Herstellertreiber über die IServ-Softwareverteilung verteilen.

Die Druckbrücke läuft danach mit HTTPS; alles Weitere geschieht im Browser." 13 74 || abort
  choose_storage
  local choice
  choice=$(whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --menu "Einstellungen für den Container" 14 74 2 \
    "Standard" "$CORES Kerne, $MEMORY MB RAM, $DISK GB, $BRIDGE mit DHCP" \
    "Erweitert" "ID, Name, Ressourcen, Netzwerk und Passwort festlegen" 3>&1 1>&2 2>&3) || abort
  [ "$choice" = "Erweitert" ] && advanced
  whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --yes-button "Anlegen" --no-button "Abbrechen" --yesno "Bitte prüfen:

$(summary_text)

Container jetzt anlegen und die Druckbrücke installieren?" 18 74 || abort
}

check_values() {
  is_number "$CTID" || die "Ungültige Container-ID: $CTID"
  id_in_use "$CTID" && die "Die ID $CTID ist bereits vergeben."
  valid_hostname "$HN" || die "Ungültiger Hostname: $HN"
  [ "$IP" = dhcp ] || valid_cidr "$IP" || die "Ungültige IP-Adresse: $IP (dhcp oder z. B. 192.168.10.50/24)"
  [ -z "$GW" ] || valid_ip "$GW" || die "Ungültiges Gateway: $GW"
  [ -z "$VLAN" ] || is_number "$VLAN" || die "Ungültiger VLAN-Tag: $VLAN"
}

# ---------------------------------------------------------------- Container
find_template() {
  step "Debian-Vorlage bereitstellen"
  run pveam update || warn "Vorlagenliste konnte nicht aktualisiert werden – verwende vorhandene."
  local available version
  available=$(pveam available --section system 2>>"$LOG_FILE" | awk '{print $2}')
  for version in 13 12; do
    TEMPLATE=$(echo "$available" | grep -E "^debian-$version-standard_.*_amd64\.tar\.(zst|xz|gz)$" | sort -V | tail -n1 || true)
    [ -n "$TEMPLATE" ] && break
    TEMPLATE=$(pveam list "$TSTORAGE" 2>>"$LOG_FILE" | awk '{print $1}' | sed 's#.*/##' \
      | grep -E "^debian-$version-standard_.*\.tar\.(zst|xz|gz)$" | sort -V | tail -n1 || true)
    [ -n "$TEMPLATE" ] && break
  done
  [ -n "$TEMPLATE" ] || die "Keine Debian-Vorlage gefunden (pveam available)."
  if ! pveam list "$TSTORAGE" 2>>"$LOG_FILE" | grep -q "/$TEMPLATE"; then
    run pveam download "$TSTORAGE" "$TEMPLATE"
  fi
  ok "Vorlage $TEMPLATE"
}

create_container() {
  step "Container $CTID anlegen"
  local net="name=eth0,bridge=$BRIDGE,ip=$IP"
  [ -n "$GW" ] && net="$net,gw=$GW"
  [ -n "$VLAN" ] && net="$net,tag=$VLAN"
  run pct create "$CTID" "$TSTORAGE:vztmpl/$TEMPLATE" \
    --hostname "$HN" --cores "$CORES" --memory "$MEMORY" --swap "$SWAP" \
    --rootfs "$STORAGE:$DISK" --net0 "$net" --unprivileged 1 --features nesting=1 \
    --onboot 1 --ostype debian --timezone host --tags druckbruecke \
    --description "Druckbrücke – wird eingerichtet …"
  CREATED=1
  run pct start "$CTID"
  ok "Container $CTID ($HN) angelegt und gestartet"
}

in_ct() { pct exec "$CTID" -- "$@"; }
# pct exec setzt PATH=/sbin:/bin:/usr/sbin:/usr/bin – die Befehle der Druckbrücke daher mit vollem Pfad
CT_BIN=/usr/local/bin

wait_network() {
  step "Auf Netzwerk im Container warten"
  local _
  for _ in $(seq 1 60); do
    if in_ct sh -c 'getent hosts deb.debian.org >/dev/null 2>&1' >>"$LOG_FILE" 2>&1; then
      ok "Netzwerk bereit ($(in_ct hostname -I 2>/dev/null | awk '{print $1}'))"
      return 0
    fi
    sleep 1
  done
  die "Der Container hat nach 60 Sekunden kein Netzwerk (DHCP, Gateway, DNS prüfen)."
}

prepare_ct() {
  step "System im Container aktualisieren"
  run in_ct bash -c 'export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get -y -qq dist-upgrade && apt-get install -y -qq curl ca-certificates'
  ok "System im Container aktuell"
  if [ -n "$PASSWORD" ]; then
    printf 'root:%s\n' "$PASSWORD" | pct exec "$CTID" -- chpasswd
  else
    # Ohne Passwort: an der Proxmox-Konsole automatisch als root anmelden (Zugriff regelt Proxmox)
    # shellcheck disable=SC2016 # $TERM wird erst im Container ausgewertet
    in_ct bash -c 'mkdir -p /etc/systemd/system/container-getty@1.service.d && cat >/etc/systemd/system/container-getty@1.service.d/override.conf <<EOF
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin root --noclear --keep-baud tty%I 115200,38400,9600 \$TERM
EOF
systemctl daemon-reload; systemctl restart container-getty@1.service 2>/dev/null || true' >>"$LOG_FILE" 2>&1
  fi
}

# Ausgabe von install.sh (ohne Terminal: „  … Schritt“, „  ✓ Ergebnis“) laufend als eigene Fortschrittszeilen zeigen;
# nach einer Fehlermeldung alle weiteren Zeilen (Protokollauszug) unverändert
relay() {
  local line failed=0
  while IFS= read -r line; do
    if [ "$failed" = 1 ]; then printf '  %s\n' "$line"; continue; fi
    case "$line" in
      "  … "*) step "${line#  … }" ;;
      "  ✓ "*) ok "${line#  ✓ }" ;;
      "  ! "*) warn "${line#  ! }" ;;
      "  ✗ "*) printf '%s  %s✗ %s%s\n' "$CL" "$R" "${line#  ✗ }" "$N"; failed=1 ;;
    esac
  done
}

install_app() {
  # Als Datei gestartet (z. B. aus einem entpackten Release): install.sh daneben verwenden, sonst herunterladen.
  # Beim Einzeiler bash -c "$(curl …)" gibt es keinen Skriptpfad.
  local self="${BASH_SOURCE[0]:-}" script_dir=""
  [ -f "$self" ] && script_dir=$(cd "$(dirname "$self")" && pwd)
  if [ -n "$script_dir" ] && [ -f "$script_dir/install.sh" ]; then
    pct push "$CTID" "$script_dir/install.sh" /root/druckbruecke-install.sh
  else
    in_ct curl -fsSL --retry 3 "$BASE_URL/install.sh" -o /root/druckbruecke-install.sh \
      || die "install.sh konnte im Container nicht geladen werden ($BASE_URL)."
  fi
  if ! pct exec "$CTID" -- env DRUCKBRUECKE_BASE_URL="$BASE_URL" bash /root/druckbruecke-install.sh --unattended 2>&1 \
      | relay; then
    die "Die Installation im Container ist fehlgeschlagen (Protokoll im Container: /var/log/druckbruecke-installer.log)."
  fi
  in_ct rm -f /root/druckbruecke-install.sh
}

finish() {
  local ip url code fp
  ip=$(in_ct hostname -I 2>/dev/null | awk '{print $1}')
  url="https://${ip:-$HN}"
  code=$(in_ct "$CT_BIN/druckbruecke" setup-code 2>/dev/null || true)
  fp=$(in_ct "$CT_BIN/druckbruecke" info 2>/dev/null | sed -n 's/^Fingerabdruck: *//p' || true)
  pct set "$CTID" --description "## Druckbrücke

Windows-Drucker mit Herstellertreiber über die IServ-Softwareverteilung.

**Adresse:** [$url]($url)

Im Container (Konsole oder \`pct enter $CTID\`):

- \`druckbruecke info\` – Adresse, Einrichtungscode, Zertifikat
- \`druckbruecke-update\` – auf die neueste Version aktualisieren
- \`systemctl status druckbruecke\` – Dienststatus

Vom Proxmox-Host aus aktualisieren: \`pct exec $CTID -- $CT_BIN/druckbruecke-update\`" >>"$LOG_FILE" 2>&1 || true

  echo
  printf '  %s%sDie Druckbrücke ist bereit.%s\n\n' "$B" "$G" "$N"
  printf '  Container:           %s (%s)\n' "$CTID" "$HN"
  printf '  Im Browser öffnen:   %s%s%s\n' "$B" "$url" "$N"
  [ -n "$code" ] && printf '  Einrichtungscode:    %s%s%s\n' "$B" "$code" "$N"
  [ -n "$fp" ] && printf '  %sZertifikat (SHA-256): %s%s\n' "$D" "$fp" "$N"
  printf '\n  %sDer Browser warnt beim ersten Aufruf, weil das Zertifikat selbst erzeugt ist – das ist erwartet.\n' "$D"
  printf '  Update später:  pct exec %s -- %s/druckbruecke-update%s\n\n' "$CTID" "$CT_BIN" "$N"
  if interactive; then
    whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" --msgbox "Die Druckbrücke ist bereit.

Im Browser öffnen:  $url
${code:+Einrichtungscode:   $code
}
Der Browser warnt beim ersten Aufruf, weil das Zertifikat selbst erzeugt ist – das ist erwartet. Ein Zertifikat eurer Firmen-CA lässt sich in der Druckbrücke hochladen.

Adresse und Code stehen auch in den Notizen des Containers." 18 76 || true
  fi
  rm -f "$LOG_FILE"
}

main() {
  parse_args "$@"
  printf '\n  %s%s%s\n\n' "$B" "$TITLE" "$N"
  check_host
  defaults
  dialogs
  choose_storage
  check_values
  find_template
  create_container
  wait_network
  prepare_ct
  install_app
  finish
}

main "$@"
