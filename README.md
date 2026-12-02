# EWP Touch – Raspberry Pi Einrichtung

Einrichtung mit einem Befehl:

```bash
curl -sSL https://raw.githubusercontent.com/EduardTele/setup_ewp_rpi/main/install.sh | sudo bash
```

Das Skript erledigt:

- **VNC-Server** und **SSH** aktivieren
- Benutzer **pi** mit Passwort **pi** (wird angelegt, falls er fehlt)
- **USB-Backup**: lädt die RonR image-utils und legt das Symbol „USB-Backup“ auf den Desktop und ins Startmenü
- **Bootscreen**: eigenes Startbild (`bootup.png`) beim Hochfahren

Unterstützt Raspberry Pi OS Buster, Bullseye, Bookworm und Trixie. Vor jeder Änderung an `cmdline.txt` wird ein Backup angelegt.
