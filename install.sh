#!/bin/bash
# ============================================================
#  Raspberry Pi Einrichtung
#  curl -sSL https://raw.githubusercontent.com/EduardTele/setup_ewp_rpi/main/install.sh | bash
# ============================================================

SETUP_VERSION="1.11.0"   # Ersatzwert - maßgeblich ist version.xml

GITHUB_USER="EduardTele"
REPO="setup_ewp_rpi"
BRANCH="main"
RAW="https://raw.githubusercontent.com/${GITHUB_USER}/${REPO}/${BRANCH}"
SELF_URL="${RAW}/install.sh"
START_CMD="curl -sSL ${SELF_URL} | bash"

# Aufruf:
#   ohne Argumente      -> Menü (läuft als normaler Benutzer)
#   --do <schritt> <dir> -> einzelner Schritt mit Root-Rechten (wird vom Menü per sudo gestartet)
#
# Hintergrund: Ab Bookworm nutzt sudo "use_pty". Ein whiptail-Menü unter sudo nimmt dann
# bei "curl | ..." keine Tasten an. Deshalb läuft das Menü ohne sudo, und nur die
# Installationsschritte (die keine Eingaben brauchen) bekommen Root-Rechte.
MODE="${1:-menu}"
DO_STEP="${2:-}"
SHARED_DIR="${3:-}"

APP_DIR="/opt/ewp"

# GitHub-Zugangsschlüssel für private Repos. Der Updater übergibt ihn als EWP_GITHUB_TOKEN.
# Sonst: gespeicherter Schlüssel des Benutzers, bei den Root-Schritten (sudo verwirft die
# Umgebung) die Datei im gemeinsamen Ordner. Ohne Schlüssel läuft alles wie bisher.
if [ -z "${EWP_GITHUB_TOKEN:-}" ] && [ -r "${HOME:-/nonexistent}/.config/ewp-updater/github.key" ]; then
    EWP_GITHUB_TOKEN="$(head -n 1 "${HOME}/.config/ewp-updater/github.key" | tr -cd 'A-Za-z0-9_')"
fi
if [ -z "${EWP_GITHUB_TOKEN:-}" ] && [ -n "$SHARED_DIR" ] && [ -r "${SHARED_DIR}/.gh_token" ]; then
    EWP_GITHUB_TOKEN="$(head -n 1 "${SHARED_DIR}/.gh_token" | tr -cd 'A-Za-z0-9_')"
fi

# curl für Dateien aus diesem Repo: Schlüssel (falls vorhanden) als Header über stdin,
# damit er nicht in der Prozessliste steht
gh_curl() {
    if [ -n "${EWP_GITHUB_TOKEN:-}" ]; then
        printf 'header = "Authorization: token %s"\n' "$EWP_GITHUB_TOKEN" | curl -K - "$@"
    else
        curl "$@"
    fi
}
THEME_DIR="/usr/share/plymouth/themes/ewp"

info() { echo ">>> $*"; }
warn() { echo "    WARNUNG: $*"; }

. /etc/os-release
CODENAME="${VERSION_CODENAME:-unknown}"

MODULES=(vnc ssh_user backup bootscreen updater reconnect netfix_on namefix_on)
declare -A TITLES=(
    [vnc]="VNC-Server aktivieren"
    [ssh_user]="SSH aktivieren + Benutzer pi / Passwort pi"
    [backup]="Backup-Tool installieren / aktualisieren"
    [bootscreen]="Bootscreen einrichten"
    [updater]="Updater installieren / aktualisieren"
    [reconnect]="USB/ETH Reconnect installieren / aktualisieren"
    [netfix_on]="Netzwerk-Fix einschalten"
    [netfix_off]="Netzwerk-Fix ausschalten"
    [namefix_on]="Namensschutz einschalten (.local nur per Kabel)"
    [namefix_off]="Namensschutz ausschalten"
    [hostname]="Hostnamen ändern"
)

# Ethernet-SSH-Offline-Fix (NetworkManager, Bookworm/Trixie)
ETH_PROFILE="ewp-ethernet-linklocal"
ETH_CONF="/etc/NetworkManager/conf.d/ewp-no-auto-default.conf"
EEE_LINE="dtparam=eee=off"

# Namensschutz: <hostname>.local nur über Ethernet, nie umbenennen (Avahi, alle Systeme)
AVAHI_CONF="/etc/avahi/avahi-daemon.conf"
NC_NAME="ewp-avahi-namecheck"
NC_SCRIPT="/usr/local/bin/${NC_NAME}.sh"
NC_SERVICE="/etc/systemd/system/${NC_NAME}.service"
NC_TIMER="/etc/systemd/system/${NC_NAME}.timer"
NC_STATE_DIR="/var/lib/ewp-setup"
NC_ORIG_HOSTNAME="${NC_STATE_DIR}/original-hostname"

# Aktive deny-interfaces-Liste aus dem Abschnitt [server] (leer = keine)
avahi_deny_current() {
    awk '/^[[:space:]]*\[/ { s = ($0 ~ /^[[:space:]]*\[server\]/) }
         s && /^[[:space:]]*deny-interfaces[[:space:]]*=/ {
             sub(/^[^=]*=/, ""); gsub(/[[:space:]]/, ""); print; exit }' "$AVAHI_CONF" 2>/dev/null
}

# Alle WLAN-Schnittstellen (wlan0 immer, dazu z. B. wlan1 von USB-WLAN-Sticks)
wifi_interfaces() {
    local d n out="wlan0"
    for d in /sys/class/net/*/wireless; do
        [ -e "$d" ] || continue
        n="${d%/wireless}"; n="${n##*/}"
        case ",$out," in *",$n,"*) ;; *) out="${out},${n}" ;; esac
    done
    echo "$out"
}

valid_hostname() {
    [[ "$1" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]]
}

# Umgebung für die Root-Schritte
init_root_env() {
    TARGET_USER="${SUDO_USER:-}"
    if [ -z "$TARGET_USER" ] || [ "$TARGET_USER" = "root" ]; then
        TARGET_USER="$(getent passwd 1000 | cut -d: -f1)"
    fi
    if [ -z "$TARGET_USER" ]; then
        echo "FEHLER: Kein normaler Benutzer gefunden."
        return 1
    fi
    TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
    if [ -f /boot/firmware/config.txt ]; then
        BOOT_DIR="/boot/firmware"
    else
        BOOT_DIR="/boot"
    fi
    CONFIG="${BOOT_DIR}/config.txt"
    CMDLINE="${BOOT_DIR}/cmdline.txt"
    TMP_DIR="$(mktemp -d)"
    trap 'rm -rf "$TMP_DIR"' EXIT
    if [ -n "$SHARED_DIR" ] && [ -d "$SHARED_DIR" ]; then
        APT_MARK="${SHARED_DIR}/.apt_done"
    else
        APT_MARK="${TMP_DIR}/.apt_done"
    fi
}
as_user() { sudo -u "$TARGET_USER" -H "$@"; }

# ============================================================
# Hilfsfunktionen
# ============================================================
fix_legacy_sources() {
    for SRC in /etc/apt/sources.list /etc/apt/sources.list.d/*.list; do
        [ -f "$SRC" ] || continue
        if grep -q "raspbian.raspberrypi.org" "$SRC"; then
            cp "$SRC" "${SRC}.backup-$(date +%Y%m%d-%H%M%S)"
            sed -i 's|raspbian.raspberrypi.org|legacy.raspbian.org|g' "$SRC"
            echo "    Paketquelle umgestellt: ${SRC}"
        fi
    done
}

# Paketlisten nur einmal pro Durchlauf aktualisieren
apt_ready() {
    [ -f "${APT_MARK}" ] && return 0
    info "Paketquellen werden aktualisiert..."
    case "$CODENAME" in
        stretch|buster) fix_legacy_sources ;;
    esac
    if ! { apt-get update --allow-releaseinfo-change 2>/dev/null || apt-get update; }; then
        fix_legacy_sources
        apt-get update --allow-releaseinfo-change 2>/dev/null || apt-get update || \
            warn "apt-get update meldet Fehler, versuche trotzdem weiter."
    fi
    touch "${APT_MARK}"
}

apt_install() {
    apt_ready
    apt-get install -y "$@" || warn "Nicht alle Pakete konnten installiert werden: $*"
}

fetch() {
    gh_curl -fsSL "${RAW}/$1?nocache=$(date +%s%N)" -o "${TMP_DIR}/$1" || { echo "FEHLER: Download von $1 fehlgeschlagen."; return 1; }
}

# ============================================================
# Module
# ============================================================
do_vnc() {
    info "VNC-Server wird aktiviert..."
    if ! command -v raspi-config >/dev/null 2>&1; then
        warn "raspi-config nicht gefunden."
        return 1
    fi
    raspi-config nonint do_vnc 0 || { warn "VNC konnte nicht aktiviert werden (Desktop installiert?)."; return 1; }
    echo "    VNC aktiviert."
}

do_ssh_user() {
    info "SSH und Benutzer pi werden eingerichtet..."
    if command -v raspi-config >/dev/null 2>&1; then
        raspi-config nonint do_ssh 0 || warn "SSH über raspi-config fehlgeschlagen."
    else
        systemctl enable --now ssh || warn "SSH konnte nicht aktiviert werden."
    fi
    echo "    SSH aktiviert."

    if ! id pi >/dev/null 2>&1; then
        echo "    Benutzer pi existiert nicht - lege ihn an."
        useradd -m -s /bin/bash pi
        GROUPS_OF_USER="$(id -nG "$TARGET_USER" | tr ' ' '\n' | grep -vx "$TARGET_USER" | paste -sd, -)"
        [ -n "$GROUPS_OF_USER" ] && usermod -aG "$GROUPS_OF_USER" pi
        usermod -aG sudo pi
        echo "pi ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/010_pi-nopasswd
        chmod 440 /etc/sudoers.d/010_pi-nopasswd
    fi
    echo "pi:pi" | chpasswd
    echo "    Passwort für pi gesetzt."
}

do_backup() {
    info "Backup-Tool wird installiert..."
    apt_install git curl parted rsync gdisk python3-tk udisks2
    fetch usb_backup.py && fetch backup-icon.png || return 1
    sed -i 's/\r$//' "${TMP_DIR}/usb_backup.py"

    mkdir -p "$APP_DIR"
    cp "${TMP_DIR}/usb_backup.py"   "${APP_DIR}/usb_backup.py"
    cp "${TMP_DIR}/backup-icon.png" "${APP_DIR}/backup-icon.png"
    rm -f "${APP_DIR}/USB_Backup.sh"
    chmod 755 "${APP_DIR}/usb_backup.py"
    chmod 644 "${APP_DIR}/backup-icon.png"

    RONR_DIR="${TARGET_HOME}/RonR-RPi-image-utils"
    if [ -d "${RONR_DIR}/.git" ]; then
        as_user git -C "$RONR_DIR" pull --ff-only || warn "image-utils konnten nicht aktualisiert werden."
    else
        rm -rf "$RONR_DIR"
        as_user git clone --depth 1 https://github.com/seamusdemora/RonR-RPi-image-utils.git "$RONR_DIR" || return 1
    fi
    chmod +x "${RONR_DIR}"/image-* 2>/dev/null || true

    DESKTOP_DIR="$(as_user xdg-user-dir DESKTOP 2>/dev/null || true)"
    if [ -z "$DESKTOP_DIR" ] || [ "$DESKTOP_DIR" = "$TARGET_HOME" ]; then
        DESKTOP_DIR="${TARGET_HOME}/Desktop"
    fi
    as_user mkdir -p "$DESKTOP_DIR"

    LAUNCHER="${DESKTOP_DIR}/USB-Backup.desktop"
    cat > "$LAUNCHER" << EOF
[Desktop Entry]
Type=Application
Name=USB-Backup
Comment=System-Backup auf USB-Stick
Icon=${APP_DIR}/backup-icon.png
Exec=python3 ${APP_DIR}/usb_backup.py
Terminal=false
Categories=System;
EOF
    chown "${TARGET_USER}:" "$LAUNCHER"
    chmod 755 "$LAUNCHER"
    cp "$LAUNCHER" /usr/share/applications/ewp-usb-backup.desktop
    chmod 644 /usr/share/applications/ewp-usb-backup.desktop

    # Doppelklick ohne Rückfrage "Ausführen?"
    LIBFM_CONF="${TARGET_HOME}/.config/libfm/libfm.conf"
    as_user mkdir -p "$(dirname "$LIBFM_CONF")"
    if [ -f "$LIBFM_CONF" ]; then
        if grep -q "^quick_exec=" "$LIBFM_CONF"; then
            sed -i 's/^quick_exec=.*/quick_exec=1/' "$LIBFM_CONF"
        elif grep -q "^\[config\]" "$LIBFM_CONF"; then
            sed -i '/^\[config\]/a quick_exec=1' "$LIBFM_CONF"
        else
            printf '\n[config]\nquick_exec=1\n' >> "$LIBFM_CONF"
        fi
    else
        printf '[config]\nquick_exec=1\n' > "$LIBFM_CONF"
    fi
    chown "${TARGET_USER}:" "$LIBFM_CONF"

    BACKUP_VER="$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' "${APP_DIR}/usb_backup.py")"
    echo "    Backup-Tool Version ${BACKUP_VER:-?} installiert, Symbol: ${LAUNCHER}"
}

do_updater() {
    info "Updater wird installiert..."
    apt_install curl python3-tk lxterminal dialog openssl
    fetch ewp_updater.py && fetch updater-icon.png || return 1
    sed -i 's/\r$//' "${TMP_DIR}/ewp_updater.py"

    mkdir -p "$APP_DIR"
    cp "${TMP_DIR}/ewp_updater.py"   "${APP_DIR}/ewp_updater.py"
    cp "${TMP_DIR}/updater-icon.png" "${APP_DIR}/updater-icon.png"
    chmod 755 "${APP_DIR}/ewp_updater.py"
    chmod 644 "${APP_DIR}/updater-icon.png"

    # Die Projektliste (~/.config/ewp-updater/projects.json) wird hier bewusst NICHT
    # angefasst. Sie gehört dem jeweiligen System und bleibt bei Updates erhalten.

    DESKTOP_DIR="$(as_user xdg-user-dir DESKTOP 2>/dev/null || true)"
    if [ -z "$DESKTOP_DIR" ] || [ "$DESKTOP_DIR" = "$TARGET_HOME" ]; then
        DESKTOP_DIR="${TARGET_HOME}/Desktop"
    fi
    as_user mkdir -p "$DESKTOP_DIR"

    LAUNCHER="${DESKTOP_DIR}/Updater.desktop"
    {
        echo "[Desktop Entry]"
        echo "Type=Application"
        echo "Name=Updater"
        echo "Comment=Projekte von GitHub aktualisieren"
        echo "Icon=${APP_DIR}/updater-icon.png"
        echo "Exec=python3 ${APP_DIR}/ewp_updater.py"
        echo "Terminal=false"
        echo "Categories=System;"
    } > "$LAUNCHER"
    chown "${TARGET_USER}:" "$LAUNCHER"
    chmod 755 "$LAUNCHER"
    cp "$LAUNCHER" /usr/share/applications/ewp-updater.desktop
    chmod 644 /usr/share/applications/ewp-updater.desktop

    # Doppelklick ohne Rückfrage "Ausführen?"
    LIBFM_CONF="${TARGET_HOME}/.config/libfm/libfm.conf"
    as_user mkdir -p "$(dirname "$LIBFM_CONF")"
    if [ -f "$LIBFM_CONF" ]; then
        if grep -q "^quick_exec=" "$LIBFM_CONF"; then
            sed -i 's/^quick_exec=.*/quick_exec=1/' "$LIBFM_CONF"
        elif grep -q "^\[config\]" "$LIBFM_CONF"; then
            sed -i '/^\[config\]/a quick_exec=1' "$LIBFM_CONF"
        else
            printf '\n[config]\nquick_exec=1\n' >> "$LIBFM_CONF"
        fi
    else
        printf '[config]\nquick_exec=1\n' > "$LIBFM_CONF"
    fi
    chown "${TARGET_USER}:" "$LIBFM_CONF"

    UPD_VER="$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' "${APP_DIR}/ewp_updater.py")"
    if [ -f "${TARGET_HOME}/.config/ewp-updater/projects.json" ]; then
        echo "    Eigene Projektliste gefunden - bleibt unverändert."
    fi
    echo "    Updater Version ${UPD_VER:-?} installiert, Symbol: ${LAUNCHER}"
}

do_reconnect() {
    info "USB/ETH Reconnect wird installiert..."
    apt_install python3-tk usbutils ethtool
    fetch usb_eth_reconnect.py && fetch usb_eth_reconnect.sh && fetch reconnect-icon.png || return 1
    sed -i 's/\r$//' "${TMP_DIR}/usb_eth_reconnect.py" "${TMP_DIR}/usb_eth_reconnect.sh"

    mkdir -p "$APP_DIR"
    cp "${TMP_DIR}/usb_eth_reconnect.py" "${APP_DIR}/usb_eth_reconnect.py"
    cp "${TMP_DIR}/usb_eth_reconnect.sh" "${APP_DIR}/usb_eth_reconnect.sh"
    cp "${TMP_DIR}/reconnect-icon.png"   "${APP_DIR}/reconnect-icon.png"
    chown root:root "${APP_DIR}/usb_eth_reconnect.py" "${APP_DIR}/usb_eth_reconnect.sh"
    chmod 755 "${APP_DIR}/usb_eth_reconnect.py" "${APP_DIR}/usb_eth_reconnect.sh"
    chmod 644 "${APP_DIR}/reconnect-icon.png"

    # Das Reset-Skript ohne Passwort starten dürfen (nur genau dieses Skript)
    local sudoers="/etc/sudoers.d/020_ewp-usb-eth-reconnect" tmp u
    tmp="$(mktemp)"
    for u in "$TARGET_USER" pi; do
        id "$u" >/dev/null 2>&1 && echo "${u} ALL=(root) NOPASSWD: ${APP_DIR}/usb_eth_reconnect.sh"
    done | sort -u > "$tmp"
    if visudo -cf "$tmp" >/dev/null 2>&1; then
        install -m 440 -o root -g root "$tmp" "$sudoers"
        echo "    sudo-Freigabe für das Reset-Skript eingetragen."
    else
        warn "sudo-Freigabe konnte nicht geprüft werden - nicht eingetragen."
    fi
    rm -f "$tmp"

    DESKTOP_DIR="$(as_user xdg-user-dir DESKTOP 2>/dev/null || true)"
    if [ -z "$DESKTOP_DIR" ] || [ "$DESKTOP_DIR" = "$TARGET_HOME" ]; then
        DESKTOP_DIR="${TARGET_HOME}/Desktop"
    fi
    as_user mkdir -p "$DESKTOP_DIR"

    LAUNCHER="${DESKTOP_DIR}/USB-ETH-Reconnect.desktop"
    {
        echo "[Desktop Entry]"
        echo "Type=Application"
        echo "Name=USB/ETH Reconnect"
        echo "Comment=Ethernet und USB ohne Neustart neu verbinden"
        echo "Icon=${APP_DIR}/reconnect-icon.png"
        echo "Exec=python3 ${APP_DIR}/usb_eth_reconnect.py"
        echo "Terminal=false"
        echo "Categories=System;"
    } > "$LAUNCHER"
    chown "${TARGET_USER}:" "$LAUNCHER"
    chmod 755 "$LAUNCHER"
    cp "$LAUNCHER" /usr/share/applications/ewp-usb-eth-reconnect.desktop
    chmod 644 /usr/share/applications/ewp-usb-eth-reconnect.desktop

    # Doppelklick ohne Rückfrage "Ausführen?"
    LIBFM_CONF="${TARGET_HOME}/.config/libfm/libfm.conf"
    as_user mkdir -p "$(dirname "$LIBFM_CONF")"
    if [ -f "$LIBFM_CONF" ]; then
        if grep -q "^quick_exec=" "$LIBFM_CONF"; then
            sed -i 's/^quick_exec=.*/quick_exec=1/' "$LIBFM_CONF"
        elif grep -q "^\[config\]" "$LIBFM_CONF"; then
            sed -i '/^\[config\]/a quick_exec=1' "$LIBFM_CONF"
        else
            printf '\n[config]\nquick_exec=1\n' >> "$LIBFM_CONF"
        fi
    else
        printf '[config]\nquick_exec=1\n' > "$LIBFM_CONF"
    fi
    chown "${TARGET_USER}:" "$LIBFM_CONF"

    RC_VER="$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' "${APP_DIR}/usb_eth_reconnect.py")"
    echo "    USB/ETH Reconnect Version ${RC_VER:-?} installiert, Symbol: ${LAUNCHER}"
    echo "    Im Terminal geht auch: sudo ${APP_DIR}/usb_eth_reconnect.sh"
}

do_bootscreen() {
    info "Bootscreen wird eingerichtet..."
    apt_install plymouth plymouth-themes
    fetch bootup.png || return 1

    mkdir -p "$THEME_DIR"
    cp "${TMP_DIR}/bootup.png" "${THEME_DIR}/bootup.png"
    cat > "${THEME_DIR}/ewp.plymouth" << EOF
[Plymouth Theme]
Name=EWP Touch
Description=EWP Touch Bootscreen
ModuleName=script

[script]
ImageDir=${THEME_DIR}
ScriptFile=${THEME_DIR}/ewp.script
EOF
    cat > "${THEME_DIR}/ewp.script" << 'EOF'
Window.SetBackgroundTopColor(0, 0, 0);
Window.SetBackgroundBottomColor(0, 0, 0);

img = Image("bootup.png");
sw = Window.GetWidth();
sh = Window.GetHeight();
scale = Math.Min(sw / img.GetWidth(), sh / img.GetHeight());
scaled = img.Scale(img.GetWidth() * scale, img.GetHeight() * scale);

logo = Sprite(scaled);
logo.SetX(Window.GetX() + (sw - scaled.GetWidth()) / 2);
logo.SetY(Window.GetY() + (sh - scaled.GetHeight()) / 2);
logo.SetZ(10);
EOF

    mkdir -p /etc/plymouth
    printf '[Daemon]\nTheme=ewp\nShowDelay=0\n' > /etc/plymouth/plymouthd.conf
    if command -v plymouth-set-default-theme >/dev/null 2>&1; then
        plymouth-set-default-theme ewp || true
    fi

    if [ -f "$CMDLINE" ]; then
        cp "$CMDLINE" "${CMDLINE}.backup-$(date +%Y%m%d-%H%M%S)"
        LINE="$(head -n 1 "$CMDLINE" | tr -d '\r')"
        for OPT in quiet splash plymouth.ignore-serial-consoles logo.nologo vt.global_cursor_default=0; do
            case " $LINE " in
                *" $OPT "*) ;;
                *) LINE="$LINE $OPT" ;;
            esac
        done
        echo "$LINE" > "$CMDLINE"
        echo "    ${CMDLINE} angepasst."
    else
        warn "${CMDLINE} nicht gefunden."
    fi

    if [ -f "$CONFIG" ] && ! grep -q "^disable_splash=1" "$CONFIG"; then
        echo "disable_splash=1" >> "$CONFIG"
        echo "    disable_splash=1 in ${CONFIG} eingetragen."
    fi

    if ls "${BOOT_DIR}"/initramfs* >/dev/null 2>&1 && command -v update-initramfs >/dev/null 2>&1; then
        echo "    Baue initramfs neu (kann etwas dauern)..."
        update-initramfs -u || warn "initramfs konnte nicht neu gebaut werden."
    fi
    echo "    Bootscreen eingerichtet."
}

# ============================================================
# Ethernet-SSH-Offline-Fix
# ============================================================
nm_running() { systemctl is-active --quiet NetworkManager 2>/dev/null; }

# UUIDs aller Profile mit dem Namen des Fixes (über UUID, nie über den Namen arbeiten)
eth_profile_uuids() {
    nmcli -g UUID,NAME con show 2>/dev/null | while IFS= read -r line; do
        [ "${line#*:}" = "$ETH_PROFILE" ] && echo "${line%%:*}"
    done
    return 0
}

# NetworkManager zeitversetzt und unabhängig von dieser Sitzung neu starten,
# damit das Skript nicht mittendrin abbricht, falls SSH kurz abreißt
schedule_nm_restart() {
    # Bei "Alles einrichten" folgt ohnehin ein Neustart - dann nicht extra neu starten,
    # damit eine SSH-Sitzung nicht mitten im Durchlauf abreißt
    if [ -n "$SHARED_DIR" ] && [ -f "${SHARED_DIR}/reboot_follows" ]; then
        echo "    Wird beim anschließenden Neustart aktiv."
        return 0
    fi
    echo "    NetworkManager wird in 5 Sekunden neu gestartet."
    echo "    (Läuft unabhängig weiter, auch wenn die SSH-Verbindung kurz abreißt.)"
    if command -v systemd-run >/dev/null 2>&1 && \
       systemd-run --quiet --collect --unit="ewp-nm-restart-$(date +%s)" --on-active=5 \
           /bin/systemctl restart NetworkManager >/dev/null 2>&1; then
        return 0
    fi
    setsid nohup bash -c 'sleep 5; systemctl restart NetworkManager' >/dev/null 2>&1 < /dev/null &
    return 0
}

do_eth_on() {
    info "Ethernet-SSH-Offline-Fix wird aktiviert..."
    if ! nm_running; then
        echo "    NetworkManager läuft auf diesem System nicht (z. B. Buster mit dhcpcd)."
        echo "    Der Fix ist für Bookworm/Trixie mit NetworkManager gedacht - Abbruch."
        return 1
    fi

    # 1. Eigenes Profil ohne Bindung an eine Schnittstelle (eingebaute Buchse + USB-Adapter)
    local uuids first u
    uuids="$(eth_profile_uuids)"
    first="$(echo "$uuids" | sed -n '1p')"
    for u in $(echo "$uuids" | sed -n '2,$p'); do
        nmcli con delete uuid "$u" >/dev/null && echo "    Doppeltes Profil entfernt ($u)."
    done
    if [ -z "$first" ]; then
        if ! nmcli con add type ethernet con-name "$ETH_PROFILE" \
                ipv4.method link-local ipv6.method link-local \
                connection.autoconnect yes connection.autoconnect-priority 100 >/dev/null 2>&1; then
            # ältere nmcli-Versionen verlangen eine Schnittstellen-Angabe
            nmcli con add type ethernet ifname "*" con-name "$ETH_PROFILE" \
                ipv4.method link-local ipv6.method link-local \
                connection.autoconnect yes connection.autoconnect-priority 100 >/dev/null
        fi
        first="$(eth_profile_uuids | sed -n '1p')"
        [ -n "$first" ] || { echo "    Profil konnte nicht angelegt werden."; return 1; }
        echo "    Profil ${ETH_PROFILE} angelegt."
    else
        echo "    Profil ${ETH_PROFILE} ist schon vorhanden - Einstellungen werden geprüft."
    fi
    # Einstellungen immer setzen (auch bei vorhandenem Profil): keine Schnittstelle, keine MAC,
    # kein Gateway, Link-Local für IPv4 und IPv6
    nmcli con modify uuid "$first" \
        connection.interface-name "" 802-3-ethernet.mac-address "" \
        ipv4.method link-local ipv4.addresses "" ipv4.gateway "" \
        ipv6.method link-local ipv6.addresses "" ipv6.gateway "" \
        connection.autoconnect yes connection.autoconnect-priority 100

    # 2. Keine automatischen DHCP-Profile für neue Adapter
    mkdir -p "$(dirname "$ETH_CONF")"
    if [ "$(cat "$ETH_CONF" 2>/dev/null)" != "$(printf '[main]\nno-auto-default=*')" ]; then
        printf '[main]\nno-auto-default=*\n' > "$ETH_CONF"
        chmod 644 "$ETH_CONF"
        echo "    ${ETH_CONF} angelegt."
    else
        echo "    ${ETH_CONF} ist schon vorhanden."
    fi

    # 3. Vorhandene Ethernet-Profile mit DHCP entfernen (sonst funken sie dazwischen)
    local list t m name removed=0
    list="$(nmcli -g UUID,TYPE con show 2>/dev/null)"
    while IFS=: read -r u t; do
        [ -n "$u" ] || continue
        [ "$t" = "802-3-ethernet" ] || continue
        [ "$u" = "$first" ] && continue
        m="$(nmcli -g ipv4.method con show uuid "$u" 2>/dev/null)"
        if [ "$m" = "auto" ]; then
            name="$(nmcli -g connection.id con show uuid "$u" 2>/dev/null)"
            nmcli con delete uuid "$u" >/dev/null && { echo "    DHCP-Profil entfernt: ${name:-$u}"; removed=1; }
        fi
    done <<< "$list"
    [ "$removed" -eq 0 ] && echo "    Keine störenden DHCP-Profile gefunden."

    # 4. NetworkManager neu starten (als letzter Schritt, zeitversetzt)
    schedule_nm_restart
    echo ""
    echo "    Fix aktiv. Erreichbar per Kabel über: ssh pi@$(hostname).local"
    echo "    Hinweis: Am Router bekommt der Pi per Kabel jetzt KEINE IP-Adresse (WLAN geht weiter)."
}

do_eth_off() {
    info "Ethernet-SSH-Offline-Fix wird deaktiviert..."
    local u found=0
    if command -v nmcli >/dev/null 2>&1 && nm_running; then
        for u in $(eth_profile_uuids); do
            nmcli con delete uuid "$u" >/dev/null && { echo "    Profil ${ETH_PROFILE} entfernt."; found=1; }
        done
    fi
    [ "$found" -eq 0 ] && echo "    Profil ${ETH_PROFILE} war nicht vorhanden."
    if [ -f "$ETH_CONF" ]; then
        rm -f "$ETH_CONF"
        echo "    ${ETH_CONF} entfernt."
    else
        echo "    ${ETH_CONF} war nicht vorhanden."
    fi
    if nm_running; then
        schedule_nm_restart
        echo ""
        echo "    NetworkManager legt danach automatisch wieder ein DHCP-Profil an,"
        echo "    der Pi bekommt am Router per Kabel wieder eine IP-Adresse."
    else
        echo "    NetworkManager läuft nicht - kein Neustart nötig."
    fi
}

# ============================================================
# EEE abschalten (Pi 3B+, Netzwerkchip lan78xx)
# ============================================================
eee_present() { grep -Eq '^[[:space:]]*dtparam=eee=off[[:space:]]*$' "$CONFIG" 2>/dev/null; }

do_eee_on() {
    info "EEE wird abgeschaltet..."
    if eee_present; then
        echo "    ${EEE_LINE} steht schon in ${CONFIG}."
        return 0
    fi
    cp "$CONFIG" "${CONFIG}.backup-$(date +%Y%m%d-%H%M%S)"
    # Vor dem ersten Abschnitt wie [pi4] einfügen, damit es für alle Modelle gilt
    awk -v line="$EEE_LINE" '
        !done && /^[[:space:]]*\[/ { print line; done = 1 }
        { print }
        END { if (!done) print line }' "$CONFIG" > "${CONFIG}.ewp-tmp"
    cat "${CONFIG}.ewp-tmp" > "$CONFIG"
    rm -f "${CONFIG}.ewp-tmp"
    echo "    ${EEE_LINE} in ${CONFIG} eingetragen."
    echo "    Wird nach einem Neustart aktiv."
}

do_eee_off() {
    info "EEE wird wieder eingeschaltet..."
    if ! eee_present; then
        echo "    ${EEE_LINE} steht nicht in ${CONFIG} - nichts zu tun."
        return 0
    fi
    cp "$CONFIG" "${CONFIG}.backup-$(date +%Y%m%d-%H%M%S)"
    sed -i '/^[[:space:]]*dtparam=eee=off[[:space:]]*$/d' "$CONFIG"
    echo "    ${EEE_LINE} aus ${CONFIG} entfernt."
    echo "    Wird nach einem Neustart aktiv."
}

# ============================================================
# Netzwerk-Fix = Ethernet-Link-Local (nur mit NetworkManager) + EEE aus
# ============================================================
do_netfix_on() {
    if nm_running; then
        do_eth_on
    else
        info "Ethernet: kein NetworkManager (z. B. Buster) - nicht nötig,"
        echo "    dhcpcd nutzt ohne Router von selbst Link-Local-Adressen."
    fi
    do_eee_on
}

do_netfix_off() {
    do_eth_off
    do_eee_off
}

# ============================================================
# Namensschutz (Avahi): .local nur über Ethernet, Name bleibt fest
# Gleich auf Buster (dhcpcd) und Bookworm/Trixie (NetworkManager).
# ============================================================

# Wächter-Skript schreiben. Es enthält auch das Ändern der avahi-daemon.conf
# (--setup / --disable), damit diese Logik nur an einer Stelle steht.
write_nc_script() {   # $1 = Zieldatei
    cat > "$1" << 'NCEOF'
#!/bin/bash
# EWP Namens-Wächter für Avahi (eingerichtet vom Raspberry-Pi-Setup)
#   ohne Argument : Prüfung, läuft jede Minute über ewp-avahi-namecheck.timer
#                   - später eingesteckte WLAN-Sticks ebenfalls ausschließen
#                   - Avahi neu starten, wenn es sich umbenannt hat (z. B. raspberrypi-2.local)
#   --setup       : alle WLAN-Schnittstellen in avahi-daemon.conf ausschließen
#   --disable     : Ausschluss wieder auskommentieren
CONF=/etc/avahi/avahi-daemon.conf
TAG=ewp-avahi-namecheck

wifi_list() {
    local d n out="wlan0"
    for d in /sys/class/net/*/wireless; do
        [ -e "$d" ] || continue
        n="${d%/wireless}"; n="${n##*/}"
        case ",$out," in *",$n,"*) ;; *) out="${out},${n}" ;; esac
    done
    echo "$out"
}

server_value() {   # Wert einer aktiven Zeile im Abschnitt [server]
    awk -v k="$1" '/^[[:space:]]*\[/ { s = ($0 ~ /^[[:space:]]*\[server\]/) }
        s && $0 ~ "^[[:space:]]*" k "[[:space:]]*=" {
            sub(/^[^=]*=/, ""); gsub(/[[:space:]]/, ""); print; exit }' "$CONF" 2>/dev/null
}

merge() {   # Listen kommagetrennt vereinigen, Reihenfolge bleibt
    local out="" x
    for x in ${1//,/ } ${2//,/ }; do
        case ",$out," in *",$x,"*) ;; *) out="${out:+$out,}$x" ;; esac
    done
    echo "$out"
}

# deny-interfaces im Abschnitt [server] setzen ($1 = Liste) oder auskommentieren ($1 leer).
# Ersetzt eine vorhandene (auch auskommentierte) Zeile, entfernt Doppelte.
# Ausgabe "geaendert", wenn die Datei verändert wurde.
write_deny() {
    local tmp
    [ -f "$CONF" ] || { echo "$CONF fehlt" >&2; return 1; }
    tmp="$(mktemp)"
    awk -v val="$1" '
        function emit() {
            if (val != "") print "deny-interfaces=" val
            else if (orig != "") print "#" orig
            done = 1
        }
        /^[[:space:]]*\[/ {
            if (insec && !done) emit()
            insec = ($0 ~ /^[[:space:]]*\[server\][[:space:]]*$/)
            if (insec) seen = 1
            print; next
        }
        insec && /^[[:space:]]*#?[[:space:]]*deny-interfaces[[:space:]]*=/ {
            if (done) next
            if ($0 ~ /^[[:space:]]*#/) {
                if (val != "") emit(); else print
                next
            }
            orig = $0; emit(); next
        }
        { print }
        END {
            if (insec && !done) emit()
            else if (!seen && val != "") { print ""; print "[server]"; print "deny-interfaces=" val }
        }' "$CONF" > "$tmp"
    if cmp -s "$tmp" "$CONF"; then rm -f "$tmp"; return 0; fi
    [ -f "${CONF}.ewp-original" ] || cp -p "$CONF" "${CONF}.ewp-original"
    cp -p "$CONF" "${CONF}.ewp-backup-$(date +%Y%m%d-%H%M%S)"
    cat "$tmp" > "$CONF"; rm -f "$tmp"
    echo "geaendert"
}

expected_name() {
    local hn dom
    hn="$(server_value host-name)"; [ -n "$hn" ] || hn="$(hostname)"
    dom="$(server_value domain-name)"; [ -n "$dom" ] || dom="local"
    echo "${hn%%.*}.${dom}"
}

case "${1:-}" in
    --setup)   write_deny "$(merge "$(server_value deny-interfaces)" "$(wifi_list)")"; exit $? ;;
    --disable) write_deny ""; exit $? ;;
esac

systemctl is-active --quiet avahi-daemon || exit 0

cur="$(server_value deny-interfaces)"
if [ -n "$cur" ]; then
    new="$(merge "$cur" "$(wifi_list)")"
    if [ "$new" != "$cur" ] && [ "$(write_deny "$new")" = "geaendert" ]; then
        logger -t "$TAG" "Neue WLAN-Schnittstelle ausgeschlossen ($new) - avahi-daemon wird neu gestartet"
        systemctl restart avahi-daemon
        exit 0
    fi
fi

want="$(expected_name)"
got="$(busctl call org.freedesktop.Avahi / org.freedesktop.Avahi.Server GetHostNameFqdn 2>/dev/null \
       | sed -n 's/^s "\(.*\)"$/\1/p')"
[ -n "$got" ] || exit 0
if [ "${got,,}" != "${want,,}" ]; then
    logger -t "$TAG" "Name war \"$got\" statt \"$want\" - avahi-daemon wird neu gestartet"
    systemctl restart avahi-daemon
fi
exit 0
NCEOF
    chmod 755 "$1"
}

avahi_published_name() {
    busctl call org.freedesktop.Avahi / org.freedesktop.Avahi.Server GetHostNameFqdn 2>/dev/null \
        | sed -n 's/^s "\(.*\)"$/\1/p'
}

restart_avahi() {
    systemctl restart avahi-daemon && echo "    avahi-daemon neu gestartet."
    local i n=""
    for i in 1 2 3 4 5 6; do
        sleep 1
        n="$(avahi_published_name)"
        [ -n "$n" ] && break
    done
    [ -n "$n" ] && echo "    Veröffentlichter Name: $n"
    return 0
}

# Hostname setzen (hostnamectl + 127.0.1.1 in /etc/hosts)
set_hostname() {
    local new="$1" old
    old="$(hostname)"
    if [ "$new" = "$old" ]; then
        echo "    Hostname ist schon \"$new\"."
        return 0
    fi
    valid_hostname "$new" || { echo "    Ungültiger Hostname: \"$new\""; return 1; }
    mkdir -p "$NC_STATE_DIR"
    if [ ! -f "$NC_ORIG_HOSTNAME" ]; then
        echo "$old" > "$NC_ORIG_HOSTNAME"; chmod 644 "$NC_ORIG_HOSTNAME"
    fi
    # Zuerst /etc/hosts, damit sudo den neuen Namen sofort auflösen kann
    cp -p /etc/hosts "/etc/hosts.ewp-backup-$(date +%Y%m%d-%H%M%S)"
    if grep -q '^127\.0\.1\.1[[:space:]]' /etc/hosts; then
        sed -i "s/^127\.0\.1\.1[[:space:]].*/127.0.1.1\t${new}/" /etc/hosts
    else
        printf '127.0.1.1\t%s\n' "$new" >> /etc/hosts
    fi
    if ! hostnamectl set-hostname "$new" 2>/dev/null; then
        echo "$new" > /etc/hostname
        hostname "$new"
    fi
    # cloud-init (neuere Images) würde den Namen sonst beim Start zurücksetzen
    if [ -d /etc/cloud/cloud.cfg.d ]; then
        printf 'preserve_hostname: true\n' > /etc/cloud/cloud.cfg.d/99-ewp-hostname.cfg
    fi
    [ "$new" = "$(cat "$NC_ORIG_HOSTNAME" 2>/dev/null)" ] && rm -f "$NC_ORIG_HOSTNAME"
    echo "    Hostname geändert: ${old} -> ${new}"
}

wanted_hostname() {   # vom Menü übergebener Name (leer = nicht ändern)
    [ -n "$SHARED_DIR" ] && cat "${SHARED_DIR}/new_hostname" 2>/dev/null
    return 0
}

do_hostname() {
    local new; new="$(wanted_hostname)"
    [ -n "$new" ] || { echo "    Kein neuer Hostname angegeben."; return 1; }
    info "Hostname wird geändert..."
    set_hostname "$new"
    systemctl is-active --quiet avahi-daemon && restart_avahi
    echo "    Neue Terminal-Fenster zeigen den neuen Namen, überall nach einem Neustart."
}

do_namefix_on() {
    info "Namensschutz wird eingerichtet (.local nur über Ethernet)..."
    if [ ! -f "$AVAHI_CONF" ]; then
        apt_install avahi-daemon
        [ -f "$AVAHI_CONF" ] || { echo "    avahi-daemon ist nicht installiert."; return 1; }
    fi

    # 1. Hostname (nur, wenn im Menü ein anderer gewählt wurde)
    local new; new="$(wanted_hostname)"
    [ -n "$new" ] && set_hostname "$new"

    # 2. Wächter-Skript schreiben und damit WLAN in avahi-daemon.conf ausschließen
    write_nc_script "$NC_SCRIPT"
    if [ "$("$NC_SCRIPT" --setup)" = "geaendert" ]; then
        echo "    WLAN in Avahi ausgeschlossen: deny-interfaces=$(avahi_deny_current)"
        echo "    (Sicherung: ${AVAHI_CONF}.ewp-backup-...)"
    else
        echo "    WLAN in Avahi schon ausgeschlossen: deny-interfaces=$(avahi_deny_current)"
    fi

    # 3. Namens-Wächter, jede Minute
    cat > "$NC_SERVICE" << EOF
[Unit]
Description=EWP: .local-Namen von Avahi festhalten
After=avahi-daemon.service

[Service]
Type=oneshot
ExecStart=${NC_SCRIPT}
EOF
    cat > "$NC_TIMER" << EOF
[Unit]
Description=EWP: .local-Namen von Avahi jede Minute prüfen

[Timer]
OnBootSec=1min
OnUnitActiveSec=1min
AccuracySec=5s

[Install]
WantedBy=timers.target
EOF
    chmod 644 "$NC_SERVICE" "$NC_TIMER"
    systemctl daemon-reload
    systemctl enable "${NC_NAME}.timer" >/dev/null 2>&1
    systemctl restart "${NC_NAME}.timer"
    echo "    Namens-Wächter aktiv (prüft jede Minute)."

    # 4. Avahi neu starten
    restart_avahi
    echo ""
    echo "    Erreichbar per Kabel unter: $(hostname).local"
    echo "    Hinweis: Über WLAN ist der Pi jetzt nur noch per IP erreichbar,"
    echo "             nicht mehr per Name."
}

do_namefix_off() {
    info "Namensschutz wird ausgeschaltet..."
    local tmp; tmp="$(mktemp)"
    write_nc_script "$tmp"
    if [ -f "$AVAHI_CONF" ]; then
        if [ "$("$tmp" --disable)" = "geaendert" ]; then
            echo "    WLAN-Ausschluss in Avahi auskommentiert (Sicherung angelegt)."
        else
            echo "    ${AVAHI_CONF}: kein aktiver Ausschluss vorhanden."
        fi
    fi
    rm -f "$tmp"
    systemctl disable --now "${NC_NAME}.timer" >/dev/null 2>&1
    systemctl stop "${NC_NAME}.service" >/dev/null 2>&1
    rm -f "$NC_TIMER" "$NC_SERVICE" "$NC_SCRIPT"
    systemctl daemon-reload
    echo "    Namens-Wächter entfernt."
    if [ -f "$AVAHI_CONF" ]; then restart_avahi; fi
    echo ""
    echo "    Der Pi ist wieder auch über WLAN per Name erreichbar."
    echo "    (Bei Namensgleichheit im WLAN kann Avahi sich wieder umbenennen.)"
}

# Status für das Menü (Klartext, eine Angabe pro Zeile)
namefix_status() {
    local pub want deny timer last ts msg
    want="$(hostname).local"
    pub="$(avahi_published_name)"
    if [ -z "$pub" ]; then pub="(Avahi antwortet nicht)"
    elif [ "${pub,,}" = "${want,,}" ]; then pub="$pub  (richtig)"
    else pub="$pub  (FALSCH, Soll: $want)"; fi
    deny="$(avahi_deny_current)"
    if systemctl is-active --quiet "${NC_NAME}.timer" 2>/dev/null; then timer="aktiv"; else timer="aus"; fi
    last="$(journalctl -t "$NC_NAME" -n 1 -o short-iso -q --no-pager 2>/dev/null | tail -n 1)"
    if [ -n "$last" ]; then
        ts="${last%% *}"; ts="${ts%%+*}"; ts="${ts/T/ }"
        msg="${last#*: }"; msg="${msg% - avahi-daemon*}"; msg="${msg% statt *}"
        last="$ts  (${msg//\"/})"
    else
        last="noch keiner"
    fi
    echo "Veröffentlichter Name: $pub"
    echo "Ausgeschlossen:        ${deny:-keine Schnittstelle}"
    echo "Namens-Wächter:        $timer"
    echo "Letzter Neustart:      $last"
}

# ============================================================
# Root-Schritt ausführen (vom Menü per sudo aufgerufen)
# ============================================================
# Installierte Version für den Updater hinterlegen
write_version_marker() {
    local d="/var/lib/ewp-updater/versions"
    mkdir -p "$d" 2>/dev/null || return 0
    chmod 755 /var/lib/ewp-updater "$d" 2>/dev/null
    echo "$1" > "${d}/${GITHUB_USER}_${REPO}" 2>/dev/null && chmod 644 "${d}/${GITHUB_USER}_${REPO}"
    return 0
}

run_step_as_root() {
    local m="$1"
    if [ -z "${TITLES[$m]:-}" ]; then
        echo "Unbekannter Schritt: $m"
        return 2
    fi
    echo ""
    echo "============================================================"
    echo "  ${TITLES[$m]}"
    echo "============================================================"
    ( set -e; "do_${m}" )
    if [ $? -eq 0 ]; then
        case "$m" in *_status) return 0 ;; esac
        local v
        v="$(cat "${SHARED_DIR}/repo_version" 2>/dev/null)"
        write_version_marker "${v:-$SETUP_VERSION}"
        echo "    -> fertig."
        return 0
    fi
    echo "    -> FEHLER, siehe Meldungen oben."
    return 1
}

if [ "$MODE" = "--do" ]; then
    if [ "$EUID" -ne 0 ]; then
        echo "FEHLER: Dieser Schritt braucht Root-Rechte."
        exit 1
    fi
    init_root_env || exit 1
    run_step_as_root "$DO_STEP"
    exit $?
fi

# Status-Abfrage für das Menü (ohne Überschrift, braucht Root für das Journal)
if [ "$MODE" = "--status" ]; then
    [ "$DO_STEP" = "namefix" ] && namefix_status
    exit 0
fi

# ============================================================
# Menü
# ============================================================

# Alter Aufruf "curl | sudo bash" auf Systemen mit use_pty: Menü würde keine Tasten annehmen
sudo_uses_pty() {
    grep -Eqs '^[[:space:]]*Defaults[[:space:]].*!use_pty' /etc/sudoers /etc/sudoers.d/* && return 1
    grep -Eqs '^[[:space:]]*Defaults[[:space:]].*use_pty' /etc/sudoers /etc/sudoers.d/* && return 0
    local v
    v="$(sudo -V 2>/dev/null | sed -n '1s/^Sudo version \([0-9.]*\).*/\1/p')"
    [ -n "$v" ] && [ "$(printf '%s\n%s\n' "1.9.14" "$v" | sort -V | head -n1)" = "1.9.14" ]
}
if [ "$EUID" -eq 0 ] && [ -n "${SUDO_USER:-}" ] && [ ! -t 0 ] && sudo_uses_pty; then
    echo ""
    echo "Dieses System braucht einen etwas anderen Startbefehl (ohne sudo):"
    echo ""
    echo "    ${START_CMD}"
    echo ""
    exit 1
fi

# Eigene Datei bestimmen (für die Root-Schritte). Bei "curl | bash" gibt es keine,
# dann wird das Skript einmal heruntergeladen.
MENU_TMP="$(mktemp -d /tmp/rpi-setup.XXXXXX)"
chmod 755 "$MENU_TMP"
trap 'rm -rf "$MENU_TMP"' EXIT
# Schlüssel für die Root-Schritte bereitlegen (nur für den Besitzer lesbar)
if [ -n "${EWP_GITHUB_TOKEN:-}" ]; then
    ( umask 077; printf '%s\n' "$EWP_GITHUB_TOKEN" > "${MENU_TMP}/.gh_token" )
fi
if [ -f "$0" ] && head -n 3 "$0" 2>/dev/null | grep -q "Raspberry Pi Einrichtung"; then
    SELF_FILE="$(readlink -f "$0")"
else
    SELF_FILE="${MENU_TMP}/install.sh"
    if ! gh_curl -fsSL "${SELF_URL}?nocache=$(date +%s%N)" -o "$SELF_FILE"; then
        echo "FEHLER: Keine Verbindung zu GitHub. Ist der Pi online?"
        exit 1
    fi
    chmod 644 "$SELF_FILE"
fi

# Maßgebliche Versionsnummer steht in version.xml im Repo
REPO_VERSION="$(gh_curl -fsSL "${RAW}/version.xml?nocache=$(date +%s%N)" 2>/dev/null \
    | sed -n 's:.*<version>[[:space:]]*\([^<[:space:]]*\)[[:space:]]*</version>.*:\1:p' | head -n 1)"
[ -n "$REPO_VERSION" ] && SETUP_VERSION="$REPO_VERSION"
echo "$SETUP_VERSION" > "${MENU_TMP}/repo_version"

if [ "$EUID" -eq 0 ]; then
    SHOW_USER="${SUDO_USER:-$(getent passwd 1000 | cut -d: -f1)}"
    AS_ROOT=()
else
    SHOW_USER="$(id -un)"
    AS_ROOT=(sudo)
    if ! sudo -n true 2>/dev/null; then
        echo "Für die Einrichtung werden Administratorrechte benötigt."
        sudo -v < /dev/tty || { echo "FEHLER: Keine sudo-Rechte."; exit 1; }
    fi
fi

# Ergebnisse der Schritte als Dateien merken (funktioniert auch, wenn ein Schritt
# in einem Ausgabefenster läuft, also in einem Unterprozess)
set_status() { echo "$2" > "${MENU_TMP}/status_$1"; }
get_status() { cat "${MENU_TMP}/status_$1" 2>/dev/null; }
need_reboot() { grep -qs "^ok$" "${MENU_TMP}"/status_* ; }

# Einen Schritt mit Root-Rechten ausführen (ohne Tastatureingabe)
step() {
    "${AS_ROOT[@]}" bash "$SELF_FILE" --do "$1" "$MENU_TMP" < /dev/null
    if [ $? -eq 0 ]; then
        set_status "$1" ok
        return 0
    fi
    set_status "$1" fehler
    return 1
}

all_steps() {
    local failed=0
    rm -f "${MENU_TMP}/new_hostname"     # "Alles einrichten" behält den aktuellen Hostnamen
    touch "${MENU_TMP}/reboot_follows"
    for m in "${MODULES[@]}"; do
        step "$m" || failed=1
    done
    echo ""
    echo "=== Zusammenfassung ==="
    for m in "${MODULES[@]}"; do
        printf "  %-46s %s\n" "${TITLES[$m]}" "$(get_status "$m")"
    done
    rm -f "${MENU_TMP}/reboot_follows"
    return $failed
}

boot_config() {
    if [ -f /boot/firmware/config.txt ]; then echo /boot/firmware/config.txt; else echo /boot/config.txt; fi
}

eth_state() {   # aktiv | teilweise | aus
    local p=0 c=0
    nmcli -g NAME con show 2>/dev/null | grep -Fxq "$ETH_PROFILE" && p=1
    [ -f "$ETH_CONF" ] && c=1
    if [ "$p" -eq 1 ] && [ "$c" -eq 1 ]; then echo aktiv
    elif [ "$p" -eq 1 ] || [ "$c" -eq 1 ]; then echo teilweise
    else echo aus; fi
}

eee_state() {   # aktiv | aus
    grep -Eqs '^[[:space:]]*dtparam=eee=off[[:space:]]*$' "$(boot_config)" && echo aktiv || echo aus
}

netfix_state() {   # an | aus | teilweise
    local e x
    x="$(eee_state)"
    if systemctl is-active --quiet NetworkManager 2>/dev/null; then e="$(eth_state)"; else e="$x"; fi
    if [ "$e" = "aktiv" ] && [ "$x" = "aktiv" ]; then echo an
    elif [ "$e" = "aus" ] && [ "$x" = "aus" ]; then echo aus
    else echo teilweise; fi
}

namefix_state() {   # an | aus | teilweise
    local d=0 t=0 cur w
    cur="$(avahi_deny_current)"
    if [ -n "$cur" ]; then
        d=1
        for w in $(wifi_interfaces | tr ',' ' '); do
            case ",$cur," in *",$w,"*) ;; *) d=2 ;; esac
        done
    fi
    [ -x "$NC_SCRIPT" ] && systemctl is-enabled --quiet "${NC_NAME}.timer" 2>/dev/null && t=1
    if [ "$d" -eq 1 ] && [ "$t" -eq 1 ]; then echo an
    elif [ "$d" -eq 0 ] && [ "$t" -eq 0 ]; then echo aus
    else echo teilweise; fi
}

label() {
    case "$(get_status "$1")" in
        ok)     echo "${TITLES[$1]}  [erledigt]" ;;
        fehler) echo "${TITLES[$1]}  [FEHLER]" ;;
        *)      echo "${TITLES[$1]}" ;;
    esac
}

# Ohne Terminal (z. B. automatisiert): alles installieren
if [ ! -e /dev/tty ] || ! { true < /dev/tty; } 2>/dev/null; then
    all_steps
    rc=$?
    [ "$rc" -eq 0 ] && "${AS_ROOT[@]}" reboot
    exit $rc
fi

# ============================================================
# Bedienoberfläche: dialog (auch per Maus/Touch bedienbar) oder whiptail
# ============================================================
if ! command -v dialog >/dev/null 2>&1; then
    echo "Menü wird vorbereitet ..."
    "${AS_ROOT[@]}" env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq dialog < /dev/null > /dev/null 2>&1 || true
fi
if command -v dialog >/dev/null 2>&1; then
    UI="dialog"
elif command -v whiptail >/dev/null 2>&1; then
    UI="whiptail"
else
    UI="text"
fi
TITLE="Raspberry Pi Einrichtung  v${SETUP_VERSION}"

term_size() {
    local s
    s="$(stty size < /dev/tty 2>/dev/null)"
    TERM_ROWS="${s%% *}"; TERM_COLS="${s##* }"
    [[ "$TERM_ROWS" =~ ^[0-9]+$ ]] || TERM_ROWS=24
    [[ "$TERM_COLS" =~ ^[0-9]+$ ]] || TERM_COLS=80
}

# Fensterhöhe passend zum Text (Zeilen + Rahmen und Knöpfe)
box_height() {
    local n
    n="$(printf '%b\n' "$1" | wc -l)"
    n=$(( n + 6 ))
    [ "$n" -lt 8 ] && n=8
    [ "$n" -gt 22 ] && n=22
    echo "$n"
}

ui_yesno() {   # ui_yesno "Text" -> 0 = Ja, 1 = Nein
    local h; h="$(box_height "$1")"
    case "$UI" in
        dialog)   dialog --title "$TITLE" --yes-label "Ja" --no-label "Nein" --yesno "$1" "$h" 78 < /dev/tty > /dev/tty 2>&1 ;;
        whiptail) whiptail --title "$TITLE" --yes-button "Ja" --no-button "Nein" --yesno "$1" "$h" 78 < /dev/tty > /dev/tty 2>&1 ;;
        *)        local a; read -r -p "$1 [J/n] " a < /dev/tty || a="j"; [[ ! "$a" =~ ^[nN] ]] ;;
    esac
}

ui_msg() {
    local h; h="$(box_height "$1")"
    case "$UI" in
        dialog)   dialog --title "$TITLE" --msgbox "$1" "$h" 78 < /dev/tty > /dev/tty 2>&1 ;;
        whiptail) whiptail --title "$TITLE" --msgbox "$1" "$h" 78 < /dev/tty > /dev/tty 2>&1 ;;
        *)        echo "$1"; read -r -p "Enter drücken ..." _ < /dev/tty || true ;;
    esac
}

# Befehl ausführen und die Ausgabe in einem Fenster mit OK-Knopf zeigen
run_box() {    # run_box "Überschrift" befehl...
    local head="$1"; shift
    if [ "$UI" = "dialog" ]; then
        term_size
        { "$@"; echo "$?" > "${MENU_TMP}/.rc"; } 2>&1 \
            | dialog --input-fd 3 --title "$head" --ok-label "OK" \
                --programbox "$(( TERM_ROWS - 2 ))" "$(( TERM_COLS - 4 ))" 3< /dev/tty 2>/dev/null
        return "$(cat "${MENU_TMP}/.rc" 2>/dev/null || echo 1)"
    fi
    clear
    echo "=== $head ==="
    "$@"
    local rc=$?
    echo ""
    read -r -p "Enter drücken, um zum Menü zurückzukehren..." _ < /dev/tty || true
    return $rc
}

network_warning() {
    if [ -n "${SSH_CONNECTION:-}" ]; then
        ui_yesno "Du bist gerade per SSH verbunden.\n\nNetworkManager wird gleich neu gestartet - die SSH-Verbindung\nkann dabei kurz abreißen. Verbinde dich danach einfach neu:\n    ssh pi@$(hostname).local\n\nFortfahren?"
    else
        ui_yesno "NetworkManager wird gleich neu gestartet.\nNetzwerkverbindungen sind dabei kurz unterbrochen.\n\nFortfahren?"
    fi
}

NETFIX_INFO="Für den Pi direkt per Kabel am PC (ohne Router): stabile SSH-Verbindung\nüber raspberrypi.local, außerdem wird EEE abgeschaltet (Pi 3B+).\n\nACHTUNG: Solange der Fix an ist, bekommt der Pi per Kabel am Router\nKEINE IP-Adresse. WLAN funktioniert normal weiter."

netfix_toggle() {
    local st; st="$(netfix_state)"
    if [ "$st" = "an" ]; then
        ui_yesno "Netzwerk-Fix ist AN.\n\nAusschalten? Danach bekommt der Pi per Kabel am Router wieder\neine IP-Adresse. Wirkt vollständig nach einem Neustart." || return
        network_warning || return
        run_box "${TITLES[netfix_off]}" step netfix_off
    else
        ui_yesno "Netzwerk-Fix ist $([ "$st" = "teilweise" ] && echo "nur TEILWEISE an" || echo "AUS").\n\nEinschalten?\n\n${NETFIX_INFO}" || return
        network_warning || return
        run_box "${TITLES[netfix_on]}" step netfix_on
    fi
}

NAMEFIX_HINT="Hinweis: Über WLAN ist der Pi danach nur noch per IP erreichbar,\nnicht mehr per Name."

# Auswahlmenü: ui_choose "Text" tag eintrag ... -> gewählter tag, "" bei Abbruch
ui_choose() {
    local text="$1"; shift
    local n=$(( $# / 2 )) h
    h=$(( $(box_height "$text") + n + 1 ))
    [ "$h" -gt 23 ] && h=23
    case "$UI" in
        dialog)   dialog --title "$TITLE" --no-collapse --ok-label "Auswählen" --cancel-label "Zurück" \
                      --menu "$text" "$h" 78 "$n" "$@" 3>&1 1>&2 2>&3 < /dev/tty ;;
        whiptail) whiptail --title "$TITLE" --ok-button "Auswählen" --cancel-button "Zurück" \
                      --menu "$text" "$h" 78 "$n" "$@" 3>&1 1>&2 2>&3 < /dev/tty ;;
        *)
            { printf '%b\n\n' "$text"; while [ $# -gt 0 ]; do printf "  %s) %s\n" "$1" "$2"; shift 2; done; } > /dev/tty
            local c; read -r -p "Auswahl: " c < /dev/tty || c=""
            echo "$c" ;;
    esac
}

# Hostnamen abfragen, Ergebnis in ${MENU_TMP}/new_hostname (leer = unverändert). 1 = Abbruch
ask_hostname() {
    local cur new text
    cur="$(hostname)"
    rm -f "${MENU_TMP}/new_hostname"
    text="${1}\n\nErlaubt: Kleinbuchstaben, Ziffern und Bindestrich (z. B. pruefplatz-3).\nDer Pi ist danach unter <name>.local erreichbar."
    while true; do
        case "$UI" in
            dialog)   new="$(dialog --title "$TITLE" --ok-label "OK" --cancel-label "Abbrechen" \
                          --inputbox "$text" 13 78 "$cur" 3>&1 1>&2 2>&3 < /dev/tty)" || return 1 ;;
            whiptail) new="$(whiptail --title "$TITLE" --ok-button "OK" --cancel-button "Abbrechen" \
                          --inputbox "$text" 13 78 "$cur" 3>&1 1>&2 2>&3 < /dev/tty)" || return 1 ;;
            *)        printf '%b\n' "$text" > /dev/tty
                      read -r -p "Hostname [$cur]: " new < /dev/tty || return 1
                      [ -n "$new" ] || new="$cur" ;;
        esac
        new="$(echo "$new" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
        [ -n "$new" ] || new="$cur"
        if valid_hostname "$new"; then
            [ "$new" != "$cur" ] && echo "$new" > "${MENU_TMP}/new_hostname"
            return 0
        fi
        ui_msg "\"$new\" ist kein gültiger Hostname.\n\nErlaubt sind Kleinbuchstaben a-z, Ziffern und Bindestrich,\nhöchstens 63 Zeichen, nicht mit Bindestrich am Anfang oder Ende."
    done
}

namefix_menu() {
    local st status text c orig
    while true; do
        st="$(namefix_state)"
        status="$("${AS_ROOT[@]}" bash "$SELF_FILE" --status namefix "$MENU_TMP" < /dev/null 2>/dev/null)"
        status="${status//$'\n'/\\n}"
        text="Namensschutz ist $(case "$st" in an) echo "AN" ;; aus) echo "AUS" ;; *) echo "nur TEILWEISE an" ;; esac).\n\n"
        text+="Der Pi ist unter $(hostname).local nur über Ethernet erreichbar und\nbenennt sich nie selbst um (z. B. in $(hostname)-2.local).\n\n"
        text+="${status}\n\n${NAMEFIX_HINT}"
        if [ "$st" = "an" ]; then
            c="$(ui_choose "$text" "1" "Ausschalten" "2" "Hostnamen ändern" "0" "Zurück")"
        else
            c="$(ui_choose "$text" "1" "Einschalten" "0" "Zurück")"
        fi
        case "$st:$c" in
            an:1)
                ui_yesno "Namensschutz ausschalten?\n\nDanach ist der Pi auch über WLAN wieder per Name erreichbar,\nkann sich bei Namensgleichheit aber wieder umbenennen." || continue
                run_box "${TITLES[namefix_off]}" step namefix_off
                orig="$(cat "$NC_ORIG_HOSTNAME" 2>/dev/null)"
                if [ -n "$orig" ] && [ "$orig" != "$(hostname)" ] && \
                   ui_yesno "Der Hostname wurde beim Einschalten von \"$orig\" auf \"$(hostname)\" geändert.\n\nWieder auf \"$orig\" zurücksetzen?"; then
                    echo "$orig" > "${MENU_TMP}/new_hostname"
                    run_box "${TITLES[hostname]}" step hostname
                fi
                rm -f "${MENU_TMP}/new_hostname" ;;
            an:2)
                ask_hostname "Neuer Hostname:" || continue
                if [ -s "${MENU_TMP}/new_hostname" ]; then
                    run_box "${TITLES[hostname]}" step hostname
                fi
                rm -f "${MENU_TMP}/new_hostname" ;;
            *:1)
                ask_hostname "Unter welchem Namen soll der Pi per Kabel erreichbar sein?\n(Ohne Änderung bleibt der aktuelle Name.)" || continue
                run_box "${TITLES[namefix_on]}" step namefix_on
                rm -f "${MENU_TMP}/new_hostname" ;;
            *) return ;;
        esac
    done
}

do_reboot() {
    clear
    echo "Starte neu..."
    "${AS_ROOT[@]}" reboot
    exit 0
}

ask_reboot() {
    if ui_yesno "Jetzt neu starten?"; then
        do_reboot
    fi
    clear
    echo "Bitte später neu starten: sudo reboot"
    exit 0
}

run_all() {
    # Schnelleinrichtung: ohne Rückfragen, Netzwerk-Fix und Namensschutz werden mit eingeschaltet
    if run_box "Alles einrichten" all_steps; then
        if [ "$UI" = "dialog" ]; then
            # Neustart nach 10 s, mit Knopf zum Abbrechen
            if dialog --title "$TITLE" --ok-label "Jetzt neu starten" --cancel-label "Nicht neu starten" \
                    --pause "Alles eingerichtet.\n\nNetzwerk-Fix und Namensschutz sind eingeschaltet\n(Ausschalten über Punkt 8 und 9).\n\nDer Pi startet in 10 Sekunden neu." 15 64 10 < /dev/tty > /dev/tty 2>&1; then
                do_reboot
            fi
        else
            echo "Alles eingerichtet. Neustart in 5 Sekunden (Strg+C zum Abbrechen)..."
            sleep 5
            do_reboot
        fi
    else
        ui_msg "Mindestens ein Schritt ist fehlgeschlagen (siehe Zusammenfassung).\nEs wird NICHT automatisch neu gestartet."
    fi
}

show_menu() {
    local text="System: ${PRETTY_NAME}\nBenutzer: ${SHOW_USER}\n\nWas soll eingerichtet werden?"
    local items=(
        "1" "Alles einrichten (Schnelleinrichtung, danach Neustart)"
        "2" "$(label vnc)"
        "3" "$(label ssh_user)"
        "4" "$(label backup)"
        "5" "$(label bootscreen)"
        "6" "$(label updater)"
        "7" "$(label reconnect)"
        "8" "Netzwerk-Fix (Pi direkt am PC)  [$(netfix_state)]"
        "9" "Namensschutz (.local nur per Kabel)  [$(namefix_state)]"
        "10" "Neustart"
        "0" "Beenden"
    )
    local def=()
    [ -n "$LAST_CHOICE" ] && def=(--default-item "$LAST_CHOICE")
    case "$UI" in
        dialog)
            dialog --title "$TITLE" --ok-label "Auswählen" --cancel-label "Beenden" "${def[@]}" \
                --menu "$text" 23 74 11 "${items[@]}" 3>&1 1>&2 2>&3 < /dev/tty || echo "0" ;;
        whiptail)
            whiptail --title "$TITLE" --ok-button "Auswählen" --cancel-button "Beenden" "${def[@]}" \
                --menu "$text" 23 74 11 "${items[@]}" 3>&1 1>&2 2>&3 < /dev/tty || echo "0" ;;
        *)
            {
                echo ""
                echo "=== ${TITLE} ==="
                echo -e "$text"
                echo ""
                local i=0
                while [ $i -lt ${#items[@]} ]; do
                    printf "  %s) %s\n" "${items[$i]}" "${items[$((i+1))]}"
                    i=$((i+2))
                done
                echo ""
            } >&2
            local c
            read -r -p "Auswahl: " c < /dev/tty || c="0"
            echo "$c" ;;
    esac
}

LAST_CHOICE=""
while true; do
    CHOICE="$(show_menu)"
    LAST_CHOICE="$CHOICE"
    case "$CHOICE" in
        1) run_all ;;
        2) run_box "${TITLES[vnc]}" step vnc ;;
        3) run_box "${TITLES[ssh_user]}" step ssh_user ;;
        4) run_box "${TITLES[backup]}" step backup ;;
        5) run_box "${TITLES[bootscreen]}" step bootscreen ;;
        6) run_box "${TITLES[updater]}" step updater ;;
        7) run_box "${TITLES[reconnect]}" step reconnect ;;
        8) netfix_toggle ;;
        9) namefix_menu ;;
        10) ask_reboot ;;
        0|"")
            if need_reboot && ui_yesno "Einige Änderungen werden erst nach einem Neustart aktiv.\n\nJetzt neu starten?"; then
                do_reboot
            fi
            clear
            need_reboot && echo "Bitte später neu starten: sudo reboot"
            echo "Beendet."
            exit 0
            ;;
        *) ;;
    esac
done
