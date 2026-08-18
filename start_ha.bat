@echo off
cd /d "C:\Users\Alex\Desktop\turing-original"
echo Starting Home Assistant en WSL Ubuntu...
wsl -d Ubuntu -u alex bash -c "source /home/alex/ha_venv/bin/activate && nohup python -m homeassistant --config /mnt/c/Users/Alex/Desktop/turing-original/homeassistant > /home/alex/ha_nohup.log 2>&1 < /dev/null & sleep 2 && echo HA PID: $(pgrep -f homeassistant)" 2>&1
echo.
echo Home Assistant corriendo en http://localhost:8123/
echo Abre la web para completar la configuracion inicial.
