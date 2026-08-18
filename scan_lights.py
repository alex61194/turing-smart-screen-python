import tinytuya, json, os
os.chdir(os.path.dirname(os.path.abspath(__file__)))
devices = tinytuya.scan()
try:
    with open('snapshot.json') as f:
        snap = json.load(f)
        print('Snapshot devices:')
        for d in snap:
            print(f'  IP: {d.get("ip")} Name: {d.get("name","?")} ID: {d.get("id","?")} Key: {d.get("key","?")} Ver: {d.get("version","?")}')
except Exception as e:
    print(f'No snapshot: {e}')
if not devices:
    print('No Tuya devices found on LAN')
else:
    for d in devices:
        print(f'Device: {json.dumps(d)}')
