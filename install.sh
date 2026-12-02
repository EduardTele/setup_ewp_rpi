#!/bin/bash
# ============================================================
#  EWP Touch - Grundeinrichtung für den Raspberry Pi
#  Aufruf:
#  curl -sSL https://raw.githubusercontent.com/EduardTele/setup_ewp_rpi/main/install.sh | sudo bash
#
#  - VNC-Server aktivieren
#  - USB-Backup (RonR image-utils) + Desktop-Symbol
#  - Eigener Bootscreen (Plymouth)
#  Unterstützt: Buster, Bullseye, Bookworm, Trixie
# ============================================================
set -e

GITHUB_USER="EduardTele"
REPO="setup_ewp_rpi"
BRANCH="main"
RAW="https://raw.githubusercontent.com/${GITHUB_USER}/${REPO}/${BRANCH}"

APP_DIR="/opt/ewp"
THEME_DIR="/usr/share/plymouth/themes/ewp"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

info() { echo ">>> $*"; }
warn() { echo "    WARNUNG: $*"; }

echo "=== EWP Touch Einrichtung ==="

# --- Root-Check ---
if [ "$EUID" -ne 0 ]; then
    echo "FEHLER: Bitte mit sudo ausführen."
    exit 1
fi

# --- Desktop-Benutzer ermitteln (der, der sudo aufgerufen hat) ---
TARGET_USER="${SUDO_USER:-}"
if [ -z "$TARGET_USER" ] || [ "$TARGET_USER" = "root" ]; then
    TARGET_USER="$(getent passwd 1000 | cut -d: -f1)"
fi
if [ -z "$TARGET_USER" ]; then
    echo "FEHLER: Kein normaler Benutzer gefunden."
    exit 1
fi
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
as_user() { sudo -u "$TARGET_USER" -H "$@"; }

# --- System erkennen ---
. /etc/os-release
CODENAME="${VERSION_CODENAME:-unknown}"
if [ -d /boot/firmware ] && [ -f /boot/firmware/config.txt ]; then
    BOOT_DIR="/boot/firmware"
else
    BOOT_DIR="/boot"
fi
CONFIG="${BOOT_DIR}/config.txt"
CMDLINE="${BOOT_DIR}/cmdline.txt"

echo "System:   ${PRETTY_NAME}"
echo "Codename: ${CODENAME}"
echo "Benutzer: ${TARGET_USER} (${TARGET_HOME})"
echo "Boot:     ${BOOT_DIR}"
echo ""

if ! curl -fsS --max-time 15 -o /dev/null "${RAW}/install.sh"; then
    echo "FEHLER: Keine Verbindung zu GitHub. Ist der Pi online?"
    exit 1
fi

# ============================================================
# 1. Paketquellen + Pakete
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
apt_update() {
    apt-get update --allow-releaseinfo-change 2>/dev/null || apt-get update
}

info "[1/6] Paketquellen und Pakete..."
case "$CODENAME" in
    stretch|buster) fix_legacy_sources ;;
esac
if ! apt_update; then
    fix_legacy_sources
    apt_update || warn "apt-get update meldet Fehler, versuche trotzdem weiter."
fi
apt-get install -y git curl plymouth plymouth-themes parted rsync gdisk python3-tk udisks2 || \
    warn "Nicht alle Pakete konnten installiert werden."

# ============================================================
# 2. Dateien von GitHub holen
# ============================================================
info "[2/6] Lade Dateien von GitHub..."
for f in usb_backup.py backup-icon.png bootup.png; do
    curl -fsSL "${RAW}/${f}" -o "${TMP_DIR}/${f}"
done
sed -i 's/\r$//' "${TMP_DIR}/usb_backup.py"

mkdir -p "$APP_DIR"
cp "${TMP_DIR}/usb_backup.py"   "${APP_DIR}/usb_backup.py"
rm -f "${APP_DIR}/USB_Backup.sh"
cp "${TMP_DIR}/backup-icon.png" "${APP_DIR}/backup-icon.png"
chmod 755 "${APP_DIR}/usb_backup.py"
chmod 644 "${APP_DIR}/backup-icon.png"

# ============================================================
# 3. VNC-Server aktivieren
# ============================================================
info "[3/6] Aktiviere VNC-Server..."
if command -v raspi-config >/dev/null 2>&1; then
    if raspi-config nonint do_vnc 0; then
        echo "    VNC aktiviert."
    else
        warn "VNC konnte nicht aktiviert werden (Desktop installiert?)."
    fi
else
    warn "raspi-config nicht gefunden - VNC übersprungen."
fi

# ============================================================
# 3b. SSH aktivieren + Benutzer pi / Passwort pi
# ============================================================
info "[4/6] Aktiviere SSH und setze Benutzer pi..."
if command -v raspi-config >/dev/null 2>&1; then
    raspi-config nonint do_ssh 0 && echo "    SSH aktiviert." || warn "SSH über raspi-config fehlgeschlagen."
else
    systemctl enable --now ssh 2>/dev/null && echo "    SSH aktiviert." || warn "SSH konnte nicht aktiviert werden."
fi

if ! id pi >/dev/null 2>&1; then
    echo "    Benutzer pi existiert nicht - lege ihn an."
    useradd -m -s /bin/bash pi
    # Gleiche Gruppen wie der bisherige Benutzer (sudo, gpio, i2c, video, ...)
    GROUPS_OF_USER="$(id -nG "$TARGET_USER" | tr ' ' '\n' | grep -vx "$TARGET_USER" | paste -sd, -)"
    [ -n "$GROUPS_OF_USER" ] && usermod -aG "$GROUPS_OF_USER" pi
    usermod -aG sudo pi
    echo "pi ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/010_pi-nopasswd
    chmod 440 /etc/sudoers.d/010_pi-nopasswd
fi
echo "pi:pi" | chpasswd
echo "    Passwort für pi gesetzt."

# ============================================================
# 4. USB-Backup: RonR image-utils + Desktop-Symbol
# ============================================================
info "[5/6] Richte USB-Backup ein..."
RONR_DIR="${TARGET_HOME}/RonR-RPi-image-utils"
if [ -d "${RONR_DIR}/.git" ]; then
    as_user git -C "$RONR_DIR" pull --ff-only || warn "RonR image-utils konnten nicht aktualisiert werden."
else
    rm -rf "$RONR_DIR"
    as_user git clone --depth 1 https://github.com/seamusdemora/RonR-RPi-image-utils.git "$RONR_DIR"
fi
chmod +x "${RONR_DIR}"/image-* 2>/dev/null || true

# Desktop-Ordner (heißt je nach Sprache "Desktop" oder "Schreibtisch")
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

# Zusätzlich ins Startmenü
cp "$LAUNCHER" /usr/share/applications/ewp-usb-backup.desktop
chmod 644 /usr/share/applications/ewp-usb-backup.desktop

# Doppelklick ohne Rückfrage "Ausführen?" (pcmanfm)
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
echo "    Symbol angelegt: ${LAUNCHER}"

# ============================================================
# 5. Bootscreen (Plymouth-Theme "ewp")
# ============================================================
info "[6/6] Richte Bootscreen ein..."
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

# Theme als Standard setzen
mkdir -p /etc/plymouth
printf '[Daemon]\nTheme=ewp\nShowDelay=0\n' > /etc/plymouth/plymouthd.conf
if command -v plymouth-set-default-theme >/dev/null 2>&1; then
    plymouth-set-default-theme ewp || true
fi

# cmdline.txt: Splash einschalten, Textausgabe und Cursor ausblenden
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

# Regenbogen-Bild der Firmware abschalten
if [ -f "$CONFIG" ] && ! grep -q "^disable_splash=1" "$CONFIG"; then
    echo "disable_splash=1" >> "$CONFIG"
    echo "    disable_splash=1 in ${CONFIG} eingetragen."
fi

# Nur wenn das System eine initramfs nutzt (z. B. Trixie), diese neu bauen
if ls "${BOOT_DIR}"/initramfs* >/dev/null 2>&1 && command -v update-initramfs >/dev/null 2>&1; then
    echo "    Baue initramfs neu (kann etwas dauern)..."
    update-initramfs -u || warn "initramfs konnte nicht neu gebaut werden."
fi

echo ""
echo "=== Einrichtung abgeschlossen! ==="
echo "VNC + SSH: aktiv (nach Neustart)"
echo "Login:     Benutzer pi / Passwort pi"
echo "Backup:    Symbol 'USB-Backup' auf dem Desktop"
echo "Bootscreen: EWP Touch"
echo ""

ANSWER="j"
if [ -e /dev/tty ]; then
    read -r -p "Jetzt neu starten? [J/n] " ANSWER < /dev/tty || ANSWER="j"
fi
case "$ANSWER" in
    n|N) echo "Bitte später manuell neu starten: sudo reboot" ;;
    *)   echo "Starte neu..."; reboot ;;
esac
