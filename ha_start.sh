#!/bin/bash
# Arranque de Home Assistant (venv) con config del proyecto
source /home/alex/ha_venv/bin/activate
export PATH="/home/alex/ha_venv/bin:$PATH"
which hass
exec hass -c /mnt/c/Users/Alex/Desktop/turing-original/homeassistant
