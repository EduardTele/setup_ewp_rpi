#!/bin/bash
# ============================================================
#  Raspberry Pi Einrichtung
#  curl -sSL https://raw.githubusercontent.com/EduardTele/setup_ewp_rpi/main/install.sh | bash
# ============================================================

SETUP_VERSION="1.7.0"   # Ersatzwert - maßgeblich ist version.xml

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
    [eth_on]="Ethernet-SSH-Offline-Fix aktivieren"
    [eth_off]="Ethernet-SSH-Offline-Fix deaktivieren"
    [eth_status]="Ethernet-SSH-Offline-Fix: Status"
    [eee_on]="EEE abschalten (dtparam=eee=off eintragen)"
    [eee_off]="EEE wieder einschalten (Eintrag entfernen)"
    [eee_status]="EEE: Status"
)

# Ethernet-SSH-Offline-Fix (NetworkManager, Bookworm/Trixie)
ETH_PROFILE="ewp-ethernet-linklocal"
ETH_CONF="/etc/NetworkManager/conf.d/ewp-no-auto-default.conf"
EEE_LINE="dtparam=eee=off"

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
    apt_install curl python3-tk lxterminal dialog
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
    echo "    Fix aktiv. Erreichbar per Kabel über: ssh pi@raspberrypi.local"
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

do_eth_status() {
    local p=0 c=0 dev
    if command -v nmcli >/dev/null 2>&1 && [ -n "$(eth_profile_uuids)" ]; then p=1; fi
    [ -f "$ETH_CONF" ] && c=1
    if [ "$p" -eq 1 ] && [ "$c" -eq 1 ]; then
        echo "Status: AKTIV"
    elif [ "$p" -eq 1 ] || [ "$c" -eq 1 ]; then
        echo "Status: TEILWEISE aktiv - bitte erneut aktivieren oder deaktivieren"
    else
        echo "Status: NICHT aktiv"
    fi
    echo "  Profil ${ETH_PROFILE}: $([ "$p" -eq 1 ] && echo vorhanden || echo fehlt)"
    if [ "$p" -eq 1 ]; then
        dev="$(nmcli -g GENERAL.DEVICES con show "$ETH_PROFILE" 2>/dev/null)"
        echo "    gerade aktiv auf: ${dev:-keiner Schnittstelle (kein Kabel?)}"
    fi
    echo "  ${ETH_CONF}: $([ "$c" -eq 1 ] && echo vorhanden || echo fehlt)"
    echo "  NetworkManager: $(nm_running && echo läuft || echo läuft nicht)"
    echo ""
    echo "=== nmcli device status ==="
    if command -v nmcli >/dev/null 2>&1 && nm_running; then
        nmcli device status
    else
        echo "(nicht verfügbar)"
    fi
    echo ""
    echo "=== IPv4-Adressen der Ethernet-Schnittstellen ==="
    local devs=""
    if command -v nmcli >/dev/null 2>&1 && nm_running; then
        devs="$(nmcli -g DEVICE,TYPE device status 2>/dev/null | awk -F: '$2=="ethernet" {print $1}')"
    fi
    [ -n "$devs" ] || devs="$(ls /sys/class/net | grep -E '^(eth|en)')"
    for dev in $devs; do
        a="$(ip -4 -o addr show dev "$dev" 2>/dev/null | awk '{print $4}' | paste -sd ' ' -)"
        echo "  ${dev}: ${a:-keine IPv4-Adresse}"
    done
    [ -n "$devs" ] || echo "  keine Ethernet-Schnittstelle gefunden"
    return 0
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

do_eee_status() {
    if eee_present; then
        echo "Status: EEE ist ABGESCHALTET (${EEE_LINE} in ${CONFIG})"
    else
        echo "Status: EEE ist NICHT abgeschaltet (Standard)"
    fi
    echo "  Modell: $( { tr -d '\0' < /proc/device-tree/model; } 2>/dev/null || echo unbekannt)"
    if command -v ethtool >/dev/null 2>&1; then
        local dev
        for dev in $(ls /sys/class/net | grep -E '^(eth|en)'); do
            echo ""
            echo "=== ethtool --show-eee ${dev} ==="
            ethtool --show-eee "$dev" 2>&1 | head -n 6
        done
    fi
    echo ""
    echo "Änderungen am EEE wirken erst nach einem Neustart."
    return 0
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

# Maßgebliche Versionsnummer steht in version.xml im Repo
REPO_VERSION="$(curl -fsSL "${RAW}/version.xml?nocache=$(date +%s%N)" 2>/dev/null \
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

# Schritt ohne Eintrag in die Statusliste (z. B. Statusanzeige, Ethernet-Fix)
step_quiet() {
    "${AS_ROOT[@]}" bash "$SELF_FILE" --do "$1" "$MENU_TMP" < /dev/null
}

# Zusatzoptionen für "Alles einrichten" (eth_on, eee_on) - am Ende ausgeführt,
# damit der Neustart von NetworkManager die anderen Schritte nicht stört
EXTRA_STEPS=()
[ "${EWP_ETH_FIX:-0}" = "1" ] && EXTRA_STEPS+=(eth_on)
[ "${EWP_EEE_OFF:-0}" = "1" ] && EXTRA_STEPS+=(eee_on)

all_steps() {
    local failed=0
    for m in "${MODULES[@]}" "${EXTRA_STEPS[@]}"; do
        step "$m" || failed=1
    done
    echo ""
    echo "=== Zusammenfassung ==="
    for m in "${MODULES[@]}" "${EXTRA_STEPS[@]}"; do
        printf "  %-46s %s\n" "${TITLES[$m]}" "$(get_status "$m")"
    done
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

ui_yesno() {   # ui_yesno "Text" -> 0 = Ja, 1 = Nein
    case "$UI" in
        dialog)   dialog --title "$TITLE" --yes-label "Ja" --no-label "Nein" --yesno "$1" 9 64 < /dev/tty > /dev/tty 2>&1 ;;
        whiptail) whiptail --title "$TITLE" --yes-button "Ja" --no-button "Nein" --yesno "$1" 9 64 < /dev/tty > /dev/tty 2>&1 ;;
        *)        local a; read -r -p "$1 [J/n] " a < /dev/tty || a="j"; [[ ! "$a" =~ ^[nN] ]] ;;
    esac
}

ui_msg() {
    case "$UI" in
        dialog)   dialog --title "$TITLE" --msgbox "$1" 10 64 < /dev/tty > /dev/tty 2>&1 ;;
        whiptail) whiptail --title "$TITLE" --msgbox "$1" 10 64 < /dev/tty > /dev/tty 2>&1 ;;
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

# Untermenü: gibt den gewählten Eintrag aus, "" bei "Zurück"
ui_submenu() {   # ui_submenu "Text" "Vorauswahl" tag1 item1 ...
    local text="$1" def="$2"; shift 2
    local d=()
    [ -n "$def" ] && d=(--default-item "$def")
    case "$UI" in
        dialog)
            dialog --title "$TITLE" --ok-label "Auswählen" --cancel-label "Zurück" "${d[@]}" \
                --menu "$text" 22 78 5 "$@" 3>&1 1>&2 2>&3 < /dev/tty || echo "" ;;
        whiptail)
            whiptail --title "$TITLE" --ok-button "Auswählen" --cancel-button "Zurück" "${d[@]}" \
                --menu "$text" 22 78 5 "$@" 3>&1 1>&2 2>&3 < /dev/tty || echo "" ;;
        *)
            {
                echo ""
                echo -e "$text"
                echo ""
                while [ $# -gt 0 ]; do printf "  %s) %s\n" "$1" "$2"; shift 2; done
                echo ""
            } >&2
            local c
            read -r -p "Auswahl: " c < /dev/tty || c=""
            echo "$c" ;;
    esac
}

network_warning() {
    if [ -n "${SSH_CONNECTION:-}" ]; then
        ui_yesno "Du bist gerade per SSH verbunden.\n\nNetworkManager wird gleich neu gestartet - die SSH-Verbindung\nkann dabei kurz abreißen. Verbinde dich danach einfach neu:\n    ssh pi@raspberrypi.local\n\nFortfahren?"
    else
        ui_yesno "NetworkManager wird gleich neu gestartet.\nNetzwerkverbindungen sind dabei kurz unterbrochen.\n\nFortfahren?"
    fi
}

eth_menu() {
    local c def="" st
    while true; do
        case "$(eth_state)" in
            aktiv) st="AKTIV" ;; teilweise) st="TEILWEISE aktiv" ;; *) st="nicht aktiv" ;;
        esac
        c="$(ui_submenu "Ethernet-SSH-Offline-Fix  -  Status: ${st}\n\nFür den Pi direkt per Kabel am PC (ohne Router): Ethernet nutzt\nLink-Local-Adressen (169.254.x.x / fe80::) statt DHCP, die SSH-Verbindung\nüber raspberrypi.local bricht nicht mehr ab.\n\nACHTUNG: Solange der Fix aktiv ist, bekommt der Pi per Kabel am Router\nKEINE IP-Adresse. WLAN funktioniert normal weiter." "$def" \
            "1" "Aktivieren" \
            "2" "Deaktivieren" \
            "3" "Status anzeigen" \
            "0" "Zurück")"
        def="$c"
        case "$c" in
            1)  if ! systemctl is-active --quiet NetworkManager 2>/dev/null; then
                    ui_msg "NetworkManager läuft auf diesem System nicht\n(z. B. Buster mit dhcpcd). Der Fix ist für Bookworm/Trixie gedacht."
                elif network_warning; then
                    run_box "${TITLES[eth_on]}" step_quiet eth_on
                fi ;;
            2)  network_warning && run_box "${TITLES[eth_off]}" step_quiet eth_off ;;
            3)  run_box "${TITLES[eth_status]}" step_quiet eth_status ;;
            *)  return ;;
        esac
    done
}

eee_menu() {
    local c def="" st
    while true; do
        [ "$(eee_state)" = "aktiv" ] && st="EEE ist ABGESCHALTET" || st="EEE ist eingeschaltet (Standard)"
        c="$(ui_submenu "EEE abschalten  -  Status: ${st}\n\nBeim Pi 3B+ (Netzwerkchip lan78xx) kann \"Energy Efficient Ethernet\"\nzu Verbindungsabbrüchen führen. Aktivieren trägt dtparam=eee=off in\ndie config.txt ein.\n\nÄnderungen wirken erst nach einem Neustart." "$def" \
            "1" "Aktivieren (EEE abschalten)" \
            "2" "Deaktivieren (EEE wieder einschalten)" \
            "3" "Status anzeigen" \
            "0" "Zurück")"
        def="$c"
        case "$c" in
            1|2) local s=eee_on; [ "$c" = "2" ] && s=eee_off
                 if run_box "${TITLES[$s]}" step "$s" && \
                    ui_yesno "Die Änderung wirkt erst nach einem Neustart.\n\nJetzt neu starten?"; then
                     do_reboot
                 fi ;;
            3)   run_box "${TITLES[eee_status]}" step_quiet eee_status ;;
            *)   return ;;
        esac
    done
}

# Zusatzoptionen für "Alles einrichten" wählen (setzt EXTRA_STEPS). 1 = Zurück
choose_extras() {
    local items=() res x
    EXTRA_STEPS=()
    if systemctl is-active --quiet NetworkManager 2>/dev/null; then
        items+=("eth" "Ethernet-SSH-Offline-Fix (Pi direkt am PC)" "off")
    fi
    items+=("eee" "EEE abschalten (Pi 3B+, Netzwerkabbrüche)" "off")
    local text="Zusätzliche Optionen für \"Alles einrichten\" (antippen zum An-/Abwählen).\n\nHinweis: Mit dem Ethernet-Fix bekommt der Pi per Kabel am Router\nKEINE IP-Adresse mehr (WLAN funktioniert weiter)."
    case "$UI" in
        dialog)
            res="$(dialog --title "$TITLE" --ok-label "Weiter" --cancel-label "Zurück" \
                --checklist "$text" 16 74 3 "${items[@]}" 3>&1 1>&2 2>&3 < /dev/tty)" || return 1 ;;
        whiptail)
            res="$(whiptail --title "$TITLE" --ok-button "Weiter" --cancel-button "Zurück" \
                --checklist "$text" 16 74 3 "${items[@]}" 3>&1 1>&2 2>&3 < /dev/tty)" || return 1 ;;
        *)
            local a
            if [ "${items[0]}" = "eth" ]; then
                read -r -p "Ethernet-SSH-Offline-Fix mit einrichten? [j/N] " a < /dev/tty || a=""
                [[ "$a" =~ ^[jJyY] ]] && res="$res eth"
            fi
            read -r -p "EEE abschalten (Pi 3B+)? [j/N] " a < /dev/tty || a=""
            [[ "$a" =~ ^[jJyY] ]] && res="$res eee" ;;
    esac
    for x in ${res//\"/}; do
        case "$x" in
            eth) EXTRA_STEPS+=(eth_on) ;;
            eee) EXTRA_STEPS+=(eee_on) ;;
        esac
    done
    if [[ " ${EXTRA_STEPS[*]} " == *" eth_on "* ]]; then
        network_warning || return 1
    fi
    return 0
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
    choose_extras || return 0
    if run_box "Alles einrichten" all_steps; then
        if [ "$UI" = "dialog" ]; then
            # Neustart nach 10 s, mit Knopf zum Abbrechen
            if dialog --title "$TITLE" --ok-label "Jetzt neu starten" --cancel-label "Nicht neu starten" \
                    --pause "Alles eingerichtet.\n\nDer Pi startet in 10 Sekunden neu." 12 60 10 < /dev/tty > /dev/tty 2>&1; then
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
        "1" "Alles einrichten (danach Neustart)"
        "2" "$(label vnc)"
        "3" "$(label ssh_user)"
        "4" "$(label backup)"
        "5" "$(label bootscreen)"
        "6" "$(label updater)"
        "7" "Ethernet-SSH-Offline-Fix  [$(eth_state)]"
        "8" "EEE abschalten  [$(eee_state)]"
        "9" "Neustart"
        "0" "Beenden"
    )
    local def=()
    [ -n "$LAST_CHOICE" ] && def=(--default-item "$LAST_CHOICE")
    case "$UI" in
        dialog)
            dialog --title "$TITLE" --ok-label "Auswählen" --cancel-label "Beenden" "${def[@]}" \
                --menu "$text" 22 74 10 "${items[@]}" 3>&1 1>&2 2>&3 < /dev/tty || echo "0" ;;
        whiptail)
            whiptail --title "$TITLE" --ok-button "Auswählen" --cancel-button "Beenden" "${def[@]}" \
                --menu "$text" 22 74 10 "${items[@]}" 3>&1 1>&2 2>&3 < /dev/tty || echo "0" ;;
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
        7) eth_menu ;;
        8) eee_menu ;;
        9) ask_reboot ;;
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
