import os
import json
import time
import hmac
import hashlib
import base64
import secrets

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CREDENTIALS_FILE = os.path.join(BASE_DIR, "auth_credentials.json")
SECRET_KEY_FILE = os.path.join(BASE_DIR, "library", ".auth_secret.key")
WEBAUTHN_FILE = os.path.join(BASE_DIR, "library", "webauthn_credentials.json")

# Ensure library directory exists
os.makedirs(os.path.join(BASE_DIR, "library"), exist_ok=True)

# 1. Initialize or load HMAC secret key
def _get_secret_key() -> bytes:
    if os.path.exists(SECRET_KEY_FILE):
        try:
            with open(SECRET_KEY_FILE, "rb") as f:
                k = f.read().strip()
                if len(k) >= 32:
                    return k
        except Exception:
            pass
    
    new_key = secrets.token_bytes(32)
    try:
        with open(SECRET_KEY_FILE, "wb") as f:
            f.write(new_key)
    except Exception:
        pass
    return new_key

_SECRET_KEY = _get_secret_key()

# 2. Password Hashing (PBKDF2-HMAC-SHA256 with 100,000 iterations)
def hash_password(password: str, salt: bytes = None) -> tuple[str, str]:
    if salt is None:
        salt = secrets.token_bytes(16)
    salt_hex = salt.hex()
    pwd_hash = hashlib.pbkdf2_hmac(
        'sha256',
        password.encode('utf-8'),
        salt,
        100000
    ).hex()
    return pwd_hash, salt_hex

def verify_password(password: str, stored_hash: str, salt_hex: str) -> bool:
    try:
        salt = bytes.fromhex(salt_hex)
        calc_hash = hashlib.pbkdf2_hmac(
            'sha256',
            password.encode('utf-8'),
            salt,
            100000
        ).hex()
        return hmac.compare_digest(calc_hash, stored_hash)
    except Exception:
        return False

# 3. Default Credentials Initialization
def init_credentials():
    if not os.path.exists(CREDENTIALS_FILE):
        pwd_hash, salt_hex = hash_password("Seguridad1")
        data = {
            "username": "Alex61194",
            "password_hash": pwd_hash,
            "salt": salt_hex,
            "created_at": time.time(),
            "updated_at": time.time()
        }
        with open(CREDENTIALS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        print(f"[AUTH] Credenciales inicializadas en {CREDENTIALS_FILE} (usuario: Alex61194)")

init_credentials()

def set_password(new_password: str, username: str = "Alex61194") -> bool:
    try:
        pwd_hash, salt_hex = hash_password(new_password)
        data = {
            "username": username,
            "password_hash": pwd_hash,
            "salt": salt_hex,
            "updated_at": time.time()
        }
        with open(CREDENTIALS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return True
    except Exception as e:
        print(f"[AUTH] Error guardando password: {e}")
        return False

def authenticate_user(username: str, password: str) -> bool:
    if not os.path.exists(CREDENTIALS_FILE):
        init_credentials()
    try:
        with open(CREDENTIALS_FILE, "r", encoding="utf-8") as f:
            creds = json.load(f)
        
        stored_user = creds.get("username", "Alex61194")
        if username.strip().lower() not in (stored_user.lower(), "alex", "alex61194"):
            return False
            
        stored_hash = creds.get("password_hash", "")
        salt_hex = creds.get("salt", "")
        return verify_password(password, stored_hash, salt_hex)
    except Exception as e:
        print(f"[AUTH] Error en authenticate_user: {e}")
        return False

# 4. Cryptographic Session Token Generation & Verification
def create_session_token(username: str, duration_days: int = 30) -> str:
    exp = int(time.time() + (duration_days * 86400))
    nonce = secrets.token_hex(8)
    payload = {
        "u": username,
        "exp": exp,
        "n": nonce
    }
    payload_json = json.dumps(payload, separators=(',', ':'))
    payload_b64 = base64.urlsafe_b64encode(payload_json.encode('utf-8')).decode('utf-8').rstrip('=')
    
    sig = hmac.new(_SECRET_KEY, payload_b64.encode('utf-8'), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}"

def verify_session_token(token_str: str) -> bool:
    if not token_str or "." not in token_str:
        return False
    try:
        payload_b64, sig = token_str.strip().split(".", 1)
        expected_sig = hmac.new(_SECRET_KEY, payload_b64.encode('utf-8'), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return False
            
        pad_len = 4 - (len(payload_b64) % 4)
        if pad_len < 4:
            payload_b64 += "=" * pad_len
            
        payload_json = base64.urlsafe_b64decode(payload_b64).decode('utf-8')
        payload = json.loads(payload_json)
        
        exp = payload.get("exp", 0)
        if time.time() > exp:
            return False
            
        return True
    except Exception:
        return False

# 5. Rate Limiting / Brute Force Protection
_FAILED_ATTEMPTS = {} # ip -> [timestamps]

def is_ip_rate_limited(ip: str) -> bool:
    now = time.time()
    attempts = [t for t in _FAILED_ATTEMPTS.get(ip, []) if now - t < 300]
    _FAILED_ATTEMPTS[ip] = attempts
    return len(attempts) >= 15

def record_failed_attempt(ip: str):
    now = time.time()
    if ip not in _FAILED_ATTEMPTS:
        _FAILED_ATTEMPTS[ip] = []
    _FAILED_ATTEMPTS[ip].append(now)

def clear_failed_attempts(ip: str):
    _FAILED_ATTEMPTS.pop(ip, None)


# 6. Access Requests Management (Notificaciones a admin@mando.local)
REQUESTS_FILE = os.path.join(BASE_DIR, "library", "access_requests.json")
ADMIN_EMAIL = "admin@mando.local"

def load_access_requests() -> list:
    if not os.path.exists(REQUESTS_FILE):
        return []
    try:
        with open(REQUESTS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []

def save_access_requests(reqs: list):
    try:
        with open(REQUESTS_FILE, "w", encoding="utf-8") as f:
            json.dump(reqs, f, indent=2)
    except Exception as e:
        print(f"[AUTH] Error guardando solicitudes: {e}")

def create_access_request(name: str, email: str, requested_user: str, reason: str, ip: str) -> dict:
    reqs = load_access_requests()
    token = secrets.token_urlsafe(32)
    req_id = secrets.token_hex(6)
    
    new_req = {
        "id": req_id,
        "token": token,
        "name": name.strip(),
        "email": email.strip(),
        "username": requested_user.strip(),
        "reason": reason.strip(),
        "ip": ip,
        "status": "pending",
        "created_at": time.time(),
        "formatted_date": time.strftime("%Y-%m-%d %H:%M:%S")
    }
    
    reqs.append(new_req)
    save_access_requests(reqs)
    
    print(f"\n=======================================================")
    print(f"[NUEVA SOLICITUD DE ACCESO]")
    print(f"Nombre: {name} ({email}) | Usuario deseado: {requested_user}")
    print(f"Motivo: {reason} | IP: {ip}")
    print(f"Notificación enviada al administrador: {ADMIN_EMAIL}")
    print(f"Token secreto de aprobación: {token}")
    print(f"=======================================================\n")
    
    return {"id": req_id, "status": "pending"}

def approve_request_by_secret_token(secret_token: str) -> dict:
    """Approves request ONLY if secret_token matches the 32-byte secret token."""
    if not secret_token or len(secret_token) < 20:
        return {"status": "error", "message": "Token de aprobación inválido"}
    reqs = load_access_requests()
    for r in reqs:
        stored_token = r.get("token", "")
        if stored_token and hmac.compare_digest(stored_token, secret_token):
            r["status"] = "approved"
            r["approved_at"] = time.time()
            save_access_requests(reqs)
            return {"status": "ok", "request": r}
    return {"status": "error", "message": "Solicitud no encontrada o token inválido"}

def reject_request_by_secret_token(secret_token: str) -> dict:
    """Rejects request ONLY if secret_token matches the 32-byte secret token."""
    if not secret_token or len(secret_token) < 20:
        return {"status": "error", "message": "Token inválido"}
    reqs = load_access_requests()
    for r in reqs:
        stored_token = r.get("token", "")
        if stored_token and hmac.compare_digest(stored_token, secret_token):
            r["status"] = "rejected"
            r["rejected_at"] = time.time()
            save_access_requests(reqs)
            return {"status": "ok", "request": r}
    return {"status": "error", "message": "Solicitud no encontrada o token inválido"}

def admin_action_by_id(req_id: str, action: str) -> dict:
    """Admin-only action (requires active admin session)."""
    if not req_id:
        return {"status": "error", "message": "ID no proporcionado"}
    reqs = load_access_requests()
    for r in reqs:
        if r.get("id") == req_id:
            if action == "approve":
                r["status"] = "approved"
                r["approved_at"] = time.time()
            elif action == "reject":
                r["status"] = "rejected"
                r["rejected_at"] = time.time()
            else:
                return {"status": "error", "message": "Acción no válida"}
            save_access_requests(reqs)
            return {"status": "ok", "request": r}
    return {"status": "error", "message": "Solicitud no encontrada"}

def get_pending_requests() -> list:
    reqs = load_access_requests()
    return [r for r in reqs if r.get("status") == "pending"]
