# SiGudang Inventory AI

Gudang 3D live untuk inventaris pintar: ESP32-CAM memotret rak, YOLO mengenali dan menghitung barang (beras, tepung, gula, minyak), server mencatat stok di SQLite dan memberi alert, ESP32 menyalakan LED, buzzer, relay dan OLED.

```
ESP32-CAM ──foto──► server.py (FastAPI) ──► detector.py (YOLO) ──► inventory.py (logika stok + SQLite)
                         │                                      │
                         ├──► gudang 3D + dashboard (browser) ◄─┤
                         └──► ESP32: LED, buzzer, relay, OLED ◄─┘   (ESP32 kirim DHT11, LDR, tombol)
```

## Cara menjalankan

**Mode simulasi** (tanpa alat): dobel klik `jalankan.bat` (otomatis memasang FastAPI kalau belum ada), atau

```bash
cd inventory_ai
pip install -r requirements.txt     # sekali saja: fastapi, uvicorn
python server.py
```

Browser terbuka ke `http://localhost:8000`. Di mode ini gudang 3D berperan sebagai ESP32-CAM, YOLO dan ESP32 virtual, sedangkan semua keputusan (stok turun, stok rendah, objek asing, cahaya kurang, LED, buzzer, relay, isi OLED) tetap dibuat oleh server, sama persis dengan saat memakai alat asli.

Server memakai **FastAPI + Uvicorn**, dan data tersimpan di **SQLite**. Dokumentasi API interaktif ada di `http://localhost:8000/docs`; semua endpoint bisa dicoba langsung dari halaman itu.

Pilihan lain: `--http-port 8080` (kalau port 8000 dipakai), `--no-browser`, `--auto-every 30` (jeda scan otomatis, detik).

**Dashboard Streamlit** (untuk monitoring & laporan): biarkan server tetap jalan, lalu buka terminal kedua dan dobel klik `jalankan_dashboard.bat`, atau

```bash
python -m streamlit run dashboard.py
```

Dashboard terbuka di `http://localhost:8501` dan punya 3 tab:

- **Live**: status gudang, tombol Scan / auto scan / relay, stok 4 barang, sensor ESP32 (suhu, kelembapan, cahaya), status LED/buzzer/relay/OLED, dan hasil deteksi AI (confidence, objek tidak dikenal). Diperbarui otomatis tiap 1-5 detik.
- **Riwayat**: grafik stok dari waktu ke waktu, grafik confidence & cahaya, dan tabel alarm, dibaca dari database SQLite `data/inventaris_sim.db` atau `inventaris_live.db`.
- **Digital twin 3D**: halaman gudang 3D ditampilkan di dalam dashboard.

Dashboard tidak menyimpan data sendiri: semua data diambil dari server FastAPI. Kalau server jalan di port lain, ganti alamatnya di sidebar (atau `set SIGUDANG_URL=http://localhost:8080`).

**Mode live** (alat asli):

```bash
pip install -r requirements.txt -r requirements-live.txt
python server.py --cam http://192.168.1.50
```

Mode live butuh model `model/best.pt` (lihat "Melatih model YOLO"). Tambahkan `--flash` untuk memakai lampu kilat ESP32-CAM saat memotret.

## Skenario demo (mode simulasi)

| Tombol | Yang terjadi |
|---|---|
| Scan / tombol merah di panel 3D | Kamera menyapu Zona A sampai D, kotak deteksi muncul, hasil dikirim ke server |
| Ambil … | Operator mengambil 3 barang dari zona terpilih; scan berikutnya memberi alert "stok turun", lalu "stok rendah" + buzzer jika di bawah batas minimum |
| Restock … | Operator menambah 4 barang |
| Barang asing | Ember diletakkan di rak, lalu LED merah menyala dan muncul alert "objek tidak dikenal" |
| Gudang gelap | LDR turun, server menyalakan relay lampu kamera |
| Gudang gelap + Relay mati | Keyakinan YOLO turun, sehingga hasil scan tidak dipakai untuk stok (mencegah alarm palsu) |

Klik rak atau baris di dashboard untuk memilih zona. Histori tersimpan di `data/inventaris_sim.db` (mode live: `data/inventaris_live.db`). Hapus file itu untuk mulai dari nol.

## Rangkaian ESP32

Panduan rakit lengkap dengan diagram berwarna, langkah per tahap dan cara uji: buka `docs/rakit_prototipe.html` di browser. Setelah merakit, upload `esp32/uji_komponen/uji_komponen.ino` dulu untuk mengecek tiap komponen tanpa WiFi. Kalau ada komponen yang tidak bereaksi, upload `esp32/cari_pin/cari_pin.ino`: program ini mencoba tiap GPIO bergantian dan memindai alamat I2C, sehingga ketahuan kabel tiap komponen masuk ke pin mana.

Demo rangkaian tanpa alat: impor `velxio/sigudang_velxio.zip` di velxio.dev. Versi ini memakai DHT22 dan berjalan sendiri tanpa server (`USE_SERVER false`): tombol memicu "scan demo", LDR gelap menyalakan relay, suhu di atas 32 °C atau kelembapan di atas 75% menyalakan alarm.

| Komponen | Pin ESP32 | Catatan |
|---|---|---|
| OLED SSD1306 | SDA GPIO21, SCL GPIO22 | VCC 3V3, alamat 0x3C |
| DHT11 | GPIO4 | VCC 3V3 |
| LDR (MH photoresistor) | AO GPIO34 | VCC 3V3; letakkan dekat kamera |
| Push button | GPIO27 ke GND | pull-up internal |
| LED merah / kuning / hijau | GPIO25 / GPIO26 / GPIO33 | masing-masing lewat resistor 220 Ω ke GND |
| Buzzer 5V | GPIO32 | kaki (−) ke GND |
| Relay IN1 | GPIO13 | VCC relay ke 5V (VIN); lampu kamera lewat COM/NO |

Arti LED: kuning berkedip = scanning, hijau = semua barang dikenali dan stok aman, merah = ada barang tidak dikenal atau stok rendah. Buzzer = stok rendah atau objek asing. Kalau scan tidak mendeteksi apa pun, server memakai LDR: cahaya cukup berarti rak kosong (stok 0, alarm), cahaya kurang berarti hasil diabaikan ("Tidak ada deteksi").

## Upload program ke alat

1. **ESP32-CAM**: buka `esp32cam/sigudang_cam/sigudang_cam.ino`, isi WiFi, board **AI Thinker ESP32-CAM**, partition **Huge APP**. Alamat kamera muncul di Serial Monitor (115200).
2. **ESP32**: install library Adafruit SSD1306, Adafruit GFX, DHT sensor library, ArduinoJson. Buka `esp32/sigudang_esp32/sigudang_esp32.ino`, isi WiFi dan `SERVER_URL` (alamatnya dicetak server saat start, baris "SERVER_URL ESP32"). Board **ESP32 Dev Module**.
3. Laptop, ESP32 dan ESP32-CAM harus di WiFi yang sama. Kalau ESP32 tidak bisa mengirim data, izinkan Python di Windows Firewall.

Jika LDR terbaca terbalik (makin terang malah makin kecil), ubah `LDR_INVERT` di program ESP32. Batas relay (`LDR_ON`, `LDR_OFF`) dan batas stok minimum ada di bagian atas `inventory.py`.

## Melatih model YOLO

Model bawaan YOLO tidak mengenal beras, tepung, gula dan minyak, jadi perlu dilatih dengan foto rak sendiri:

1. Pasang kamera di posisi akhir, lalu kumpulkan foto: `python kumpulkan_foto.py --cam http://192.168.1.50 --n 150`. Selama berjalan, ubah susunan barang dan pencahayaan.
2. Beri label (kotak + kelas `beras`, `tepung`, `gula`, `minyak`) di Roboflow atau Label Studio, lalu ekspor format **YOLOv8**.
3. Latih (laptop atau Google Colab): `yolo detect train data=data.yaml model=yolov8n.pt epochs=60 imgsz=640`
4. Salin `runs/detect/train/weights/best.pt` ke `model/best.pt`.

Hasil training (precision, recall, mAP, confusion matrix) ada di folder `runs/detect/train/` dan bisa dipakai untuk laporan.

## API (untuk pengembangan)

| Endpoint | Fungsi |
|---|---|
| `GET /api/state` | Semua status untuk dashboard |
| `POST /api/device` | ESP32 kirim `{temp, hum, ldr, button}`, balasan berisi perintah LED/buzzer/relay/OLED |
| `POST /api/scan` | Minta scan (`{source}`) |
| `POST /api/detections` | Kirim hasil YOLO dari AI server terpisah: `{items:[{label, conf, zone, box}]}` |
| `POST /api/config` | `{auto: bool, relay_auto: bool}` |
| `GET /api/cam/latest.jpg` | Foto terakhir ESP32-CAM (mode live) |
