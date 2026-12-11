#!/bin/bash
# ============================================================
#  USB/ETH Reconnect - Ethernet und USB ohne Neustart zurückholen
#  (vor allem für den Raspberry Pi 3B+, dessen LAN-Chip am USB hängt)
#
#  Aufruf:  sudo /opt/ewp/usb_eth_reconnect.sh [schnittstelle]   (Standard: eth0)
#  Wird normalerweise von usb_eth_reconnect.py (Desktop-Symbol) gestartet.
#
#  Stufen:
#    1  Netzwerkanschluss aus- und wieder einschalten
#    2  LAN-Chip neu anmelden            (nur wenn noch kein Link)
#    3  alle USB-Geräte neu anmelden     (wie Aus- und Einstecken, immer)
#    4  kompletten USB-Bus neu anmelden  (nur wenn immer noch kein Link)
#    5  Netzwerk neu verbinden (dhcpcd bzw. NetworkManager)
#
#  Steuerzeilen für die Oberfläche:
#    @@STAGE <nr> <text>
#    @@RESULT ok|nolink
#  Version: siehe CHANGELOG.md (USB/ETH Reconnect)
# ============================================================

IF="${1:-eth0}"
USB="/sys/bus/usb/devices"

if [ "$(id -u)" -ne 0 ]; then
    echo "Dieses Skript braucht Root-Rechte: sudo $0" >&2
    exit 1
fi

exec 9> /run/ewp-usb-eth-reconnect.lock
if ! flock -n 9; then
    echo "USB/ETH Reconnect läuft bereits."
    exit 3
fi

stage() { echo "@@STAGE $1 $2"; echo "==> $2"; }

has_link() { [ "$(cat "/sys/class/net/$IF/carrier" 2>/dev/null)" = "1" ]; }

# Bis zu $1 Sekunden auf Schnittstelle + Link warten
wait_link() {
    for _ in $(seq 1 "$1"); do
        if [ -e "/sys/class/net/$IF" ]; then
            ip link set "$IF" up 2>/dev/null
            has_link && return 0
        fi
        sleep 1
    done
    return 1
}

# USB-Gerät abmelden und wieder anmelden (wirkt wie Aus- und Einstecken)
usb_cycle() {
    [ -w "$1/authorized" ] || return 1
    echo "    $(basename "$1"): $(cat "$1/product" 2>/dev/null || echo "$(cat "$1/idVendor"):$(cat "$1/idProduct")")"
    echo 0 > "$1/authorized" 2>/dev/null || return 1
    sleep 2
    echo 1 > "$1/authorized" 2>/dev/null
}

# Pfad des LAN-Chips (Pi 3B+: 0424:7800, Pi 1-3B: 0424:ec00)
lan_chip() {
    local d
    for d in "$USB"/*; do
        [ -f "$d/idVendor" ] || continue
        case "$(cat "$d/idVendor"):$(cat "$d/idProduct")" in
            0424:7800|0424:ec00) echo "$d"; return 0 ;;
        esac
    done
    return 1
}

# Läuft das System (/ oder /boot) von einem USB-Laufwerk? Dann darf USB nicht zurückgesetzt werden.
on_usb_disk() {   # $1 = Einhängepunkt
    local mm src dev
    mountpoint -q "$1" 2>/dev/null || return 1
    mm="$(mountpoint -d "$1" 2>/dev/null)"
    if [ -n "$mm" ] && [ -e "/sys/dev/block/$mm" ]; then
        readlink -f "/sys/dev/block/$mm" | grep -q '/usb[0-9]'
        return $?
    fi
    # z. B. Overlay-Dateisystem: Laufwerk aus root= in der cmdline bestimmen
    src="$(tr ' ' '\n' < /proc/cmdline | sed -n 's/^root=//p' | tail -n 1)"
    case "$src" in
        PARTUUID=*|UUID=*) dev="$(blkid -l -o device -t "$src" 2>/dev/null)" ;;
        /dev/*)            dev="$src" ;;
    esac
    [ -n "$dev" ] && [ -e "$dev" ] || return 1
    readlink -f "/sys/class/block/$(basename "$(readlink -f "$dev")")" | grep -q '/usb[0-9]'
}

system_on_usb() {
    on_usb_disk / || on_usb_disk /boot || on_usb_disk /boot/firmware
}

echo "USB/ETH Reconnect - Schnittstelle $IF"
sync

USB_OK=1
if system_on_usb; then
    USB_OK=0
    echo "    Das System läuft von einem USB-Laufwerk - USB wird NICHT zurückgesetzt."
fi

# --- Stufe 1 ------------------------------------------------
stage 1 "Netzwerkanschluss $IF neu starten"
if [ -e "/sys/class/net/$IF" ]; then
    ip link set "$IF" down 2>/dev/null
    sleep 1
    ip link set "$IF" up 2>/dev/null
    command -v ethtool >/dev/null 2>&1 && ethtool -r "$IF" >/dev/null 2>&1
    wait_link 6 && echo "    Link ist da."
else
    echo "    $IF ist gerade nicht vorhanden."
fi

if [ "$USB_OK" -eq 1 ]; then
    # --- Stufe 2 --------------------------------------------
    if ! has_link; then
        LAN="$(lan_chip)"
        if [ -n "$LAN" ]; then
            stage 2 "LAN-Chip neu anmelden"
            usb_cycle "$LAN"
            wait_link 12 && echo "    Link ist da."
        fi
    fi

    # --- Stufe 3 --------------------------------------------
    stage 3 "Alle USB-Geräte neu anmelden"
    for d in "$USB"/[0-9]*-[0-9]*; do
        n="$(basename "$d")"
        case "$n" in *.*|*:*) continue ;; esac     # nur die oberste Ebene (Hub)
        usb_cycle "$d"
    done
    sleep 3
    wait_link 15 && echo "    Link ist da."

    # --- Stufe 4 --------------------------------------------
    if ! has_link; then
        stage 4 "Kompletten USB-Bus neu anmelden"
        for d in "$USB"/usb*; do
            usb_cycle "$d"
        done
        sleep 3
        wait_link 20 && echo "    Link ist da."
    fi
fi

# --- Stufe 5 ------------------------------------------------
stage 5 "Netzwerk neu verbinden"
if systemctl is-active --quiet NetworkManager 2>/dev/null; then
    nmcli device connect "$IF" >/dev/null 2>&1 || true
elif systemctl is-active --quiet dhcpcd 2>/dev/null; then
    dhcpcd -n "$IF" >/dev/null 2>&1 || systemctl restart dhcpcd
fi
if has_link; then
    for _ in $(seq 1 12); do
        ip -4 -o addr show dev "$IF" 2>/dev/null | grep -q inet && break
        sleep 1
    done
fi

echo ""
if has_link; then
    echo "Ethernet ist verbunden: $(ip -4 -o addr show dev "$IF" 2>/dev/null | awk '{print $4}' | head -n 1)"
    echo "@@RESULT ok"
else
    echo "Kein Link auf $IF - Kabel und Gegenstelle (PC/Router) prüfen, sonst neu starten."
    echo "@@RESULT nolink"
fi
exit 0
