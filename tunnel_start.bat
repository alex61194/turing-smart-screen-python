@echo off
cd /d "%~dp0"
start "Tunnel" /MIN pythonw start_tunnel.py
echo Tunnel started. URLs in cf_final_*.txt
