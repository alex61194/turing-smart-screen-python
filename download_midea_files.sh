#!/bin/bash
DIR="/mnt/c/Users/Alex/Desktop/turing-original/homeassistant/custom_components/midea_ac"
BASE="https://raw.githubusercontent.com/mill1000/midea-ac-py/main/custom_components/midea_ac"

mkdir -p "$DIR/brand" "$DIR/translations"

for f in coordinator.py binary_sensor.py button.py device_proxy.py diagnostics.py fan.py icons.json number.py select.py sensor.py services.yaml switch.py; do
    echo "DL $f"
    curl -sL "$BASE/$f" -o "$DIR/$f"
done

curl -sL "$BASE/brand/__init__.py" -o "$DIR/brand/__init__.py"
curl -sL "$BASE/translations/en.json" -o "$DIR/translations/en.json"

echo "OK"
find "$DIR" -type f | sort
