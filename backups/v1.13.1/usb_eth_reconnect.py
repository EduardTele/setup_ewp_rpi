#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EWP Touch - USB/ETH Reconnect (grafische Oberfläche)

Holt Ethernet und USB-Geräte ohne Neustart zurück:
  1. zeigt einige Sekunden, was VORHER angeschlossen ist
  2. startet usb_eth_reconnect.sh (per sudo) und zeigt den Fortschritt
  3. zeigt einige Sekunden, was NACHHER angeschlossen ist
     (wieder da = grün, fehlt = rot) und schließt sich dann selbst

Version: siehe APP_VERSION / CHANGELOG.md
"""
import os
import re
import glob
import fcntl
import queue
import threading
import subprocess
import tkinter as tk
from tkinter import ttk

APP_VERSION = "1.0.0"

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_FILE = os.path.join(APP_DIR, "reconnect-icon.png")
RESET_SCRIPT = os.path.join(APP_DIR, "usb_eth_reconnect.sh")
IFACE = "eth0"
SYS_USB = "/sys/bus/usb/devices"
SYS_NET = "/sys/class/net"

BEFORE_SECONDS = 4      # so lange bleibt das Vorher-Bild stehen
AFTER_SECONDS = 7       # so lange bleibt das Nachher-Bild stehen, dann schließt das Fenster

COL = {
    "bg": "#0F1E36", "card": "#162B4D", "card2": "#1D3760", "line": "#2A4A7A",
    "text": "#F1F5F9", "muted": "#9FB3CF", "accent": "#38BDF8", "accent2": "#0EA5E9",
    "yellow": "#FBBF24", "ok": "#22C55E", "err": "#EF4444", "btn": "#24406B",
    "violet": "#7C3AED", "pink": "#EC4899", "orange": "#F97316",
}
FONT = "DejaVu Sans"
MONO = "DejaVu Sans Mono"

# Kurzzeichen und Farbe je Geräteart
KIND_COLOR = {
    "LAN": COL["accent2"], "HUB": COL["line"], "TAST": COL["violet"], "MAUS": COL["violet"],
    "HID": COL["violet"], "USB": COL["orange"], "WLAN": COL["accent2"], "BT": COL["accent2"],
    "SER": COL["yellow"], "AUD": COL["pink"], "CAM": COL["pink"], "DRU": COL["line"],
    "GER": COL["btn"],
}

# Bekannte eingebaute Bausteine
KNOWN = {
    ("0424", "7800"): ("LAN", "Ethernet-Chip (intern)"),
    ("0424", "ec00"): ("LAN", "Ethernet-Chip (intern)"),
    ("0424", "2514"): ("HUB", "USB-Hub (intern)"),
    ("0424", "9514"): ("HUB", "USB-Hub (intern)"),
    ("2109", "3431"): ("HUB", "USB-Hub (intern)"),
}
NET_DRIVERS = {"lan78xx", "smsc95xx", "r8152", "ax88179_178a", "asix", "cdc_ether", "cdc_ncm"}
WIFI_DRIVERS = {"rtl8xxxu", "rtl8192cu", "8192cu", "8188eu", "r8188eu", "rtl8188eu", "mt7601u",
                "mt76x0u", "mt76x2u", "mt7921u", "rt2800usb", "ath9k_htc", "brcmfmac",
                "88XXau", "8812au", "8821cu", "rtw_8821cu", "rtw88_8821cu"}
SERIAL_DRIVERS = {"ftdi_sio", "cp210x", "ch341", "pl2303", "cdc_acm"}


# ------------------------------------------------------------------
# Geräte erfassen
# ------------------------------------------------------------------
def read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def port_key(name):
    return [int(x) for x in re.split(r"[-.]", name) if x.isdigit()]


def classify(dev, vid, pid):
    """(Kurzzeichen, Geräteart) aus Schnittstellen-Klassen und Treibern bestimmen."""
    if (vid, pid) in KNOWN:
        return KNOWN[(vid, pid)]
    base = os.path.basename(dev)
    classes, drivers = [], set()
    for itf in glob.glob(os.path.join(dev, base + ":*")):
        classes.append((read(os.path.join(itf, "bInterfaceClass")).lower(),
                        read(os.path.join(itf, "bInterfaceProtocol")).lower()))
        drv = os.path.join(itf, "driver")
        if os.path.exists(drv):
            drivers.add(os.path.basename(os.path.realpath(drv)))
    if drivers & NET_DRIVERS:
        return ("LAN", "Netzwerk-Adapter")
    if drivers & WIFI_DRIVERS:
        return ("WLAN", "WLAN-Stick")
    if drivers & SERIAL_DRIVERS:
        return ("SER", "Seriell-Adapter")
    for cls, proto in classes:
        if cls == "09":
            return ("HUB", "USB-Hub")
        if cls == "08":
            return ("USB", "USB-Speicher")
        if cls == "03":
            if proto == "01":
                return ("TAST", "Tastatur")
            if proto == "02":
                return ("MAUS", "Maus")
            return ("HID", "Eingabegerät / Touch")
        if cls == "e0":
            return ("BT", "Bluetooth")
        if cls == "01":
            return ("AUD", "Audio")
        if cls == "0e":
            return ("CAM", "Kamera")
        if cls == "07":
            return ("DRU", "Drucker")
        if cls in ("02", "0a"):
            return ("SER", "Modem / Seriell")
    if read(os.path.join(dev, "bDeviceClass")) == "09":
        return ("HUB", "USB-Hub")
    return ("GER", "USB-Gerät")


_LSUSB_CACHE = {}


def lsusb_name(vid, pid):
    if (vid, pid) not in _LSUSB_CACHE:
        name = ""
        try:
            out = subprocess.run(["lsusb", "-d", "%s:%s" % (vid, pid)], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, universal_newlines=True,
                                 timeout=5).stdout
            m = re.search(r"ID [0-9a-fA-F]{4}:[0-9a-fA-F]{4}\s+(.+)", out)
            if m:
                name = m.group(1).strip()
        except Exception:  # noqa
            pass
        _LSUSB_CACHE[(vid, pid)] = name
    return _LSUSB_CACHE[(vid, pid)]


def scan_usb():
    """Alle angeschlossenen USB-Geräte (ohne die Root-Hubs), nach Anschluss sortiert."""
    devices = []
    for dev in glob.glob(os.path.join(SYS_USB, "*")):
        name = os.path.basename(dev)
        if ":" in name or name.startswith("usb"):
            continue
        vid = read(os.path.join(dev, "idVendor"))
        pid = read(os.path.join(dev, "idProduct"))
        if not vid:
            continue
        kind, label = classify(dev, vid, pid)
        product = read(os.path.join(dev, "product"))
        maker = read(os.path.join(dev, "manufacturer"))
        if (vid, pid) in KNOWN:
            title = label
        else:
            title = product or lsusb_name(vid, pid) or maker or label
        devices.append({
            "key": "%s|%s:%s|%s" % (name, vid, pid, read(os.path.join(dev, "serial"))),
            "port": name, "id": "%s:%s" % (vid, pid),
            "kind": kind, "label": label, "title": title,
        })
    devices.sort(key=lambda d: port_key(d["port"]))
    return devices


def eth_status(iface=IFACE):
    base = os.path.join(SYS_NET, iface)
    if not os.path.exists(base):
        return {"state": "missing", "text": "%s nicht vorhanden" % iface}
    if read(os.path.join(base, "carrier")) != "1":
        return {"state": "nolink", "text": "Kein Link (Kabel / Gegenstelle?)"}
    parts = ["Verbunden"]
    speed = read(os.path.join(base, "speed"))
    if speed.isdigit() and int(speed) > 0:
        parts.append("%s Mbit/s" % speed)
    ip = ""
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", "dev", iface],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             universal_newlines=True, timeout=5).stdout
        m = re.search(r"inet (\S+)", out)
        if m:
            ip = m.group(1).split("/")[0]
    except Exception:  # noqa
        pass
    parts.append(ip or "noch keine IP")
    return {"state": "ok", "text": "  ·  ".join(parts)}


def snapshot():
    return {"usb": scan_usb(), "eth": eth_status()}


# ------------------------------------------------------------------
# Oberfläche
# ------------------------------------------------------------------
class ReconnectApp:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.timer_job = None
        self.before = None
        self.after_snap = None
        self.result = None
        self.log_lines = []
        self.closing = False

        root.title("EWP Touch – USB/ETH Reconnect v%s" % APP_VERSION)
        root.configure(bg=COL["bg"])
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        if sw <= 1024 or sh <= 600:
            root.geometry("%dx%d+0+0" % (sw, sh))
            root.attributes("-fullscreen", True)
        else:
            root.geometry("800x480+%d+%d" % ((sw - 800) // 2, (sh - 480) // 2))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda e: self.close())

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        for name, color in (("EWP", COL["accent"]), ("EWPok", COL["ok"])):
            style.configure("%s.Horizontal.TProgressbar" % name, troughcolor=COL["card2"],
                            background=color, bordercolor=COL["card2"],
                            lightcolor=color, darkcolor=color, thickness=10)

        self.icon = None
        try:
            img = tk.PhotoImage(file=ICON_FILE)
            self.icon = img.subsample(max(1, img.width() // 56))
            root.iconphoto(True, img)
            self._icon_full = img
        except tk.TclError:
            pass

        self.build_header()
        self.body = tk.Frame(root, bg=COL["bg"])
        self.body.pack(fill="both", expand=True, padx=18, pady=(2, 12))

        self.root.after(100, self.poll_queue)
        self.before = snapshot()
        self.show_snapshot("before")

    # ---------- Bausteine ----------
    def build_header(self):
        head = tk.Frame(self.root, bg=COL["bg"])
        head.pack(fill="x", padx=18, pady=(10, 4))
        if self.icon:
            tk.Label(head, image=self.icon, bg=COL["bg"]).pack(side="left", padx=(0, 12))
        box = tk.Frame(head, bg=COL["bg"])
        box.pack(side="left", fill="x", expand=True)
        trow = tk.Frame(box, bg=COL["bg"])
        trow.pack(anchor="w")
        tk.Label(trow, text="USB/ETH Reconnect", font=(FONT, 20, "bold"),
                 fg=COL["text"], bg=COL["bg"]).pack(side="left")
        tk.Label(trow, text="v" + APP_VERSION, font=(FONT, 10), fg=COL["muted"],
                 bg=COL["bg"]).pack(side="left", padx=(8, 0), pady=(8, 0))
        self.subtitle = tk.Label(box, text="", font=(FONT, 11), fg=COL["muted"], bg=COL["bg"])
        self.subtitle.pack(anchor="w")
        self.button(head, "✕", self.close, kind="ghost", width=3).pack(side="right")

    def button(self, parent, text, cmd, kind="normal", width=None):
        colors = {
            "primary": (COL["accent"], "#06263F", COL["accent2"]),
            "normal": (COL["btn"], COL["text"], COL["line"]),
            "ghost": (COL["bg"], COL["muted"], COL["card"]),
        }[kind]
        b = tk.Button(parent, text=text, command=cmd, font=(FONT, 12, "bold"),
                      bg=colors[0], fg=colors[1], activebackground=colors[2],
                      activeforeground=colors[1], relief="flat", bd=0,
                      highlightthickness=0, padx=16, pady=8, cursor="hand2")
        if width:
            b.configure(width=width)
        return b

    def clear_body(self):
        self.stop_timer()
        for w in self.body.winfo_children():
            w.destroy()

    def pill(self, parent, text, color, fg="#06263F", size=10):
        return tk.Label(parent, text=" %s " % text, font=(FONT, size, "bold"),
                        bg=color, fg=fg, padx=6, pady=2)

    def eth_card(self, parent, eth, before_eth=None):
        card = tk.Frame(parent, bg=COL["card"], highlightthickness=0)
        card.pack(fill="x", pady=(0, 8))
        color = {"ok": COL["ok"], "nolink": COL["err"], "missing": COL["err"]}[eth["state"]]
        tk.Label(card, text="ETH", font=(FONT, 12, "bold"), bg=color, fg="#06263F",
                 width=5, pady=10).pack(side="left", fill="y")
        box = tk.Frame(card, bg=COL["card"])
        box.pack(side="left", fill="x", expand=True, padx=12, pady=6)
        tk.Label(box, text="Ethernet (%s)" % IFACE, font=(FONT, 12, "bold"),
                 fg=COL["text"], bg=COL["card"], anchor="w").pack(fill="x")
        line = eth["text"]
        if before_eth is not None and before_eth["text"] != eth["text"]:
            line = "vorher: %s   →   jetzt: %s" % (before_eth["text"], eth["text"])
        tk.Label(box, text=line, font=(FONT, 10), fg=color if eth["state"] != "ok" else COL["muted"],
                 bg=COL["card"], anchor="w").pack(fill="x")

    def device_grid(self, parent, items):
        """items: Liste von (gerät, status) mit status None | 'new' | 'gone'"""
        grid = tk.Frame(parent, bg=COL["bg"])
        grid.pack(fill="both", expand=True)
        if not items:
            tk.Label(grid, text="Keine USB-Geräte gefunden", font=(FONT, 12),
                     fg=COL["err"], bg=COL["bg"]).pack(pady=20)
            return
        cols = 2 if len(items) <= 10 else 3
        for c in range(cols):
            grid.columnconfigure(c, weight=1, uniform="dev")
        for i, (dev, status) in enumerate(items):
            gone = status == "gone"
            card = tk.Frame(grid, bg=COL["card"] if not gone else COL["bg"],
                            highlightthickness=1,
                            highlightbackground={"new": COL["ok"], "gone": COL["err"]}.get(status, COL["card"]))
            card.grid(row=i // cols, column=i % cols, sticky="nsew", padx=3, pady=3)
            badge_bg = COL["err"] if gone else KIND_COLOR.get(dev["kind"], COL["btn"])
            tk.Label(card, text=dev["kind"], font=(FONT, 9, "bold"), bg=badge_bg,
                     fg=COL["text"], width=5).pack(side="left", fill="y")
            # Markierung zuerst packen, damit sie bei langen Namen nicht abgeschnitten wird
            if status == "new":
                self.pill(card, "WIEDER DA", COL["ok"], size=8).pack(side="right", padx=6)
            elif gone:
                self.pill(card, "FEHLT", COL["err"], fg=COL["text"], size=8).pack(side="right", padx=6)
            box = tk.Frame(card, bg=card["bg"])
            box.pack(side="left", fill="both", expand=True, padx=8, pady=3)
            title = dev["title"]
            maxlen = 24 if status else 34
            if len(title) > maxlen:
                title = title[:maxlen - 1] + "…"
            tk.Label(box, text=title, font=(FONT, 10, "bold"), anchor="w", bg=card["bg"],
                     fg=COL["muted"] if gone else COL["text"]).pack(fill="x")
            if dev["title"] == dev["label"]:
                sub = "Port %s  ·  %s" % (dev["port"], dev["id"])
            else:
                sub = "%s  ·  Port %s" % (dev["label"], dev["port"])
            tk.Label(box, text=sub, font=(FONT, 8), anchor="w", bg=card["bg"],
                     fg=COL["muted"]).pack(fill="x")

    def footer(self, seconds, text, buttons, style="EWP"):
        foot = tk.Frame(self.body, bg=COL["bg"])
        foot.pack(fill="x", side="bottom", pady=(8, 0))
        for label, cmd, kind in reversed(buttons):
            self.button(foot, label, cmd, kind=kind).pack(side="right", padx=(8, 0))
        box = tk.Frame(foot, bg=COL["bg"])
        box.pack(side="left", fill="x", expand=True)
        self.count_label = tk.Label(box, text="", font=(FONT, 10), fg=COL["muted"],
                                    bg=COL["bg"], anchor="w")
        self.count_label.pack(fill="x")
        self.count_bar = ttk.Progressbar(box, style="%s.Horizontal.TProgressbar" % style,
                                         mode="determinate", maximum=seconds * 10)
        self.count_bar.pack(fill="x", pady=(2, 0))
        self.count_text = text

    # ---------- Countdown ----------
    def start_timer(self, seconds, on_done):
        self.stop_timer()
        self.ticks_total = seconds * 10
        self.ticks_left = self.ticks_total
        self.on_timer_done = on_done
        self.tick()

    def tick(self):
        self.count_bar["value"] = self.ticks_left
        secs = (self.ticks_left + 9) // 10
        self.count_label.configure(text=self.count_text % secs)
        if self.ticks_left <= 0:
            self.timer_job = None
            self.on_timer_done()
            return
        self.ticks_left -= 1
        self.timer_job = self.root.after(100, self.tick)

    def stop_timer(self):
        if self.timer_job:
            self.root.after_cancel(self.timer_job)
            self.timer_job = None

    def keep_open(self):
        self.stop_timer()
        self.count_label.configure(text="Bleibt offen – mit „Schließen“ beenden.")
        self.count_bar["value"] = 0

    # ---------- Ansichten ----------
    def show_snapshot(self, phase):
        self.clear_body()
        before = phase == "before"
        snap = self.before if before else self.after_snap

        top = tk.Frame(self.body, bg=COL["bg"])
        top.pack(fill="x", pady=(0, 8))
        if before:
            self.subtitle.configure(text="Das ist jetzt angeschlossen")
            self.pill(top, "VORHER", COL["accent"], size=12).pack(side="left")
            head = "%d USB-Geräte erkannt" % len(snap["usb"])
            items = [(d, None) for d in snap["usb"]]
        else:
            old = {d["key"] for d in self.before["usb"]}
            new = {d["key"] for d in snap["usb"]}
            items = [(d, None if d["key"] in old else "new") for d in snap["usb"]]
            gone = [d for d in self.before["usb"] if d["key"] not in new]
            items += [(d, "gone") for d in gone]
            items.sort(key=lambda x: port_key(x[0]["port"]))
            n_new = sum(1 for _, s in items if s == "new")
            ok = snap["eth"]["state"] == "ok"
            self.subtitle.configure(text="Fertig – das ist jetzt angeschlossen")
            self.pill(top, "NACHHER", COL["ok"] if ok else COL["yellow"], size=12).pack(side="left")
            parts = ["%d USB-Geräte" % len(snap["usb"])]
            if n_new:
                parts.append("%d wieder da" % n_new)
            if gone:
                parts.append("%d %s" % (len(gone), "fehlt" if len(gone) == 1 else "fehlen"))
            if not n_new and not gone:
                parts.append("nichts hat gefehlt")
            head = "  ·  ".join(parts)
        tk.Label(top, text=head, font=(FONT, 12, "bold"), fg=COL["text"],
                 bg=COL["bg"]).pack(side="left", padx=12)

        if before:
            self.footer(BEFORE_SECONDS, "Neu verbinden startet in %d s …",
                        [("Abbrechen", self.close, "normal"),
                         ("Jetzt starten", self.start_reset, "primary")])
        else:
            self.footer(AFTER_SECONDS, "Fenster schließt in %d s …",
                        [("Offen lassen", self.keep_open, "normal"),
                         ("Schließen", self.close, "primary")], style="EWPok")

        self.eth_card(self.body, snap["eth"], None if before else self.before["eth"])
        self.device_grid(self.body, items)

        if before:
            self.start_timer(BEFORE_SECONDS, self.start_reset)
        elif self.result == "ok":
            self.start_timer(AFTER_SECONDS, self.close)
        else:
            # Ethernet kam nicht zurück: auch dann schließen, aber länger stehen lassen
            self.start_timer(AFTER_SECONDS + 5, self.close)

    def show_progress(self):
        self.clear_body()
        self.subtitle.configure(text="Ethernet und USB werden neu verbunden")
        card = tk.Frame(self.body, bg=COL["card"])
        card.pack(fill="both", expand=True)
        self.pill(card, "LÄUFT", COL["yellow"], size=12).pack(anchor="w", padx=16, pady=(16, 6))
        self.stage_label = tk.Label(card, text="Wird vorbereitet …", font=(FONT, 16, "bold"),
                                    fg=COL["text"], bg=COL["card"], anchor="w")
        self.stage_label.pack(fill="x", padx=16)
        tk.Label(card, text="Maus, Tastatur und Touch können kurz ausfallen.",
                 font=(FONT, 10), fg=COL["muted"], bg=COL["card"], anchor="w").pack(fill="x", padx=16)
        bar = ttk.Progressbar(card, style="EWP.Horizontal.TProgressbar", mode="indeterminate")
        bar.pack(fill="x", padx=16, pady=12)
        bar.start(12)
        self.log_view = tk.Label(card, text="", font=(MONO, 9), fg=COL["muted"], bg=COL["card"],
                                 anchor="nw", justify="left")
        self.log_view.pack(fill="both", expand=True, padx=16, pady=(0, 12))

    # ---------- Ablauf ----------
    def start_reset(self):
        self.stop_timer()
        self.show_progress()
        threading.Thread(target=self.worker, daemon=True).start()

    def worker(self):
        cmd = [RESET_SCRIPT, IFACE]
        if os.geteuid() != 0:
            cmd = ["sudo", "-n"] + cmd
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    universal_newlines=True, bufsize=1)
            for line in proc.stdout:
                self.q.put(("line", line.rstrip("\n")))
            rc = proc.wait()
        except Exception as err:  # noqa
            self.q.put(("line", "FEHLER: %s" % err))
            rc = 1
        self.q.put(("done", rc))

    def poll_queue(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "line":
                    self.handle_line(val)
                elif kind == "done":
                    self.finished(val)
        except queue.Empty:
            pass
        if not self.closing:
            self.root.after(100, self.poll_queue)

    def handle_line(self, line):
        if line.startswith("@@STAGE "):
            parts = line.split(" ", 2)
            text = parts[2] if len(parts) > 2 else ""
            self.stage_label.configure(text="Schritt %s: %s" % (parts[1], text))
            return
        if line.startswith("@@RESULT "):
            self.result = line.split(" ", 1)[1].strip()
            return
        if line.startswith("==> ") or not line.strip():
            return
        self.log_lines = (self.log_lines + [line])[-7:]
        if hasattr(self, "log_view") and self.log_view.winfo_exists():
            self.log_view.configure(text="\n".join(self.log_lines))

    def finished(self, rc):
        if self.result is None:
            self.show_error(rc)
            return
        self.root.after(800, self._show_after)

    def _show_after(self):
        self.after_snap = snapshot()
        self.show_snapshot("after")

    def show_error(self, rc):
        self.clear_body()
        self.subtitle.configure(text="Neu verbinden hat nicht geklappt")
        card = tk.Frame(self.body, bg=COL["card"])
        card.pack(fill="both", expand=True)
        self.pill(card, "FEHLER", COL["err"], fg=COL["text"], size=12).pack(anchor="w", padx=16, pady=(16, 6))
        text = "\n".join(self.log_lines) or "Keine Ausgabe (Rückgabewert %s)." % rc
        if "password" in text.lower() or "passwort" in text.lower():
            text += "\n\nKeine Berechtigung. Bitte im Einrichtungs-Menü\n„USB/ETH Reconnect installieren“ erneut ausführen."
        tk.Label(card, text=text, font=(MONO, 9), fg=COL["text"], bg=COL["card"],
                 anchor="nw", justify="left").pack(fill="both", expand=True, padx=16, pady=(0, 12))
        foot = tk.Frame(self.body, bg=COL["bg"])
        foot.pack(fill="x", pady=(8, 0))
        self.button(foot, "Schließen", self.close, kind="primary").pack(side="right")

    def close(self):
        self.closing = True
        self.stop_timer()
        self.root.destroy()


def main():
    lock = open("/tmp/ewp_reconnect_%d.lock" % os.getuid(), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # läuft bereits
    root = tk.Tk()
    ReconnectApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
