@echo off
title Deteniendo Turing Monitor...
powershell.exe -ExecutionPolicy Bypass -NoProfile -File "%~dp0detener_turing_todo.ps1"
pause
exit
