# Changelog

## Setup (`install.sh`)

### 1.13.2 – 11.12.2026
- `EWP_PROJEKT_ANLEITUNG.md`: neue Pflicht-Regel 12 – jedes Projekt (auch neue) muss sich auch
  **ohne Updater vom USB-Stick** installieren lassen: ZIP entpacken, auf den Stick, am Pi
  `installieren.desktop` doppelklicken → „Ausführen“ oder „Im Terminal ausführen“
- `install.sh`-Vorlage: installiert aus dem Ordner neben sich (Stick), öffnet sich ohne Terminal
  selbst in einem Terminalfenster, wartet am Ende auf Enter, ältere Version nur nach Rückfrage,
  überschreibt sich nicht mehr während der Ausführung; `ICON` für die Desktop-Verknüpfung
- Neue Vorlagen `installieren.desktop` und README-Abschnitt; Prüfliste und `CLAUDE.md`-Vorlage ergänzt

### 1.13.1 – 11.12.2026
- `EWP_PROJEKT_ANLEITUNG.md` überarbeitet: gehört nur in dieses Repo (nicht in die Projekt-Repos),
  die `CLAUDE.md`-Vorlage enthält die wichtigsten Regeln jetzt direkt

### 1.13.0 – 11.12.2026
- Updater 1.6.0
- `EWP_PROJEKT_ANLEITUNG.md`: Anleitung für KIs, wie ein Projekt updater-fähig gebaut wird
  (Installer-Vorlage, Startskript, Versionierung, Autostart, Verknüpfung)

### 1.12.0 – 11.12.2026
- Updater 1.5.0 (Autostart-Schalter)

### 1.11.1 – 11.12.2026
- Updater 1.4.1 (USB-Stick-Erkennung für GitUSB)

### 1.11.0 – 10.12.2026
- Updater-Installation installiert zusätzlich `openssl` (für den GitUSB-Schlüssel)
- Updater 1.4.0 mit GitUSB

### 1.10.0 – 10.12.2026
- Neues Tool „USB/ETH Reconnect“ (Menüpunkt 7, auch in „Alles einrichten“) mit Desktop-Symbol
- Netzwerk-Fix und Namensschutz sind jetzt Punkt 8 und 9, Neustart Punkt 10

### 1.9.1 – 03.12.2026
- „Alles einrichten“ ist eine Schnelleinrichtung: keine Rückfragen mehr, Netzwerk-Fix und
  Namensschutz werden direkt mit eingeschaltet, danach Neustart
- Dabei kein separater NetworkManager-Neustart mehr (SSH reißt nicht mitten im Durchlauf ab)
- Updater 1.3.1: Übersicht zeigt nur Titel und Version, den Befehl nur noch in den Einstellungen

### 1.9.0 – 03.12.2026
- Neuer Menüpunkt „Namensschutz“ (an/aus, mit Status): `<hostname>.local` nur über Ethernet,
  nie über WLAN; Avahi benennt sich nie mehr dauerhaft in `…-2.local` um
  - WLAN-Schnittstellen per `deny-interfaces` in avahi-daemon.conf ausgeschlossen (mit Sicherung),
    später eingesteckte USB-WLAN-Sticks werden automatisch nachgetragen
  - Namens-Wächter (systemd-Timer, jede Minute) startet Avahi bei falschem Namen neu, protokolliert per logger
  - Hostname beim Einschalten optional änderbar, beim Ausschalten wird nur gefragt, ob er zurück soll
  - gleich auf Buster (dhcpcd) und Bookworm/Trixie (NetworkManager), unabhängig vom Netzwerk-Fix
- „Alles einrichten“ schaltet Netzwerk-Fix und Namensschutz zusammen ein

### 1.8.0 – 03.12.2026
- Ethernet-Fix und EEE zu einem Schalter „Netzwerk-Fix“ (an/aus) zusammengefasst
- „Alles einrichten“ schaltet den Netzwerk-Fix automatisch mit ein
- Frage-Fenster passen ihre Größe dem Text an

### 1.7.0 – 03.12.2026
- Neuer Menüpunkt „Ethernet-SSH-Offline-Fix“ (Aktivieren, Deaktivieren, Status)
- Neuer Menüpunkt „EEE abschalten“ (dtparam=eee=off)
- „Alles einrichten“: beide als Zusatzoptionen wählbar

### 1.6.0 – 03.12.2026
- Versionsnummer kommt aus `version.xml`

### 1.5.0 – 03.12.2026
- Hinterlegt nach jedem erfolgreichen Schritt die installierte Version für den Updater

### 1.4.0 – 02.12.2026
- Menü per Maus/Touch bedienbar (dialog statt whiptail, whiptail bleibt als Ersatz)
- Ausgabe der Schritte in einem Fenster mit OK-Knopf, Neustart-Fragen als Ja/Nein-Fenster
- „Alles einrichten“: Neustart nach 10 s mit Knopf „Nicht neu starten“

### 1.3.1 – 02.12.2026
- Nachgeladene Dateien kommen immer frisch von GitHub (kein veralteter Zwischenspeicher)

### 1.3.0 – 02.12.2026
- Neuer Menüpunkt: Updater installieren / aktualisieren (auch in „Alles einrichten“)

### 1.2.0 – 02.12.2026
- Menü läuft ohne sudo, nur die Installationsschritte bekommen Root-Rechte – Tasten funktionieren jetzt auch auf Bookworm/Trixie
- Paketlisten werden pro Durchlauf nur einmal aktualisiert, auch über mehrere Schritte

### 1.1.0 – 02.12.2026
- Start ohne `sudo` (`curl … | bash`)
- Versionsnummer im Menütitel

### 1.0.0
- Menü zur Auswahl einzelner Schritte

## Updater (`ewp_updater.py`)

Die Projektliste liegt in `~/.config/ewp-updater/projects.json` und wird bei Updates nie überschrieben.

**Wichtig:** Bei jeder Änderung an einem Repo die Versionsnummer in dessen `version.xml` erhöhen,
sonst meldet der Updater keine neue Version.

### 1.6.0 – 11.12.2026
- Beim Löschen eines Projekts wird auch seine Desktop-Verknüpfung entfernt
  (`LAUNCHER=` in `~/.config/ewp-updater/apps/<besitzer>_<repo>.conf`, nur `.desktop`-Dateien im Home-Ordner)

### 1.5.0 – 11.12.2026
- **Autostart-Schalter** in der Projektliste (rechts neben „Aktualisieren“) für Projekte, deren
  Installer `~/.config/ewp-updater/apps/<besitzer>_<repo>.conf` anlegt (z. B. FZT2121_SDB400_Gen2);
  AN legt `~/.config/autostart/ewp-<besitzer>_<repo>.desktop` an, AUS löscht ihn
- Beim Löschen eines Projekts aus der Liste wird sein Autostart mit ausgeschaltet

### 1.4.1 – 11.12.2026
- USB-Sticks werden zuverlässiger erkannt: alle eingehängten USB-Laufwerke (aus /proc/mounts),
  dazu /media und /run/media, auch mit Leerzeichen im Namen
- „GitUSB hinzufügen“ unterscheidet jetzt „kein Stick“ und „Stick ohne Schlüssel“
  (mit Button „Stick erstellen“)
- `ewp-github.key` wird auch mit anderer Groß-/Kleinschreibung oder angehängtem `.txt` gefunden

### 1.4.0 – 10.12.2026
- **GitUSB**: GitHub-Schlüssel (Fine-grained Token, nur Lesen) mit PIN verschlüsselt auf einem
  USB-Stick (`ewp-github.key`); Einstellungen → „GitUSB hinzufügen“ liest ihn per Bildschirm-
  Zifferntastatur ein und speichert ihn in `~/.config/ewp-updater/github.key` (Rechte 600)
- Anzeige „GitHub verbunden als …“ mit Ablaufdatum, Button „Schlüssel entfernen“
- „Repos von GitHub hinzufügen“: Liste aller Repos (privat/öffentlich) mit „+“, legt den
  Projekteintrag automatisch an; Repos ohne `install.sh` sind ausgegraut
- „GitUSB-Stick erstellen“ in den Einstellungen oder `python3 ewp_updater.py --make-gitusb`
- Versionsprüfung privater Repos mit Schlüssel; der Schlüssel geht nur an
  raw.githubusercontent.com und api.github.com und nie bei Weiterleitungen mit
- Das Terminal bekommt den Schlüssel als `EWP_GITHUB_TOKEN` (nicht im Befehlstext)
- Standardprojekte (Setup, Display-Treiber) bleiben unverändert beim gewohnten `curl … | bash`
- Neue Anzeige „Kein Zugriff“, wenn ein Repo privat ist und kein passender Schlüssel da ist

### 1.3.0 – 03.12.2026
- Version wird aus `version.xml` im selben Repo gelesen
- Updater blendet sich aus, solange das Terminal-Fenster läuft, und kommt danach zurück
- Erneuter Klick auf das Symbol holt den laufenden Updater nach vorne

### 1.2.0 – 03.12.2026
- Versionsprüfung: zeigt installierte Version und Version auf GitHub, hebt neue Versionen gelb hervor
- Knopf „Neu prüfen“, Anzeige aktualisiert sich nach einem Update von selbst
- Optionales Feld „Versionsprüfung“ für eigene Projekte

### 1.1.0 – 02.12.2026
- Terminal-Fenster endet mit antippbarem Knopf „Fenster schließen“ statt Enter
- Größeres Terminal-Fenster für die Installer-Menüs

### 1.0.1 – 02.12.2026
- Standardprojekte laden immer die neueste Version (Zeitstempel gegen GitHub-Zwischenspeicher)

### 1.0.0 – 02.12.2026
- Erste Version: Projektliste mit Aktualisieren-Knopf, Ausführung im Terminal-Fenster
- Einstellungen: Projekte hinzufügen, bearbeiten, löschen, sortieren

## USB/ETH Reconnect (`usb_eth_reconnect.py`, `usb_eth_reconnect.sh`)

Holt Ethernet und USB-Geräte ohne Neustart zurück (vor allem Pi 3B+, dessen LAN-Chip am USB hängt).
Die Versionsnummer steht in `usb_eth_reconnect.py` (`APP_VERSION`).

### 1.0.0 – 10.12.2026
- Zeigt einige Sekunden, was vorher per USB angeschlossen ist, und den Ethernet-Status
- Setzt in Stufen zurück: Netzwerkanschluss, LAN-Chip, alle USB-Geräte, bei Bedarf den ganzen USB-Bus
- Zeigt danach, was jetzt angeschlossen ist (wieder da = grün, fehlt = rot), und schließt sich selbst
- Überspringt den USB-Reset, wenn das System von einem USB-Laufwerk läuft
- Reset-Skript auch im Terminal nutzbar: `sudo /opt/ewp/usb_eth_reconnect.sh`

## Backup-Tool (`usb_backup.py`)

Die Versionsnummer steht in `usb_backup.py` (`APP_VERSION`) und wird im Programmfenster neben dem Titel angezeigt.
Schema: **Hauptversion.Funktion.Fehlerbehebung** – z. B. 2.1.0 für eine neue Funktion, 2.0.1 für einen Fehlerfix.

### 2.0.1 – 02.12.2026
- Beschriftung unter dem Fortschrittsbalken wird nicht mehr am rechten Rand abgeschnitten

### 2.0.0 – 02.12.2026
- Ein gemeinsamer Fortschrittsbalken für das ganze Backup, unterteilt in **Vorbereiten**, **Daten kopieren** und **Verkleinern & Prüfen**
- Gesamte Restzeit statt Restzeit je Abschnitt
- Fortschritt auch beim Anlegen der Image-Datei (exFAT/FAT) und beim Prüfen des Images
- Versionsnummer im Fenster, im Protokoll und in der Installer-Ausgabe

### 1.1.0
- Grafische Oberfläche statt Terminal
- Abfrage bei vorhandenem Backup: überschreiben oder als `pi_backup(2).img` speichern
- Sicheres Überschreiben: altes Backup bleibt bis zum Erfolg erhalten
- Platz- und FAT32-Prüfung, Abbrechen-Knopf, Protokoll, sicheres Auswerfen

### 1.0.0
- Terminal-Skript `USB_Backup.sh` mit Fortschrittsanzeige in whiptail
