import requests
import re
import base64
import random
import string
import hashlib
import json
import subprocess

ROUTER = "http://192.168.1.1"
USER = "admin"
PASSWORD = "987654321"

def gen_salt(length=32):
    chars = string.ascii_lowercase + string.digits
    return ''.join(random.choice(chars) for _ in range(length))

def md5_hex(s_bytes):
    return hashlib.md5(s_bytes).hexdigest()

def b64(s_str):
    if isinstance(s_str, str):
        s_str = s_str.encode('latin1')
    return base64.b64encode(s_str).decode('ascii')

def get_authenticated_session(router_ip=ROUTER, user=USER, password=PASSWORD):
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": f"{router_ip}/login.htm"
    })

    # 1. GET login.htm
    r_login = session.get(f"{router_ip}/login.htm", timeout=5)
    htm = r_login.text

    # 2. Extract Data URI and Key/IV/Token
    data_uri = re.search(r'data:image/[^"\'\s]+', htm).group(0)
    sub = data_uri[78:]
    pad = len(sub) % 4
    if pad: sub += ('=' * (4 - pad))
    decoded = base64.b64decode(sub).decode('latin1')

    key_str = decoded[0:32]
    iv_str = decoded[32:48]
    token_str = decoded[48:]

    # 3. Compute payloads
    salt1 = gen_salt()
    salt2 = gen_salt()

    user_b64 = b64(user)
    user_md5 = md5_hex(user_b64.encode())
    user_combined = b64(f"{salt1} {user_md5}")

    pwd_b64 = b64(password)
    pwd_md5 = md5_hex(pwd_b64.encode())
    pwd_combined = b64(f"{salt2} {pwd_md5}")

    node_args = json.dumps({
        "key": key_str,
        "iv": iv_str,
        "token": token_str,
        "user": user_combined,
        "pwd": pwd_combined
    })

    res = subprocess.run(["node", r"C:\Users\Alex\Desktop\turing-original\livebox_enc_helper.js", node_args], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Node encryption error: {res.stderr}")

    enc_data = json.loads(res.stdout)
    dfr_val = enc_data["dfr"]
    cnl_val = enc_data["cnl"]

    # 4. POST to login.cgi
    post_payload = {
        "dfr597hf": dfr_val,
        "cnlvd2xh": cnl_val,
        "httoken": token_str
    }
    
    r_post = session.post(f"{router_ip}/login.cgi", data=post_payload, allow_redirects=False, timeout=5)
    
    loc = r_post.headers.get("Location", "")
    if loc and "err=" not in loc:
        return session
    else:
        raise RuntimeError(f"Login failed, location: {loc}")

if __name__ == "__main__":
    s = get_authenticated_session()
    print("Logged in successfully! SID Cookie:", s.cookies.get("SID"))
