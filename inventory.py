"""Inventory backend SiGudang: membandingkan hasil scan, menentukan alert dan output ESP32, menyimpan ke SQLite.

Dipakai oleh server.py. Semua keputusan (stok turun, stok rendah, objek tidak dikenal,
cahaya kurang, LED, buzzer, relay, isi OLED) dibuat di sini, baik di mode simulasi
maupun saat memakai alat asli.
"""
import json
import sqlite3
import threading
import time
from collections import deque

# ----------------------------- KONFIGURASI -----------------------------
CLASSES = [  # key = nama kelas di model YOLO
    {"key": "beras",  "name": "Beras",  "short": "BRS", "zone": "A", "min": 5},
    {"key": "tepung", "name": "Tepung", "short": "TPG", "zone": "B", "min": 5},
    {"key": "gula",   "name": "Gula",   "short": "GUL", "zone": "C", "min": 4},
    {"key": "minyak", "name": "Minyak", "short": "MNY", "zone": "D", "min": 4},
]
KEYS = [c["key"] for c in CLASSES]
BY_KEY = {c["key"]: c for c in CLASSES}

CONF_UNKNOWN = 0.50   # deteksi di bawah ini dianggap objek tidak dikenal
CONF_TRUST = 0.70     # rata-rata keyakinan minimum agar hasil scan dipakai untuk stok
LDR_ON = 35           # % cahaya: di bawah ini relay menyalakan lampu kamera
LDR_OFF = 85          # % cahaya: di atas ini lampu dimatikan lagi (lampu sendiri ikut menaikkan LDR)
BUZZ_SECONDS = 2.0    # lama buzzer berbunyi saat alarm
SCAN_TIMEOUT = 45     # detik; scan dibatalkan jika tidak ada hasil
HISTORY_LEN = 24
ALERTS_LEN = 30


class Inventory:
    def __init__(self, db_path, mode="sim", auto_every=20):
        self.lock = threading.RLock()
        self.mode = mode
        self.auto = True
        self.auto_every = auto_every
        self.next_scan = time.time() + 6
        self.scanning = False
        self.scan_started = 0.0
        self.scan_req = 0
        self.scan_src = ""
        self.on_request = None          # callback mode live: jalankan kamera + YOLO
        self.last_client = 0.0

        self.counts = None              # stok terpercaya terakhir {key: n}
        self.prev = None                # stok sebelum itu
        self.conf = None
        self.last_scan = None
        self.trusted = True
        self.detections = []
        self.verdict = {"level": "idle", "title": "Belum ada scan", "sub": "Tekan Scan atau tunggu scan otomatis."}
        self.history = deque(maxlen=HISTORY_LEN)
        self.alerts = deque(maxlen=ALERTS_LEN)

        self.sensors = {"temp": None, "hum": None, "ldr": None, "seen": 0.0, "source": None}
        self.relay_auto = True
        self.relay = False
        self.led = {"r": False, "g": False}
        self.buzz_until = 0.0
        self.cam = {"url": None, "ok": None, "error": None, "img_ts": 0}

        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS scans(
                id INTEGER PRIMARY KEY, ts REAL, source TEXT,
                beras INT, tepung INT, gula INT, minyak INT, unknown INT,
                conf REAL, trusted INT, ldr REAL, items TEXT);
            CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, ts REAL, level TEXT, msg TEXT);
        """)
        self._load()

    # ----------------------------- penyimpanan -----------------------------
    def _load(self):
        cur = self.db.cursor()
        rows = cur.execute(f"SELECT ts,{','.join(KEYS)},conf FROM scans WHERE trusted=1 ORDER BY id DESC LIMIT ?",
                           (HISTORY_LEN,)).fetchall()
        if rows:
            self.counts = dict(zip(KEYS, rows[0][1:5]))
            self.prev = dict(zip(KEYS, rows[1][1:5])) if len(rows) > 1 else dict(self.counts)
            self.last_scan, self.conf = rows[0][0], rows[0][5]
            for r in reversed(rows):
                self.history.append(sum(r[1:5]))
            self.verdict = {"level": "ok", "title": "Data tersimpan",
                            "sub": "Stok diambil dari scan terakhir di database. Scan ulang untuk memperbarui."}
        for ts, level, msg in reversed(cur.execute(
                "SELECT ts,level,msg FROM alerts ORDER BY id DESC LIMIT ?", (ALERTS_LEN,)).fetchall()):
            self.alerts.appendleft({"ts": ts, "level": level, "msg": msg})

    def _alert(self, level, msg, now=None):
        now = now or time.time()
        self.alerts.appendleft({"ts": now, "level": level, "msg": msg})
        self.db.execute("INSERT INTO alerts(ts,level,msg) VALUES(?,?,?)", (now, level, msg))
        self.db.commit()

    def reset(self):
        with self.lock:
            self.db.executescript("DELETE FROM scans; DELETE FROM alerts;")
            self.db.commit()
            self.counts = self.prev = self.conf = self.last_scan = None
            self.history.clear()
            self.alerts.clear()
            self.detections = []
            self.led = {"r": False, "g": False}
            self.verdict = {"level": "idle", "title": "Belum ada scan", "sub": "Histori dihapus."}

    # ----------------------------- scan -----------------------------
    def request_scan(self, source):
        with self.lock:
            if self.scanning:
                return False
            self.scanning = True
            self.scan_started = time.time()
            self.scan_req += 1
            self.scan_src = source
            self.led = {"r": False, "g": False}
            self._alert("info", f"Scan {source} dimulai")
            cb = self.on_request
        if cb:
            cb(source)
        return True

    def scan_failed(self, reason):
        with self.lock:
            self.scanning = False
            self.next_scan = time.time() + self.auto_every
            self.verdict = {"level": "bad", "title": "Scan gagal", "sub": reason}
            self._alert("bad", f"Scan gagal: {reason}")

    def process_scan(self, items, source, ldr=None):
        """items: [{label, conf, zone?, box?[x0,y0,x1,y1] 0..1}] dari YOLO atau simulator."""
        with self.lock:
            now = time.time()
            clean = []
            for d in items or []:
                try:
                    c = float(d.get("conf", 0))
                except (TypeError, ValueError):
                    continue
                label = str(d.get("label", "unknown"))[:32]
                e = {"label": label, "conf": round(c, 3), "zone": str(d.get("zone", "?"))[:2],
                     "bad": not (label in KEYS and c >= CONF_UNKNOWN)}
                if isinstance(d.get("box"), (list, tuple)) and len(d["box"]) == 4:
                    e["box"] = [round(float(v), 4) for v in d["box"]]
                clean.append(e)
            known = [d for d in clean if not d["bad"]]
            unknown = [d for d in clean if d["bad"]]
            counts = {k: 0 for k in KEYS}
            for d in known:
                counts[d["label"]] += 1
            conf = sum(d["conf"] for d in known) / len(known) if known else 0.0
            if ldr is None:
                ldr = self.sensors.get("ldr")
            total = sum(counts.values())
            empty = not clean
            # tidak ada deteksi sama sekali: kalau cahaya cukup, anggap rak memang kosong (stok 0)
            trusted = conf >= CONF_TRUST or (empty and ldr is not None and ldr >= LDR_ON)
            low = []

            level, title, sub, alarm = "ok", "Aman", "Semua barang dikenali, stok di atas batas minimum.", False
            if not trusted and empty:
                level, title = "warn", "Tidak ada deteksi"
                sub = "Kamera tidak melihat barang dan cahaya kurang/tidak diketahui. Cek lampu dan posisi kamera, lalu scan ulang."
                self._alert("warn", "Scan tanpa deteksi dan cahaya kurang. Stok tidak diperbarui", now)
            elif not trusted:
                level, title = "warn", "Cahaya kurang"
                sub = f"Keyakinan rata-rata {conf:.2f}. Hasil tidak dipakai untuk mengubah stok; nyalakan lampu lalu scan ulang."
                ldr_txt = f", LDR {round(ldr)}%" if ldr is not None else ""
                self._alert("warn", f"Scan ragu (keyakinan {conf:.2f}{ldr_txt}). Stok tidak diperbarui", now)
            else:
                first = self.counts is None
                base = counts if first else self.counts
                self.prev = dict(base)
                dn = [k for k in KEYS if counts[k] < base[k]]
                up = [k for k in KEYS if counts[k] > base[k]]
                low = [k for k in KEYS if counts[k] <= BY_KEY[k]["min"]]
                if first:
                    self._alert("ok", f"Scan pertama: {total} barang dicatat sebagai stok awal", now)
                for k in dn:
                    self._alert("warn", f"Stok visual {BY_KEY[k]['name']} turun {base[k]} → {counts[k]}", now)
                for k in up:
                    self._alert("ok", f"Stok {BY_KEY[k]['name']} bertambah +{counts[k] - base[k]} (Zona {BY_KEY[k]['zone']})", now)
                if dn:
                    level, title = "warn", "Stok berkurang"
                    sub = ", ".join(f"{BY_KEY[k]['name']} {base[k]} → {counts[k]}" for k in dn) + "."
                if low:
                    level, title, alarm = "bad", "Stok rendah", True
                    sub = ", ".join(f"{BY_KEY[k]['name']} tinggal {counts[k]} (min {BY_KEY[k]['min']})" for k in low) + ". Segera restock."
                    for k in low:
                        self._alert("bad", f"ALERT stok {BY_KEY[k]['name']} rendah: {counts[k]} ≤ {BY_KEY[k]['min']}", now)
                    if empty:
                        sub = "Tidak ada barang terdeteksi di rak: stok habis atau kamera terhalang. Segera cek." 
                if not first and not dn and not low:
                    self._alert("ok", f"Scan selesai: {total} barang, keyakinan {conf:.2f}", now)
                self.counts = counts
                self.history.append(total)
            if unknown:
                u = min(unknown, key=lambda d: d["conf"])
                why = (f"keyakinan {u['conf']:.2f} (di bawah 0,50)" if u["label"] in KEYS or u["label"] == "unknown"
                       else f"terdeteksi sebagai '{u['label']}', bukan barang gudang")
                extra = sub if (trusted and level != "ok") else ""
                level, title, alarm = "bad", "Objek tidak dikenal", True
                sub = f"Ada benda di Zona {u['zone']} dengan {why}. {extra}".strip()
                self._alert("bad", f"Objek tidak dikenal di Zona {u['zone']} ({u['label']} {u['conf']:.2f})", now)

            self.led = {"r": bool(unknown or low), "g": not unknown and not low and trusted}
            if alarm:
                self.buzz_until = now + BUZZ_SECONDS
            self.verdict = {"level": level, "title": title, "sub": sub}
            self.detections = clean
            self.conf, self.last_scan, self.trusted = conf, now, trusted
            self.scanning = False
            self.next_scan = now + self.auto_every
            self.db.execute(
                f"INSERT INTO scans(ts,source,{','.join(KEYS)},unknown,conf,trusted,ldr,items) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (now, source, *[counts[k] for k in KEYS], len(unknown), conf, int(trusted), ldr, json.dumps(clean)))
            self.db.commit()
            return self.verdict

    # ----------------------------- ESP32 -----------------------------
    def device_update(self, data, source):
        with self.lock:
            got = False
            for k in ("temp", "hum", "ldr"):
                v = data.get(k)
                if isinstance(v, (int, float)):
                    self.sensors[k] = float(v)
                    got = True
            if got:  # kiriman tanpa nilai sensor (mis. 3D saat ESP32 Velxio/asli aktif) tidak menimpa sumber
                self.sensors["seen"] = time.time()
                self.sensors["source"] = source
        if data.get("button"):
            self.request_scan("tombol")
        return self.actuators()

    def actuators(self):
        with self.lock:
            ldr = self.sensors.get("ldr")
            if not self.relay_auto:
                self.relay = False
            elif ldr is not None:
                if ldr < LDR_ON:
                    self.relay = True
                elif ldr > LDR_OFF:
                    self.relay = False
            return {"led": {"r": self.led["r"], "y": self.scanning, "g": self.led["g"]},
                    "buzzer": time.time() < self.buzz_until, "relay": self.relay,
                    "scanning": self.scanning, "oled": self.oled()}

    def oled(self):
        c = self.counts
        n = (lambda k: f"{c[k]:02d}" if c else "--")
        status = {"Aman": "OK semua aman", "Stok rendah": "! STOK RENDAH", "Objek tidak dikenal": "! OBJEK ASING",
                  "Cahaya kurang": "! CAHAYA KURANG", "Stok berkurang": "v STOK TURUN", "Scan gagal": "! SCAN GAGAL",
                  "Belum ada scan": "BELUM ADA SCAN", "Data tersimpan": "OK data tersimpan",
                  "Tidak ada deteksi": "! TIDAK ADA DETEKSI"}.get(self.verdict["title"], "")
        if self.scanning:
            status = "SCANNING ..."
        return {"head": "INVENTORI", "mode": "SCAN" if self.scanning else ("AUTO" if self.auto else "MANUAL"),
                "l1": f"{CLASSES[0]['short']} {n('beras')}  {CLASSES[1]['short']} {n('tepung')}",
                "l2": f"{CLASSES[2]['short']} {n('gula')}  {CLASSES[3]['short']} {n('minyak')}",
                "status": status}

    # ----------------------------- loop & status -----------------------------
    def set_config(self, data):
        with self.lock:
            if "auto" in data:
                self.auto = bool(data["auto"])
                self.next_scan = time.time() + self.auto_every
            if "relay_auto" in data:
                self.relay_auto = bool(data["relay_auto"])

    def tick(self):
        now = time.time()
        with self.lock:
            if self.scanning and now - self.scan_started > SCAN_TIMEOUT:
                self.scanning = False
                self.next_scan = now + self.auto_every
                self._alert("warn", "Scan dibatalkan: tidak ada hasil dari kamera/AI")
            due = self.auto and not self.scanning and now >= self.next_scan
            if due and self.mode == "sim" and now - self.last_client > 5:
                self.next_scan = now + 2     # simulasi butuh halaman 3D terbuka
                due = False
        if due:
            self.request_scan("otomatis")

    def snapshot(self, client=False):
        with self.lock:
            now = time.time()
            if client:
                self.last_client = now
            act = self.actuators()
            age = now - self.sensors["seen"] if self.sensors["seen"] else None
            return {
                "mode": self.mode, "server_time": now,
                "auto": self.auto, "auto_every": self.auto_every,
                "next_scan_in": max(0, round(self.next_scan - now)),
                "scanning": self.scanning, "scan_req": self.scan_req, "scan_src": self.scan_src,
                "classes": CLASSES, "conf_unknown": CONF_UNKNOWN,
                "counts": self.counts, "prev": self.prev, "conf": self.conf,
                "last_scan": self.last_scan, "trusted": self.trusted,
                "verdict": self.verdict, "detections": self.detections,
                "sensors": {k: self.sensors[k] for k in ("temp", "hum", "ldr", "source")} | {"age": age},
                "act": act, "relay_auto": self.relay_auto,
                "history": list(self.history), "alerts": list(self.alerts),
                "cam": dict(self.cam),
            }
