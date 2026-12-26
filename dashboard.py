"""SiGudang Inventory AI: dashboard Streamlit.

Dashboard ini membaca data dari server FastAPI (server.py) dan riwayat dari
database SQLite di folder data/. Server harus jalan lebih dulu.

Cara pakai:
    python server.py               (terminal 1)
    streamlit run dashboard.py     (terminal 2)

Alamat server bisa diubah di sidebar, atau lewat variabel lingkungan
SIGUDANG_URL (contoh: http://localhost:8080).
"""

import json
import os
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
LOCAL_TZ = datetime.now().astimezone().tzinfo

st.set_page_config(
    page_title="SiGudang: dashboard inventory AI",
    page_icon=":material/warehouse:",
    layout="wide",
)


# ---------------------------------------------------------------- koneksi API
def api(base, path, body=None):
    """GET (body None) atau POST JSON ke server. Mengembalikan dict atau None."""
    url = base.rstrip("/") + path
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return json.loads(r.read().decode() or "{}")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None


def jam(ts):
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S") if ts else "-"


# ---------------------------------------------------------------- SQLite
@st.cache_data(ttl=10, show_spinner=False)
def load_history(mode, limit):
    """Baca riwayat scan dan alarm (read-only) dari data/inventaris_<mode>.db."""
    db = DATA / f"inventaris_{mode}.db"
    if not db.exists():
        return None, None
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        scans = pd.read_sql_query(
            "SELECT ts, source, beras, tepung, gula, minyak, unknown, conf, "
            "trusted, ldr FROM scans ORDER BY id DESC LIMIT ?",
            con,
            params=(limit,),
        )
        alerts = pd.read_sql_query(
            "SELECT ts, level, msg FROM alerts ORDER BY id DESC LIMIT 200", con
        )
    finally:
        con.close()
    for df in (scans, alerts):
        df["waktu"] = (
            pd.to_datetime(df["ts"], unit="s", utc=True)
            .dt.tz_convert(LOCAL_TZ)
            .dt.tz_localize(None)
        )
    scans = scans.sort_values("ts")
    return scans, alerts


def is_sigudang(state):
    """True kalau jawaban /api/state memang dari server SiGudang Inventory AI."""
    return isinstance(state, dict) and "classes" in state and "counts" in state


@st.cache_data(ttl=30, show_spinner=False)
def find_server():
    """Cari server SiGudang: SIGUDANG_URL dulu, lalu port 8000 dan 8080."""
    cands = [os.environ.get("SIGUDANG_URL"), "http://localhost:8000",
             "http://localhost:8080"]
    for url in [c for c in cands if c]:
        if is_sigudang(api(url, "/api/state")):
            return url
    return cands[0] or cands[1]


# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("SiGudang", anchor=False)
    base = st.text_input("Alamat server FastAPI", value=find_server())
    every = st.segmented_control(
        "Refresh otomatis", ["1s", "2s", "5s"], default="2s", required=True
    )
    limit = st.select_slider(
        "Jumlah scan di riwayat", options=[50, 100, 200, 500, 1000], value=200
    )
    st.caption(
        "Halaman 3D dan dokumentasi API ada di server yang sama: "
        f"[3D]({base}) · [API docs]({base.rstrip('/')}/docs)"
    )

st.title("SiGudang: dashboard inventory AI", anchor=False)

first = api(base, "/api/state")
if first is None:
    st.error(
        f"Server tidak bisa dihubungi di **{base}**. Jalankan `python server.py` "
        "dulu (atau `jalankan.bat`), lalu cek alamat & port di sidebar.",
        icon=":material/cloud_off:",
    )
    st.stop()
if not is_sigudang(first):
    st.error(
        f"Ada program di **{base}**, tapi itu **bukan** server SiGudang Inventory AI "
        "(mungkin server proyek lama yang masih jalan). Tutup program itu, atau "
        "ganti alamat di sidebar ke server yang benar, misalnya "
        "`http://localhost:8080`.",
        icon=":material/report:",
    )
    st.stop()

CLASSES = first["classes"]
NAMES = {c["key"]: c["name"] for c in CLASSES}


# ---------------------------------------------------------------- panel live
def oled_text(o):
    """Isi layar OLED (dict head/mode/l1/l2/status) jadi satu baris teks."""
    if isinstance(o, dict):
        parts = [o.get(k) for k in ("head", "l1", "l2", "status")]
        return " | ".join(p for p in parts if p) or "-"
    if isinstance(o, (list, tuple)):
        return " | ".join(map(str, o)) or "-"
    return str(o) if o else "-"


def send(path, body, ok_msg):
    if api(base, path, body) is None:
        st.toast("Gagal mengirim perintah ke server", icon=":material/error:")
    else:
        st.toast(ok_msg, icon=":material/check_circle:")


@st.fragment(run_every=every)
def live():
    s = api(base, "/api/state")
    if not is_sigudang(s):
        st.error("Koneksi ke server terputus. Mencoba lagi...",
                 icon=":material/cloud_off:")
        return

    # Status utama (teks + ikon, bukan warna saja)
    v = s["verdict"]
    box = {"ok": st.success, "warn": st.warning}.get(v["level"], st.error)
    icon = {"ok": ":material/check_circle:", "warn": ":material/warning:"}.get(
        v["level"], ":material/error:"
    )
    mode = "Simulasi" if s["mode"] == "sim" else "Live (kamera + YOLO)"
    box(f"**{v['title']}**: {v['sub']}  \nMode: {mode}", icon=icon)

    # Kontrol
    with st.container(horizontal=True, vertical_alignment="center"):
        if st.button("Scan sekarang", icon=":material/document_scanner:",
                     type="primary", disabled=s["scanning"]):
            send("/api/scan", {"source": "streamlit"}, "Perintah scan dikirim")
        auto = s["auto"]
        if st.button("Matikan auto scan" if auto else "Nyalakan auto scan",
                     icon=":material/autorenew:"):
            send("/api/config", {"auto": not auto},
                 "Auto scan " + ("dimatikan" if auto else "dinyalakan"))
        ra = s.get("relay_auto", True)
        if st.button("Relay manual" if ra else "Relay otomatis (LDR)",
                     icon=":material/lightbulb:"):
            send("/api/config", {"relay_auto": not ra},
                 "Relay " + ("manual" if ra else "otomatis"))
        if s["scanning"]:
            st.caption(":material/hourglass_top: Sedang scan...")
        elif auto:
            st.caption(f"Scan otomatis berikutnya dalam {s['next_scan_in']:.0f} detik")

    # Stok
    st.subheader("Stok barang", anchor=False)
    with st.container(horizontal=True):
        for c in CLASSES:
            k = c["key"]
            n = s["counts"].get(k, 0)
            d = n - s["prev"].get(k, n)
            st.metric(
                f"{c['name']} (zona {c['zone']})",
                f"{n} unit",
                delta=d,
                delta_description="dari scan sebelumnya",
                border=True,
                help=f"Batas minimum {c['min']} unit",
            )

    low = [f"{c['name']} ({s['counts'].get(c['key'], 0)}/{c['min']})"
           for c in CLASSES if s["counts"].get(c["key"], 0) < c["min"]]
    if low:
        st.warning("Stok di bawah minimum: " + ", ".join(low),
                   icon=":material/inventory:")

    # Sensor & aktuator ESP32
    sen, act = s["sensors"], s["act"]
    st.subheader("Sensor & aktuator ESP32", anchor=False)
    with st.container(horizontal=True):
        def fmt(x, unit, nd=1):
            return "-" if x is None else f"{x:.{nd}f} {unit}"
        st.metric("Suhu", fmt(sen.get("temp"), "°C"), border=True)
        st.metric("Kelembapan", fmt(sen.get("hum"), "%"), border=True)
        st.metric("Cahaya (LDR)", fmt(sen.get("ldr"), "%", 0), border=True)
        age = sen.get("age")
        src = sen.get("source") or "-"
        st.metric("Sumber data", src,
                  delta_description=("-" if age is None else f"{age:.0f} detik lalu"),
                  border=True)

    led = act["led"]
    nyala = [nm for key, nm in (("r", "Merah"), ("y", "Kuning"), ("g", "Hijau"))
             if led.get(key)]
    st.table(
        {
            ":material/emoji_objects: LED menyala": ", ".join(nyala) or "Tidak ada",
            ":material/campaign: Buzzer": "Bunyi" if act.get("buzzer") else "Diam",
            ":material/power: Relay lampu": "ON" if act.get("relay") else "OFF",
            ":material/tv: OLED": oled_text(act.get("oled")),
        },
        border="horizontal",
        width="content",
        alt="Status LED, buzzer, relay, dan OLED di ESP32 saat ini",
    )

    # Hasil AI
    st.subheader("Hasil AI (deteksi terakhir)", anchor=False)
    dets = pd.DataFrame(s.get("detections") or [])
    unknown = int(dets["bad"].sum()) if not dets.empty else 0
    with st.container(horizontal=True):
        st.metric("Rata-rata confidence", f"{(s['conf'] or 0) * 100:.0f}%",
                  border=True)
        st.metric("Objek tidak dikenal", unknown, border=True)
        st.metric("Hasil dipercaya", "Ya" if s["trusted"] else "Tidak",
                  border=True)
        st.metric("Scan terakhir", jam(s["last_scan"]), border=True)
    if dets.empty:
        st.info("Belum ada deteksi.", icon=":material/info:")
    else:
        dets["label"] = dets["label"].map(lambda x: NAMES.get(x, x))
        dets["status"] = dets["bad"].map({True: "Tidak dikenal", False: "OK"})
        st.dataframe(
            dets[["label", "zone", "conf", "status"]],
            column_config={
                "label": "Barang",
                "zone": "Zona",
                "conf": st.column_config.ProgressColumn(
                    "Confidence", min_value=0, max_value=1, format="percent"
                ),
                "status": "Status",
            },
            hide_index=True,
            height=250,
            alt="Daftar objek yang dideteksi AI pada scan terakhir",
        )


# ---------------------------------------------------------------- riwayat
def history():
    scans, alerts = load_history(first["mode"], limit)
    if scans is None:
        st.info("Database belum ada. Lakukan scan dulu.", icon=":material/info:")
        return
    if scans.empty:
        st.info("Belum ada riwayat scan.", icon=":material/info:")
    else:
        src = scans.assign(waktu=scans["waktu"].dt.strftime("%Y-%m-%d %H:%M:%S"))
        src = src[["waktu", "beras", "tepung", "gula", "minyak", "unknown",
                   "conf", "ldr"]].to_dict("records")
        st.subheader("Stok per barang dari waktu ke waktu", anchor=False)
        st.echarts_chart(
            {
                "dataset": {"source": src},
                "legend": {},
                "tooltip": {"trigger": "axis"},
                "xAxis": {"type": "time"},
                "yAxis": {"name": "unit"},
                "dataZoom": [{"type": "inside"}, {"type": "slider"}],
                "series": [
                    {"type": "line", "name": NAMES[k], "showSymbol": False,
                     "step": "end", "encode": {"x": "waktu", "y": k}}
                    for k in ("beras", "tepung", "gula", "minyak")
                ],
            },
            alt="Riwayat jumlah stok beras, tepung, gula, dan minyak per scan",
        )
        st.subheader("Kualitas deteksi & cahaya", anchor=False)
        st.echarts_chart(
            {
                "dataset": {"source": src},
                "legend": {},
                "tooltip": {"trigger": "axis"},
                "xAxis": {"type": "time"},
                "yAxis": [{"name": "confidence", "min": 0, "max": 1},
                          {"name": "LDR %", "min": 0, "max": 100}],
                "series": [
                    {"type": "line", "name": "Confidence", "showSymbol": False,
                     "encode": {"x": "waktu", "y": "conf"}},
                    {"type": "line", "name": "Cahaya (LDR)", "showSymbol": False,
                     "yAxisIndex": 1, "connectNulls": True,
                     "encode": {"x": "waktu", "y": "ldr"}},
                    {"type": "bar", "name": "Objek tidak dikenal",
                     "encode": {"x": "waktu", "y": "unknown"}},
                ],
            },
            alt="Confidence AI, tingkat cahaya, dan objek tidak dikenal per scan",
        )
    st.subheader("Riwayat alarm", anchor=False)
    if alerts.empty:
        st.info("Belum ada alarm.", icon=":material/info:")
    else:
        st.dataframe(
            alerts[["waktu", "level", "msg"]],
            column_config={
                "waktu": st.column_config.DatetimeColumn(
                    "Waktu", format="YYYY-MM-DD HH:mm:ss"),
                "level": "Level",
                "msg": "Pesan",
            },
            hide_index=True,
            alt="Alarm terbaru dari sistem SiGudang",
        )
    st.caption(f"Sumber: data/inventaris_{first['mode']}.db (diperbarui tiap 10 detik)")


tab_live, tab_hist, tab_3d = st.tabs(
    [":material/monitoring: Live", ":material/history: Riwayat",
     ":material/view_in_ar: Digital twin 3D"],
    on_change="rerun",
    key="tab",
)
if tab_live.open:
    live()
if tab_hist.open:
    history()
if tab_3d.open:
    st.iframe(base, height=720,
              alt="Simulasi 3D gudang SiGudang yang tersambung ke server")
