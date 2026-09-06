import subprocess, re, sys, os, time, threading, urllib.request, json, base64

cf_path = os.path.join(os.environ['TEMP'], 'cloudflared.exe')
outdir = os.path.dirname(os.path.abspath(__file__))

token = os.environ.get('GITHUB_TOKEN', '')
if not token and os.path.exists(os.path.join(outdir, 'github_token.txt')):
    try:
        with open(os.path.join(outdir, 'github_token.txt'), 'r', encoding='utf-8') as _tf:
            token = _tf.read().strip()
    except Exception:
        pass
repo = 'alex61194/smart-home-dashboard'

def sync_github_pages(tunnel_url):
    """Automatically updates GitHub Pages index.html to redirect to the new active tunnel URL."""
    try:
        redirect_html = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <meta http-equiv="refresh" content="0; url={tunnel_url}">
  <title>Centro de Mando 61194</title>
  <script>window.location.replace("{tunnel_url}");</script>
  <style>
    body {{
      background: #06070b;
      color: #00f0ff;
      font-family: sans-serif;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      min-height: 100vh;
      margin: 0;
      text-align: center;
    }}
    a {{
      color: #10b981;
      font-weight: bold;
      text-decoration: none;
      display: inline-block;
      margin-top: 15px;
      padding: 10px 20px;
      border: 1px solid #10b981;
      border-radius: 8px;
    }}
  </style>
</head>
<body>
  <h2>⚡ CENTRO DE MANDO 61194</h2>
  <p>Redirigiendo a tu servidor seguro...</p>
  <a href="{tunnel_url}">Entrar Directamente</a>
</body>
</html>"""
        get_req = urllib.request.Request(
            f'https://api.github.com/repos/{repo}/contents/index.html',
            headers={'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github.v3+json', 'User-Agent': 'Pages-AutoSync'}
        )
        sha = None
        try:
            with urllib.request.urlopen(get_req) as resp:
                sha = json.loads(resp.read().decode()).get('sha')
        except Exception:
            pass

        put_payload = {
            'message': f'chore: Auto-sync live tunnel to {tunnel_url}',
            'content': base64.b64encode(redirect_html.encode('utf-8')).decode('utf-8')
        }
        if sha:
            put_payload['sha'] = sha

        put_req = urllib.request.Request(
            f'https://api.github.com/repos/{repo}/contents/index.html',
            data=json.dumps(put_payload).encode('utf-8'),
            headers={'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github.v3+json', 'User-Agent': 'Pages-AutoSync'},
            method='PUT'
        )
        with urllib.request.urlopen(put_req) as resp:
            print(f'[GitHub Pages AutoSync] Updated redirect to {tunnel_url}', flush=True)
    except Exception as e:
        print(f'[GitHub Pages Sync Error] {e}', flush=True)

def run_cloudflare_tunnel(port, name):
    outfile = os.path.join(outdir, f'cf_url_{name}.txt')
    with open(outfile, 'w') as f:
        f.write(f'Starting Cloudflare tunnel for {name} on port {port}...\n')
    proc = subprocess.Popen(
        [cf_path, 'tunnel', '--url', f'http://localhost:{port}'],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1
    )
    with open(outfile, 'w') as f:
        for line in proc.stdout:
            f.write(line)
            f.flush()
            m = re.search(r'https://[a-zA-Z0-9-]+\.trycloudflare\.com', line)
            if m:
                final = os.path.join(outdir, f'cf_final_{name}.txt')
                url = m.group(0)
                with open(final, 'w') as uf:
                    uf.write(url)
                print(f'\n[Cloudflare {name}] URL: {url}', flush=True)
                if name == 'dashboard':
                    sync_github_pages(url)
    proc.wait()

def run_localtunnel(port, subdomain):
    while True:
        try:
            print(f'\n[Localtunnel] Iniciando https://{subdomain}.loca.lt en puerto {port}...', flush=True)
            proc = subprocess.Popen(
                ['cmd.exe', '/c', f'npx --yes localtunnel --port {port} --subdomain {subdomain}'],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1
            )
            for line in proc.stdout:
                if 'your url is:' in line:
                    url = line.split('your url is:')[-1].strip()
                    print(f'\n[Custom URL] {url}', flush=True)
                    with open(os.path.join(outdir, 'custom_url.txt'), 'w') as f:
                        f.write(url)
            proc.wait()
        except Exception as e:
            print(f'[Localtunnel Error] {e}', flush=True)
        time.sleep(5)

if __name__ == '__main__':
    ports = {'dashboard': 65001, 'ac': 8080}
    threads = []
    
    # 1. Custom URL via localtunnel: https://centrodemando61194.loca.lt
    t_lt = threading.Thread(target=run_localtunnel, args=(65001, 'centrodemando61194'), daemon=True)
    t_lt.start()
    threads.append(t_lt)

    # 2. Cloudflare high-speed Tunnels
    for name, port in ports.items():
        t = threading.Thread(target=run_cloudflare_tunnel, args=(port, name), daemon=True)
        t.start()
        threads.append(t)
        
    print(f'Túneles iniciados correctamente.', flush=True)
    try:
        while True:
            time.sleep(60)
    except KeyboardInterrupt:
        print('\nDetenido')
