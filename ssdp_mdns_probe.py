import socket
import time

print("=== SSDP Discovery Probe ===")
ssdp_request = (
    "M-SEARCH * HTTP/1.1\r\n"
    "HOST: 239.255.255.250:1900\r\n"
    "MAN: \"ssdp:discover\"\r\n"
    "MX: 2\r\n"
    "ST: ssdp:all\r\n"
    "\r\n"
)

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.settimeout(2.5)
sock.bind(('', 0))
sock.sendto(ssdp_request.encode(), ('239.255.255.250', 1900))

responses = []
t_end = time.time() + 2.5
while time.time() < t_end:
    try:
        data, addr = sock.recvfrom(2048)
        resp_text = data.decode('latin1', errors='ignore')
        responses.append((addr[0], resp_text))
    except Exception:
        break

print(f"Received {len(responses)} SSDP responses:")
seen_ips = set()
for ip, text in responses:
    if ip not in seen_ips:
        seen_ips.add(ip)
        print(f"\n[SSDP from {ip}]")
        for line in text.splitlines():
            if any(k in line.upper() for k in ["LOCATION:", "SERVER:", "ST:", "USN:"]):
                print(" ", line)
