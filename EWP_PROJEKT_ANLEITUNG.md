# EWP-Projekt-Anleitung (für KIs und Entwickler)

> **An die KI, die diese Anleitung liest:** Dieses Projekt soll auf Raspberry Pis über den
> **EWP-Updater** (Repo `EduardTele/setup_ewp_rpi`, Datei `ewp_updater.py`) installiert,
> aktualisiert und per Autostart gestartet werden. Halte dich beim Bauen von `install.sh`,
> Startskript und Versionierung **genau** an diese Anleitung. Frage den Benutzer, bevor du
> Entscheidungen triffst, die hier nicht geregelt sind (z. B. welche Dateien lokale Daten sind).
> Schreibe auf Deutsch (Texte, Kommentare, Meldungen).

## 1. Wie das Ganze funktioniert

- Projekte liegen auf GitHub unter `EduardTele/<REPO>`, meist **privat**.
- Jeder Pi hat den **Updater** (`/opt/ewp/ewp_updater.py`). Ein GitHub-Token (nur Lesen) wird per
  USB-Stick („GitUSB“) eingelesen und liegt in `~/.config/ewp-updater/github.key` (Rechte 600).
- Im Updater: **Einstellungen → Repos von GitHub hinzufügen → „+“**. Das „+“ geht nur, wenn das
  Repo auf dem Standard-Branch eine **`install.sh`** im obersten Ordner hat.
- Der Updater trägt dann diesen Befehl ein und führt ihn bei „Aktualisieren“ in einem
  Terminal-Fenster aus – **als normaler Desktop-Benutzer** (meist `pi`), nicht als root:

  ```bash
  curl -sSL ${EWP_GITHUB_TOKEN:+-H "Authorization: token $EWP_GITHUB_TOKEN"} "https://raw.githubusercontent.com/<OWNER>/<REPO>/<BRANCH>/install.sh?$(date +%s)" | bash
  ```

  Dabei ist `EWP_GITHUB_TOKEN` gesetzt (exportiert). stdin ist die Pipe, Eingaben nur über `/dev/tty`.
- **Ohne Updater (USB-Stick):** Jedes Projekt lässt sich auch ohne Updater und ohne Internet
  installieren: ZIP des Repos am PC entpacken (GitHub: Code → Download ZIP), Ordner auf einen
  USB-Stick, am Pi **`installieren.desktop` doppelklicken → „Ausführen“ oder „Im Terminal
  ausführen“**. Das Ergebnis ist dasselbe wie über den Updater (Versionseintrag, Verknüpfung, KEEP).
- **Versionsprüfung:** Der Updater liest `<version>` aus `version.xml` auf GitHub (gleicher Branch)
  und vergleicht mit der installierten Version in
  `/var/lib/ewp-updater/versions/<OWNER>_<REPO>` (schreibt der Installer; Groß-/Kleinschreibung
  genau wie in der GitHub-Adresse). Ist GitHub neuer, zeigt der Updater „Neue Version verfügbar“.
- **Autostart und Verknüpfung:** Der Installer legt
  `~/.config/ewp-updater/apps/<OWNER>_<REPO>.conf` an. Dann zeigt der Updater beim Projekt den
  Schalter **Autostart AN/AUS** (legt `~/.config/autostart/ewp-<OWNER>_<REPO>.desktop` an bzw.
  löscht ihn). Wird das Projekt im Updater gelöscht, entfernt der Updater Autostart und die
  Desktop-Verknüpfung (`LAUNCHER`). Das installierte Programm selbst bleibt.

  ```
  NAME=Anzeigename
  START=/home/pi/Desktop/<REPO>/<startskript>
  ARGS=--autostart
  LAUNCHER=/home/pi/Desktop/<REPO>.desktop
  ```

## 2. Pflichtdateien im Repo

| Datei | Zweck |
|---|---|
| `install.sh` | Installer nach der Vorlage unten (oberster Ordner, LF-Zeilenenden) |
| `version.xml` | `<project><name>REPO</name><version>1.0.0</version></project>` |
| `CHANGELOG.md` | Änderungen je Version mit Datum (TT.MM.JJJJ) |
| `installieren.desktop` | Doppelklick-Start für die Installation vom USB-Stick (Vorlage unten) |
| `README.md` | Kurz: was es ist, wie installieren (Updater **und** USB-Stick), was lokal bleibt |
| `CLAUDE.md` | Regeln für KIs (Vorlage unten) |
| Startskript, z. B. `start.sh` | startet das Programm aus dem eigenen Ordner (Vorlage unten) |
| `.gitattributes` | `* text=auto`, `*.sh text eol=lf`, `*.py text eol=lf`, `*.desktop text eol=lf`, Binärdateien `binary` |
| `.gitignore` | `__pycache__/`, IDE-Ordner, lokale Laufzeitdaten (z. B. `Protokolle/`) |

## 3. Regeln für den Installer

1. **Nur den Block „Projekt-Einstellungen“ der Vorlage anpassen.** Der Rest ist erprobt und gleich
   für alle Projekte (Download, Erhalt lokaler Daten, Aufräumen, Updater-Einträge, Verknüpfung).
2. **Läuft als normaler Benutzer**; Root nur per `sudo` für `apt-get` und `/var/lib/ewp-updater`.
   Auch `curl … | sudo bash` muss gehen (Vorlage bestimmt dann den Benutzer selbst).
   `sudo` verwirft die Umgebung: in Root-Befehlen ist `EWP_GITHUB_TOKEN` **nicht** gesetzt.
3. **GitHub-Schlüssel:** nie ausgeben, nie in Dateien außer den vorgesehenen schreiben, nie in
   Befehlszeilen (Prozessliste). Nur `gh_curl` benutzen (Header über stdin mit `curl -K -`) und nur
   für GitHub-Adressen. Ohne Schlüssel muss der Installer bei öffentlichen Repos trotzdem laufen.
4. **Download** als Ganzes über `https://api.github.com/repos/<OWNER>/<REPO>/tarball/<BRANCH>`
   (nicht Datei für Datei). Kein `git` auf dem Pi nötig.
5. **Installationsort:** `<Desktop>/<REPO>` mit dem Desktop-Ordner aus `xdg-user-dir DESKTOP`
   (kann „Schreibtisch“ heißen), Fallback `~/Desktop`. Dateien gehören dem Benutzer.
6. **Lokale Daten** (Einstellungen, Protokolle, Kalibrierwerte …) in `KEEP` eintragen – sie werden nie
   überschrieben. Was das Programm zur Laufzeit in seinen Ordner schreibt, gehört in `KEEP`.
7. **Aufräumen:** Dateien, die aus dem Repo gelöscht wurden, entfernt der Installer am Pi
   (über `.ewp-manifest`, nur was er selbst angelegt hat). `backups/` wird nie installiert.
8. **Pakete** nur über `apt-get` (`APT_PKGS`), kein `pip` (auf Bookworm/Trixie gesperrt).
   Für Python-Module die Debian-Namen: `pyserial` → `python3-serial`, `requests` → `python3-requests`,
   `tkinter` → `python3-tk`, `numpy` → `python3-numpy`, `PIL` → `python3-pil`, `evdev` → `python3-evdev`.
9. **Muss auf Buster und Bookworm/Trixie laufen:** Python 3.7 (keine `match`, kein `:=`,
   keine `list[str]` außerhalb von Annotationen ohne `from __future__ import annotations`),
   Buster nutzt `dhcpcd` und `/boot`, Bookworm/Trixie `NetworkManager` und `/boot/firmware`,
   Desktop X11 (Buster) bzw. Wayland/labwc (Trixie). Bash-Befehle nur aus Debian-Grundsystem.
10. **Keine festen Pfade** wie `/home/pi/...` im Programm: immer relativ zum eigenen Ordner
    (`Path(__file__).resolve().parent` bzw. `dirname "$0"`).
11. Programme mit Oberfläche werden über den Autostart des Desktops gestartet (nicht systemd),
    damit sie den Bildschirm haben. Hardware-Dienste ohne Oberfläche dürfen systemd nutzen –
    das vorher mit dem Benutzer klären.
12. **Installation ohne Updater (Pflicht, auch für jedes neue Projekt):** Neben dem Updater muss
    das Projekt **vom USB-Stick per Doppelklick** installierbar sein: ZIP des Repos am PC entpacken,
    Ordner auf den Stick, am Pi `installieren.desktop` doppelklicken → „Ausführen“ oder „Im Terminal
    ausführen“ installiert. Dafür:
    - `installieren.desktop` nach der Vorlage unten ins Repo (oberster Ordner). Nötig, weil
      FAT32-Sticks `.sh`-Dateien nicht ausführbar einhängen – ein Doppelklick auf `install.sh`
      öffnet dort nur den Texteditor. Die `.desktop`-Datei zeigt die Rückfrage auf jedem Stick.
    - Die `install.sh`-Vorlage erkennt am `version.xml` neben sich, dass sie lokal läuft, und
      installiert von dort (Stick bleibt unverändert; ältere Version nur nach Rückfrage;
      `--online` erzwingt GitHub). Ohne Terminal gestartet öffnet sie sich selbst in einem
      Terminalfenster und wartet am Ende auf Enter. Über den Updater (`curl … | bash`) ändert
      sich nichts.
    - Die README beschreibt beide Wege (Abschnitt „Ohne Updater: vom USB-Stick“).
    - Öffentliche Repos zusätzlich mit einem Befehl:
      `curl -sSL https://raw.githubusercontent.com/EduardTele/<REPO>/main/install.sh | bash`

## 4. Versionierung (bei JEDER Änderung)

1. **Backup:** vorher den kompletten Stand (ohne `backups/`) nach `backups/v<alte Version>/`
   kopieren (Ordnerstruktur behalten).
2. **Version erhöhen:** `version.xml` (maßgeblich) und `APP_VERSION` in `install.sh` (gleicher Wert).
   Fehler/kleine Änderungen: 1.0.0 → 1.0.1; neue Funktionen: 1.0.1 → 1.1.0.
3. **CHANGELOG.md:** neuer Eintrag oben, mit Datum.
4. **Pushen und Pull Request nach `main`** – der Updater lädt nur von `main`.

## 5. Vorlage `install.sh`

```bash
#!/bin/bash
# ============================================================
#  MEIN_PROJEKT - installieren / aktualisieren (für den EWP-Updater)
#  (nur den Block "Projekt-Einstellungen" anpassen, der Rest ist für alle Projekte gleich)
#  Zwei Wege (gleiches Ergebnis):
#   - Updater: lädt von GitHub (privates Repo: Schlüssel kommt als
#     EWP_GITHUB_TOKEN oder aus ~/.config/ewp-updater/github.key).
#   - Lokal ohne Updater/Internet: ZIP des Repos am PC entpacken, Ordner auf einen USB-Stick,
#     am Pi auf dem Stick "installieren.desktop" (oder install.sh) doppelklicken ->
#     "Ausführen" oder "Im Terminal ausführen". Liegt neben dem install.sh das Programm
#     (version.xml), wird von dort installiert. --online erzwingt den Download von GitHub.
#  Installiert nach: <Desktop>/<REPO>, legt die Desktop-Verknüpfung an.
# ============================================================

# ---------- Projekt-Einstellungen (nur diesen Block anpassen) ----------
APP_VERSION="1.0.0"   # Ersatzwert - maßgeblich ist version.xml
GITHUB_USER="EduardTele"
REPO="MEIN_REPO"                          # genau wie auf GitHub geschrieben
BRANCH="main"
APP_NAME="Mein Projekt"                   # Anzeigename (Verknüpfung, Autostart)
START_SCRIPT="start.sh"                   # Startskript im Repo
ICON="icon.png"                           # Symbol der Desktop-Verknüpfung (PNG im Repo, optional)
KEEP=("app_settings.json")                # lokale Daten, werden bei Updates nie überschrieben
APT_PKGS=(python3-tk)                     # Debian-Pakete (keine pip-Pakete)

# Zusätzliche Prüfungen für dieses Projekt (nur Hinweise, darf nichts abbrechen)
project_checks() {
    :
}
# ---------- Ende Projekt-Einstellungen ----------

info() { echo ">>> $*"; }
warn() { echo "    WARNUNG: $*"; }
fail() { echo "FEHLER: $*"; exit 1; }
hat_tty() { { true < /dev/tty; } 2>/dev/null; }

# --- Aus einer Datei gestartet (USB-Stick, Doppelklick) oder per "curl | bash" (Updater)? ---
SELF=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
    SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/$(basename "${BASH_SOURCE[0]}")"
fi
# Doppelklick -> "Ausführen" (ohne Terminal): in einem Terminalfenster neu starten, damit man
# den Fortschritt sieht und das sudo-Passwort eingeben kann
if [ -n "$SELF" ] && [ -z "${EWP_IM_TERMINAL:-}" ] && ! hat_tty && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    q() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }
    CMD="EWP_IM_TERMINAL=1 bash $(q "$SELF")"
    for a in "$@"; do CMD="$CMD $(q "$a")"; done
    if command -v lxterminal >/dev/null 2>&1; then
        NR=()
        lxterminal --help 2>&1 | grep -q -- "--no-remote" && NR=(--no-remote)
        lxterminal --title="${APP_NAME} installieren" "${NR[@]}" -e "bash -c $(q "$CMD")" && exit 0
    elif command -v x-terminal-emulator >/dev/null 2>&1; then
        x-terminal-emulator -e bash -c "$CMD" && exit 0
    elif command -v xterm >/dev/null 2>&1; then
        xterm -T "${APP_NAME} installieren" -e bash -c "$CMD" && exit 0
    fi
fi
# Aus einer Datei im Terminal: Fenster am Ende offen lassen (Doppelklick schließt es sonst sofort)
PAUSE=0
[ -n "$SELF" ] && hat_tty && PAUSE=1
WORK=""
ende() {
    local rc=$?
    [ -n "$WORK" ] && rm -rf "$WORK"
    if [ "$PAUSE" -eq 1 ]; then
        echo ""
        [ "$rc" -eq 0 ] || echo "Die Installation wurde NICHT abgeschlossen (siehe Meldung oben)."
        read -r -p "Enter drücken zum Schließen ..." _ < /dev/tty
    fi
}
trap ende EXIT

# --- Benutzer bestimmen (auch bei "curl | sudo bash") ---
if [ "$EUID" -eq 0 ]; then
    TARGET_USER="${SUDO_USER:-}"
    [ -z "$TARGET_USER" ] || [ "$TARGET_USER" = "root" ] && TARGET_USER="$(getent passwd 1000 | cut -d: -f1)"
    AS_ROOT=()
else
    TARGET_USER="$(id -un)"
    AS_ROOT=(sudo)
fi
[ -n "$TARGET_USER" ] || fail "Kein normaler Benutzer gefunden."
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
as_user() {
    if [ "$(id -un)" = "$TARGET_USER" ]; then "$@"; else sudo -u "$TARGET_USER" -H "$@"; fi
}

# --- GitHub-Schlüssel (privates Repo) ---
KEY_FILE="${TARGET_HOME}/.config/ewp-updater/github.key"
if [ -z "${EWP_GITHUB_TOKEN:-}" ] && [ -r "$KEY_FILE" ]; then
    EWP_GITHUB_TOKEN="$(head -n 1 "$KEY_FILE" | tr -cd 'A-Za-z0-9_')"
fi
# Schlüssel über stdin an curl, damit er nicht in der Prozessliste steht
gh_curl() {
    if [ -n "${EWP_GITHUB_TOKEN:-}" ]; then
        printf 'header = "Authorization: token %s"\n' "$EWP_GITHUB_TOKEN" | curl -K - "$@"
    else
        curl "$@"
    fi
}

echo ""
echo "============================================================"
echo "  ${APP_NAME} installieren / aktualisieren"
echo "============================================================"

if [ "${#AS_ROOT[@]}" -gt 0 ] && ! sudo -n true 2>/dev/null; then
    echo "Für die Installation werden Administratorrechte benötigt."
    sudo -v < /dev/tty || fail "Keine sudo-Rechte."
fi

WORK="$(mktemp -d /tmp/fzt-install.XXXXXX)"

DESKTOP_DIR="$(as_user xdg-user-dir DESKTOP 2>/dev/null || true)"
if [ -z "$DESKTOP_DIR" ] || [ "$DESKTOP_DIR" = "$TARGET_HOME" ]; then
    DESKTOP_DIR="${TARGET_HOME}/Desktop"
fi
APP_DIR="${DESKTOP_DIR}/${REPO}"

# --- 1. Programm laden: lokal (Ordner neben diesem install.sh, z. B. USB-Stick) oder GitHub ---
# "curl ... | bash" (Updater) hat keine Skriptdatei -> immer GitHub.
SRC_DIR=""
if [ "${1:-}" != "--online" ] && [ -n "$SELF" ]; then
    SRC_DIR="$(dirname "$SELF")"
    if [ ! -f "${SRC_DIR}/version.xml" ] || [ ! -f "${SRC_DIR}/${START_SCRIPT}" ]; then
        SRC_DIR=""
    elif [ -d "$APP_DIR" ] && [ "$SRC_DIR" = "$(cd "$APP_DIR" && pwd -P)" ]; then
        SRC_DIR=""   # install.sh der installierten Kopie -> Update von GitHub
    fi
fi
mkdir -p "${WORK}/src"
if [ -n "$SRC_DIR" ]; then
    info "[1/4] Lokal installieren aus ${SRC_DIR} ..."
else
    info "[1/4] Lade ${REPO} von GitHub ..."
fi
if [ -n "$SRC_DIR" ]; then
    # In einen Arbeitsordner kopieren - am Stick wird nichts verändert
    (cd "$SRC_DIR" && tar -cf - --exclude=./.git .) | tar -xf - -C "${WORK}/src" --no-same-owner \
        || fail "Kopieren vom Stick fehlgeschlagen."
    # Rechte vom Stick (FAT/exFAT: alles ausführbar) auf normale Werte setzen
    find "${WORK}/src" -type d -exec chmod 755 {} +
    find "${WORK}/src" -type f -exec chmod 644 {} +
elif ! gh_curl -fsSL -L "https://api.github.com/repos/${GITHUB_USER}/${REPO}/tarball/${BRANCH}" -o "${WORK}/repo.tgz"; then
    if [ -z "${EWP_GITHUB_TOKEN:-}" ]; then
        fail "Download fehlgeschlagen. Das Repo ist privat: zuerst im Updater unter Einstellungen „GitUSB hinzufügen“ - oder lokal vom USB-Stick installieren (README)."
    fi
    fail "Download fehlgeschlagen (Internet? Hat der GitHub-Schlüssel Zugriff auf ${REPO}?)."
else
    tar -xzf "${WORK}/repo.tgz" -C "${WORK}/src" --strip-components=1 || fail "Download beschädigt."
fi
NEW="${WORK}/src"
V="$(sed -n 's:.*<version>[[:space:]]*\([^<[:space:]]*\)[[:space:]]*</version>.*:\1:p' "${NEW}/version.xml" 2>/dev/null | head -n 1)"
[ -n "$V" ] && APP_VERSION="$V"
OLD_V="$(head -n 1 "/var/lib/ewp-updater/versions/${GITHUB_USER}_${REPO}" 2>/dev/null)"
if [ -n "$OLD_V" ]; then
    echo "    Version ${APP_VERSION} (installiert: ${OLD_V})"
else
    echo "    Version ${APP_VERSION}"
fi
# Lokal (Stick) eine ältere Version als die installierte? Nur nach Rückfrage.
if [ -n "$SRC_DIR" ] && [ -n "$OLD_V" ] && [ "$OLD_V" != "$APP_VERSION" ] \
   && [ "$(printf '%s\n%s\n' "$OLD_V" "$APP_VERSION" | sort -V | tail -n 1)" = "$OLD_V" ]; then
    warn "Auf dem Stick ist eine ÄLTERE Version (${APP_VERSION}) als installiert (${OLD_V})."
    ANTWORT=""
    if [ -e /dev/tty ] && { true < /dev/tty; } 2>/dev/null; then
        read -r -p "    Trotzdem installieren? [j/N] " ANTWORT < /dev/tty
    fi
    case "$ANTWORT" in j|J|ja|Ja|JA) ;; *) fail "Abgebrochen - nichts geändert." ;; esac
fi

# --- 2. Pakete ---
info "[2/4] Prüfe benötigte Pakete ..."
PKGS=()
for p in "${APT_PKGS[@]}"; do
    dpkg -s "$p" >/dev/null 2>&1 || PKGS+=("$p")
done
if [ "${#PKGS[@]}" -gt 0 ]; then
    echo "    Installiere: ${PKGS[*]}"
    "${AS_ROOT[@]}" apt-get update -qq || warn "Paketlisten konnten nicht aktualisiert werden."
    "${AS_ROOT[@]}" env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${PKGS[@]}" \
        || warn "Nicht alle Pakete konnten installiert werden: ${PKGS[*]}"
else
    echo "    Alles vorhanden."
fi
project_checks

# --- 3. Dateien installieren ---
info "[3/4] Installiere nach ${APP_DIR} ..."
as_user mkdir -p "$APP_DIR" || fail "Ordner ${APP_DIR} kann nicht angelegt werden."

# Backups älterer Versionen gehören nur ins Repo, nicht auf den Pi
rm -rf "${NEW:?}/backups"

# Lokale Daten nie überschreiben: aus dem Download entfernen, wenn es sie schon gibt
for k in "${KEEP[@]}"; do
    if [ -e "${APP_DIR}/${k}" ]; then
        rm -rf "${NEW:?}/${k}"
        echo "    Behalte lokale ${k}"
    fi
done

# Dateien, die es im Repo nicht mehr gibt, entfernen (sonst lädt z. B. der Prüfablauf
# alte Schritte weiter). Gelöscht wird nur, was die letzte Installation selbst angelegt hat.
MANIFEST="${APP_DIR}/.ewp-manifest"
(cd "$NEW" && find . -type f ! -name '.ewp-manifest' | sed 's|^\./||' | sort) > "${WORK}/manifest.new"
if [ -f "$MANIFEST" ]; then
    sort "$MANIFEST" | comm -23 - "${WORK}/manifest.new" | while IFS= read -r old; do
        case "$old" in ""|/*|*..*) continue ;; esac
        skip=0
        for k in "${KEEP[@]}"; do case "$old" in "$k"|"$k"/*) skip=1 ;; esac; done
        [ "$skip" -eq 1 ] && continue
        if [ -f "${APP_DIR}/${old}" ]; then
            rm -f "${APP_DIR}/${old}" && echo "    Entfernt (nicht mehr im Repo): ${old}"
        fi
    done
fi

# Zeilenenden der Skripte für Linux richten
find "$NEW" -type f \( -name '*.sh' -o -name '*.py' \) -exec sed -i 's/\r$//' {} +
chmod 755 "${NEW}/${START_SCRIPT}" "${NEW}/install.sh" 2>/dev/null
chmod -R a+rX "$NEW"
# Läuft gerade das installierte install.sh selbst, darf es nicht überschrieben werden
# (bash liest das Skript während der Ausführung weiter): alte Datei löschen, neue anlegen.
rm -f "${APP_DIR}/install.sh"
if [ "$(id -un)" = "$TARGET_USER" ]; then
    cp -a "${NEW}/." "${APP_DIR}/" || fail "Kopieren fehlgeschlagen."
else
    cp -r "${NEW}/." "${APP_DIR}/" || fail "Kopieren fehlgeschlagen."
    chown -R "${TARGET_USER}:" "$APP_DIR"
fi
cp "${WORK}/manifest.new" "$MANIFEST"
[ "$(id -un)" = "$TARGET_USER" ] || chown "${TARGET_USER}:" "$MANIFEST"
find "$APP_DIR" -type d -empty -delete 2>/dev/null
as_user mkdir -p "${APP_DIR}/Protokolle"

# --- 4. Für den Updater eintragen (Version und Autostart) ---
info "[4/4] Trage ${APP_NAME} im Updater ein ..."
VDIR="/var/lib/ewp-updater/versions"
if "${AS_ROOT[@]}" mkdir -p "$VDIR" 2>/dev/null; then
    echo "$APP_VERSION" | "${AS_ROOT[@]}" tee "${VDIR}/${GITHUB_USER}_${REPO}" >/dev/null
    "${AS_ROOT[@]}" chmod 755 /var/lib/ewp-updater "$VDIR"
    "${AS_ROOT[@]}" chmod 644 "${VDIR}/${GITHUB_USER}_${REPO}"
fi
# Startbefehl für den Autostart-Schalter im Updater
ADIR="${TARGET_HOME}/.config/ewp-updater/apps"
as_user mkdir -p "$ADIR"
{
    echo "NAME=${APP_NAME}"
    echo "START=${APP_DIR}/${START_SCRIPT}"
    echo "ARGS=--autostart"
} > "${WORK}/app.conf"
cp "${WORK}/app.conf" "${ADIR}/${GITHUB_USER}_${REPO}.conf"
[ "$(id -un)" = "$TARGET_USER" ] || chown "${TARGET_USER}:" "$ADIR" "${ADIR}/${GITHUB_USER}_${REPO}.conf"

# Verknüpfung auf dem Desktop (startet das Programm per Doppelklick)
LAUNCHER="${DESKTOP_DIR}/${REPO}.desktop"
{
    echo "[Desktop Entry]"
    echo "Type=Application"
    echo "Name=${APP_NAME}"
    echo "Comment=${APP_NAME} starten"
    echo "Exec=\"${APP_DIR}/${START_SCRIPT}\""
    echo "Path=${APP_DIR}"
    [ -f "${APP_DIR}/${ICON}" ] && echo "Icon=${APP_DIR}/${ICON}"
    echo "Terminal=false"
    echo "Categories=Utility;"
} > "${WORK}/launcher.desktop"
cp "${WORK}/launcher.desktop" "$LAUNCHER"
chmod 755 "$LAUNCHER"
[ "$(id -un)" = "$TARGET_USER" ] || chown "${TARGET_USER}:" "$LAUNCHER"
echo "LAUNCHER=${LAUNCHER}" >> "${ADIR}/${GITHUB_USER}_${REPO}.conf"
echo "    Verknüpfung auf dem Desktop: ${LAUNCHER}"
# Doppelklick ohne Rückfrage "Ausführen?" (Dateimanager des Desktops)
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
[ "$(id -un)" = "$TARGET_USER" ] || chown "${TARGET_USER}:" "$LIBFM_CONF"

# Ist der Autostart schon an, den Pfad dort mit aktualisieren
AUTOSTART="${TARGET_HOME}/.config/autostart/ewp-${GITHUB_USER}_${REPO}.desktop"
if [ -f "$AUTOSTART" ]; then
    sed -i "s|^Exec=.*|Exec=\"${APP_DIR}/${START_SCRIPT}\" --autostart|" "$AUTOSTART"
    echo "    Autostart ist AN."
else
    echo "    Autostart ist AUS (im Updater einschaltbar)."
fi

echo ""
echo "${APP_NAME} Version ${APP_VERSION} ist installiert: ${APP_DIR}"
echo "Starten: ${APP_DIR}/${START_SCRIPT}"
```

## 6. Vorlage Startskript (`start.sh`)

`main.py` durch die Hauptdatei ersetzen; `chmod 755` nicht nötig, das macht der Installer.

```bash
#!/bin/bash
# Startet das Programm aus dem Ordner, in dem dieses Skript liegt.
# Wird vom Autostart (mit --autostart) und von der Desktop-Verknüpfung benutzt.
DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "$DIR" || exit 1

# Beim Autostart kurz warten, bis der Desktop fertig ist
[ "${1:-}" = "--autostart" ] && sleep 5

LOG_DIR="${HOME}/.cache/ewp"
mkdir -p "$LOG_DIR" 2>/dev/null
LOG="${LOG_DIR}/$(basename "$DIR").log"
# Log klein halten (über 1 MB -> alte Datei wegschieben)
[ -f "$LOG" ] && [ "$(stat -c %s "$LOG" 2>/dev/null || echo 0)" -gt 1048576 ] && mv -f "$LOG" "${LOG}.1"
exec python3 "$DIR/main.py" >> "$LOG" 2>&1
```

## 7. Vorlage `installieren.desktop`

Nur `Name` anpassen. Die `Exec`-Zeile genau so übernehmen (erprobt mit pcmanfm/libfm: `%k` ist dort
der Ordner, ohne Anführungszeichen – daher `"$*"`; `desktop-file-validate` meckert, das ist egal).

```ini
[Desktop Entry]
Type=Application
Name=Mein Projekt installieren
Comment=Installiert oder aktualisiert das Programm aus diesem Ordner (z. B. vom USB-Stick)
Exec=bash -c 'd="$*"; [ -d "$d" ] || d="$(dirname "$d")"; [ -f "$d/install.sh" ] && exec bash "$d/install.sh"; echo "install.sh nicht gefunden in: $d"; read -r -p "Enter drücken zum Schließen ..." _' installieren %k
Icon=system-software-install
Terminal=true
Categories=Utility;
```

README-Abschnitt dazu (Namen anpassen):

```markdown
### Ohne Updater: vom USB-Stick (auch ohne Internet am Pi)

1. Am PC im Browser bei GitHub anmelden, bei diesem Repo **Code → Download ZIP**.
2. ZIP **entpacken** und den Ordner `<REPO>-main` auf einen USB-Stick kopieren.
3. Stick am Pi einstecken, den Ordner öffnen und **`installieren.desktop`** doppelklicken.
4. Bei der Frage **„Ausführen“** oder **„Im Terminal ausführen“** drücken – beides installiert.
   Ein Terminalfenster zeigt den Fortschritt; am Ende **Enter** drücken.
```

## 8. Vorlage `CLAUDE.md`

```markdown
# Hinweise für Claude

<Ein Satz, was das Programm macht.> Wird über den EWP-Updater (Repo `EduardTele/setup_ewp_rpi`)
installiert und aktualisiert. Muss auf Buster (Python 3.7) und Bookworm/Trixie laufen.

- `install.sh`: nur den Block „Projekt-Einstellungen“ ändern; Schlüssel nur über `gh_curl`,
  nie ausgeben; Pakete nur per `apt-get`, kein `pip`
- Keine festen Pfade (`/home/pi/...`), immer relativ zum eigenen Ordner
- Alles, was das Programm zur Laufzeit in seinen Ordner schreibt, gehört in `KEEP`
- Installation muss auf zwei Wegen gehen: Updater und USB-Stick (Doppelklick auf
  `installieren.desktop` im entpackten ZIP). Beide in der README beschreiben; nach Änderungen an
  `install.sh` beide testen. Gilt auch für jedes neue Projekt.

## Bei jeder Änderung
1. Backup nach `backups/v<alte Version>/`
2. Version in `version.xml` und `APP_VERSION` (install.sh) erhöhen, `CHANGELOG.md` ergänzen
3. Pushen und Pull Request nach `main`

Lokale Daten am Pi (nie überschreiben): <z. B. app_settings.json, Protokolle/>
```

## 9. Prüfliste vor dem Pull Request

- [ ] `bash -n install.sh` und `bash -n <startskript>` ohne Fehler
- [ ] Python-Dateien mit Python-3.7-Syntax (`python3 -c "import ast;ast.parse(open('x.py').read(),feature_version=(3,7))"`)
- [ ] `version.xml` und `APP_VERSION` gleich und erhöht, `CHANGELOG.md` ergänzt, Backup angelegt
- [ ] Alles, was das Programm zur Laufzeit schreibt, steht in `KEEP`
- [ ] Keine festen Pfade (`/home/pi`), keine Windows-Zeilenenden in `.sh`/`.py`
- [ ] Kein Schlüssel/Token in Dateien, Ausgaben oder Befehlszeilen
- [ ] `installieren.desktop` vorhanden, README beschreibt Updater **und** USB-Stick
- [ ] Beide Wege getestet: `cat install.sh | bash` (wie Updater, wartet nicht) und
      `bash <entpacktes ZIP>/install.sh` (lokal, wartet am Ende auf Enter)
