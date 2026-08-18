#!/usr/bin/env python3
"""
Saca el Local Key de tus dispositivos Lidl Home / Tuya y los guarda
en lights_config.json listos para que lights_bridge.py los controle.

Uso:
    python get_lidl_keys.py

Pide:
  - Usuario (email) de la app Lidl Home (o Tuya Smart / SmartLife)
  - Contraseña de esa cuenta
  - Región: EU (Europa), US o CN

Flujo:
  1. Se conecta a la nube Tuya con tus credenciales de Lidl Home.
  2. Descarga la lista de tus dispositivos con su Local Key.
  3. Hace un scan de red local para cruzar IDs con IPs actuales.
  4. Añade los dispositivos nuevos a lights_config.json.
"""
import getpass
import json
import os
import sys

import tinytuya

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lights_config.json")

REGIONS = {"1": ("Central Europe Data Center", "eu"), "2": ("Western Europe Data Center", "eu-west1"),
           "3": ("USA Data Center", "us"), "4": ("China Data Center", "cn")}


def load_config():
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE) as f:
            return json.load(f)
    return {"devices": []}


def save_config(cfg):
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2)


def main():
    print("=== Obtener Local Keys de Lidl Home / Tuya ===")
    print("Lidl Home usa la plataforma Tuya, por eso funciona aquí.\n")

    user = input("Email de tu cuenta Lidl Home (o Tuya): ").strip()
    if not user:
        print("Error: necesitas un email."); sys.exit(1)
    pwd = getpass.getpass("Contraseña (no se muestra): ")

    print("\nRegión de tu cuenta Lidl Home:")
    for k, (name, code) in REGIONS.items():
        print(f"  {k}) {name} ({code})")
    r = input("Elige [1]: ").strip() or "1"
    region = REGIONS.get(r, REGIONS["1"])[1]

    print(f"\nConectando a la nube Tuya ({region})...")
    try:
        cloud = tinytuya.CloudCloudLogin(apiRegion=region, apiKey="", apiSecret="", newUser=user, newPw=pwd) \
            if hasattr(tinytuya, "CloudCloudLogin") else None
    except Exception:
        cloud = None

    # tinytuya.wizard hace todo el proceso completo (login + inventario + keys)
    print("Lanzando wizard de tinytuya (genera devices.json y snapshot.json)...\n")
    import subprocess
    py = sys.executable
    wizard = os.path.join(os.path.dirname(tinytuya.__file__), "wizard.py")
    # El wizard pide los mismos datos por stdin; le pasamos las respuestas.
    answers = f"{user}\n{pwd}\n{region}\n"
    try:
        subprocess.run([py, wizard], input=answers, text=True, check=False)
    except FileNotFoundError:
        print("No se encontró wizard.py. Ejecuta: python -m tinytuya.wizard")
        sys.exit(1)

    dev_json = os.path.join(os.getcwd(), "devices.json")
    if not os.path.exists(dev_json):
        print("\nNo se generó devices.json. Revisa que las credenciales y la región sean correctas.")
        sys.exit(1)

    with open(dev_json) as f:
        cloud_devices = json.load(f)
    print(f"\nDispositivos en la nube: {len(cloud_devices)}")

    # Scan local para tener IPs actuales
    print("Escaneando red local (18s)...")
    local = {d["id"]: d for d in (tinytuya.scan() or []) if "id" in d}

    cfg = load_config()
    existing_ids = {d["id"] for d in cfg.get("devices", [])}
    added = 0
    for d in cloud_devices:
        dev_id = d.get("id")
        key = d.get("key", "")
        name = d.get("name", "Dispositivo")
        local_d = local.get(dev_id, {})
        ip = local_d.get("ip", "") or d.get("ip", "")
        ver = str(d.get("ver") or local_d.get("version") or local_d.get("ver") or "3.3")
        if not dev_id or not key:
            print(f"  - {name} ({dev_id}): SIN key, saltado")
            continue
        if dev_id in existing_ids:
            print(f"  = {name} ({dev_id}) ya estaba en lights_config.json")
            continue
        cfg["devices"].append({"name": name, "id": dev_id, "ip": ip, "key": key, "ver": ver})
        added += 1
        print(f"  + {name} | id={dev_id} | ip={ip or '(no hallada)'} | ver={ver} | key={'OK' if key else 'FALTA'}")

    save_config(cfg)
    print(f"\nAñadidos: {added}. Total en lights_config.json: {len(cfg['devices'])}")
    if added:
        print("\nReinicia lights_bridge.py para que los controle.")


if __name__ == "__main__":
    main()
