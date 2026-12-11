# Hinweise für Claude

Raspberry-Pi-Einrichtung (install.sh) mit Tools unter /opt/ewp. Muss auf **Buster** (Python 3.7, dhcpcd, /boot)
und **Bookworm/Trixie** (NetworkManager, /boot/firmware, Wayland) laufen – Änderungen immer auf beide prüfen.

## Bei jeder Änderung

1. **Backup der vorherigen Version**: alle Dateien des aktuellen Stands (ohne `backups/`) nach
   `backups/v<alte Version>/` kopieren, bevor etwas geändert wird.
2. **Version hochsetzen**, sonst erkennt der Updater das Update nicht:
   - `version.xml` → `<version>` (maßgeblich für den Updater)
   - `install.sh` → `SETUP_VERSION` (Ersatzwert, gleich halten)
   - `CHANGELOG.md` → neuer Eintrag mit Datum
   - bei geänderten Tools zusätzlich deren `APP_VERSION` (z. B. `usb_backup.py`, `ewp_updater.py`,
     `usb_eth_reconnect.py`) und den Abschnitt im CHANGELOG
3. **Pushen und immer einen Pull Request nach `main` erstellen** (der Installer und der Updater lesen von `main`).

`EWP_PROJEKT_ANLEITUNG.md` beschreibt, wie Projekte für den Updater gebaut werden. Ändert sich am Updater
etwas, das Projekte betrifft (Befehl, Version, apps/*.conf, Autostart), diese Datei mit anpassen.

`EWP_PROJEKT_ANLEITUNG.md` beschreibt, wie neue Projekte für den Updater gebaut werden. Ändert sich am
Updater etwas, das Projekte betrifft (Befehl, Version, apps/*.conf, Autostart, Verknüpfung), diese Datei mit
anpassen. Sie wird nicht in die Projekt-Repos kopiert.
