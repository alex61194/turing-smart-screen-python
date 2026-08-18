#!/bin/bash
HA_CONFIG="/mnt/c/Users/Alex/Desktop/turing-original/homeassistant"
mkdir -p "$HA_CONFIG/custom_components/midea_ac"

BASE="https://raw.githubusercontent.com/mill1000/midea-ac-py/main/custom_components/midea_ac"

for f in __init__.py climate.py config_flow.py const.py manifest.json strings.json; do
    echo "Downloading $f..."
    curl -sL "$BASE/$f" -o "$HA_CONFIG/custom_components/midea_ac/$f"
done

echo "=== Files ==="
ls -la "$HA_CONFIG/custom_components/midea_ac/"
echo "=== Manifest ==="
cat "$HA_CONFIG/custom_components/midea_ac/manifest.json"
