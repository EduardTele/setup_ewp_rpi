#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EWP Touch - Updater

Zeigt eine Liste von Projekten (z. B. von GitHub). Ein Druck auf
"Aktualisieren" führt den hinterlegten Befehl in einem Terminal-Fenster aus,
damit Menüs und Rückfragen der Installer normal bedienbar sind.

Die Projektliste steht in ~/.config/ewp-updater/projects.json. Diese Datei
gehört dem jeweiligen System und wird bei Updates des Updaters NIE überschrieben.

Versionsprüfung:
  - Version auf GitHub: <version>1.2.3</version> aus der Datei version.xml im
    selben Repo wie der Befehl. Fehlt sie, wird die Datei des Befehls geprüft.
  - Installierte Version: schreiben die Installer selbst nach
    /var/lib/ewp-updater/versions/<besitzer>_<repo>. Für andere Projekte merkt
    sich der Updater die Version nach einem erfolgreichen Lauf (Code 0).

Private Repos (GitUSB):
  - Ein GitHub-Zugangsschlüssel (Fine-grained Token, nur Lesen) liegt mit PIN
    verschlüsselt als ewp-github.key auf einem USB-Stick. Einstellungen ->
    "GitUSB hinzufügen" liest ihn ein und speichert ihn in
    ~/.config/ewp-updater/github.key (Rechte 600).
  - Der Schlüssel wird nur an raw.githubusercontent.com und api.github.com
    gesendet und dem Terminal als EWP_GITHUB_TOKEN übergeben (nie im Befehlstext).
  - Stick erstellen: Einstellungen -> "GitUSB-Stick erstellen" oder
    python3 ewp_updater.py --make-gitusb [ordner-des-sticks]
"""
import os
import re
import sys
import json
import glob
import time
import fcntl
import queue
import shlex
import shutil
import hashlib
import getpass
import datetime
import threading
import subprocess
import urllib.error
import urllib.parse
import urllib.request
try:
    import tkinter as tk
except ImportError:      # --make-gitusb geht auch ohne Oberfläche
    tk = None

APP_VERSION = "1.6.0"

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_FILE = os.path.join(APP_DIR, "updater-icon.png")
CONFIG_DIR = os.path.expanduser("~/.config/ewp-updater")
CONFIG_FILE = os.path.join(CONFIG_DIR, "projects.json")
INSTALLED_FILE = os.path.join(CONFIG_DIR, "installed.json")
SYSTEM_VERSION_DIR = "/var/lib/ewp-updater/versions"
SHOW_REQUEST = "/tmp/ewp_updater_%d.show" % os.getuid()

# GitHub-Zugangsschlüssel (GitUSB)
GITHUB_KEY_FILE = os.path.join(CONFIG_DIR, "github.key")
GITHUB_INFO_FILE = os.path.join(CONFIG_DIR, "github.json")   # Benutzername, Ablaufdatum (nicht geheim)
GITUSB_NAME = "ewp-github.key"
GITUSB_MAGIC = "EWP-GITHUB-KEY-1"
GITHUB_HOSTS = ("raw.githubusercontent.com", "api.github.com")
GITHUB_API = "https://api.github.com"
TOKEN_RE = re.compile(r"[A-Za-z0-9_]{20,255}")
PIN_MIN, PIN_MAX = 6, 12
OPENSSL_ARGS = ["enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-md", "sha256", "-a", "-A"]
TOKEN_HANDOVER_PREFIX = "ewp_updater_token_"

# Autostart: ein Installer legt ~/.config/ewp-updater/apps/<besitzer>_<repo>.conf an
# (NAME=..., START=<startskript>, ARGS=..., LAUNCHER=<verknüpfung>.desktop). Dann zeigt der
# Updater beim Projekt einen Autostart-Schalter, der ~/.config/autostart/ewp-<besitzer>_<repo>.desktop
# anlegt/löscht. Wird das Projekt aus der Liste gelöscht, entfernt er Autostart und Verknüpfung.
APPS_DIR = os.path.join(CONFIG_DIR, "apps")
AUTOSTART_DIR = os.path.expanduser("~/.config/autostart")

RAW_RE = re.compile(r"https://raw\.githubusercontent\.com/([^/\s\"'?]+)/([^/\s\"'?]+)/([^/\s\"'?]+)/[^\s\"'?]+")
XML_RE = re.compile(r"<version>\s*([^<\s]+)\s*</version>", re.I)
VERSION_RE = re.compile(r"^[ \t]*(?:export[ \t]+)?[A-Z][A-Z0-9_]*VERSION[ \t]*=[ \t]*[\"']?([0-9][0-9A-Za-z.+-]*)", re.M)

# Befehl für Repos, die über "Repos von GitHub hinzufügen" eingetragen werden. Der Schlüssel
# steht beim Ausführen in $EWP_GITHUB_TOKEN und wird nur dann als Header mitgeschickt.
INSTALL_CMD = ("curl -sSL ${EWP_GITHUB_TOKEN:+-H \"Authorization: token $EWP_GITHUB_TOKEN\"} "
               "\"https://raw.githubusercontent.com/%s/%s/%s/install.sh?$(date +%%s)\" | bash")

# Die Standardprojekte sind öffentlich und bleiben beim gewohnten Befehl
DEFAULT_PROJECTS = [
    {"title": "Display-Treiber",
     "command": "curl -sSL \"https://raw.githubusercontent.com/EduardTele/display_hat_rpi/main/install.sh?$(date +%s)\" | bash"},
    {"title": "Setup",
     "command": "curl -sSL \"https://raw.githubusercontent.com/EduardTele/setup_ewp_rpi/main/install.sh?$(date +%s)\" | bash"},
]

COL = {
    "bg": "#0F1E36", "card": "#162B4D", "card2": "#1D3760", "line": "#2A4A7A",
    "text": "#F1F5F9", "muted": "#9FB3CF", "accent": "#38BDF8", "accent2": "#0EA5E9",
    "ok": "#22C55E", "err": "#EF4444", "btn": "#24406B", "yellow": "#FBBF24",
}
FONT = "DejaVu Sans"
MONO = "DejaVu Sans Mono"


# ------------------------------------------------------------------
# Projektliste laden / speichern
# ------------------------------------------------------------------
def load_projects():
    """Liest die Projektliste. Fehlt sie, wird sie einmalig mit den Standardprojekten angelegt."""
    if not os.path.exists(CONFIG_FILE):
        save_projects(DEFAULT_PROJECTS)
        return [dict(p) for p in DEFAULT_PROJECTS], ""
    try:
        with open(CONFIG_FILE) as f:
            data = json.load(f)
        projects = []
        for p in data.get("projects", []):
            if p.get("title") and p.get("command"):
                entry = {"title": str(p["title"]), "command": str(p["command"])}
                if p.get("version_url"):
                    entry["version_url"] = str(p["version_url"])
                projects.append(entry)
        return projects, ""
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
        # Defekte Datei nicht stillschweigend überschreiben, sondern sichern
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        broken = CONFIG_FILE + ".defekt-" + stamp
        try:
            shutil.copy2(CONFIG_FILE, broken)
        except OSError:
            broken = ""
        save_projects(DEFAULT_PROJECTS)
        msg = "Die Projektliste war beschädigt und wurde neu angelegt."
        if broken:
            msg += " Alte Datei gesichert: " + broken.replace(os.path.expanduser("~"), "~")
        return [dict(p) for p in DEFAULT_PROJECTS], msg


def save_projects(projects):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"version": 1, "projects": projects}, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CONFIG_FILE)


# ------------------------------------------------------------------
# Versionen
# ------------------------------------------------------------------
def version_url(project):
    """Adresse der version.xml (eigene Angabe oder im selben Repo wie der Befehl)."""
    own = project.get("version_url", "").strip()
    if own:
        return own
    m = RAW_RE.search(project["command"])
    if not m:
        return ""
    return "https://raw.githubusercontent.com/%s/%s/%s/version.xml" % m.groups()


def fallback_url(project):
    """Datei des Befehls - wird geprüft, falls es keine version.xml gibt."""
    m = RAW_RE.search(project["command"])
    return m.group(0) if m else ""


def system_version_file(url):
    m = RAW_RE.match(url)
    if not m:
        return ""
    return os.path.join(SYSTEM_VERSION_DIR, "%s_%s" % (m.group(1), m.group(2)))


def _load_installed():
    try:
        with open(INSTALLED_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def read_installed(url):
    """Installierte Version: zuerst die Datei des Installers, sonst die vom Updater gemerkte."""
    sf = system_version_file(url)
    if sf:
        try:
            with open(sf) as f:
                v = f.read().strip()
            if v:
                return v
        except OSError:
            pass
    return str(_load_installed().get(url, "")).strip()


def mark_installed(url, version):
    data = _load_installed()
    data[url] = version
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = INSTALLED_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, INSTALLED_FILE)


def _download(url, timeout):
    sep = "&" if "?" in url else "?"
    req = _request(url + sep + "t=%d" % int(time.time()), load_token(),
                   {"Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(1024 * 1024).decode("utf-8", "replace")


def parse_version(data):
    m = XML_RE.search(data) or VERSION_RE.search(data)
    if m:
        return m.group(1)
    return "#" + hashlib.sha256(data.encode("utf-8")).hexdigest()[:7]


def fetch_remote_version(url, timeout=8, fallback=""):
    """Version auf GitHub (immer frisch). Fehlt version.xml (404), wird fallback geprüft."""
    try:
        return parse_version(_download(url, timeout))
    except urllib.error.HTTPError as err:
        if err.code == 404 and fallback and fallback != url:
            return parse_version(_download(fallback, timeout))
        raise


# ------------------------------------------------------------------
# GitHub-Zugangsschlüssel (GitUSB)
# ------------------------------------------------------------------
class GitHubError(Exception):
    """Fehler mit verständlicher deutscher Meldung."""


def is_github_url(url):
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and (parts.hostname or "").lower() in GITHUB_HOSTS


def _request(url, token="", headers=None):
    """Anfrage; der Schlüssel geht nur an GitHub-Adressen und nicht bei Weiterleitungen mit."""
    h = {"User-Agent": "ewp-updater"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    if token and is_github_url(url):
        req.add_unredirected_header("Authorization", "token " + token)
    return req


def load_token():
    try:
        with open(GITHUB_KEY_FILE) as f:
            token = f.readline().strip()
    except OSError:
        return ""
    return token if TOKEN_RE.fullmatch(token) else ""


def load_github_info():
    try:
        with open(GITHUB_INFO_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_private(path, text):
    """Datei nur für den Besitzer lesbar (600) schreiben."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, text.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def save_token(token, login, expires=""):
    _write_private(GITHUB_KEY_FILE, token + "\n")
    _write_private(GITHUB_INFO_FILE, json.dumps({"login": login, "expires": expires}))


def remove_token():
    """Schlüssel löschen. Rückgabe: True, wenn danach keine Schlüsseldatei mehr da ist."""
    for path in (GITHUB_KEY_FILE, GITHUB_KEY_FILE + ".tmp", GITHUB_INFO_FILE):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError:
            pass
    return not os.path.exists(GITHUB_KEY_FILE)


def fmt_expiry(value):
    """'2027-03-01 00:00:00 UTC' -> '01.03.2027'"""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", value or "")
    return "%s.%s.%s" % (m.group(3), m.group(2), m.group(1)) if m else ""


def github_api(path, token, timeout=15):
    """GitHub-API abfragen -> (daten, header)."""
    url = path if path.startswith("https://") else GITHUB_API + path
    req = _request(url, token, {"Accept": "application/vnd.github+json",
                                "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8")), r.headers
    except urllib.error.HTTPError as err:
        if err.code == 401:
            raise GitHubError("Der GitHub-Schlüssel ist ungültig oder abgelaufen.")
        if err.code in (403, 429) and err.headers.get("X-RateLimit-Remaining") == "0":
            raise GitHubError("GitHub-Abfragelimit erreicht – bitte später erneut versuchen.")
        if err.code == 403:
            raise GitHubError("Keine Berechtigung – Rechte des GitHub-Schlüssels prüfen.")
        if err.code == 404:
            raise GitHubError("Nicht gefunden (404).")
        raise GitHubError("GitHub meldet Fehler %d." % err.code)
    except (urllib.error.URLError, OSError):
        raise GitHubError("GitHub nicht erreichbar – Internetverbindung prüfen.")
    except ValueError:
        raise GitHubError("Unerwartete Antwort von GitHub.")


def github_check_token(token):
    """Schlüssel prüfen -> (benutzername, ablaufdatum). Wirft GitHubError."""
    if not TOKEN_RE.fullmatch(token or ""):
        raise GitHubError("Das ist kein gültiger GitHub-Schlüssel.")
    data, headers = github_api("/user", token)
    login = str(data.get("login", "")) if isinstance(data, dict) else ""
    if not login:
        raise GitHubError("Unerwartete Antwort von GitHub.")
    return login, headers.get("GitHub-Authentication-Token-Expiration", "") or ""


def github_list_repos(token):
    """Alle Repos, auf die der Schlüssel Zugriff hat (mit Seitenweise-Abruf)."""
    url = GITHUB_API + "/user/repos?per_page=100&sort=updated"
    repos = []
    for _ in range(30):
        data, headers = github_api(url, token)
        if not isinstance(data, list):
            raise GitHubError("Unerwartete Antwort von GitHub.")
        for r in data:
            try:
                repos.append({"owner": r["owner"]["login"], "name": r["name"],
                              "branch": r.get("default_branch") or "main",
                              "private": bool(r.get("private")),
                              "description": r.get("description") or ""})
            except (KeyError, TypeError):
                continue
        m = re.search(r'<([^>]+)>;\s*rel="next"', headers.get("Link", "") or "")
        if not m or not is_github_url(m.group(1)):
            break
        url = m.group(1)
    return repos


def github_has_file(token, owner, name, branch, path="install.sh"):
    """True / False (404) / None (unklar)."""
    try:
        github_api("/repos/%s/%s/contents/%s?ref=%s" % (
            urllib.parse.quote(owner), urllib.parse.quote(name), path,
            urllib.parse.quote(branch, safe="")), token)
        return True
    except GitHubError as err:
        return False if "404" in str(err) else None


def readable_title(name):
    return re.sub(r"\s+", " ", re.sub(r"[_\-.]+", " ", name)).strip() or name


def _openssl(args, data, pin):
    """openssl enc aufrufen; die PIN geht über eine Pipe (nicht in der Befehlszeile)."""
    if not shutil.which("openssl"):
        raise GitHubError("Das Programm openssl fehlt (sudo apt install openssl).")
    r, w = os.pipe()
    try:
        os.write(w, (pin + "\n").encode("utf-8"))
        os.close(w)
        w = None
        p = subprocess.run(["openssl"] + OPENSSL_ARGS + args + ["-pass", "fd:%d" % r],
                           input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           pass_fds=(r,), timeout=120)
    finally:
        os.close(r)
        if w is not None:
            os.close(w)
    return p.returncode, p.stdout


def encrypt_token(token, pin):
    rc, out = _openssl(["-salt"], (GITUSB_MAGIC + "\n" + token + "\n").encode("utf-8"), pin)
    if rc != 0 or not out.strip():
        raise GitHubError("Verschlüsseln fehlgeschlagen.")
    return ("# EWP GitUSB-Schlüssel (GitHub-Token, mit PIN verschlüsselt)\n"
            + out.decode("ascii").strip() + "\n")


def decrypt_token(text, pin):
    data = "".join(l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#"))
    if not data:
        raise GitHubError("Die Schlüsseldatei ist leer oder beschädigt.")
    rc, out = _openssl(["-d"], data.encode("ascii", "replace"), pin)
    lines = out.decode("utf-8", "replace").splitlines() if rc == 0 else []
    if len(lines) < 2 or lines[0] != GITUSB_MAGIC:
        raise GitHubError("Falsche PIN (oder die Schlüsseldatei ist beschädigt).")
    token = lines[1].strip()
    if not TOKEN_RE.fullmatch(token):
        raise GitHubError("Die Schlüsseldatei ist beschädigt.")
    return token


SYSTEM_MOUNTS = ("/", "/boot", "/boot/firmware", "/home", "/var", "/usr", "/tmp")


def _unescape_mount(path):
    """In /proc/mounts stehen Leerzeichen usw. als \\040."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), path)


def _is_usb_device(dev):
    """Hängt das Blockgerät (z. B. /dev/sda1) am USB?"""
    if not dev.startswith("/dev/"):
        return False
    try:
        name = os.path.basename(os.path.realpath(dev))
        return "/usb" in os.path.realpath("/sys/class/block/" + name)
    except OSError:
        return False


def usb_mounts():
    """Eingehängte USB-Sticks: alles unter /media und /run/media sowie jedes
    eingehängte USB-Laufwerk (ohne die Systempartitionen)."""
    user = getpass.getuser()
    found = []

    def add(path):
        if path not in found and path not in SYSTEM_MOUNTS and os.path.isdir(path):
            found.append(path)

    try:
        with open("/proc/self/mounts") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    for line in lines:
        parts = line.split()
        if len(parts) < 2:
            continue
        dev, mnt = parts[0], _unescape_mount(parts[1])
        if mnt.startswith(("/media/", "/run/media/")) or _is_usb_device(dev):
            add(mnt)
    for pattern in ("/media/%s/*" % user, "/media/*", "/run/media/%s/*" % user):
        for path in sorted(glob.glob(pattern)):
            if os.path.ismount(path):
                add(path)
    return found


def find_gitusb_keys():
    """ewp-github.key im obersten Ordner der Sticks (Groß-/Kleinschreibung egal, auch
    mit angehängtem .txt, wie es beim Kopieren unter Windows passieren kann)."""
    names = (GITUSB_NAME.lower(), GITUSB_NAME.lower() + ".txt")
    found = []
    for m in usb_mounts():
        try:
            entries = sorted(os.listdir(m))
        except OSError:
            continue
        for e in entries:
            path = os.path.join(m, e)
            if e.lower() in names and os.path.isfile(path):
                found.append(path)
    return found


def write_gitusb(mount, token, pin):
    """Verschlüsselten Schlüssel auf den Stick schreiben -> Dateipfad."""
    text = encrypt_token(token, pin)
    if decrypt_token(text, pin) != token:
        raise GitHubError("Prüfung nach dem Verschlüsseln fehlgeschlagen.")
    path = os.path.join(mount, GITUSB_NAME)
    try:
        with open(path, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    except OSError as err:
        raise GitHubError("Konnte nicht auf den Stick schreiben: %s" % err.strerror)
    subprocess.run(["sync"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return path


def app_key(project):
    """'<besitzer>_<repo>' wie im Befehl geschrieben (für Autostart-Dateien)."""
    for text in (project.get("command", ""), project.get("version_url", "")):
        m = RAW_RE.search(text or "")
        if m:
            return "%s_%s" % (m.group(1), m.group(2))
    return ""


def app_info(project):
    """Vom Installer hinterlegte Startdaten -> dict oder None (dann kein Autostart-Schalter)."""
    key = app_key(project)
    if not key:
        return None
    info = {}
    try:
        with open(os.path.join(APPS_DIR, key + ".conf")) as f:
            for line in f:
                k, sep, v = line.rstrip("\n").partition("=")
                if sep:
                    info[k.strip()] = v.strip()
    except OSError:
        return None
    if not info.get("START"):
        return None
    info["key"] = key
    return info


def autostart_file(key):
    return os.path.join(AUTOSTART_DIR, "ewp-%s.desktop" % key)


def autostart_enabled(key):
    try:
        with open(autostart_file(key)) as f:
            text = f.read()
    except OSError:
        return False
    return not re.search(r"^\s*Hidden\s*=\s*true", text, re.M | re.I)


def _desktop_quote(path):
    return '"%s"' % re.sub(r'(["`$\\])', r"\\\1", path)


def set_autostart(info, on):
    path = autostart_file(info["key"])
    if not on:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return not os.path.exists(path)
    os.makedirs(AUTOSTART_DIR, exist_ok=True)
    exec_line = _desktop_quote(info["START"])
    if info.get("ARGS"):
        exec_line += " " + info["ARGS"]
    text = ("[Desktop Entry]\n"
            "Type=Application\n"
            "Name=%s\n"
            "Comment=Autostart über den EWP-Updater\n"
            "Exec=%s\n"
            "Terminal=false\n"
            "X-GNOME-Autostart-enabled=true\n" % (info.get("NAME") or info["key"], exec_line))
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, path)
    return True


def launcher_path(info):
    """Verknüpfung des Projekts, nur wenn sie eine .desktop-Datei im eigenen Home-Ordner ist."""
    path = (info or {}).get("LAUNCHER", "")
    if not path.endswith(".desktop"):
        return ""
    real = os.path.realpath(path)
    home = os.path.realpath(os.path.expanduser("~"))
    return real if real.startswith(home + os.sep) else ""


def remove_launcher(info):
    path = launcher_path(info)
    if path:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
    return path


def repo_of(project):
    """(besitzer, repo) in Kleinbuchstaben aus Befehl oder Versionsprüfung."""
    for text in (project.get("command", ""), project.get("version_url", "")):
        m = RAW_RE.search(text or "")
        if m:
            return m.group(1).lower(), m.group(2).lower()
    return None


def _as_tuple(v):
    if re.fullmatch(r"\d+(\.\d+)*", v or ""):
        return tuple(int(x) for x in v.split("."))
    return None


def compare_versions(installed, remote):
    """'unknown', 'same', 'newer' (GitHub neuer) oder 'older' (installiert neuer)."""
    if not installed:
        return "unknown"
    if installed == remote:
        return "same"
    a, b = _as_tuple(installed), _as_tuple(remote)
    if a is not None and b is not None:
        a, b = a + (0,) * (len(b) - len(a)), b + (0,) * (len(a) - len(b))
        if a == b:
            return "same"
        return "newer" if b > a else "older"
    return "newer"


def fmt_ver(v):
    if not v:
        return "?"
    if v.startswith("#"):
        return "Stand " + v[1:]
    return "v" + v if v[0].isdigit() else v


# ------------------------------------------------------------------
# Befehl in einem Terminal-Fenster ausführen
# ------------------------------------------------------------------
def _lxterminal_no_remote():
    """Neuere lxterminal-Versionen kennen --no-remote (eigener Prozess je Fenster)."""
    try:
        out = subprocess.run(["lxterminal", "--help"], stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, universal_newlines=True, timeout=5).stdout
        return "--no-remote" in out
    except Exception:  # noqa
        return False


def _handover_dir():
    run = os.environ.get("XDG_RUNTIME_DIR", "")
    if run and os.path.isdir(run) and os.access(run, os.W_OK):
        return run
    return CONFIG_DIR


def cleanup_token_handover(max_age=600):
    """Liegengebliebene Übergabedateien (z. B. Terminal startete nicht) entfernen."""
    for path in glob.glob(os.path.join(_handover_dir(), TOKEN_HANDOVER_PREFIX + "*")):
        try:
            if time.time() - os.path.getmtime(path) > max_age:
                os.remove(path)
        except OSError:
            pass


def token_handover():
    """Schlüssel für das Terminal in einer Datei (600) bereitlegen -> Pfad oder ''.
    So steht er nie im Befehlstext; das Terminal liest ihn ein und löscht die Datei sofort."""
    token = load_token()
    if not token:
        return ""
    path = os.path.join(_handover_dir(), "%s%d_%d" % (TOKEN_HANDOVER_PREFIX, os.getuid(),
                                                       int(time.time() * 1000)))
    try:
        _write_private(path, token + "\n")
    except OSError:
        return ""
    return path


def open_terminal(title, command, mark_url="", mark_version=""):
    """Startet den Befehl im Terminal. Rückgabe: Datei, die am Ende angelegt wird."""
    done_file = "/tmp/ewp_updater_%d_%d.done" % (os.getuid(), int(time.time() * 1000))
    # GitHub-Schlüssel als Umgebungsvariable EWP_GITHUB_TOKEN (nicht im Befehlstext)
    key_file = token_handover()
    key = ""
    if key_file:
        q = shlex.quote(key_file)
        key = ("EWP_GITHUB_TOKEN=\"$(head -n 1 %s 2>/dev/null)\"; rm -f %s; "
               "[ -n \"$EWP_GITHUB_TOKEN\" ] && export EWP_GITHUB_TOKEN || unset EWP_GITHUB_TOKEN; " % (q, q))
    # Nach erfolgreichem Lauf die Version merken (für Projekte ohne eigene Versionsdatei)
    mark = ""
    if mark_url and mark_version:
        mark = "%s %s --mark %s %s >/dev/null 2>&1; " % (
            shlex.quote(sys.executable or "python3"), shlex.quote(os.path.abspath(__file__)),
            shlex.quote(mark_url), shlex.quote(mark_version))
    # Am Ende ein Fenster mit OK-Knopf (per Touch/Maus antippbar), sonst Enter
    # Die Merker-Datei wird auch angelegt, wenn das Fenster vorzeitig geschlossen wird
    script = (key + "trap " + shlex.quote("touch " + shlex.quote(done_file)) + " EXIT; "
              "trap 'exit 129' HUP INT TERM; " +
              command + "; rc=$?; echo; "
              "if [ $rc -eq 0 ]; then " + mark + "m='Fertig.'; else m=\"Beendet mit Fehlercode $rc.\"; fi; "
              "echo \"$m\"; "
              "if command -v dialog >/dev/null 2>&1; then "
              "dialog --title 'Updater' --ok-label 'Fenster schließen' --msgbox \"$m\" 7 46; "
              "else read -r -p 'Enter drücken zum Schließen ...' _; fi")
    try:
        if shutil.which("lxterminal"):
            cmd = ["lxterminal", "--title=" + title, "--geometry=84x26"]
            if _lxterminal_no_remote():
                cmd.append("--no-remote")
            cmd += ["-e", "bash -c " + shlex.quote(script)]
        elif shutil.which("x-terminal-emulator"):
            cmd = ["x-terminal-emulator", "-e", "bash", "-c", script]
        elif shutil.which("xterm"):
            cmd = ["xterm", "-T", title, "-e", "bash", "-c", script]
        else:
            raise RuntimeError("Kein Terminal-Programm gefunden (lxterminal, x-terminal-emulator, xterm).")
        subprocess.Popen(cmd, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        if key_file:
            try:
                os.remove(key_file)
            except OSError:
                pass
        raise
    return done_file


# ------------------------------------------------------------------
# Oberfläche
# ------------------------------------------------------------------
class UpdaterApp:
    def __init__(self, root):
        self.root = root
        self.projects, self.notice = load_projects()
        self.remote = {}          # url -> ("ok", version) | ("error", text) | ("checking", "")
        self.results = queue.Queue()
        self.cards = []           # Widgets der Projektkarten in der Hauptansicht
        self.main_visible = False
        self.fullscreen = False
        self.running = None       # (Titel, Merker-Datei) eines laufenden Updates
        self.ui_q = queue.Queue()  # Ergebnisse von Hintergrund-Aufgaben (GitHub)
        self.view = 0             # zählt Ansichtswechsel; alte Ergebnisse werden verworfen
        self.gh_state = None      # None (ungeprüft) | "ok" | "invalid" | "offline"
        cleanup_token_handover()

        root.title("EWP Touch – Updater v%s" % APP_VERSION)
        root.configure(bg=COL["bg"])
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        if sw <= 1024 or sh <= 600:
            root.geometry("%dx%d+0+0" % (sw, sh))
            root.attributes("-fullscreen", True)
            self.fullscreen = True
        else:
            root.geometry("800x480+%d+%d" % ((sw - 800) // 2, (sh - 480) // 2))
        root.protocol("WM_DELETE_WINDOW", root.destroy)

        self.icon = None
        try:
            img = tk.PhotoImage(file=ICON_FILE)
            self.icon = img.subsample(max(1, img.width() // 56))
            root.iconphoto(True, img)
        except tk.TclError:
            pass

        self.build_header()
        self.body = tk.Frame(root, bg=COL["bg"])
        self.body.pack(fill="both", expand=True, padx=18, pady=(4, 14))
        self.show_main(self.notice)
        self.check_all()
        self.root.after(200, self.poll_results)
        self.root.after(3000, self.refresh_installed)
        self.root.after(500, self.watch)

    # ---------- Bausteine ----------
    def build_header(self):
        head = tk.Frame(self.root, bg=COL["bg"])
        head.pack(fill="x", padx=18, pady=(12, 4))
        if self.icon:
            tk.Label(head, image=self.icon, bg=COL["bg"]).pack(side="left", padx=(0, 12))
        box = tk.Frame(head, bg=COL["bg"])
        box.pack(side="left", fill="x", expand=True)
        row = tk.Frame(box, bg=COL["bg"])
        row.pack(anchor="w")
        tk.Label(row, text="Updater", font=(FONT, 20, "bold"), fg=COL["text"],
                 bg=COL["bg"]).pack(side="left")
        tk.Label(row, text="v" + APP_VERSION, font=(FONT, 10), fg=COL["muted"],
                 bg=COL["bg"]).pack(side="left", padx=(8, 0), pady=(8, 0))
        self.subtitle = tk.Label(box, text="Projekte von GitHub aktualisieren", font=(FONT, 11),
                                 fg=COL["muted"], bg=COL["bg"])
        self.subtitle.pack(anchor="w")
        self.button(head, "✕  Abbrechen", self.root.destroy, kind="danger").pack(side="right")

    def button(self, parent, text, cmd, kind="normal", small=False):
        colors = {
            "primary": (COL["accent"], "#06263F", COL["accent2"]),
            "normal": (COL["btn"], COL["text"], COL["line"]),
            "danger": ("#B91C1C", "#FFFFFF", "#DC2626"),
            "update": (COL["yellow"], "#2A1A00", "#F59E0B"),
            "ghost": (COL["bg"], COL["muted"], COL["card"]),
        }[kind]
        return tk.Button(parent, text=text, command=cmd,
                         font=(FONT, 11 if small else 13, "bold"),
                         bg=colors[0], fg=colors[1], activebackground=colors[2],
                         activeforeground=colors[1], relief="flat", bd=0, highlightthickness=0,
                         padx=12 if small else 18, pady=6 if small else 10, cursor="hand2")

    def card(self, parent):
        return tk.Frame(parent, bg=COL["card"], highlightbackground=COL["line"], highlightthickness=1)

    def clear(self):
        self.main_visible = False
        self.cards = []
        self.view += 1
        self.root.unbind("<Key>")
        for w in self.body.winfo_children():
            w.destroy()

    def bg(self, func, done, *args):
        """func(*args) im Hintergrund ausführen; done(ok, ergebnis) danach in der Oberfläche,
        aber nur, wenn die Ansicht inzwischen nicht gewechselt wurde."""
        view = self.view

        def work():
            try:
                res = (True, func(*args))
            except GitHubError as err:
                res = (False, str(err))
            except Exception as err:  # noqa
                res = (False, "Fehler: %s" % err)
            self.ui_q.put((view, done, res))

        threading.Thread(target=work, daemon=True).start()

    # ---------- Versionsprüfung ----------
    def check_all(self):
        seen = set()
        for p in self.projects:
            url = version_url(p)
            if url and url not in seen:
                seen.add(url)
                self.check(url, fallback_url(p))

    def check(self, url, fallback=""):
        self.remote[url] = ("checking", "")

        def work():
            try:
                self.results.put((url, ("ok", fetch_remote_version(url, fallback=fallback))))
            except urllib.error.HTTPError as err:
                # 404 bei raw.githubusercontent.com: Datei fehlt oder Repo ist privat
                self.results.put((url, ("error", "noaccess" if err.code in (401, 403, 404) else "")))
            except Exception:  # noqa
                self.results.put((url, ("error", "")))

        threading.Thread(target=work, daemon=True).start()

    def poll_results(self):
        changed = False
        try:
            while True:
                url, res = self.results.get_nowait()
                self.remote[url] = res
                changed = True
        except queue.Empty:
            pass
        if changed:
            self.update_cards()
        try:
            while True:
                view, done, res = self.ui_q.get_nowait()
                if view == self.view:
                    done(*res)
        except queue.Empty:
            pass
        self.root.after(200, self.poll_results)

    def refresh_installed(self):
        # Lokale Versionsdateien regelmäßig neu lesen (z. B. nach einem Update im Terminal)
        if self.main_visible:
            self.update_cards()
        self.root.after(3000, self.refresh_installed)

    def project_state(self, p):
        """-> (zustand, installiert, github)"""
        url = version_url(p)
        if not url:
            return "none", "", ""
        installed = read_installed(url)
        kind, value = self.remote.get(url, ("checking", ""))
        if kind == "checking":
            return "checking", installed, ""
        if kind == "error":
            return ("noaccess" if value == "noaccess" else "error"), installed, ""
        return compare_versions(installed, value), installed, value

    def describe(self, state, installed, remote):
        """-> (Statuszeile, Farbe, Knopftext, Knopfart)"""
        if state == "newer":
            return ("●  Neue Version verfügbar:  %s  →  %s" % (fmt_ver(installed), fmt_ver(remote)),
                    COL["yellow"], "Jetzt updaten", "update")
        if state in ("same", "older"):
            extra = "  (neuer als GitHub)" if state == "older" else ""
            return ("✓  Aktuell – %s%s" % (fmt_ver(installed), extra), COL["ok"], "Starten", "primary")
        if state == "unknown":
            return ("GitHub: %s  ·  installierte Version unbekannt" % fmt_ver(remote),
                    COL["accent"], "Aktualisieren", "primary")
        if state == "checking":
            inst = ("Installiert: %s  ·  " % fmt_ver(installed)) if installed else ""
            return (inst + "Prüfe Version auf GitHub …", COL["muted"], "Aktualisieren", "primary")
        if state == "error":
            inst = ("Installiert: %s  ·  " % fmt_ver(installed)) if installed else ""
            return (inst + "GitHub nicht erreichbar", COL["muted"], "Aktualisieren", "primary")
        if state == "noaccess":
            inst = ("Installiert: %s  ·  " % fmt_ver(installed)) if installed else ""
            hint = "Schlüssel hat keinen Zugriff?" if load_token() else "privat? → GitUSB hinzufügen"
            return (inst + "Kein Zugriff (%s)" % hint, "#FCA5A5", "Aktualisieren", "primary")
        return ("Keine Versionsprüfung für diesen Befehl", COL["muted"], "Starten", "primary")

    def update_cards(self):
        if not self.main_visible:
            return
        updates, pending, unclear = 0, 0, 0
        for idx, (frame, status, btn) in enumerate(self.cards):
            state, installed, remote = self.project_state(self.projects[idx])
            text, color, btext, bkind = self.describe(state, installed, remote)
            status.configure(text=text, fg=color)
            colors = {"update": (COL["yellow"], "#2A1A00", "#F59E0B"),
                      "primary": (COL["accent"], "#06263F", COL["accent2"])}[bkind]
            btn.configure(text=btext, bg=colors[0], fg=colors[1], activebackground=colors[2],
                          activeforeground=colors[1])
            frame.configure(highlightbackground=COL["yellow"] if state == "newer" else COL["line"],
                            highlightthickness=2 if state == "newer" else 1)
            updates += state == "newer"
            pending += state == "checking"
            unclear += state in ("unknown", "error", "noaccess")
        if pending:
            self.subtitle.configure(text="Prüfe auf neue Versionen …", fg=COL["muted"])
        elif updates:
            self.subtitle.configure(text="%d Update%s verfügbar" % (updates, "s" if updates > 1 else ""),
                                    fg=COL["yellow"])
        elif self.projects and unclear:
            self.subtitle.configure(text="Keine neuen Versionen gefunden", fg=COL["muted"])
        elif self.projects:
            self.subtitle.configure(text="Alles aktuell", fg=COL["ok"])
        else:
            self.subtitle.configure(text="Projekte von GitHub aktualisieren", fg=COL["muted"])

    def scroll_area(self, parent):
        """Rollbarer Bereich (Scrollbalken breit genug für den Finger)."""
        outer = tk.Frame(parent, bg=COL["bg"])
        canvas = tk.Canvas(outer, bg=COL["bg"], highlightthickness=0, bd=0)
        bar = tk.Scrollbar(outer, orient="vertical", command=canvas.yview, width=22,
                           bg=COL["card2"], troughcolor=COL["bg"], relief="flat", bd=0)
        inner = tk.Frame(canvas, bg=COL["bg"])
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        def update_bar(_e=None):
            canvas.configure(scrollregion=canvas.bbox("all"))
            needed = inner.winfo_reqheight() > canvas.winfo_height() > 1
            if needed and not bar.winfo_ismapped():
                bar.pack(side="right", fill="y", padx=(6, 0), before=canvas)
            elif not needed and bar.winfo_ismapped():
                bar.pack_forget()
                canvas.yview_moveto(0)

        inner.bind("<Configure>", update_bar)
        canvas.bind("<Configure>", lambda e: (canvas.itemconfigure(win, width=e.width), update_bar()))
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        for seq, delta in (("<Button-4>", -2), ("<Button-5>", 2)):
            canvas.bind_all(seq, lambda e, d=delta: canvas.yview_scroll(d, "units"))
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        return outer, inner

    @staticmethod
    def short(text, n):
        return text if len(text) <= n else text[:n - 1] + "…"

    # ---------- Hauptansicht ----------
    def show_main(self, status=""):
        self.clear()
        self.subtitle.configure(text="Projekte von GitHub aktualisieren", fg=COL["muted"])
        area, inner = self.scroll_area(self.body)
        area.pack(fill="both", expand=True)

        if not self.projects:
            c = self.card(inner)
            c.pack(fill="x", pady=4)
            tk.Label(c, text="Noch keine Projekte eingetragen.\nUnter „Einstellungen“ kannst du welche hinzufügen.",
                     font=(FONT, 13), fg=COL["muted"], bg=COL["card"], justify="left").pack(padx=16, pady=16, anchor="w")
        for idx, p in enumerate(self.projects):
            c = self.card(inner)
            c.pack(fill="x", pady=4)
            btn = self.button(c, "Aktualisieren", lambda i=idx: self.show_confirm(i), kind="primary")
            btn.pack(side="right", padx=12, pady=10)
            info = app_info(p)
            if info:
                auto = self.button(c, "", None)
                auto.configure(command=lambda b=auto, inf=info: self.toggle_autostart(b, inf))
                self.style_autostart(auto, autostart_enabled(info["key"]))
                auto.pack(side="right", pady=10)
            txt = tk.Frame(c, bg=COL["card"])
            txt.pack(side="left", fill="x", expand=True, padx=14, pady=8)
            tk.Label(txt, text=self.short(p["title"], 30), font=(FONT, 14, "bold"), fg=COL["text"],
                     bg=COL["card"], anchor="w").pack(anchor="w")
            status_lbl = tk.Label(txt, text="", font=(FONT, 11, "bold"), fg=COL["muted"],
                                  bg=COL["card"], anchor="w")
            status_lbl.pack(anchor="w", pady=(2, 2))
            self.cards.append((c, status_lbl, btn))

        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        tk.Label(bar, text=status, font=(FONT, 11), fg=COL["ok"] if status.startswith("„") else COL["yellow"],
                 bg=COL["bg"], anchor="w", justify="left", wraplength=520).pack(side="left", fill="x", expand=True)
        self.button(bar, "⚙  Einstellungen", self.show_settings).pack(side="right")
        self.button(bar, "↻  Neu prüfen", self.recheck).pack(side="right", padx=(0, 10))
        self.main_visible = True
        self.update_cards()

    def style_autostart(self, b, on):
        if on:
            b.configure(text="Autostart\nAN", bg=COL["ok"], fg="#052E16", activebackground="#16A34A",
                        activeforeground="#052E16")
        else:
            b.configure(text="Autostart\nAUS", bg=COL["btn"], fg=COL["muted"], activebackground=COL["line"],
                        activeforeground=COL["text"])
        b.configure(font=(FONT, 11, "bold"), pady=3, width=9)

    def toggle_autostart(self, b, info):
        on = not autostart_enabled(info["key"])
        try:
            set_autostart(info, on)
        except OSError as err:
            self.show_main("Autostart konnte nicht geändert werden: %s" % err)
            return
        self.style_autostart(b, autostart_enabled(info["key"]))

    def recheck(self):
        self.check_all()
        self.update_cards()

    def show_confirm(self, idx):
        p = self.projects[idx]
        state, installed, remote = self.project_state(p)
        self.clear()
        c = self.card(self.body)
        c.pack(fill="both", expand=True)
        if state == "newer":
            head = "„%s“ auf %s aktualisieren?" % (p["title"], fmt_ver(remote))
        elif state in ("same", "older"):
            head = "„%s“ erneut ausführen?" % p["title"]
        else:
            head = "„%s“ jetzt aktualisieren?" % p["title"]
        tk.Label(c, text=head, font=(FONT, 16, "bold"),
                 fg=COL["text"], bg=COL["card"], wraplength=720, justify="left").pack(anchor="w", padx=16, pady=(16, 4))
        text, color, _, _ = self.describe(state, installed, remote)
        tk.Label(c, text=text, font=(FONT, 12, "bold"), fg=color, bg=COL["card"],
                 wraplength=720, justify="left").pack(anchor="w", padx=16, pady=(0, 8))
        tk.Label(c, text="Es öffnet sich ein Terminal-Fenster. Dort läuft der Installer und\n"
                         "zeigt sein Menü bzw. seine Rückfragen an.",
                 font=(FONT, 12), fg=COL["muted"], bg=COL["card"], justify="left").pack(anchor="w", padx=16)
        tk.Label(c, text="Befehl:", font=(FONT, 11, "bold"), fg=COL["muted"],
                 bg=COL["card"]).pack(anchor="w", padx=16, pady=(14, 2))
        tk.Label(c, text=p["command"], font=(MONO, 10), fg=COL["text"], bg=COL["card2"],
                 wraplength=700, justify="left", padx=10, pady=8).pack(anchor="w", padx=16, fill="x")
        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        _, _, btext, bkind = self.describe(state, installed, remote)
        self.button(bar, btext, lambda: self.run_project(idx), kind=bkind).pack(side="right")
        self.button(bar, "Zurück", lambda: self.show_main()).pack(side="right", padx=(0, 10))

    def run_project(self, idx):
        p = self.projects[idx]
        url = version_url(p)
        kind, value = self.remote.get(url, ("", ""))
        try:
            done = open_terminal("Update: " + p["title"], p["command"],
                                 mark_url=url, mark_version=value if kind == "ok" else "")
        except Exception as err:  # noqa
            self.show_main("Konnte nicht gestartet werden: %s" % err)
            return
        self.running = (p["title"], done)
        self.show_running()
        # Updater aus dem Weg räumen, damit das Terminal-Fenster sichtbar bleibt
        self.root.after(600, self.hide_window)

    def show_running(self):
        title = self.running[0]
        self.clear()
        self.subtitle.configure(text="Update läuft …", fg=COL["yellow"])
        c = self.card(self.body)
        c.pack(fill="both", expand=True)
        tk.Label(c, text="„%s“ läuft im Terminal-Fenster" % title, font=(FONT, 16, "bold"),
                 fg=COL["text"], bg=COL["card"], wraplength=720, justify="left").pack(anchor="w", padx=16, pady=(16, 6))
        tk.Label(c, text="Der Updater blendet sich aus, solange das Update läuft, und kommt\n"
                         "von selbst zurück, sobald das Terminal-Fenster geschlossen ist.\n\n"
                         "Siehst du das Terminal-Fenster nicht? Tippe auf „Terminal anzeigen“.",
                 font=(FONT, 12), fg=COL["muted"], bg=COL["card"], justify="left").pack(anchor="w", padx=16)
        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Terminal anzeigen", self.hide_window, kind="primary").pack(side="right")
        self.button(bar, "Zur Liste", self.leave_running, kind="ghost").pack(side="left")

    def leave_running(self):
        # Falls das Terminal-Fenster schon weg ist, ohne dass es gemeldet wurde
        self.running = None
        self.show_main()

    def hide_window(self):
        try:
            self.root.iconify()
        except tk.TclError:
            pass

    def show_window(self):
        try:
            self.root.deiconify()
            if self.fullscreen:
                self.root.attributes("-fullscreen", True)
            self.root.lift()
            self.root.focus_force()
        except tk.TclError:
            pass

    def watch(self):
        # Ende eines Updates erkennen
        if self.running and os.path.exists(self.running[1]):
            title, done = self.running
            try:
                os.remove(done)
            except OSError:
                pass
            self.running = None
            self.show_window()
            self.show_main("„%s“ beendet." % title)
            self.update_cards()
        # Ein zweiter Start des Updaters (z. B. über das Symbol) holt dieses Fenster nach vorne
        if os.path.exists(SHOW_REQUEST):
            try:
                os.remove(SHOW_REQUEST)
            except OSError:
                pass
            self.show_window()
        self.root.after(500, self.watch)

    # ---------- Einstellungen ----------
    def show_settings(self, status=""):
        self.clear()
        self.subtitle.configure(text="Einstellungen – Projekte verwalten")
        area, inner = self.scroll_area(self.body)
        area.pack(fill="both", expand=True)
        self.github_card(inner, status)

        if not self.projects:
            tk.Label(inner, text="Keine Projekte eingetragen.", font=(FONT, 13),
                     fg=COL["muted"], bg=COL["bg"]).pack(anchor="w", pady=8)
        for idx, p in enumerate(self.projects):
            c = self.card(inner)
            c.pack(fill="x", pady=3)
            btns = tk.Frame(c, bg=COL["card"])
            btns.pack(side="right", padx=8)
            txt = tk.Frame(c, bg=COL["card"])
            txt.pack(side="left", fill="x", expand=True, padx=12, pady=8)
            tk.Label(txt, text=self.short(p["title"], 24), font=(FONT, 13, "bold"), fg=COL["text"],
                     bg=COL["card"], anchor="w").pack(anchor="w")
            tk.Label(txt, text=self.short(p["command"], 30), font=(MONO, 9), fg=COL["muted"],
                     bg=COL["card"], anchor="w").pack(anchor="w")
            self.button(btns, "▲", lambda i=idx: self.move(i, -1), small=True).pack(side="left", padx=2)
            self.button(btns, "▼", lambda i=idx: self.move(i, 1), small=True).pack(side="left", padx=2)
            self.button(btns, "Bearbeiten", lambda i=idx: self.show_edit(i), small=True).pack(side="left", padx=2)
            self.button(btns, "Löschen", lambda i=idx: self.show_delete(i), kind="danger",
                        small=True).pack(side="left", padx=2)

        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Fertig", lambda: self.show_main(), kind="primary").pack(side="right")
        self.button(bar, "+ Neues Projekt", lambda: self.show_edit(None)).pack(side="right", padx=(0, 10))
        missing = [d for d in DEFAULT_PROJECTS if d["command"] not in [p["command"] for p in self.projects]]
        if missing:
            self.button(bar, "Standardprojekte", self.add_defaults, kind="ghost").pack(side="left")
        if status:
            tk.Label(bar, text=status, font=(FONT, 11), fg=COL["ok"], bg=COL["bg"]).pack(side="left", padx=8)

    def move(self, idx, delta):
        j = idx + delta
        if 0 <= j < len(self.projects):
            self.projects[idx], self.projects[j] = self.projects[j], self.projects[idx]
            self.save_and_show("Reihenfolge gespeichert.")

    def add_defaults(self):
        cmds = [p["command"] for p in self.projects]
        for d in DEFAULT_PROJECTS:
            if d["command"] not in cmds:
                self.projects.append(dict(d))
        self.save_and_show("Standardprojekte hinzugefügt.")

    def save_and_show(self, msg):
        try:
            save_projects(self.projects)
            self.show_settings(msg)
        except OSError as err:
            self.show_settings("Speichern fehlgeschlagen: %s" % err)

    def show_edit(self, idx):
        self.clear()
        is_new = idx is None
        p = {"title": "", "command": ""} if is_new else self.projects[idx]
        p_ver = p.get("version_url", "")
        self.subtitle.configure(text="Neues Projekt" if is_new else "Projekt bearbeiten")
        c = self.card(self.body)
        c.pack(fill="both", expand=True)

        def field(label, value, mono=False):
            tk.Label(c, text=label, font=(FONT, 12, "bold"), fg=COL["text"],
                     bg=COL["card"]).pack(anchor="w", padx=16, pady=(10, 3))
            e = tk.Entry(c, font=(MONO if mono else FONT, 12), bg=COL["card2"], fg=COL["text"],
                         insertbackground=COL["text"], relief="flat", highlightthickness=1,
                         highlightbackground=COL["line"], highlightcolor=COL["accent"])
            e.pack(fill="x", padx=16, ipady=6)
            e.insert(0, value)
            return e

        title_e = field("Titel (wird in der Liste angezeigt)", p["title"])
        cmd_e = field("Befehl (wird beim Aktualisieren im Terminal ausgeführt)", p["command"], mono=True)
        tk.Label(c, text="Beispiel:  curl -sSL https://raw.githubusercontent.com/NAME/REPO/main/install.sh | bash",
                 font=(MONO, 9), fg=COL["muted"], bg=COL["card"]).pack(anchor="w", padx=16, pady=(4, 0))
        ver_e = field("Versionsprüfung (optional – leer = version.xml im selben Repo)", p_ver, mono=True)
        err = tk.Label(c, text="", font=(FONT, 11, "bold"), fg="#FCA5A5", bg=COL["card"])
        err.pack(anchor="w", padx=16, pady=(6, 0))
        title_e.focus_set()

        def save():
            t, cmd = title_e.get().strip(), cmd_e.get().strip()
            if not t or not cmd:
                err.configure(text="Bitte Titel und Befehl ausfüllen.")
                return
            entry = {"title": t, "command": cmd}
            if ver_e.get().strip():
                entry["version_url"] = ver_e.get().strip()
            if is_new:
                self.projects.append(entry)
            else:
                self.projects[idx] = entry
            url = version_url(entry)
            if url and url not in self.remote:
                self.check(url, fallback_url(entry))
            self.save_and_show("„%s“ gespeichert." % t)

        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Speichern", save, kind="primary").pack(side="right")
        self.button(bar, "Zurück", lambda: self.show_settings()).pack(side="right", padx=(0, 10))

    def show_delete(self, idx):
        p = self.projects[idx]
        self.clear()
        c = self.card(self.body)
        c.pack(fill="both", expand=True)
        tk.Label(c, text="„%s“ wirklich löschen?" % p["title"], font=(FONT, 16, "bold"),
                 fg=COL["text"], bg=COL["card"]).pack(anchor="w", padx=16, pady=(16, 6))
        tk.Label(c, text="Der Eintrag wird nur aus dieser Liste entfernt. Installierte Programme bleiben erhalten.",
                 font=(FONT, 12), fg=COL["muted"], bg=COL["card"], wraplength=720,
                 justify="left").pack(anchor="w", padx=16)

        info = app_info(p)
        auto_on = bool(info and autostart_enabled(info["key"]))
        launcher = launcher_path(info)
        has_launcher = bool(launcher and os.path.exists(launcher))
        if auto_on or has_launcher:
            what = " und ".join(x for x in (
                "der Autostart wird ausgeschaltet" if auto_on else "",
                "die Verknüpfung auf dem Desktop wird gelöscht" if has_launcher else "") if x)
            tk.Label(c, text="Dabei " + what + ".", font=(FONT, 12, "bold"), fg=COL["yellow"],
                     bg=COL["card"], wraplength=720, justify="left").pack(anchor="w", padx=16, pady=(8, 0))

        def delete():
            self.projects.pop(idx)
            if info:
                try:
                    set_autostart(info, False)
                    remove_launcher(info)
                except OSError:
                    pass
            self.save_and_show("„%s“ gelöscht." % p["title"])

        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Löschen", delete, kind="danger").pack(side="right")
        self.button(bar, "Zurück", lambda: self.show_settings()).pack(side="right", padx=(0, 10))

    # ---------- GitHub / GitUSB ----------
    def github_card(self, parent, status=""):
        token = load_token()
        info = load_github_info()
        c = self.card(parent)
        c.pack(fill="x", pady=(0, 8))
        top = tk.Frame(c, bg=COL["card"])
        top.pack(fill="x", padx=12, pady=(8, 2))
        tk.Label(top, text="GitHub", font=(FONT, 13, "bold"), fg=COL["text"],
                 bg=COL["card"]).pack(side="left")
        if token and self.gh_state == "invalid":
            text, color = "Schlüssel ungültig oder abgelaufen – bitte neuen GitUSB einlesen", "#FCA5A5"
        elif token:
            text = "GitHub verbunden als %s" % (info.get("login") or "?")
            exp = fmt_expiry(info.get("expires", ""))
            if exp:
                text += "  ·  gültig bis %s" % exp
            color = COL["ok"]
            if self.gh_state == "offline":
                text += "  (gerade nicht prüfbar)"
        else:
            text, color = "Kein Schlüssel – nur öffentliche Repos erreichbar", COL["muted"]
        tk.Label(top, text=text, font=(FONT, 11, "bold"), fg=color, bg=COL["card"],
                 anchor="w").pack(side="left", padx=(12, 0))
        row = tk.Frame(c, bg=COL["card"])
        row.pack(fill="x", padx=8, pady=(4, 8))
        if token and self.gh_state != "invalid":
            self.button(row, "Repos von GitHub hinzufügen", self.show_repos, kind="primary",
                        small=True).pack(side="left", padx=4)
        self.button(row, "GitUSB hinzufügen", self.show_gitusb_import, small=True).pack(side="left", padx=4)
        row2 = tk.Frame(c, bg=COL["card"]) if token else row
        if token:
            row2.pack(fill="x", padx=8, pady=(0, 8))
            self.button(row2, "Schlüssel entfernen", self.show_remove_key, kind="danger",
                        small=True).pack(side="left", padx=4)
        self.button(row2, "GitUSB-Stick erstellen", self.show_make_stick, kind="ghost",
                    small=True).pack(side="right", padx=4)
        # Schlüssel einmal pro Sitzung im Hintergrund prüfen
        if token and self.gh_state is None:
            self.gh_state = "checking"
            self.bg(github_check_token, lambda ok, res: self._token_checked(ok, res, status), token)

    def _token_checked(self, ok, res, status):
        if ok:
            self.gh_state = "ok"
            info = load_github_info()
            if info.get("login") != res[0] or info.get("expires") != res[1]:
                try:
                    _write_private(GITHUB_INFO_FILE, json.dumps({"login": res[0], "expires": res[1]}))
                except OSError:
                    pass
        else:
            self.gh_state = "invalid" if "ungültig" in res else "offline"
        self.show_settings(status)

    def message(self, head, text, color=None, buttons=None):
        """Einfache Meldung mit Knöpfen [(text, befehl, art)]."""
        self.clear()
        self.subtitle.configure(text="GitHub-Schlüssel (GitUSB)", fg=COL["muted"])
        c = self.card(self.body)
        c.pack(fill="both", expand=True)
        tk.Label(c, text=head, font=(FONT, 16, "bold"), fg=color or COL["text"], bg=COL["card"],
                 wraplength=720, justify="left").pack(anchor="w", padx=16, pady=(16, 6))
        if text:
            tk.Label(c, text=text, font=(FONT, 12), fg=COL["muted"], bg=COL["card"],
                     wraplength=720, justify="left").pack(anchor="w", padx=16)
        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        if buttons is None:
            buttons = [("Zurück", lambda: self.show_settings(), "normal")]
        for label, cmd, kind in reversed(buttons):
            self.button(bar, label, cmd, kind=kind).pack(side="right", padx=(10, 0))
        return c

    def busy(self, head, text=""):
        self.message(head, text, buttons=[])
        self.subtitle.configure(text="Bitte warten …", fg=COL["muted"])

    # PIN-Eingabe mit Bildschirm-Zifferntastatur
    def show_pin(self, head, hint, on_ok, on_back, error="", min_len=1):
        self.clear()
        self.subtitle.configure(text="PIN eingeben", fg=COL["muted"])
        pin = []
        wrap = tk.Frame(self.body, bg=COL["bg"])
        wrap.pack(fill="both", expand=True)
        left = self.card(wrap)
        left.pack(side="left", fill="both", expand=True, padx=(0, 10))
        tk.Label(left, text=head, font=(FONT, 15, "bold"), fg=COL["text"], bg=COL["card"],
                 wraplength=330, justify="left").pack(anchor="w", padx=14, pady=(14, 4))
        tk.Label(left, text=hint, font=(FONT, 11), fg=COL["muted"], bg=COL["card"],
                 wraplength=330, justify="left").pack(anchor="w", padx=14)
        dots = tk.Label(left, text="", font=(MONO, 24, "bold"), fg=COL["accent"], bg=COL["card2"],
                        anchor="w", padx=12, pady=4)
        dots.pack(fill="x", padx=14, pady=(12, 6))
        err = tk.Label(left, text=error, font=(FONT, 11, "bold"), fg="#FCA5A5", bg=COL["card"],
                       wraplength=330, justify="left")
        err.pack(anchor="w", padx=14)

        def show():
            dots.configure(text=("● " * len(pin)).strip() or " ")

        def press(d):
            if len(pin) < PIN_MAX:
                pin.append(d)
                err.configure(text="")
                show()

        def back():
            if pin:
                pin.pop()
                show()

        def ok():
            if len(pin) < min_len:
                err.configure(text="Die PIN braucht mindestens %d Ziffern." % min_len)
                return
            on_ok("".join(pin))

        pad = tk.Frame(wrap, bg=COL["bg"])
        pad.pack(side="right", fill="y")
        keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "⌫", "0", "OK"]
        for i, k in enumerate(keys):
            if k == "⌫":
                cmd, kind = back, "normal"
            elif k == "OK":
                cmd, kind = ok, "primary"
            else:
                cmd, kind = (lambda d=k: press(d)), "normal"
            b = self.button(pad, k, cmd, kind=kind)
            b.configure(font=(FONT, 18, "bold"), width=3, pady=6)
            b.grid(row=i // 3, column=i % 3, padx=3, pady=3, sticky="nsew")

        def key(e):
            if e.char and e.char.isdigit():
                press(e.char)
            elif e.keysym == "BackSpace":
                back()
            elif e.keysym in ("Return", "KP_Enter"):
                ok()
            elif e.keysym == "Escape":
                on_back()

        self.root.bind("<Key>", key)
        show()
        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Zurück", on_back).pack(side="left")

    # GitUSB einlesen
    def show_gitusb_import(self):
        files = find_gitusb_keys()
        mounts = usb_mounts()
        if not files and mounts:
            self.message("Kein Schlüssel auf dem Stick",
                         "Gefunden: %s\n\nDarauf liegt keine Datei „%s“ (direkt im obersten Ordner).\n"
                         "Zuerst mit „GitUSB-Stick erstellen“ den Schlüssel auf einen Stick schreiben\n"
                         "oder die Datei von einem fertigen GitUSB-Stick daraufkopieren." % (
                             ", ".join(mounts), GITUSB_NAME),
                         buttons=[("Zurück", lambda: self.show_settings(), "normal"),
                                  ("Stick erstellen", self.show_make_stick, "normal"),
                                  ("Erneut suchen", self.show_gitusb_import, "primary")])
            self.subtitle.configure(text="GitUSB hinzufügen", fg=COL["muted"])
            return
        if not files:
            self.message("USB-Stick einstecken",
                         "Gesucht wird die Datei „%s“ auf eingesteckten USB-Sticks\n"
                         "(unter /media/%s/, /media/ und allen eingehängten USB-Laufwerken).\n\n"
                         "Wird ein Stick nicht gefunden, kurz warten, bis er eingehängt ist,\n"
                         "und dann auf „Erneut suchen“ tippen." % (GITUSB_NAME, getpass.getuser()),
                         buttons=[("Zurück", lambda: self.show_settings(), "normal"),
                                  ("Erneut suchen", self.show_gitusb_import, "primary")])
            self.subtitle.configure(text="GitUSB hinzufügen", fg=COL["muted"])
            # Stick automatisch erkennen, sobald er eingehängt ist
            view = self.view

            def again():
                if self.view == view:
                    if find_gitusb_keys():
                        self.show_gitusb_import()
                    else:
                        self.root.after(2000, again)
            self.root.after(2000, again)
            return
        if len(files) == 1:
            self.ask_import_pin(files[0])
            return
        self.clear()
        self.subtitle.configure(text="GitUSB hinzufügen – Stick wählen", fg=COL["muted"])
        area, inner = self.scroll_area(self.body)
        area.pack(fill="both", expand=True)
        for path in files:
            c = self.card(inner)
            c.pack(fill="x", pady=3)
            self.button(c, "Wählen", lambda f=path: self.ask_import_pin(f), kind="primary",
                        small=True).pack(side="right", padx=10, pady=8)
            tk.Label(c, text=path, font=(MONO, 11), fg=COL["text"], bg=COL["card"],
                     anchor="w").pack(side="left", padx=12)
        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Zurück", lambda: self.show_settings()).pack(side="left")

    def ask_import_pin(self, path, error=""):
        self.show_pin("GitUSB-Schlüssel gefunden",
                      "%s\nBitte die PIN des Schlüssels eingeben." % os.path.dirname(path),
                      lambda pin: self.import_key(path, pin), lambda: self.show_settings(), error)

    def import_key(self, path, pin):
        self.busy("Schlüssel wird entschlüsselt und bei GitHub geprüft …")

        def work():
            try:
                with open(path) as f:
                    text = f.read(64 * 1024)
            except OSError as err:
                raise GitHubError("Schlüsseldatei nicht lesbar: %s" % err.strerror)
            token = decrypt_token(text, pin)
            login, expires = github_check_token(token)
            save_token(token, login, expires)
            return login

        def done(ok, res):
            if not ok:
                if "PIN" in res:
                    self.ask_import_pin(path, res)
                else:
                    self.message("Schlüssel konnte nicht eingelesen werden", res, "#FCA5A5",
                                 [("Zurück", lambda: self.show_settings(), "normal"),
                                  ("Nochmal", lambda: self.ask_import_pin(path), "primary")])
                return
            self.gh_state = "ok"
            self.check_all()      # private Projekte jetzt mit Schlüssel prüfen
            self.show_settings("GitHub verbunden als %s." % res)

        self.bg(work, done)

    def show_remove_key(self):
        self.message("GitHub-Schlüssel entfernen?",
                     "Der Schlüssel wird von diesem Pi gelöscht. Private Repos lassen sich danach\n"
                     "nicht mehr prüfen oder aktualisieren, bis wieder ein GitUSB eingelesen wird.\n"
                     "Die Projekte in der Liste bleiben erhalten.",
                     buttons=[("Zurück", lambda: self.show_settings(), "normal"),
                              ("Entfernen", self.remove_key, "danger")])

    def remove_key(self):
        self.gh_state = None
        if remove_token():
            self.check_all()
            self.show_settings("Schlüssel entfernt.")
        else:
            self.message("Schlüssel konnte nicht gelöscht werden",
                         "Bitte im Terminal löschen:\n  rm -f %s" % GITHUB_KEY_FILE, "#FCA5A5")

    # Repos von GitHub hinzufügen
    def show_repos(self):
        token = load_token()
        if not token:
            self.show_settings()
            return
        self.clear()
        self.subtitle.configure(text="Repos von GitHub hinzufügen", fg=COL["muted"])
        area, inner = self.scroll_area(self.body)
        area.pack(fill="both", expand=True)
        loading = tk.Label(inner, text="Lade Repos von GitHub …", font=(FONT, 13),
                           fg=COL["muted"], bg=COL["bg"])
        loading.pack(anchor="w", pady=12)
        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Fertig", lambda: self.show_main(), kind="primary").pack(side="right")
        self.button(bar, "Zurück", lambda: self.show_settings()).pack(side="right", padx=(0, 10))
        note = tk.Label(bar, text="", font=(FONT, 11), fg=COL["ok"], bg=COL["bg"], anchor="w")
        note.pack(side="left", fill="x", expand=True)

        def listed(ok, res):
            loading.destroy()
            if not ok:
                tk.Label(inner, text=res, font=(FONT, 13, "bold"), fg="#FCA5A5", bg=COL["bg"],
                         wraplength=700, justify="left").pack(anchor="w", pady=12)
                if "ungültig" in res:
                    self.gh_state = "invalid"
                return
            if not res:
                tk.Label(inner, text="Keine Repos gefunden (Rechte des Schlüssels prüfen).",
                         font=(FONT, 13), fg=COL["muted"], bg=COL["bg"]).pack(anchor="w", pady=12)
                return
            added = {repo_of(p) for p in self.projects}
            rows = {}
            for r in res:
                rows[(r["owner"], r["name"])] = self.repo_row(inner, r, (r["owner"].lower(), r["name"].lower()) in added, note)
            # Im Hintergrund prüfen, ob es eine install.sh gibt
            todo = [r for r in res if (r["owner"].lower(), r["name"].lower()) not in added]
            view = self.view

            def check_files():
                for r in todo:
                    if self.view != view:
                        return
                    has = github_has_file(token, r["owner"], r["name"], r["branch"])
                    self.ui_q.put((view, rows[(r["owner"], r["name"])], (True, has)))

            threading.Thread(target=check_files, daemon=True).start()

        self.bg(github_list_repos, listed, token)

    def repo_row(self, parent, r, is_added, note):
        c = self.card(parent)
        c.pack(fill="x", pady=3)
        right = tk.Frame(c, bg=COL["card"])
        right.pack(side="right", padx=10, pady=6)
        txt = tk.Frame(c, bg=COL["card"])
        txt.pack(side="left", fill="x", expand=True, padx=12, pady=6)
        head = tk.Frame(txt, bg=COL["card"])
        head.pack(anchor="w")
        tk.Label(head, text=self.short(r["name"], 32), font=(FONT, 13, "bold"), fg=COL["text"],
                 bg=COL["card"]).pack(side="left")
        tk.Label(head, text=" privat " if r["private"] else " öffentlich ", font=(FONT, 9, "bold"),
                 bg=COL["yellow"] if r["private"] else COL["line"],
                 fg="#2A1A00" if r["private"] else COL["text"]).pack(side="left", padx=(8, 0))
        desc = tk.Label(txt, text=self.short(r["description"], 62) or r["owner"], font=(FONT, 10),
                        fg=COL["muted"], bg=COL["card"], anchor="w")
        desc.pack(anchor="w")

        def mark_added():
            for w in right.winfo_children():
                w.destroy()
            tk.Label(right, text="✓ hinzugefügt", font=(FONT, 12, "bold"), fg=COL["ok"],
                     bg=COL["card"]).pack(padx=6, pady=8)

        def add():
            entry = {"title": readable_title(r["name"]),
                     "command": INSTALL_CMD % (r["owner"], r["name"], r["branch"])}
            self.projects.append(entry)
            try:
                save_projects(self.projects)
            except OSError as err:
                self.projects.pop()
                note.configure(text="Speichern fehlgeschlagen: %s" % err, fg="#FCA5A5")
                return
            url = version_url(entry)
            if url:
                self.check(url, fallback_url(entry))
            mark_added()
            note.configure(text="„%s“ hinzugefügt." % entry["title"], fg=COL["ok"])

        if is_added:
            mark_added()
            return lambda ok, has: None
        plus = self.button(right, "+", add, kind="primary")
        plus.configure(font=(FONT, 20, "bold"), width=2, pady=2)
        plus.pack()

        def file_checked(ok, has):
            if has is False and plus.winfo_exists():
                plus.configure(state="disabled", bg=COL["btn"], fg=COL["muted"], cursor="")
                desc.configure(text="keine install.sh – kann nicht hinzugefügt werden", fg="#FCA5A5")
        return file_checked

    # GitUSB-Stick erstellen
    def show_make_stick(self):
        mounts = usb_mounts()
        if not mounts:
            self.message("USB-Stick einstecken",
                         "Auf den Stick wird die Datei „%s“ geschrieben (mit PIN verschlüsselt).\n"
                         "Andere Dateien auf dem Stick bleiben erhalten." % GITUSB_NAME,
                         buttons=[("Zurück", lambda: self.show_settings(), "normal"),
                                  ("Erneut suchen", self.show_make_stick, "primary")])
            self.subtitle.configure(text="GitUSB-Stick erstellen", fg=COL["muted"])
            return
        self.clear()
        self.subtitle.configure(text="GitUSB-Stick erstellen – 1/3 Stick wählen", fg=COL["muted"])
        area, inner = self.scroll_area(self.body)
        area.pack(fill="both", expand=True)
        for m in mounts:
            c = self.card(inner)
            c.pack(fill="x", pady=3)
            self.button(c, "Wählen", lambda mm=m: self.make_stick_token(mm), kind="primary",
                        small=True).pack(side="right", padx=10, pady=8)
            extra = "  (enthält schon einen Schlüssel – wird ersetzt)" if os.path.isfile(
                os.path.join(m, GITUSB_NAME)) else ""
            tk.Label(c, text=m + extra, font=(MONO, 11), fg=COL["text"], bg=COL["card"],
                     anchor="w").pack(side="left", padx=12)
        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Zurück", lambda: self.show_settings()).pack(side="left")
        self.button(bar, "Erneut suchen", self.show_make_stick).pack(side="right")

    def make_stick_token(self, mount, error="", value=""):
        self.clear()
        self.subtitle.configure(text="GitUSB-Stick erstellen – 2/3 GitHub-Token", fg=COL["muted"])
        c = self.card(self.body)
        c.pack(fill="both", expand=True)
        tk.Label(c, text="GitHub-Token eingeben", font=(FONT, 15, "bold"), fg=COL["text"],
                 bg=COL["card"]).pack(anchor="w", padx=16, pady=(14, 4))
        tk.Label(c, text="Fine-grained Token (beginnt mit „github_pat_“), Rechte: Contents read-only.\n"
                         "Dafür wird eine Tastatur gebraucht, oder per VNC einfügen.",
                 font=(FONT, 11), fg=COL["muted"], bg=COL["card"], justify="left").pack(anchor="w", padx=16)
        e = tk.Entry(c, font=(MONO, 12), bg=COL["card2"], fg=COL["text"], show="•",
                     insertbackground=COL["text"], relief="flat", highlightthickness=1,
                     highlightbackground=COL["line"], highlightcolor=COL["accent"])
        e.pack(fill="x", padx=16, pady=(10, 4), ipady=6)
        e.insert(0, value)
        e.focus_set()
        tools = tk.Frame(c, bg=COL["card"])
        tools.pack(anchor="w", padx=12)

        def paste():
            try:
                e.delete(0, "end")
                e.insert(0, self.root.clipboard_get().strip())
            except tk.TclError:
                err.configure(text="Zwischenablage ist leer.")

        def toggle():
            e.configure(show="" if e.cget("show") else "•")

        self.button(tools, "Einfügen", paste, small=True).pack(side="left", padx=4)
        self.button(tools, "Anzeigen", toggle, kind="ghost", small=True).pack(side="left", padx=4)
        err = tk.Label(c, text=error, font=(FONT, 11, "bold"), fg="#FCA5A5", bg=COL["card"],
                       wraplength=720, justify="left")
        err.pack(anchor="w", padx=16, pady=(6, 0))

        def nxt():
            token = e.get().strip()
            if not TOKEN_RE.fullmatch(token):
                err.configure(text="Das sieht nicht wie ein GitHub-Token aus.")
                return
            self.make_stick_pin(mount, token)

        e.bind("<Return>", lambda _e: nxt())
        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Weiter", nxt, kind="primary").pack(side="right")
        self.button(bar, "Zurück", self.show_make_stick).pack(side="right", padx=(0, 10))

    def make_stick_pin(self, mount, token, error=""):
        back = lambda: self.make_stick_token(mount, value=token)  # noqa: E731
        self.show_pin("PIN festlegen (3/3)",
                      "Mindestens %d Ziffern. Ohne PIN lässt sich der Schlüssel nicht nutzen." % PIN_MIN,
                      lambda pin: self.show_pin("PIN wiederholen", "Zur Bestätigung noch einmal eingeben.",
                                                lambda pin2: self.write_stick(mount, token, pin, pin2),
                                                back, min_len=PIN_MIN),
                      back, error, min_len=PIN_MIN)

    def write_stick(self, mount, token, pin, pin2):
        if pin != pin2:
            self.make_stick_pin(mount, token, "Die beiden PINs sind verschieden – bitte neu festlegen.")
            return
        self.busy("Token wird bei GitHub geprüft und auf den Stick geschrieben …")

        def work():
            login, expires = github_check_token(token)
            path = write_gitusb(mount, token, pin)
            return path, login, expires

        def done(ok, res):
            if not ok:
                if "Stick" in res or "Verschlüsseln" in res or "openssl" in res:
                    self.message("Stick konnte nicht erstellt werden", res, "#FCA5A5")
                else:
                    self.make_stick_token(mount, res, token)
                return
            path, login, expires = res
            exp = fmt_expiry(expires)

            def use_here():
                try:
                    save_token(token, login, expires)
                except OSError as err:
                    self.message("Speichern fehlgeschlagen", str(err), "#FCA5A5")
                    return
                self.gh_state = "ok"
                self.check_all()
                self.show_settings("GitHub verbunden als %s." % login)

            self.message("GitUSB-Stick erstellt", "Datei: %s\nGitHub-Benutzer: %s%s\n\n"
                         "PIN gut merken – sie steht nirgends.\n"
                         "Den Stick kann man jetzt sicher entfernen." % (
                             path, login, ("\nGültig bis: %s" % exp) if exp else ""), COL["ok"],
                         [("Fertig", lambda: self.show_settings(), "normal"),
                          ("Auch auf diesem Pi verwenden", use_here, "primary")])

        self.bg(work, done)


def make_gitusb_cli(target=""):
    """python3 ewp_updater.py --make-gitusb [ordner]: Stick im Terminal erstellen."""
    print("GitUSB-Stick erstellen (GitHub-Token mit PIN verschlüsselt)\n")
    try:
        if target:
            mount = target
        else:
            mounts = usb_mounts()
            if not mounts:
                print("Kein USB-Stick gefunden (/media/%s/*, /media/*)." % getpass.getuser())
                print("Stick einstecken oder Ordner angeben: --make-gitusb /media/pi/STICK")
                return 1
            for i, m in enumerate(mounts, 1):
                print("  %d) %s" % (i, m))
            choice = input("Stick wählen [1]: ").strip() or "1"
            if not choice.isdigit() or not 1 <= int(choice) <= len(mounts):
                print("Ungültige Auswahl.")
                return 1
            mount = mounts[int(choice) - 1]
        if not os.path.isdir(mount):
            print("Ordner nicht gefunden: %s" % mount)
            return 1
        if os.path.exists(os.path.join(mount, GITUSB_NAME)):
            if input("Auf dem Stick liegt schon ein Schlüssel. Ersetzen? [j/N]: ").strip().lower() not in ("j", "ja", "y"):
                return 1
        token = getpass.getpass("GitHub-Token (Eingabe unsichtbar): ").strip()
        if not TOKEN_RE.fullmatch(token):
            print("Das sieht nicht wie ein GitHub-Token aus.")
            return 1
        print("Prüfe Token bei GitHub …")
        login, expires = github_check_token(token)
        print("OK – Benutzer %s%s" % (login, (", gültig bis %s" % fmt_expiry(expires)) if expires else ""))
        while True:
            pin = getpass.getpass("PIN festlegen (mind. %d Ziffern): " % PIN_MIN).strip()
            if not (pin.isdigit() and PIN_MIN <= len(pin) <= PIN_MAX):
                print("Nur Ziffern, %d bis %d Stellen." % (PIN_MIN, PIN_MAX))
                continue
            if getpass.getpass("PIN wiederholen: ").strip() != pin:
                print("Die PINs sind verschieden.")
                continue
            break
        path = write_gitusb(mount, token, pin)
        print("\nFertig: %s" % path)
        print("PIN gut merken. Am Pi: Updater -> Einstellungen -> GitUSB hinzufügen.")
        return 0
    except GitHubError as err:
        print("FEHLER: %s" % err)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nAbgebrochen.")
        return 1


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--mark":
        mark_installed(sys.argv[2], sys.argv[3])
        return
    if len(sys.argv) >= 2 and sys.argv[1] == "--make-gitusb":
        sys.exit(make_gitusb_cli(sys.argv[2] if len(sys.argv) > 2 else ""))
    if tk is None:
        print("python3-tk fehlt: sudo apt install python3-tk")
        sys.exit(1)
    lock = open("/tmp/ewp_updater_%d.lock" % os.getuid(), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        # läuft bereits: das vorhandene Fenster nach vorne holen lassen
        try:
            open(SHOW_REQUEST, "w").close()
        except OSError:
            pass
        return
    try:
        os.remove(SHOW_REQUEST)
    except OSError:
        pass
    root = tk.Tk()
    UpdaterApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
