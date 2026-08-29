import json
import os
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/assistant-sdk-prototype"]
CLIENT_SECRET_FILE = "C:/Users/Alex/Desktop/turing-original/google_assistant_client_secret.json"
TOKEN_FILE = "C:/Users/Alex/Desktop/turing-original/google_assistant_token.json"

def main():
    flow = InstalledAppFlow.from_client_secrets_file(
        CLIENT_SECRET_FILE,
        scopes=SCOPES
    )
    # run_local_server opens browser automatically with matching state
    creds = flow.run_local_server(port=8089, prompt='consent', access_type='offline')
    with open(TOKEN_FILE, 'w') as f:
        f.write(creds.to_json())
    print("TOKEN_SAVED_SUCCESSFULLY", flush=True)

if __name__ == "__main__":
    main()
