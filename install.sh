#!/bin/bash
# ============================================================
#  Raspberry Pi Einrichtung
#  curl -sSL https://raw.githubusercontent.com/EduardTele/setup_ewp_rpi/main/install.sh | bash
# ============================================================

SETUP_VERSION="1.3.1"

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
THEME_DIR="/usr/share/plymouth/themes/ewp"

info() { echo ">>> $*"; }
warn() { echo "    WARNUNG: $*"; }

. /etc/os-release
CODENAME="${VERSION_CODENAME:-unknown}"

MODULES=(vnc ssh_user backup bootscreen updater)
declare -A TITLES=(
    [vnc]="VNC-Server aktivieren"
    [ssh_user]="SSH aktivieren + Benutzer pi / Passwort pi"
    [backup]="Backup-Tool installieren / aktualisieren"
    [bootscreen]="Bootscreen einrichten"
    [updater]="Updater installieren / aktualisieren"
)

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
    curl -fsSL "${RAW}/$1?nocache=$(date +%s%N)" -o "${TMP_DIR}/$1" || { echo "FEHLER: Download von $1 fehlgeschlagen."; return 1; }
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
    apt_install curl python3-tk lxterminal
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
# Root-Schritt ausführen (vom Menü per sudo aufgerufen)
# ============================================================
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
if [ -f "$0" ] && head -n 3 "$0" 2>/dev/null | grep -q "Raspberry Pi Einrichtung"; then
    SELF_FILE="$(readlink -f "$0")"
else
    SELF_FILE="${MENU_TMP}/install.sh"
    if ! curl -fsSL "${SELF_URL}?nocache=$(date +%s%N)" -o "$SELF_FILE"; then
        echo "FEHLER: Keine Verbindung zu GitHub. Ist der Pi online?"
        exit 1
    fi
    chmod 644 "$SELF_FILE"
fi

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

declare -A STATUS
NEED_REBOOT=0

# Einen Schritt mit Root-Rechten ausführen (ohne Tastatureingabe)
step() {
    "${AS_ROOT[@]}" bash "$SELF_FILE" --do "$1" "$MENU_TMP" < /dev/null
    if [ $? -eq 0 ]; then
        STATUS[$1]="ok"
        NEED_REBOOT=1
        return 0
    fi
    STATUS[$1]="fehler"
    return 1
}

label() {
    case "${STATUS[$1]}" in
        ok)     echo "${TITLES[$1]}  [erledigt]" ;;
        fehler) echo "${TITLES[$1]}  [FEHLER]" ;;
        *)      echo "${TITLES[$1]}" ;;
    esac
}

do_reboot() {
    echo "Starte neu..."
    "${AS_ROOT[@]}" reboot
    exit 0
}

ask_reboot() {
    local a="j"
    read -r -p "Jetzt neu starten? [J/n] " a < /dev/tty || a="j"
    case "$a" in
        n|N) echo "Bitte später neu starten: sudo reboot"; exit 0 ;;
        *)   do_reboot ;;
    esac
}

run_all() {
    local failed=0
    for m in "${MODULES[@]}"; do
        step "$m"
        [ $? -ne 0 ] && failed=1
    done
    echo ""
    echo "=== Zusammenfassung ==="
    for m in "${MODULES[@]}"; do
        printf "  %-50s %s\n" "${TITLES[$m]}" "${STATUS[$m]}"
    done
    echo ""
    if [ "$failed" -eq 0 ]; then
        echo "Alles eingerichtet. Neustart in 5 Sekunden (Strg+C zum Abbrechen)..."
        sleep 5
        do_reboot
    fi
    echo "Mindestens ein Schritt ist fehlgeschlagen. Es wird NICHT automatisch neu gestartet."
    return 1
}

# Ohne Terminal (z. B. automatisiert): alles installieren
if [ ! -e /dev/tty ] || ! { true < /dev/tty; } 2>/dev/null; then
    run_all
    exit $?
fi

HAS_WHIPTAIL=0
command -v whiptail >/dev/null 2>&1 && HAS_WHIPTAIL=1

show_menu() {
    if [ "$HAS_WHIPTAIL" -eq 1 ]; then
        whiptail --title "Raspberry Pi Einrichtung  v${SETUP_VERSION}" --cancel-button "Beenden" --ok-button "Auswählen" \
            --menu "System: ${PRETTY_NAME}\nBenutzer: ${SHOW_USER}\n\nWas soll eingerichtet werden?" 20 74 8 \
            "1" "Alles einrichten (danach Neustart)" \
            "2" "$(label vnc)" \
            "3" "$(label ssh_user)" \
            "4" "$(label backup)" \
            "5" "$(label bootscreen)" \
            "6" "$(label updater)" \
            "7" "Neustart" \
            "0" "Beenden" \
            3>&1 1>&2 2>&3 < /dev/tty || echo "0"
    else
        {
            echo ""
            echo "=== Raspberry Pi Einrichtung v${SETUP_VERSION} ==="
            echo "System: ${PRETTY_NAME}  |  Benutzer: ${SHOW_USER}"
            echo ""
            echo "  1) Alles einrichten (danach Neustart)"
            echo "  2) $(label vnc)"
            echo "  3) $(label ssh_user)"
            echo "  4) $(label backup)"
            echo "  5) $(label bootscreen)"
            echo "  6) $(label updater)"
            echo "  7) Neustart"
            echo "  0) Beenden"
            echo ""
        } >&2
        local c
        read -r -p "Auswahl: " c < /dev/tty || c="0"
        echo "$c"
    fi
}

pause() {
    echo ""
    read -r -p "Enter drücken, um zum Menü zurückzukehren..." _ < /dev/tty || true
}

while true; do
    CHOICE="$(show_menu)"
    clear
    case "$CHOICE" in
        1) run_all; pause ;;
        2) step vnc; pause ;;
        3) step ssh_user; pause ;;
        4) step backup; pause ;;
        5) step bootscreen; pause ;;
        6) step updater; pause ;;
        7) ask_reboot ;;
        0|"")
            if [ "$NEED_REBOOT" -eq 1 ]; then
                echo "Einige Änderungen werden erst nach einem Neustart aktiv."
                ask_reboot
            fi
            echo "Beendet."
            exit 0
            ;;
        *) ;;
    esac
done
