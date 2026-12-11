# setup_ewp_rpi

Hilfsskripte zur Einrichtung eines Raspberry Pi.

```bash
curl -sSL https://raw.githubusercontent.com/EduardTele/setup_ewp_rpi/main/install.sh | bash
```

Im Menü einzeln oder zusammen auswählbar:

- Fernzugriff (VNC, SSH) und Benutzer
- Backup-Werkzeug mit Desktop-Symbol
- Eigener Startbildschirm
- Updater für eigene Projekte (auch private GitHub-Repos per GitUSB-Schlüssel)
- USB/ETH Reconnect: Ethernet und USB ohne Neustart zurückholen (Desktop-Symbol)
- Netzwerk-Optionen für den Betrieb direkt am PC
- Fester Gerätename im Netzwerk (nur per Kabel)

## Private Repos mit GitUSB

Der Updater kann private GitHub-Repos prüfen und installieren. Dafür braucht er einen
GitHub-Zugangsschlüssel (Token). Ein Schlüssel für alle Pis: Er liegt **mit PIN verschlüsselt**
auf einem USB-Stick („GitUSB“), der Stick wird an jedem Pi einmal eingesteckt und eingelesen.
Der Schlüssel steht nie in einem Repo.

`setup_ewp_rpi` und `display_hat_rpi` bleiben öffentlich und werden wie gewohnt mit
`curl -sSL https://raw.githubusercontent.com/EduardTele/<repo>/main/install.sh | bash` gestartet.

### 1. Token auf GitHub erstellen

1. Auf github.com anmelden → oben rechts Profilbild → **Settings** → ganz unten
   **Developer settings** → **Personal access tokens** → **Fine-grained tokens** →
   **Generate new token**.
2. **Token name**: z. B. `ewp-pi`. **Expiration**: ein Ablaufdatum wählen (z. B. 1 Jahr).
3. **Repository access**: „All repositories“ oder „Only select repositories“
   (dann alle privaten Repos auswählen, die die Pis bekommen sollen).
4. **Permissions** → **Repository permissions** → **Contents: Read-only**
   (**Metadata: Read-only** wird automatisch gesetzt). Sonst nichts.
5. **Generate token** und den Token (beginnt mit `github_pat_`) kopieren. Er wird nur einmal angezeigt.

### 2. GitUSB-Stick erstellen

USB-Stick einstecken (FAT32 oder exFAT, er darf andere Dateien enthalten). Dann entweder

- im Updater: **⚙ Einstellungen → GitUSB-Stick erstellen** → Stick wählen → Token einfügen →
  PIN festlegen (mindestens 6 Ziffern) und wiederholen, oder
- im Terminal (z. B. per SSH):

  ```bash
  python3 /opt/ewp/ewp_updater.py --make-gitusb
  ```

Der Token wird bei GitHub geprüft und als `ewp-github.key` verschlüsselt auf den Stick geschrieben
(AES-256, PIN mit PBKDF2 / 200 000 Runden, mit `openssl`). Ohne PIN ist die Datei nutzlos.
Die PIN steht nirgends – gut merken.

Die Datei `ewp-github.key` darf beliebig oft auf andere Sticks kopiert werden (direkt in den
obersten Ordner des Sticks). Alle Kopien haben dieselbe PIN und denselben Schlüssel.

### 3. Am Pi einlesen

1. Stick einstecken, Updater öffnen → **⚙ Einstellungen → GitUSB hinzufügen**.
2. PIN auf der Bildschirm-Zifferntastatur eingeben → **OK**.
3. Der Updater prüft den Schlüssel bei GitHub und zeigt **„GitHub verbunden als …“**
   mit Ablaufdatum. Der Schlüssel liegt jetzt in `~/.config/ewp-updater/github.key` (Rechte 600).
   Der Stick kann wieder weg.

### 4. Repo hinzufügen

**⚙ Einstellungen → Repos von GitHub hinzufügen** zeigt alle Repos, auf die der Schlüssel
Zugriff hat. Ein Druck auf **+** legt das Projekt an (Titel, Befehl, Versionsprüfung über
`version.xml`); es erscheint danach in der normalen Update-Liste. Bereits eingetragene Repos sind
mit „✓ hinzugefügt“ markiert, Repos ohne `install.sh` sind ausgegraut. Titel usw. lassen sich wie
bisher über „Bearbeiten“ ändern.

Lädt die `install.sh` eines privaten Repos selbst weitere Dateien aus dem Repo, muss sie dabei
den Schlüssel mitschicken (der Updater stellt ihn als `EWP_GITHUB_TOKEN` bereit). Vorlage:

```bash
gh_curl() {
    if [ -n "${EWP_GITHUB_TOKEN:-}" ]; then
        printf 'header = "Authorization: token %s"\n' "$EWP_GITHUB_TOKEN" | curl -K - "$@"
    else
        curl "$@"
    fi
}
gh_curl -fsSL "https://raw.githubusercontent.com/OWNER/REPO/main/datei" -o datei
```

Schritte, die per `sudo` laufen, sehen `EWP_GITHUB_TOKEN` nicht (sudo verwirft die Umgebung).

### Autostart

Projekte, deren Installer einen Startbefehl hinterlegt (z. B. `FZT2121_SDB400_Gen2`), zeigen nach
der ersten Installation in der Projektliste rechts den Schalter **Autostart AN/AUS**. Bei AN startet
das Programm nach jedem Neustart des Pi automatisch (über `~/.config/autostart`), bei AUS nicht.

Dafür legt die `install.sh` des Projekts die Datei
`~/.config/ewp-updater/apps/<besitzer>_<repo>.conf` an:

```
NAME=Anzeigename
START=/voller/pfad/zum/startskript.sh
ARGS=--autostart
LAUNCHER=/home/pi/Desktop/<repo>.desktop
```

Wird das Projekt im Updater gelöscht, entfernt der Updater auch den Autostart und die
Verknüpfung `LAUNCHER`.

### Neue Projekte für den Updater bauen

`EWP_PROJEKT_ANLEITUNG.md` in das neue Repo kopieren und der KI sagen, sie soll sich daran halten.
Darin stehen Installer-Vorlage, Startskript, Versionierung und alle Regeln.

### Neue Projekte für den Updater bauen

`EWP_PROJEKT_ANLEITUNG.md` (in diesem Repo) der KI im neuen Projekt mitgeben und sagen, dass sie
sich daran halten soll. Darin stehen Installer-Vorlage, Startskript, Versionierung und alle Regeln.
Die Anleitung gehört nur hierher, nicht in die einzelnen Projekt-Repos.

### Was tun, wenn Stick oder Pi verloren gehen?

1. Auf GitHub **Settings → Developer settings → Personal access tokens → Fine-grained tokens**
   den Token öffnen und **Delete** (sperren). Ab sofort funktioniert er nirgends mehr –
   weder auf dem Stick noch auf den Pis, die ihn eingelesen haben.
2. Einen neuen Token erstellen (Schritt 1) und einen neuen GitUSB-Stick (Schritt 2).
3. Auf den übrigen Pis **GitUSB hinzufügen** mit dem neuen Stick (ersetzt den alten Schlüssel).

Am Pi selbst löscht **⚙ Einstellungen → Schlüssel entfernen** den gespeicherten Schlüssel.
Läuft ein Token ab, zeigt der Updater „Schlüssel ungültig oder abgelaufen“ – dann ebenfalls
neuen Token und Stick erstellen.

**Sicherheit:** Der Token kann nur lesen. Die PIN schützt den Stick, ersetzt aber keinen
sicheren Aufbewahrungsort: Wer Stick und genug Rechenzeit hat, kann eine kurze PIN durchprobieren.
Deshalb lange PIN wählen (8+ Ziffern), Token mit Ablaufdatum und bei Verlust sofort sperren.
