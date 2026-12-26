"""AI server (mode live): ambil foto dari ESP32-CAM lalu jalankan YOLO untuk mengenali dan menghitung barang.

Butuh: pip install -r requirements-live.txt  (ultralytics)
Model:  model/best.pt hasil training YOLO dengan kelas beras, tepung, gula, minyak.
"""
import io
import urllib.request
from pathlib import Path

ZONES = "ABCD"   # rak dibagi rata dari kiri ke kanan foto: Zona A sampai D


class CamDetector:
    def __init__(self, cam_url, model_path, conf_min=0.25, imgsz=640):
        self.cam_url = cam_url.rstrip("/")
        self.model_path = Path(model_path)
        self.conf_min = conf_min      # deteksi 0.25-0.50 tetap dikirim agar bisa ditandai "tidak dikenal"
        self.imgsz = imgsz
        self._model = None

    def capture(self, flash=False):
        url = f"{self.cam_url}/capture" + ("?flash=1" if flash else "")
        with urllib.request.urlopen(url, timeout=8) as r:
            data = r.read()
        if not data.startswith(b"\xff\xd8"):
            raise RuntimeError("ESP32-CAM tidak mengirim gambar JPEG")
        return data

    def model(self):
        if self._model is None:
            try:
                from ultralytics import YOLO
            except ImportError as e:
                raise RuntimeError("library ultralytics belum terpasang (pip install -r requirements-live.txt)") from e
            if not self.model_path.exists():
                raise RuntimeError(f"model YOLO tidak ditemukan di {self.model_path}")
            self._model = YOLO(str(self.model_path))
        return self._model

    def detect(self, jpeg):
        from PIL import Image
        img = Image.open(io.BytesIO(jpeg)).convert("RGB")
        res = self.model().predict(img, conf=self.conf_min, imgsz=self.imgsz, verbose=False)[0]
        names = res.names
        out = []
        for cls, conf, box in zip(res.boxes.cls.tolist(), res.boxes.conf.tolist(), res.boxes.xyxyn.tolist()):
            cx = (box[0] + box[2]) / 2
            out.append({"label": names[int(cls)], "conf": float(conf), "box": box,
                        "zone": ZONES[min(len(ZONES) - 1, int(cx * len(ZONES)))]})
        return out
