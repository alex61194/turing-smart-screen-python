import subprocess
import json
import os
import requests

ROUTER_IP = "192.168.1.1"

def generate_livebox_login_payload(username, password):
    """
    Executes a Node.js helper to compute the exact Arcadyan Livebox
    AES/MD5 encryption payload for login.cgi.
    """
    node_script = f"""
    const http = require('http');
    async function get(url) {{
        return new Promise((resolve, reject) => {{
            http.get(url, (res) => {{
                let data = '';
                res.on('data', chunk => data += chunk);
                res.on('end', () => resolve(data));
            }}).on('error', reject);
        }});
    }}
    (async () => {{
        try {{
            const globalJs = await get('http://{ROUTER_IP}/js/global.js');
            const arcCrypt = await get('http://{ROUTER_IP}/js/arc-crypt.js');

            var window = {{
                navigator: {{
                    userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                    appVersion: '5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
                }},
                location: {{ href: 'http://{ROUTER_IP}/login.htm' }},
                btoa: str => Buffer.from(str, 'binary').toString('base64'),
                atob: b64 => Buffer.from(b64, 'base64').toString('binary')
            }};
            window.top = window; window.self = window; window.parent = window;
            var top = window; var self = window; var parent = window;
            var document = {{
                createElement: () => ({{ setAttribute: ()=>{}, getAttribute: ()=>'' }}),
                createTextNode: () => ({{}}), getElementById: () => ({{}}),
                getElementsByTagName: () => [], write: () => {{}}, writeln: () => {{}}
            }};
            var navigator = window.navigator;

            eval(globalJs);
            eval(arcCrypt);

            function generatepassword() {{
                var characters = '0123456789abcdefghijklmnopqrstuvwxyz';
                var passwordlength = 32;
                var password = '';
                var n = 0;
                while (n < passwordlength) {{
                    n++;
                    password += characters.substring(Math.floor(characters.length * Math.random()), Math.floor(characters.length * Math.random()) + 1);
                }}
                return password;
            }}

            var pwd = {json.dumps(password)};
            var user = {json.dumps(username)};

            var dfr = do_encode(window.btoa(generatepassword() + ' ' + arc.crypt.md5.hex(window.btoa(user))));
            var cnl = do_encode(window.btoa(generatepassword() + ' ' + arc.crypt.md5.hex(window.btoa(pwd))));

            process.stdout.write(JSON.stringify({{ dfr597hf: dfr, cnlvd2xh: cnl }}));
        }} catch (e) {{
            process.stderr.write(e.message);
            process.exit(1);
        }}
    }})();
    """
    res = subprocess.run(["node", "-e", node_script], capture_output=True, text=True, timeout=10)
    if res.returncode != 0:
        raise RuntimeError(f"Node encryption failed: {res.stderr}")
    return json.loads(res.stdout)


def login_livebox(password, username="admin"):
    """
    Attempts to log in to Livebox and returns dict with success/session info.
    """
    payload = generate_livebox_login_payload(username, password)
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": f"http://{ROUTER_IP}/login.htm"
    })
    
    resp = session.post(
        f"http://{ROUTER_IP}/login.cgi",
        data={
            "dfr597hf": payload["dfr597hf"],
            "cnlvd2xh": payload["cnlvd2xh"],
            "httoken": ""
        },
        allow_redirects=False,
        timeout=5
    )
    
    loc = resp.headers.get("Location", "")
    if "err=" in loc:
        err_code = loc.split("err=")[-1]
        return {
            "success": False,
            "error_code": err_code,
            "message": "Contraseña o usuario incorrecto (err=1)" if err_code == "1" else f"Error de autenticación {err_code}"
        }
    
    return {
        "success": True,
        "session": session,
        "cookies": dict(session.cookies),
        "location": loc
    }

if __name__ == "__main__":
    import sys
    pwd = sys.argv[1] if len(sys.argv) > 1 else "987654321"
    print(f"Testing login for password: {pwd}...")
    res = login_livebox(pwd)
    print("Result:", res)
