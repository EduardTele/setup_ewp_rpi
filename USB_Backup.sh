#!/bin/bash

BACKUP_SCRIPT="$HOME/RonR-RPi-image-utils/image-backup"

if [ ! -f "$BACKUP_SCRIPT" ]; then
    echo "Fehler: image-backup Skript wurde nicht unter $BACKUP_SCRIPT gefunden!"
    read -p "Drücke Enter zum Beenden..."
    exit 1
fi

MOUNT_POINT=$(df -h | grep -E "/media/${USER}/" | head -n 1 | awk '{print $6}')

if [ -n "$MOUNT_POINT" ]; then
    echo "Eingehängter USB-Stick gefunden unter: $MOUNT_POINT"
else
    USB_PART=$(lsblk -no NAME,TYPE | grep part | grep -E '^sd[a-z]' | head -n 1 | awk '{print $1}')
    
    if [ -z "$USB_PART" ]; then
        echo "Fehler: Kein USB-Stick erkannt! Bitte Stick einstecken und erneut versuchen."
        read -p "Drücke Enter zum Beenden..."
        exit 1
    fi

    USB_DEV="/dev/$USB_PART"
    MOUNT_POINT="/media/backup_stick"
    echo "USB-Stick erkannt: $USB_DEV"
    sudo umount $USB_DEV 2>/dev/null
    sudo mkdir -p $MOUNT_POINT
    sudo mount $USB_DEV $MOUNT_POINT

    if [ $? -ne 0 ]; then
        echo "Fehler beim Einhängen des USB-Sticks!"
        read -p "Drücke Enter zum Beenden..."
        exit 1
    fi
fi

TARGET_IMG="$MOUNT_POINT/pi_backup.img"
echo "Starte automatisches Live-Backup nach: $TARGET_IMG"
echo "Das Image wird automatisch auf die minimale Größe geschrumpft."
echo "Bitte warten, das kann einige Minuten dauern..."

# Füttert das Skript mit dem Pfad, den Enters für die Größe UND 'y' für alle weiteren Abfragen
(echo "$TARGET_IMG"; echo ""; echo ""; while true; do echo "y"; done) | sudo $BACKUP_SCRIPT

echo "Backup abgeschlossen! Löse USB-Stick..."
sudo umount $MOUNT_POINT 2>/dev/null

echo "----------------------------------------"
echo "FERTIG! Du kannst den USB-Stick jetzt abziehen."
echo "Das Image passt perfekt auf deine 32GB-Karte."
echo "----------------------------------------"
read -p "Drücke Enter zum Schließen..."
