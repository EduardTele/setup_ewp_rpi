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
"""
import os
import re
import sys
import json
import time
import fcntl
import queue
import shlex
import shutil
import hashlib
import datetime
import threading
import subprocess
import urllib.error
import urllib.request
import tkinter as tk

APP_VERSION = "1.3.0"

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_FILE = os.path.join(APP_DIR, "updater-icon.png")
CONFIG_DIR = os.path.expanduser("~/.config/ewp-updater")
CONFIG_FILE = os.path.join(CONFIG_DIR, "projects.json")
INSTALLED_FILE = os.path.join(CONFIG_DIR, "installed.json")
SYSTEM_VERSION_DIR = "/var/lib/ewp-updater/versions"
SHOW_REQUEST = "/tmp/ewp_updater_%d.show" % os.getuid()

RAW_RE = re.compile(r"https://raw\.githubusercontent\.com/([^/\s\"'?]+)/([^/\s\"'?]+)/([^/\s\"'?]+)/[^\s\"'?]+")
XML_RE = re.compile(r"<version>\s*([^<\s]+)\s*</version>", re.I)
VERSION_RE = re.compile(r"^[ \t]*(?:export[ \t]+)?[A-Z][A-Z0-9_]*VERSION[ \t]*=[ \t]*[\"']?([0-9][0-9A-Za-z.+-]*)", re.M)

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
    req = urllib.request.Request(url + sep + "t=%d" % int(time.time()),
                                 headers={"Cache-Control": "no-cache", "User-Agent": "ewp-updater"})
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


def open_terminal(title, command, mark_url="", mark_version=""):
    """Startet den Befehl im Terminal. Rückgabe: Datei, die am Ende angelegt wird."""
    done_file = "/tmp/ewp_updater_%d_%d.done" % (os.getuid(), int(time.time() * 1000))
    # Nach erfolgreichem Lauf die Version merken (für Projekte ohne eigene Versionsdatei)
    mark = ""
    if mark_url and mark_version:
        mark = "%s %s --mark %s %s >/dev/null 2>&1; " % (
            shlex.quote(sys.executable or "python3"), shlex.quote(os.path.abspath(__file__)),
            shlex.quote(mark_url), shlex.quote(mark_version))
    # Am Ende ein Fenster mit OK-Knopf (per Touch/Maus antippbar), sonst Enter
    # Die Merker-Datei wird auch angelegt, wenn das Fenster vorzeitig geschlossen wird
    script = ("trap " + shlex.quote("touch " + shlex.quote(done_file)) + " EXIT; "
              "trap 'exit 129' HUP INT TERM; " +
              command + "; rc=$?; echo; "
              "if [ $rc -eq 0 ]; then " + mark + "m='Fertig.'; else m=\"Beendet mit Fehlercode $rc.\"; fi; "
              "echo \"$m\"; "
              "if command -v dialog >/dev/null 2>&1; then "
              "dialog --title 'Updater' --ok-label 'Fenster schließen' --msgbox \"$m\" 7 46; "
              "else read -r -p 'Enter drücken zum Schließen ...' _; fi")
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
        for w in self.body.winfo_children():
            w.destroy()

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
            return "error", installed, ""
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
            unclear += state in ("unknown", "error")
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
            txt = tk.Frame(c, bg=COL["card"])
            txt.pack(side="left", fill="x", expand=True, padx=14, pady=8)
            tk.Label(txt, text=self.short(p["title"], 30), font=(FONT, 14, "bold"), fg=COL["text"],
                     bg=COL["card"], anchor="w").pack(anchor="w")
            status_lbl = tk.Label(txt, text="", font=(FONT, 11, "bold"), fg=COL["muted"],
                                  bg=COL["card"], anchor="w")
            status_lbl.pack(anchor="w", pady=(2, 0))
            tk.Label(txt, text=self.short(p["command"], 60), font=(MONO, 8), fg=COL["muted"],
                     bg=COL["card"], anchor="w").pack(anchor="w", pady=(1, 0))
            self.cards.append((c, status_lbl, btn))

        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        tk.Label(bar, text=status, font=(FONT, 11), fg=COL["ok"] if status.startswith("„") else COL["yellow"],
                 bg=COL["bg"], anchor="w", justify="left", wraplength=520).pack(side="left", fill="x", expand=True)
        self.button(bar, "⚙  Einstellungen", self.show_settings).pack(side="right")
        self.button(bar, "↻  Neu prüfen", self.recheck).pack(side="right", padx=(0, 10))
        self.main_visible = True
        self.update_cards()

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

        def delete():
            self.projects.pop(idx)
            self.save_and_show("„%s“ gelöscht." % p["title"])

        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Löschen", delete, kind="danger").pack(side="right")
        self.button(bar, "Zurück", lambda: self.show_settings()).pack(side="right", padx=(0, 10))


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--mark":
        mark_installed(sys.argv[2], sys.argv[3])
        return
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
