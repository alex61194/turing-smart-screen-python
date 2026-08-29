@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel% equ 0 (
    set PY=pythonw
) else (
    set PY=C:\Users\Alex\AppData\Local\Programs\Python\Python312\pythonw.exe
)
echo Iniciando servicios Turing...
:: Bridge solar (Modbus -> HTTP :65000)
start "Solar Bridge" /MIN "%PY%" solar_bridge.py
timeout /t 3 /nobreak >nul
:: AC web (FastAPI :8080)
start "AC Web" /MIN "%PY%" ac_web.py
timeout /t 2 /nobreak >nul
:: Dashboard web (:65001)
start "Dashboard" /MIN "%PY%" dashboard.py
timeout /t 2 /nobreak >nul
:: Luces Tuya (:65002)
start "Lights Bridge" /MIN "%PY%" lights_bridge.py
echo Todos los servicios iniciados.
echo   Solar:  http://localhost:65000
echo   AC:     http://localhost:8080
echo   Panel:  http://localhost:65001
echo   Luces:  http://localhost:65002
