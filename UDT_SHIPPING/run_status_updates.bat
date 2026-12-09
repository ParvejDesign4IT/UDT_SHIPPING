@echo off
cd /d "C:\Users\desig\OneDrive\Desktop\udt_shipping\UDT_SHIPPING"

set PY="C:\Users\desig\OneDrive\Desktop\udt_shipping\.venv\Scripts\python.exe"

echo ===== %date% %time% ===== >> logs\status_refresh.log
%PY% manage.py refresh_status_daily >> logs\status_refresh.log 2>&1

echo ===== %date% %time% ===== >> logs\status_updates.log
%PY% manage.py send_status_updates >> logs\status_updates.log 2>&1