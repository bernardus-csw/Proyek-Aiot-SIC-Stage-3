"""Kumpulkan foto rak dari ESP32-CAM untuk dataset training YOLO.

  python kumpulkan_foto.py --cam http://192.168.1.50 --n 150 --interval 2

Foto tersimpan di dataset/images/. Selama berjalan, ubah susunan barang di rak
(tambah, kurangi, geser, nyalakan/matikan lampu) supaya model belajar banyak variasi.
Setelah itu beri label (kotak + kelas beras/tepung/gula/minyak) dengan Roboflow atau Label Studio,
lalu latih: lihat bagian "Melatih model YOLO" di README.md.
Hanya butuh Python 3 (tanpa library tambahan).
"""
import argparse
import time
import urllib.request
from datetime import datetime
from pathlib import Path


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--cam", required=True, help="alamat ESP32-CAM, mis. http://192.168.1.50")
    p.add_argument("--n", type=int, default=150, help="jumlah foto")
    p.add_argument("--interval", type=float, default=2.0, help="jeda antar foto (detik)")
    p.add_argument("--flash", action="store_true", help="pakai lampu kilat ESP32-CAM")
    p.add_argument("--out", default=str(Path(__file__).resolve().parent / "dataset" / "images"))
    a = p.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    url = a.cam.rstrip("/") + "/capture" + ("?flash=1" if a.flash else "")
    ok = 0
    print(f"Mengambil {a.n} foto dari {url} ke {out}  (Ctrl+C untuk berhenti)")
    try:
        while ok < a.n:
            try:
                with urllib.request.urlopen(url, timeout=8) as r:
                    data = r.read()
                if data.startswith(b"\xff\xd8"):
                    name = out / f"rak_{datetime.now():%Y%m%d_%H%M%S_%f}.jpg"
                    name.write_bytes(data)
                    ok += 1
                    print(f"[{ok}/{a.n}] {name.name}")
            except OSError as e:
                print(f"gagal mengambil foto: {e}")
            time.sleep(a.interval)
    except KeyboardInterrupt:
        pass
    print(f"Selesai: {ok} foto tersimpan.")


if __name__ == "__main__":
    main()
