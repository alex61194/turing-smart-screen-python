import subprocess, re, sys, os, time, threading

cf_path = os.path.join(os.environ['TEMP'], 'cloudflared.exe')
outdir = os.path.dirname(os.path.abspath(__file__))

def run_tunnel(port, name):
    outfile = os.path.join(outdir, f'cf_url_{name}.txt')
    with open(outfile, 'w') as f:
        f.write(f'Starting tunnel for {name} on port {port}...\n')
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
                with open(final, 'w') as uf:
                    uf.write(m.group(0))
                print(f'\n[{name}] URL: {m.group(0)}', flush=True)
    proc.wait()

if __name__ == '__main__':
    ports = {'dashboard': 65001, 'ac': 8080}
    threads = []
    for name, port in ports.items():
        t = threading.Thread(target=run_tunnel, args=(port, name), daemon=True)
        t.start()
        threads.append(t)
    print(f'Túneles iniciados, URLs guardadas en cf_final_*.txt', flush=True)
    try:
        while True:
            time.sleep(60)
    except KeyboardInterrupt:
        print('\nDetenido')
