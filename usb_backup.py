#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EWP Touch - System-Backup auf USB-Stick (grafische Oberfläche)

Nutzt RonR image-backup im Hintergrund und zeigt:
  - USB-Stick-Erkennung mit Platz- und Dateisystem-Prüfung
  - Abfrage bei vorhandenem Backup (überschreiben / neues Image)
  - Fortschrittsbalken, Geschwindigkeit, Laufzeit, Restzeit
  - Protokoll aller Meldungen, bleibt am Ende sichtbar
  - Sicheres Auswerfen des Sticks
"""
import os
import re
import json
import time
import glob
import fcntl
import queue
import datetime
import threading
import subprocess
import tkinter as tk
from tkinter import ttk

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_FILE = os.path.join(APP_DIR, "backup-icon.png")
BACKUP_TOOL = os.path.expanduser("~/RonR-RPi-image-utils/image-backup")
LOG_DIR = os.path.expanduser("~/.local/share/ewp-backup")
BASE_NAME = "pi_backup"
FALLBACK_MNT = "/media/ewp_backup"
GIB = 1024 ** 3
FAT32_LIMIT = 4 * GIB - 1

COL = {
    "bg": "#0F1E36", "card": "#162B4D", "card2": "#1D3760", "line": "#2A4A7A",
    "text": "#F1F5F9", "muted": "#9FB3CF", "accent": "#38BDF8", "accent2": "#0EA5E9",
    "yellow": "#FBBF24", "ok": "#22C55E", "err": "#EF4444", "btn": "#24406B",
}
FONT = "DejaVu Sans"
MONO = "DejaVu Sans Mono"

PROGRESS_RE = re.compile(r"^\s*([\d.,]+)\s+(\d{1,3})%\s+(\S+/s)\s+\d+:\d{2}:\d{2}")
FINALIZE_HINTS = ("resize2fs", "Resizing", "e2fsck", "Pass 1", "Checking inodes")


# ------------------------------------------------------------------
# Hilfsfunktionen
# ------------------------------------------------------------------
def run(cmd, timeout=60):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True, timeout=timeout)
        return r.returncode, r.stdout.strip()
    except Exception as err:  # noqa
        return 1, str(err)


def fmt_gb(b):
    return ("%.1f GB" % (b / GIB)).replace(".", ",")


def fmt_time(sec):
    sec = int(max(0, sec))
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    return "%d:%02d:%02d" % (h, m, s) if h else "%02d:%02d" % (m, s)


def boot_mount():
    return "/boot/firmware" if os.path.ismount("/boot/firmware") else "/boot"


def used_bytes(path):
    try:
        st = os.statvfs(path)
        return (st.f_blocks - st.f_bfree) * st.f_frsize
    except OSError:
        return 0


def free_bytes(path):
    try:
        st = os.statvfs(path)
        return st.f_bavail * st.f_frsize
    except OSError:
        return 0


def system_size():
    """Datenmenge, die gesichert wird."""
    return used_bytes("/") + used_bytes(boot_mount())


def needed_image_bytes():
    """Startgröße, die image-backup anlegt (wie im Original: belegt + 20 % + Boot)."""
    boot_mb = 512 if boot_mount() == "/boot/firmware" else 256
    return int(used_bytes("/") * 1.2) + boot_mb * 1024 * 1024


def find_usb():
    rc, out = run(["lsblk", "-J", "-b", "-o",
                   "NAME,SIZE,TYPE,TRAN,MOUNTPOINT,FSTYPE,LABEL,MODEL,VENDOR"])
    if rc != 0:
        return None
    try:
        data = json.loads(out)
    except ValueError:
        return None
    for disk in data.get("blockdevices", []):
        if disk.get("type") != "disk" or (disk.get("tran") or "") != "usb":
            continue
        parts = disk.get("children") or []
        # Niemals das Laufwerk nehmen, von dem der Pi selbst läuft
        if any((p.get("mountpoint") or "") in ("/", "/boot", "/boot/firmware") for p in parts):
            continue
        cands = [p for p in parts if p.get("fstype") and p.get("fstype") != "swap"]
        if not cands and disk.get("fstype"):
            cands = [disk]
        if not cands:
            continue
        part = max(cands, key=lambda p: int(p.get("size") or 0))
        name = " ".join(x for x in ((disk.get("vendor") or "").strip(),
                                     (disk.get("model") or "").strip()) if x) or "USB-Stick"
        return {
            "disk": disk["name"], "dev": "/dev/" + part["name"],
            "size": int(part.get("size") or 0), "fstype": part.get("fstype") or "",
            "label": (part.get("label") or "").strip(), "name": name,
            "mount": part.get("mountpoint") or "",
        }
    return None


def ensure_mounted(stick):
    if stick["mount"]:
        return stick["mount"], ""
    rc, out = run(["udisksctl", "mount", "-b", stick["dev"], "--no-user-interaction"])
    if rc == 0:
        m = re.search(r" at (.+?)\.?$", out)
        if m:
            return m.group(1), ""
    run(["sudo", "-n", "mkdir", "-p", FALLBACK_MNT])
    rc2, out2 = run(["sudo", "-n", "mount", stick["dev"], FALLBACK_MNT])
    if rc2 == 0:
        return FALLBACK_MNT, ""
    return "", (out + "\n" + out2).strip()


def eject(stick, mount):
    run(["sync"], timeout=300)
    if mount and os.path.ismount(mount):
        rc, _ = run(["udisksctl", "unmount", "-b", stick["dev"], "--no-user-interaction"])
        if rc != 0:
            run(["sudo", "-n", "umount", mount])
    if mount and os.path.ismount(mount):
        return False
    if mount == FALLBACK_MNT:
        run(["sudo", "-n", "rmdir", FALLBACK_MNT])
    rc, _ = run(["udisksctl", "power-off", "-b", "/dev/" + stick["disk"], "--no-user-interaction"])
    if rc != 0:
        run(["sudo", "-n", "sh", "-c", "echo 1 > /sys/block/%s/device/delete" % stick["disk"]])
    return True


def written_bytes(disk):
    """Bisher auf das Laufwerk geschriebene Bytes (Kernel-Statistik, Feld 7 = Sektoren)."""
    try:
        with open("/sys/block/%s/stat" % disk) as f:
            return int(f.read().split()[6]) * 512
    except (OSError, IndexError, ValueError):
        return None


def next_free_name(mount):
    n = 2
    while os.path.exists(os.path.join(mount, "%s(%d).img" % (BASE_NAME, n))):
        n += 1
    return os.path.join(mount, "%s(%d).img" % (BASE_NAME, n))


# ------------------------------------------------------------------
# Oberfläche
# ------------------------------------------------------------------
class BackupApp:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.stick = None
        self.mount = ""
        self.proc = None
        self.running = False
        self.cancelled = False
        self.scan_job = None
        self.log_lines = []
        self.log_file = None

        root.title("EWP Touch – System-Backup")
        root.configure(bg=COL["bg"])
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        if sw <= 1024 or sh <= 600:
            root.geometry("%dx%d+0+0" % (sw, sh))
            root.attributes("-fullscreen", True)
        else:
            root.geometry("800x480+%d+%d" % ((sw - 800) // 2, (sh - 480) // 2))
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("EWP.Horizontal.TProgressbar", troughcolor=COL["card2"],
                        background=COL["accent"], bordercolor=COL["card2"],
                        lightcolor=COL["accent"], darkcolor=COL["accent2"], thickness=24)

        self.icon = None
        self.big_icon = None
        try:
            img = tk.PhotoImage(file=ICON_FILE)
            factor = max(1, img.width() // 56)
            self.icon = img.subsample(factor, factor)
            self.big_icon = img.subsample(max(1, img.width() // 110))
            root.iconphoto(True, img)
        except tk.TclError:
            pass

        self.build_header()
        self.body = tk.Frame(root, bg=COL["bg"])
        self.body.pack(fill="both", expand=True, padx=18, pady=(4, 14))

        self.root.after(150, self.poll_queue)
        self.show_search()

    # ---------- Bausteine ----------
    def build_header(self):
        head = tk.Frame(self.root, bg=COL["bg"])
        head.pack(fill="x", padx=18, pady=(12, 4))
        if self.icon:
            tk.Label(head, image=self.icon, bg=COL["bg"]).pack(side="left", padx=(0, 12))
        box = tk.Frame(head, bg=COL["bg"])
        box.pack(side="left", fill="x", expand=True)
        tk.Label(box, text="System-Backup", font=(FONT, 20, "bold"),
                 fg=COL["text"], bg=COL["bg"]).pack(anchor="w")
        self.subtitle = tk.Label(box, text="Sicherung auf USB-Stick", font=(FONT, 11),
                                 fg=COL["muted"], bg=COL["bg"])
        self.subtitle.pack(anchor="w")
        self.close_btn = self.button(head, "✕", self.on_close, kind="ghost", width=3)
        self.close_btn.pack(side="right")

    def button(self, parent, text, cmd, kind="normal", width=None):
        colors = {
            "primary": (COL["accent"], "#06263F", COL["accent2"]),
            "normal": (COL["btn"], COL["text"], COL["line"]),
            "danger": ("#7F1D1D", COL["text"], "#991B1B"),
            "ghost": (COL["bg"], COL["muted"], COL["card"]),
        }[kind]
        b = tk.Button(parent, text=text, command=cmd, font=(FONT, 13, "bold"),
                      bg=colors[0], fg=colors[1], activebackground=colors[2],
                      activeforeground=colors[1], relief="flat", bd=0,
                      highlightthickness=0, padx=18, pady=10, cursor="hand2")
        if width:
            b.configure(width=width, padx=4)
        return b

    def card(self, parent):
        f = tk.Frame(parent, bg=COL["card"], highlightbackground=COL["line"],
                     highlightthickness=1)
        return f

    def clear(self):
        if self.scan_job:
            self.root.after_cancel(self.scan_job)
            self.scan_job = None
        for w in self.body.winfo_children():
            w.destroy()

    def info_row(self, parent, label, value, color=None):
        row = tk.Frame(parent, bg=COL["card"])
        row.pack(fill="x", padx=16, pady=3)
        tk.Label(row, text=label, font=(FONT, 12), fg=COL["muted"], bg=COL["card"],
                 width=14, anchor="w").pack(side="left")
        tk.Label(row, text=value, font=(FONT, 12, "bold"), fg=color or COL["text"],
                 bg=COL["card"], anchor="w", justify="left", wraplength=520).pack(side="left", fill="x")

    def log_box(self, parent, height):
        frame = tk.Frame(parent, bg=COL["card"], highlightbackground=COL["line"],
                         highlightthickness=1)
        txt = tk.Text(frame, height=height, bg=COL["card"], fg=COL["muted"],
                      font=(MONO, 9), relief="flat", bd=0, wrap="word",
                      highlightthickness=0, padx=8, pady=6)
        sb = tk.Scrollbar(frame, command=txt.yview, bg=COL["card2"], troughcolor=COL["card"],
                          relief="flat", bd=0, width=14)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        txt.tag_configure("err", foreground="#FCA5A5")
        txt.tag_configure("ok", foreground="#86EFAC")
        txt.tag_configure("info", foreground=COL["accent"])
        for line, tag in self.log_lines:
            txt.insert("end", line + "\n", tag)
        txt.see("end")
        txt.configure(state="disabled")
        self.log_widget = txt
        return frame

    def log(self, msg, tag=""):
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        line = "[%s] %s" % (stamp, msg)
        self.log_lines.append((line, tag))
        if self.log_file:
            try:
                self.log_file.write(line + "\n")
                self.log_file.flush()
            except OSError:
                pass
        w = getattr(self, "log_widget", None)
        if w is not None and w.winfo_exists():
            w.configure(state="normal")
            w.insert("end", line + "\n", tag)
            w.see("end")
            w.configure(state="disabled")

    # ---------- Bildschirm 1: Stick suchen ----------
    def show_search(self):
        self.clear()
        self.subtitle.configure(text="Sicherung auf USB-Stick")
        c = self.card(self.body)
        c.pack(fill="both", expand=True)
        inner = tk.Frame(c, bg=COL["card"])
        inner.place(relx=0.5, rely=0.45, anchor="center")
        if self.big_icon:
            tk.Label(inner, image=self.big_icon, bg=COL["card"]).pack()
        tk.Label(inner, text="Bitte USB-Stick einstecken", font=(FONT, 18, "bold"),
                 fg=COL["text"], bg=COL["card"]).pack(pady=(6, 2))
        self.search_hint = tk.Label(inner, text="Suche läuft automatisch …", font=(FONT, 12),
                                    fg=COL["muted"], bg=COL["card"])
        self.search_hint.pack()
        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Schließen", self.on_close).pack(side="right")
        self.scan()

    def scan(self):
        if not os.path.isfile(BACKUP_TOOL):
            self.show_error_screen("image-backup nicht gefunden",
                                   "Erwartet unter:\n%s\n\nBitte das Setup erneut ausführen." % BACKUP_TOOL)
            return
        stick = find_usb()
        if stick:
            self.stick = stick
            self.show_ready()
        else:
            self.scan_job = self.root.after(1500, self.scan)

    # ---------- Bildschirm 2: Stick gefunden ----------
    def show_ready(self):
        self.clear()
        if self.mount and os.path.ismount(self.mount):
            mount, err = self.mount, ""
        else:
            mount, err = ensure_mounted(self.stick)
        if not mount:
            self.show_error_screen("USB-Stick konnte nicht eingehängt werden", err or "Unbekannter Fehler")
            return
        self.mount = mount

        free = free_bytes(mount)
        sysz = system_size()
        need = needed_image_bytes()
        fs = self.stick["fstype"].lower()
        stick_title = self.stick["label"] or self.stick["name"]

        problem = ""
        if fs == "vfat" and need > FAT32_LIMIT:
            problem = ("Der Stick ist mit FAT32 formatiert. Dort sind keine Dateien über 4 GB möglich.\n"
                       "Bitte den Stick am PC als exFAT oder NTFS formatieren.")
        elif free < need:
            problem = "Zu wenig freier Platz: benötigt ca. %s, frei sind %s." % (fmt_gb(need), fmt_gb(free))

        c = self.card(self.body)
        c.pack(fill="both", expand=True)
        tk.Label(c, text="USB-Stick gefunden", font=(FONT, 15, "bold"), fg=COL["ok"],
                 bg=COL["card"]).pack(anchor="w", padx=16, pady=(12, 6))
        self.info_row(c, "Stick", "%s  (%s)" % (stick_title, fmt_gb(self.stick["size"])))
        self.info_row(c, "Dateisystem", fs.upper() or "unbekannt")
        self.info_row(c, "Freier Platz", fmt_gb(free))
        self.info_row(c, "Zu sichern", "%s  (Platzbedarf beim Erstellen ca. %s)" % (fmt_gb(sysz), fmt_gb(need)))
        existing = sorted(glob.glob(os.path.join(mount, BASE_NAME + "*.img")))
        if existing:
            self.info_row(c, "Vorhanden", "%d Backup(s) auf dem Stick" % len(existing), COL["yellow"])
        if problem:
            tk.Label(c, text="⚠  " + problem, font=(FONT, 12, "bold"), fg="#FCA5A5", bg=COL["card"],
                     justify="left", wraplength=700).pack(anchor="w", padx=16, pady=(10, 0))

        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        start = self.button(bar, "Backup starten", self.on_start, kind="primary")
        start.pack(side="right")
        if problem and "FAT32" in problem:
            start.configure(state="disabled", bg=COL["btn"], fg=COL["muted"])
        self.button(bar, "Abbrechen", self.cancel_to_close).pack(side="right", padx=(0, 10))

    def on_start(self):
        target = os.path.join(self.mount, BASE_NAME + ".img")
        if os.path.exists(target):
            self.show_existing(target)
        else:
            self.check_space_and_run(target, mode="new")

    # ---------- Bildschirm 3: Backup schon vorhanden ----------
    def show_existing(self, target):
        self.clear()
        st = os.stat(target)
        when = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%d.%m.%Y um %H:%M")
        alt = next_free_name(self.mount)

        c = self.card(self.body)
        c.pack(fill="both", expand=True)
        tk.Label(c, text="Es gibt bereits ein Backup", font=(FONT, 16, "bold"),
                 fg=COL["yellow"], bg=COL["card"]).pack(anchor="w", padx=16, pady=(14, 6))
        self.info_row(c, "Datei", os.path.basename(target))
        self.info_row(c, "Größe", fmt_gb(st.st_size))
        self.info_row(c, "Erstellt", when)
        tk.Label(c, text="Was soll mit dem neuen Backup passieren?", font=(FONT, 13),
                 fg=COL["text"], bg=COL["card"]).pack(anchor="w", padx=16, pady=(14, 0))

        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Als %s speichern" % os.path.basename(alt),
                    lambda: self.check_space_and_run(alt, mode="new"), kind="primary").pack(side="right")
        self.button(bar, "Überschreiben",
                    lambda: self.check_space_and_run(target, mode="overwrite")).pack(side="right", padx=(0, 10))
        self.button(bar, "Abbrechen", self.show_ready, kind="ghost").pack(side="left")

    def check_space_and_run(self, target, mode):
        free = free_bytes(self.mount)
        need = needed_image_bytes()
        if mode == "new":
            if free < need:
                self.show_error_screen("Zu wenig Platz auf dem Stick",
                                       "Benötigt ca. %s, frei sind %s.\n\nTipp: altes Backup überschreiben "
                                       "oder einen größeren Stick verwenden." % (fmt_gb(need), fmt_gb(free)),
                                       back=self.show_ready)
                return
            self.start_backup(target, target, keep_old=False)
            return

        # Überschreiben: wenn Platz für beide da ist, wird zuerst neu geschrieben und erst
        # danach das alte ersetzt. So bleibt das alte Backup erhalten, falls etwas schiefgeht.
        if free >= need:
            self.start_backup(target, target + ".neu", keep_old=True)
            return
        old_size = os.path.getsize(target)
        if free + old_size < need:
            self.show_error_screen("Zu wenig Platz auf dem Stick",
                                   "Selbst nach dem Löschen des alten Backups reicht der Platz nicht.\n"
                                   "Benötigt ca. %s." % fmt_gb(need), back=self.show_ready)
            return
        self.show_confirm_direct(target)

    def show_confirm_direct(self, target):
        self.clear()
        c = self.card(self.body)
        c.pack(fill="both", expand=True)
        tk.Label(c, text="⚠  Nicht genug Platz für beide Backups", font=(FONT, 16, "bold"),
                 fg=COL["yellow"], bg=COL["card"]).pack(anchor="w", padx=16, pady=(14, 8))
        tk.Label(c, text="Das alte Backup wird beim Start gelöscht. Falls das neue Backup fehlschlägt,\n"
                         "ist danach kein Backup mehr auf dem Stick.\n\nTrotzdem fortfahren?",
                 font=(FONT, 13), fg=COL["text"], bg=COL["card"], justify="left").pack(anchor="w", padx=16)
        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Ja, überschreiben", lambda: self.start_backup(target, target, keep_old=False),
                    kind="danger").pack(side="right")
        self.button(bar, "Zurück", self.show_ready).pack(side="right", padx=(0, 10))

    # ---------- Bildschirm 4: Backup läuft ----------
    def start_backup(self, final_target, work_file, keep_old):
        self.clear()
        self.running = True
        self.cancelled = False
        self.final_target = final_target
        self.work_file = work_file
        self.keep_old = keep_old
        self.phase = "prep"
        self.start_time = time.time()
        self.copy_start = None
        self.last_pct = 0
        self.prep_target = needed_image_bytes()
        self.write_base = written_bytes(self.stick["disk"])
        self.listing = False
        self.prep_rest = None
        self.log_lines = []
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            name = datetime.datetime.now().strftime("backup_%Y%m%d_%H%M%S.log")
            self.log_path = os.path.join(LOG_DIR, name)
            self.log_file = open(self.log_path, "w")
        except OSError:
            self.log_path = ""
            self.log_file = None
        self.subtitle.configure(text="Backup läuft – bitte den Stick nicht abziehen")
        self.close_btn.configure(state="disabled")

        top = self.card(self.body)
        top.pack(fill="x")
        self.phase_lbl = tk.Label(top, text="Image-Datei wird angelegt …", font=(FONT, 15, "bold"),
                                  fg=COL["text"], bg=COL["card"])
        self.phase_lbl.pack(anchor="w", padx=16, pady=(10, 6))
        row = tk.Frame(top, bg=COL["card"])
        row.pack(fill="x", padx=16)
        self.pbar = ttk.Progressbar(row, style="EWP.Horizontal.TProgressbar", maximum=100)
        self.pbar.pack(side="left", fill="x", expand=True)
        self.pct_lbl = tk.Label(row, text="0 %", font=(FONT, 18, "bold"), fg=COL["accent"],
                                bg=COL["card"], width=5, anchor="e")
        self.pct_lbl.pack(side="right", padx=(10, 0))
        self.detail_lbl = tk.Label(top, text="", font=(FONT, 12), fg=COL["muted"], bg=COL["card"])
        self.detail_lbl.pack(anchor="w", padx=16, pady=(6, 0))
        self.time_lbl = tk.Label(top, text="", font=(FONT, 12), fg=COL["muted"], bg=COL["card"])
        self.time_lbl.pack(anchor="w", padx=16, pady=(0, 6))

        steps = tk.Frame(top, bg=COL["card"])
        steps.pack(fill="x", padx=16, pady=(0, 10))
        self.step_lbls = {}
        for key, text in (("prep", "Vorbereiten"), ("copy", "Dateien kopieren"),
                          ("final", "Verkleinern & prüfen"), ("eject", "Stick auswerfen")):
            lbl = tk.Label(steps, text="○ " + text, font=(FONT, 11), fg=COL["muted"], bg=COL["card"])
            lbl.pack(side="left", padx=(0, 16))
            self.step_lbls[key] = (lbl, text)
        self.set_step("prep")

        self.log_box(self.body, height=5).pack(fill="both", expand=True, pady=(8, 0))
        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(8, 0))
        self.cancel_btn = self.button(bar, "Backup abbrechen", self.ask_cancel, kind="danger")
        self.cancel_btn.pack(side="right")

        self.log("Backup gestartet: %s" % os.path.basename(final_target), "info")
        if keep_old:
            self.log("Altes Backup bleibt erhalten, bis das neue fertig ist.", "info")
        self.log("Zu sichern: %s" % fmt_gb(system_size()), "info")

        threading.Thread(target=self.worker, daemon=True).start()
        self.tick()

    def set_step(self, active):
        order = ["prep", "copy", "final", "eject"]
        idx = order.index(active) if active in order else len(order)
        for i, key in enumerate(order):
            lbl, text = self.step_lbls[key]
            if i < idx:
                lbl.configure(text="✓ " + text, fg=COL["ok"])
            elif i == idx:
                lbl.configure(text="● " + text, fg=COL["accent"])
            else:
                lbl.configure(text="○ " + text, fg=COL["muted"])

    def tick(self):
        if not self.running:
            return
        elapsed = time.time() - self.start_time
        txt = "Laufzeit: %s" % fmt_time(elapsed)
        if self.phase == "prep":
            self.update_prep(elapsed)
            if self.prep_rest is not None:
                txt += "     ·     Restzeit Vorbereiten: ca. %s" % fmt_time(self.prep_rest)
        elif self.phase == "copy" and self.copy_start and 0 < self.last_pct < 100:
            copy_el = time.time() - self.copy_start
            rest = copy_el * (100 - self.last_pct) / self.last_pct
            txt += "     ·     Restzeit Kopieren: ca. %s" % fmt_time(rest)
        elif self.phase == "copy":
            txt += "     ·     Dateiliste wird erstellt …" if self.listing else ""
        elif self.phase == "final":
            txt += "     ·     fast fertig"
        self.time_lbl.configure(text=txt)
        self.root.after(1000, self.tick)

    def update_prep(self, elapsed):
        self.prep_rest = None
        now = written_bytes(self.stick["disk"])
        if now is None or self.write_base is None or self.prep_target <= 0:
            self.detail_lbl.configure(text="Image-Datei wird angelegt …")
            return
        done = max(0, now - self.write_base)
        pct = min(99, int(done * 100 / self.prep_target))
        self.pbar.configure(value=pct)
        self.pct_lbl.configure(text="%d %%" % pct)
        speed = done / elapsed if elapsed > 0 else 0
        if pct >= 99:
            self.phase_lbl.configure(text="Image wird formatiert …")
            self.detail_lbl.configure(text="Dateisysteme werden im Image angelegt")
            return
        det = "Angelegt: %s von %s" % (fmt_gb(done), fmt_gb(self.prep_target))
        if speed > 0:
            det += "     ·     %.2f MB/s" % (speed / 1024 / 1024)
        self.detail_lbl.configure(text=det.replace(".", ","))
        if speed > 0 and elapsed > 5:
            self.prep_rest = (self.prep_target - done) / speed

    def set_listing(self, on):
        """Unbestimmter Balken, solange rsync die Dateiliste erstellt."""
        if on and not self.listing:
            self.listing = True
            self.pbar.configure(mode="indeterminate", value=0)
            self.pbar.start(15)
            self.pct_lbl.configure(text="")
            self.detail_lbl.configure(text="Dateiliste wird erstellt …")
        elif not on and self.listing:
            self.listing = False
            self.pbar.stop()
            self.pbar.configure(mode="determinate", value=0)

    def set_phase(self, phase):
        if phase == self.phase:
            return
        self.phase = phase
        self.set_step(phase)
        if phase == "copy":
            self.copy_start = time.time()
            self.phase_lbl.configure(text="Dateien werden kopiert …")
            self.log("Image angelegt, Kopieren gestartet", "info")
            self.set_listing(True)
        elif phase == "final":
            self.set_listing(False)
            self.phase_lbl.configure(text="Image wird verkleinert und geprüft …")
            self.detail_lbl.configure(text="Das kann einige Minuten dauern.")
            self.pct_lbl.configure(text="")
            self.pbar.configure(mode="indeterminate")
            self.pbar.start(15)
            self.log("Kopieren abgeschlossen, Image wird verkleinert und geprüft", "info")
        elif phase == "eject":
            self.pbar.stop()
            self.pbar.configure(mode="determinate", value=99)
            self.phase_lbl.configure(text="USB-Stick wird sicher ausgeworfen …")
            self.detail_lbl.configure(text="")

    # ---------- Hintergrund-Arbeit ----------
    def worker(self):
        cmd = ["sudo", "-n", BACKUP_TOOL, "-i", self.work_file,
               "-o", "--info=progress2,--no-inc-recursive"]
        rc = 1
        try:
            if os.path.exists(self.work_file) and self.work_file != self.final_target:
                run(["sudo", "-n", "rm", "-f", self.work_file])
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT)
            try:
                self.proc.stdin.write(b"y\n" * 50)
                self.proc.stdin.close()
            except OSError:
                pass
            fd = self.proc.stdout.fileno()
            buf = b""
            while True:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                buf += chunk
                pieces = re.split(rb"[\r\n]", buf)
                buf = pieces.pop()
                for p in pieces:
                    line = p.decode("utf-8", "replace").strip()
                    if line:
                        self.q.put(("line", line))
            if buf.strip():
                self.q.put(("line", buf.decode("utf-8", "replace").strip()))
            rc = self.proc.wait()
        except Exception as err:  # noqa
            self.q.put(("log", ("Fehler beim Starten: %s" % err, "err")))
            rc = 1

        ok = (rc == 0) and not self.cancelled
        if ok and self.work_file != self.final_target:
            r, out = run(["sudo", "-n", "mv", "-f", self.work_file, self.final_target], timeout=600)
            if r != 0:
                ok = False
                self.q.put(("log", ("Umbenennen fehlgeschlagen: %s" % out, "err")))
            else:
                self.q.put(("log", ("Altes Backup durch neues ersetzt.", "ok")))
        if not ok and os.path.exists(self.work_file):
            run(["sudo", "-n", "rm", "-f", self.work_file], timeout=120)
            self.q.put(("log", ("Unvollständiges Image gelöscht: %s" % os.path.basename(self.work_file), "")))

        size = 0
        if ok:
            try:
                size = os.path.getsize(self.final_target)
            except OSError:
                pass

        self.q.put(("phase", "eject"))
        self.q.put(("log", ("Schreibe Daten fertig und werfe den Stick aus …", "info")))
        ejected = eject(self.stick, self.mount)
        self.q.put(("done", {"ok": ok, "rc": rc, "size": size, "ejected": ejected}))

    def poll_queue(self):
        try:
            while True:
                kind, data = self.q.get_nowait()
                if kind == "line":
                    self.handle_line(data)
                elif kind == "log":
                    self.log(*data)
                elif kind == "phase":
                    self.set_phase(data)
                elif kind == "done":
                    self.show_done(data)
        except queue.Empty:
            pass
        self.root.after(150, self.poll_queue)

    def handle_line(self, line):
        m = PROGRESS_RE.match(line)
        if m:
            if self.phase == "prep":
                self.set_phase("copy")
            pct = int(m.group(2))
            done = int(re.sub(r"\D", "", m.group(1)) or 0)
            if self.listing and (done > 0 or pct > 0):
                self.set_listing(False)
                self.copy_start = time.time()
            if self.listing:
                return
            self.last_pct = pct
            self.pbar.configure(value=pct)
            self.pct_lbl.configure(text="%d %%" % pct)
            total = done * 100 / pct if pct else 0
            det = "Kopiert: %s" % fmt_gb(done)
            if total:
                det += " von ca. %s" % fmt_gb(total)
            det += "     ·     %s" % m.group(3).replace("MB/s", " MB/s").replace("kB/s", " kB/s")
            self.detail_lbl.configure(text=det)
            return
        if self.phase in ("prep", "copy") and any(h in line for h in FINALIZE_HINTS) and self.copy_start:
            self.set_phase("final")
        if self.phase == "prep" and "Starting full backup" in line:
            self.set_phase("copy")
        tag = "err" if re.search(r"(?i)error|fehler|unable|failed|aborted|corrupt", line) else ""
        self.log(line, tag)

    # ---------- Abbrechen ----------
    def ask_cancel(self):
        if not self.running:
            return
        win = tk.Toplevel(self.root, bg=COL["card"])
        win.transient(self.root)
        win.overrideredirect(True)
        w, h = 460, 190
        x = self.root.winfo_rootx() + (self.root.winfo_width() - w) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - h) // 2
        win.geometry("%dx%d+%d+%d" % (w, h, x, y))
        win.configure(highlightbackground=COL["line"], highlightthickness=2)
        tk.Label(win, text="Backup wirklich abbrechen?", font=(FONT, 15, "bold"),
                 fg=COL["text"], bg=COL["card"]).pack(pady=(22, 6))
        tk.Label(win, text="Das unvollständige Image wird gelöscht.", font=(FONT, 12),
                 fg=COL["muted"], bg=COL["card"]).pack()
        bar = tk.Frame(win, bg=COL["card"])
        bar.pack(pady=18)
        self.button(bar, "Weiter sichern", win.destroy, kind="primary").pack(side="left", padx=6)
        self.button(bar, "Abbrechen", lambda: (win.destroy(), self.do_cancel()),
                    kind="danger").pack(side="left", padx=6)
        win.grab_set()

    def do_cancel(self):
        if not self.running or self.cancelled:
            return
        self.cancelled = True
        self.cancel_btn.configure(state="disabled", text="Wird abgebrochen …")
        self.log("Abbruch angefordert …", "err")
        run(["sudo", "-n", "pkill", "-INT", "-f", "img-backup-mnt"])
        run(["sudo", "-n", "pkill", "-INT", "-f", "RonR-RPi-image-utils/image-backup"])

    # ---------- Bildschirm 5: Ergebnis ----------
    def show_done(self, res):
        self.running = False
        try:
            self.pbar.stop()
        except tk.TclError:
            pass
        duration = fmt_time(time.time() - self.start_time)
        ok = res["ok"]
        if ok:
            self.log("Backup erfolgreich abgeschlossen (%s, Dauer %s)" % (fmt_gb(res["size"]), duration), "ok")
        elif self.cancelled:
            self.log("Backup abgebrochen nach %s" % duration, "err")
        else:
            self.log("Backup FEHLGESCHLAGEN (Code %s) nach %s" % (res["rc"], duration), "err")
        self.log("USB-Stick ausgeworfen" if res["ejected"] else "USB-Stick konnte NICHT ausgehängt werden",
                 "ok" if res["ejected"] else "err")
        if self.log_file:
            self.log_file.close()
            self.log_file = None

        self.clear()
        self.close_btn.configure(state="normal")
        self.subtitle.configure(text="Sicherung auf USB-Stick")

        c = self.card(self.body)
        c.pack(fill="x")
        row = tk.Frame(c, bg=COL["card"])
        row.pack(fill="x", padx=16, pady=(12, 4))
        if ok:
            sym, color, title = "✓", COL["ok"], "Backup vollständig"
        elif self.cancelled:
            sym, color, title = "■", COL["yellow"], "Backup abgebrochen"
        else:
            sym, color, title = "✕", COL["err"], "Backup fehlgeschlagen"
        tk.Label(row, text=sym, font=(FONT, 30, "bold"), fg=color, bg=COL["card"]).pack(side="left", padx=(0, 12))
        box = tk.Frame(row, bg=COL["card"])
        box.pack(side="left", fill="x")
        tk.Label(box, text=title, font=(FONT, 18, "bold"), fg=color, bg=COL["card"]).pack(anchor="w")
        if ok:
            sub = "%s  ·  %s  ·  Dauer %s" % (os.path.basename(self.final_target), fmt_gb(res["size"]), duration)
        elif self.keep_old:
            sub = "Dauer %s  ·  vorhandenes Backup ist unverändert" % duration
        elif self.cancelled:
            sub = "Dauer %s" % duration
        else:
            sub = "Dauer %s  ·  Details im Protokoll unten" % duration
        tk.Label(box, text=sub, font=(FONT, 12), fg=COL["muted"], bg=COL["card"]).pack(anchor="w")

        if res["ejected"]:
            ej_txt, ej_col = "✓  USB-Stick wurde sicher ausgeworfen und kann abgezogen werden.", COL["ok"]
        else:
            ej_txt, ej_col = "⚠  USB-Stick konnte nicht ausgeworfen werden – bitte vor dem Abziehen herunterfahren.", COL["yellow"]
        tk.Label(c, text=ej_txt, font=(FONT, 12, "bold"), fg=ej_col, bg=COL["card"],
                 wraplength=720, justify="left").pack(anchor="w", padx=16, pady=(2, 10))

        self.log_box(self.body, height=7).pack(fill="both", expand=True, pady=(8, 0))
        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(8, 0))
        if self.log_path:
            tk.Label(bar, text="Protokoll: " + self.log_path.replace(os.path.expanduser("~"), "~"),
                     font=(FONT, 10), fg=COL["muted"], bg=COL["bg"]).pack(side="left")
        self.button(bar, "Schließen", self.root.destroy, kind="primary").pack(side="right")
        if not ok:
            self.button(bar, "Erneut versuchen", self.restart).pack(side="right", padx=(0, 10))

    def restart(self):
        self.log_lines = []
        self.stick = None
        self.mount = ""
        self.show_search()

    # ---------- Fehler / Schließen ----------
    def show_error_screen(self, title, text, back=None):
        self.clear()
        c = self.card(self.body)
        c.pack(fill="both", expand=True)
        tk.Label(c, text="✕  " + title, font=(FONT, 16, "bold"), fg=COL["err"],
                 bg=COL["card"]).pack(anchor="w", padx=16, pady=(14, 8))
        tk.Label(c, text=text, font=(FONT, 12), fg=COL["text"], bg=COL["card"],
                 justify="left", wraplength=720).pack(anchor="w", padx=16)
        bar = tk.Frame(self.body, bg=COL["bg"])
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "Schließen", self.on_close).pack(side="right")
        self.button(bar, "Zurück" if back else "Erneut versuchen",
                    back or self.restart, kind="primary").pack(side="right", padx=(0, 10))

    def cancel_to_close(self):
        self.on_close()

    def on_close(self):
        if self.running:
            self.ask_cancel()
            return
        self.root.destroy()


def main():
    lock = open("/tmp/ewp_backup_%d.lock" % os.getuid(), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # läuft bereits
    root = tk.Tk()
    BackupApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
