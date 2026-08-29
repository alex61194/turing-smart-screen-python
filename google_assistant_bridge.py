import os
os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"
import json
import logging
import sys
import grpc
from google.oauth2.credentials import Credentials
from google.assistant.embedded.v1alpha2 import embedded_assistant_pb2, embedded_assistant_pb2_grpc
import google.auth.transport.grpc
import google.auth.transport.requests

_LOGGER = logging.getLogger("google_assistant_bridge")
ASSISTANT_API_ENDPOINT = "embeddedassistant.googleapis.com"
TOKEN_FILE = "C:/Users/Alex/Desktop/turing-original/google_assistant_token.json"

def send_assistant_command(text_command: str) -> dict:
    """Sends a natural language text command to Google Assistant / Google Home."""
    if not os.path.exists(TOKEN_FILE):
        return {"error": "Falta el token de Google Assistant. Autoriza la cuenta primero.", "success": False}

    try:
        with open(TOKEN_FILE, "r") as f:
            token_data = json.load(f)

        creds = Credentials.from_authorized_user_info(token_data)
        if creds.expired and creds.refresh_token:
            creds.refresh(google.auth.transport.requests.Request())
            with open(TOKEN_FILE, "w") as f:
                f.write(creds.to_json())

        channel = google.auth.transport.grpc.secure_authorized_channel(
            creds,
            google.auth.transport.requests.Request(),
            ASSISTANT_API_ENDPOINT
        )
        assistant = embedded_assistant_pb2_grpc.EmbeddedAssistantStub(channel)

        config = embedded_assistant_pb2.AssistConfig(
            audio_out_config=embedded_assistant_pb2.AudioOutConfig(
                encoding=embedded_assistant_pb2.AudioOutConfig.MP3,
                sample_rate_hertz=16000,
                volume_percentage=100
            ),
            dialog_state_in=embedded_assistant_pb2.DialogStateIn(
                language_code="es-ES"
            ),
            device_config=embedded_assistant_pb2.DeviceConfig(
                device_id="desktop_dashboard_bridge",
                device_model_id="desktop_dashboard_bridge"
            ),
            text_query=text_command
        )

        req = embedded_assistant_pb2.AssistRequest(config=config)
        responses = assistant.Assist(iter([req]))
        
        reply_texts = []
        has_audio = False
        for resp in responses:
            if resp.dialog_state_out and resp.dialog_state_out.supplemental_display_text:
                reply_texts.append(resp.dialog_state_out.supplemental_display_text)
            if resp.audio_out and resp.audio_out.audio_data:
                has_audio = True

        reply_str = " ".join(reply_texts)
        if not reply_str:
            if has_audio:
                reply_str = "Comando ejecutado correctamente en Google Home."
            else:
                return {
                    "success": False,
                    "reply": "Sin respuesta de Google Assistant.",
                    "command": text_command
                }
        return {"success": True, "reply": reply_str, "command": text_command}

    except Exception as e:
        _LOGGER.error("Google Assistant error: %s", e)
        return {"error": str(e), "success": False}

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "Enciende la luz dormitorio"
    print(send_assistant_command(cmd))
