#!/bin/bash
set -e
echo "Starting HA install..."
echo "Python3: $(python3 --version)"
HA_CONFIG="/mnt/c/Users/Alex/Desktop/turing-original/homeassistant"
mkdir -p "$HA_CONFIG"
echo "Config dir: $HA_CONFIG"
cd /home/alex
python3 -m venv ha_venv
echo "Venv created"
source ha_venv/bin/activate
pip install --upgrade pip setuptools wheel 2>&1 | tail -3
echo "Pip upgraded"
pip install homeassistant 2>&1 | tail -10
echo "HA installation complete"
python -c "from homeassistant import core; print(core.__version__)"
echo "DONE"
