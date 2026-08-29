import json
import os
import urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/assistant-sdk-prototype"]
CLIENT_SECRET_FILE = "C:/Users/Alex/Desktop/turing-original/google_assistant_client_secret.json"
TOKEN_FILE = "C:/Users/Alex/Desktop/turing-original/google_assistant_token.json"

flow = InstalledAppFlow.from_client_secrets_file(
    CLIENT_SECRET_FILE,
    scopes=SCOPES,
    redirect_uri="http://localhost:8089/"
)
auth_url, flow_state = flow.authorization_url(prompt='consent', access_type='offline')

print("="*60, flush=True)
print(f"GOOGLE_AUTH_URL: {auth_url}", flush=True)
print("="*60, flush=True)

class CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        if "code" in qs:
            code = qs["code"][0]
            try:
                flow.fetch_token(code=code)
                with open(TOKEN_FILE, 'w') as f:
                    f.write(flow.credentials.to_json())
                self.send_response(200)
                self.send_header('Content-type', 'text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write(b"<h1>Autenticacion Completada con Exito!</h1><p>Ya puedes cerrar esta pestana y volver al Dashboard.</p>")
                print("TOKEN_SAVED_SUCCESSFULLY", flush=True)
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write(f"<h1>Error</h1><p>{e}</p>".encode())
                print(f"ERROR_FETCH_TOKEN: {e}", flush=True)
        else:
            self.send_response(400)
            self.end_headers()

def run():
    server = HTTPServer(('localhost', 8089), CallbackHandler)
    server.handle_request() # handle single request and exit

if __name__ == "__main__":
    run()
