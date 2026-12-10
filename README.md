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
GitHub-Zugangsschlüssel (Token). Der Schlüssel liegt **mit PIN verschlüsselt** auf einem
USB-Stick („GitUSB“) und wird am Pi einmal eingelesen. Er steht nie in einem Repo.

### 1. Token auf GitHub erstellen

1. Auf github.com anmelden → oben rechts Profilbild → **Settings** → ganz unten
   **Developer settings** → **Personal access tokens** → **Fine-grained tokens** →
   **Generate new token**.
2. **Token name**: z. B. `ewp-pi`. **Expiration**: ein Ablaufdatum wählen (z. B. 1 Jahr).
3. **Repository access**: „All repositories“ oder „Only select repositories“
   (dann alle Repos auswählen, die der Pi bekommen soll, auch `setup_ewp_rpi` und
   `display_hat_rpi`, falls diese einmal privat werden).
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

Damit ein privates Repo mit dem Updater funktioniert, muss seine `install.sh` alle Dateien aus dem
Repo mit dem Schlüssel laden. Vorlage (wie in diesem Repo):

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

Im Terminal startet man ein privates Repo so (Schlüssel vorher per GitUSB eingelesen):

```bash
curl -sSL -H "Authorization: token $(cat ~/.config/ewp-updater/github.key)" https://raw.githubusercontent.com/EduardTele/setup_ewp_rpi/main/install.sh | bash
```

Schritte, die per `sudo` laufen, sehen `EWP_GITHUB_TOKEN` nicht (sudo verwirft die Umgebung);
`setup_ewp_rpi` und `display_hat_rpi` reichen ihn dafür über eine Datei (Rechte 600) im
temporären Ordner weiter.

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
