"""SiGudang Inventory AI - server lokal (FastAPI + SQLite).

  python server.py                         mode simulasi (gudang 3D mensimulasikan kamera, YOLO dan ESP32)
  python server.py --cam http://<IP-CAM>   mode live: ESP32-CAM + YOLO (model/best.pt) + ESP32 asli

Buka http://localhost:8000. Dokumentasi API otomatis: http://localhost:8000/docs
Butuh sekali install: pip install -r requirements.txt  (fastapi, uvicorn)
"""
import argparse
import socket
import threading
import time
import webbrowser
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict

from inventory import Inventory

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
DATA = HERE / "data"


class Live:
    """Menghubungkan ESP32-CAM + YOLO ke inventory backend."""

    def __init__(self, inv, cam_url, model, flash):
        from detector import CamDetector
        self.inv, self.flash = inv, flash
        self.det = CamDetector(cam_url, model)
        self.jpeg = None
        inv.cam["url"] = cam_url
        inv.on_request = lambda src: threading.Thread(target=self.scan, daemon=True).start()
        threading.Thread(target=self.preview_loop, daemon=True).start()

    def _store(self, jpeg):
        self.jpeg = jpeg
        with self.inv.lock:
            self.inv.cam.update(ok=True, error=None, img_ts=time.time())

    def scan(self):
        try:
            jpeg = self.det.capture(self.flash)
            self._store(jpeg)
            items = self.det.detect(jpeg)
            self.inv.process_scan(items, "esp32-cam")
            print(f"[scan] {len(items)} deteksi -> {self.inv.verdict['title']}")
        except Exception as e:  # kamera mati, model belum ada, dll.
            with self.inv.lock:
                self.inv.cam.update(ok=False, error=str(e))
            self.inv.scan_failed(str(e))
            print(f"[scan] gagal: {e}")

    def preview_loop(self):
        while True:
            if not self.inv.scanning:
                try:
                    self._store(self.det.capture())
                except Exception as e:
                    with self.inv.lock:
                        self.inv.cam.update(ok=False, error=str(e))
            time.sleep(3)


# ----------------------------- skema data API -----------------------------
class Loose(BaseModel):
    model_config = ConfigDict(extra="allow")   # field tambahan tidak ditolak (ESP32 lama / alat lain)


class DeviceIn(Loose):
    """Kiriman ESP32 tiap 1 detik."""
    temp: Optional[float] = None
    hum: Optional[float] = None
    ldr: Optional[float] = None
    button: Optional[int] = 0
    source: str = "esp32"


class ScanIn(Loose):
    source: str = "manual"


class Detection(Loose):
    label: str = "unknown"
    conf: float = 0.0
    zone: Optional[str] = None
    box: Optional[List[float]] = None        # [x0, y0, x1, y1] 0..1


class ScanResultIn(Loose):
    """Hasil YOLO: dari simulator 3D, detector.py, atau AI server terpisah."""
    items: List[Detection] = []
    ldr: Optional[float] = None
    source: str = "ai"


class ConfigIn(Loose):
    auto: Optional[bool] = None
    relay_auto: Optional[bool] = None


def create_app(inv: Inventory, live: Optional[Live]) -> FastAPI:
    app = FastAPI(title="SiGudang Inventory AI",
                  description="ESP32-CAM + YOLO menghitung stok rak, SQLite menyimpan histori, "
                              "ESP32 menjalankan LED, buzzer, relay dan OLED.",
                  version="1.0")

    @app.middleware("http")
    async def no_cache(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/api/state", tags=["dashboard"], summary="Seluruh status untuk dashboard")
    def state():
        return inv.snapshot(client=True)

    @app.get("/api/device", tags=["esp32"], summary="Perintah output untuk ESP32 (tanpa kirim sensor)")
    def device_get():
        return inv.actuators()

    @app.post("/api/device", tags=["esp32"], summary="ESP32 kirim sensor, terima perintah LED/buzzer/relay/OLED")
    def device_post(d: DeviceIn):
        return inv.device_update(d.model_dump(exclude_none=True), d.source[:20])

    @app.post("/api/scan", tags=["scan"], summary="Minta scan (tombol dashboard / push button)")
    def scan(d: Optional[ScanIn] = None):
        ok = inv.request_scan((d.source if d else "manual")[:20])
        return {"ok": ok, "scanning": True}

    @app.post("/api/scan/result", tags=["scan"], summary="Kirim hasil deteksi YOLO")
    @app.post("/api/detections", tags=["scan"], include_in_schema=False)
    def scan_result(d: ScanResultIn):
        src = d.source[:20]
        if src == "sim-3d" and not inv.scanning:   # tab 3D kedua mengirim hasil yang sama: abaikan
            return inv.verdict
        return inv.process_scan([x.model_dump(exclude_none=True) for x in d.items], src, d.ldr)

    @app.post("/api/config", tags=["dashboard"], summary="Auto scan dan relay otomatis on/off")
    def config(d: ConfigIn):
        inv.set_config(d.model_dump(exclude_none=True))
        return {"ok": True}

    @app.post("/api/reset", tags=["dashboard"], summary="Hapus semua histori scan dan alert")
    def reset():
        inv.reset()
        return {"ok": True}

    @app.get("/api/cam/latest.jpg", tags=["kamera"], summary="Foto terakhir ESP32-CAM (mode live)")
    def cam_latest():
        if live and live.jpeg:
            return Response(live.jpeg, media_type="image/jpeg")
        return JSONResponse({"error": "belum ada gambar kamera"}, status_code=404)

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")   # gudang 3D + dashboard
    return app


def lan_ip():
    try:  # tidak mengirim paket; hanya memilih antarmuka jaringan
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


def port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def main():
    p = argparse.ArgumentParser(description="SiGudang Inventory AI")
    p.add_argument("--cam", help="alamat ESP32-CAM, mis. http://192.168.1.50 (mengaktifkan mode live)")
    p.add_argument("--model", default=str(HERE / "model" / "best.pt"), help="file model YOLO")
    p.add_argument("--flash", action="store_true", help="nyalakan lampu kilat ESP32-CAM saat memotret")
    p.add_argument("--auto-every", type=int, default=20, help="jeda scan otomatis (detik)")
    p.add_argument("--http-port", type=int, default=8000)
    p.add_argument("--no-browser", action="store_true")
    a = p.parse_args()

    if not port_free(a.http_port):
        print(f"Port {a.http_port} sudah dipakai. Coba: python server.py --http-port 8080")
        raise SystemExit(1)

    DATA.mkdir(exist_ok=True)
    mode = "live" if a.cam else "sim"
    inv = Inventory(DATA / ("inventaris_live.db" if mode == "live" else "inventaris_sim.db"), mode, a.auto_every)
    live = Live(inv, a.cam, a.model, a.flash) if a.cam else None

    def ticker():
        while True:
            inv.tick()
            time.sleep(0.5)
    threading.Thread(target=ticker, daemon=True).start()

    url = f"http://localhost:{a.http_port}"
    ip = lan_ip()
    print("=" * 60)
    print(f" SiGudang Inventory AI  |  mode {'LIVE' if live else 'SIMULASI'}  |  FastAPI + SQLite")
    print(f" Buka di laptop : {url}")
    print(f" Dokumentasi API: {url}/docs")
    if ip:
        print(f" Buka dari HP   : http://{ip}:{a.http_port}")
        print(f" SERVER_URL ESP32: http://{ip}:{a.http_port}")
    if live:
        print(f" Kamera         : {a.cam}   model: {a.model}")
    print(" Hentikan dengan Ctrl+C")
    print("=" * 60)
    if not a.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()

    import uvicorn
    uvicorn.run(create_app(inv, live), host="0.0.0.0", port=a.http_port, log_level="warning")
    print("\nServer berhenti.")


if __name__ == "__main__":
    main()
