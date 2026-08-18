#!/usr/bin/env python3
"""Setup script to discover and configure Tuya/Lidl smart devices."""

import json, os, sys

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lights_config.json")

def load_cfg():
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE) as f:
            return json.load(f)
    return {"devices": []}

def save_cfg(cfg):
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    print(f"\nGuardado en {CONFIG_FILE}")

def scan():
    import tinytuya
    print("Escaneando dispositivos Tuya en la LAN...")
    devices = tinytuya.scan()
    if not devices:
        print("No se encontraron dispositivos.")
        return []
    cfg = load_cfg()
    print(f"\nEncontrados {len(devices)} dispositivos:")
    for i, d in enumerate(devices):
        ip = d.get("ip", "?")
        did = d.get("id", "?")
        ver = d.get("version", "3.3")
        print(f"  [{i}] IP: {ip}  ID: {did}  Versión: {ver}")
        n = input(f"      Nombre (Enter para omitir): ").strip()
        if n:
            key = input(f"      Local Key (si la tienes, o Enter): ").strip()
            cfg["devices"].append({
                "name": n, "id": did, "ip": ip,
                "key": key, "ver": str(ver)
            })
    save_cfg(cfg)
    return cfg["devices"]

def list_devices():
    cfg = load_cfg()
    if not cfg["devices"]:
        print("No hay dispositivos configurados.")
        return
    print("\nDispositivos configurados:")
    for d in cfg["devices"]:
        print(f"  {d.get('name','?')}  IP:{d.get('ip','?')}  ID:{d.get('id','?')}  Key:{'✓' if d.get('key') else '✗'}")

def test():
    cfg = load_cfg()
    if not cfg["devices"]:
        print("No hay dispositivos para testear.")
        return
    import tinytuya
    for d in cfg["devices"]:
        print(f"\nProbando {d.get('name','?')} ({d.get('ip','?')})...")
        dev = tinytuya.Device(d["id"], d["ip"], d.get("key", ""))
        dev.set_version(float(d.get("ver", "3.3")))
        try:
            data = dev.status()
            print(f"  Status: {json.dumps(data, indent=2)}")
        except Exception as e:
            print(f"  Error: {e}")
            if not d.get("key"):
                print("  → Necesitas la Local Key. Descárgala desde iot.tuya.com")
                print("    1. Ve a https://iot.tuya.com y crea cuenta")
                print("    2. Crea un proyecto Cloud → Smart Home")
                print("    3. Ve a Dispositivos → Vincula los dispositivos")
                print("    4. Obtén Access ID/Secret y ejecuta:")
                print(f"       python -m tinytuya wizard")

if __name__ == "__main__":
    print("=== Configuración de dispositivos Tuya/Lidl ===\n")
    print("1. Escanear y configurar")
    print("2. Listar dispositivos")
    print("3. Probar conexión")
    print("4. Configurar manualmente (IP, ID, Key)")
    op = input("\nOpción [1-4]: ").strip()
    if op == "1":
        devices = scan()
        if devices:
            test()
    elif op == "2":
        list_devices()
    elif op == "3":
        test()
    elif op == "4":
        cfg = load_cfg()
        name = input("Nombre del dispositivo: ").strip()
        ip = input("IP: ").strip()
        did = input("Device ID: ").strip()
        key = input("Local Key (Enter si no): ").strip()
        ver = input("Versión (3.3 por defecto): ").strip() or "3.3"
        cfg["devices"].append({"name": name, "id": did, "ip": ip, "key": key, "ver": ver})
        save_cfg(cfg)
    else:
        print("Opción inválida")
