@echo off
cd /d "%~dp0"
python -c "import streamlit, pandas" 2>nul || python -m pip install -r requirements.txt
rem Server FastAPI (server.py / jalankan.bat) harus sudah jalan lebih dulu.
rem Kalau server memakai port lain, ubah baris berikut, contoh: set SIGUDANG_URL=http://localhost:8080
if "%SIGUDANG_URL%"=="" set SIGUDANG_URL=http://localhost:8000
python -m streamlit run dashboard.py
if errorlevel 1 pause
