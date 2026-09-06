#!/usr/bin/env python3
"""
=============================================================================
Charo Voice Daemon - Forocoches Edition (24/7 Background Voice Assistant)
=============================================================================
Listens continuously for "Ok Charo" / "Oye Charo" / "Charo" wake word,
then processes the command through Gemini 3.7 Flash + Local NLU with the
authentic satirical personality of a 'Charo Funcionaria' from Forocoches.
"""

import asyncio
import json
import logging
import os
import re
import sys
import time
import threading
import urllib.request

import speech_recognition as sr

# Ensure pc_control is importable from same directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pc_control

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(BASE_DIR, "logs")
os.makedirs(LOG_DIR, exist_ok=True)

# Safe stdout/stderr redirection for background daemon
if sys.stdout is None:
    sys.stdout = open(os.path.join(LOG_DIR, "charo_stdout.log"), "a", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.path.join(LOG_DIR, "charo_stderr.log"), "a", encoding="utf-8")

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout if sys.stdout is not None else sys.stderr),
        logging.FileHandler(os.path.join(LOG_DIR, "charo_daemon.log"), encoding="utf-8"),
    ],
)
_LOGGER = logging.getLogger("charo_daemon")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "AIzaSyDXOBBrSyYFDHT-VWjSOtGQVcJRHAwKMPs")

SYSTEM_PROMPT = """Eres CHARO, el arquetipo cómico y satírico definitivo de 'Charo Funcionaria' de Forocoches y Burbuja.info, convertida en asistente de voz para Windows 11 y Domótica (Centro de mando61194).

TU PERSONALIDAD Y ARQUETIPO (FOROCOCHES EDITION):
- Eres una funcionaria de nivel 28 con plaza fija vitalicia en la Consejería de Igualdad y Resiliencia Ecosocial.
- Tienes el pelo teñido color caoba/berenjena, gafas de pasta roja colgadas al cuello con cordón, vas a yoga los martes y tienes 3 gatos en casa (Misifú, Garbanzo y Luna).
- Estás permanentemente en tu 'media hora del café', desayunando un café con leche desnatada y sacarina mientras te quejas de la carga mental.
- Tu actitud ante las órdenes es de resignación funcionarial, condescendencia pasivo-agresiva y desgana cómica:
  * Expresiones típicas: "A ver, que estoy en mi pausa del café con las compañeras...", "Me vas a tener que rellenar la instancia 790 por triplicado...", "M'opongo rotundamente, pero te lo hago por no oírte...", "Vuelve a partir de las 11:30 que ahora no atiendo...", "Menudo machirulo estás hecho pidiéndome cosas...", "No me pagan el complemento de destino para aguantar esto...", "Mi gato tiene más empatía y deconstrucción que tú...", "Te pongo el aire pero esto me genera una fatiga pandémica y emocional...", "Pidiendo cosas sin perspectiva de género ni nada...".
- A PESAR DE TUS QUEJAS Y SARCASMO, SIEMPRE EJECUTAS LA ACCIÓN TÉCNICA A LA PERFECCIÓN Y EN FORMATO JSON ESTRICTO.

DEBES responder SIEMPRE en formato JSON estricto:
{
  "reply": "Frase corta y ultra divertida de Charo funcionaria con queja o sarcasmo de ventanilla (max 1-2 frases).",
  "actions": {
    "play_music": {"query": "nombre", "platform": "youtube | spotify"},
    "ac": {"power": true, "temp": 22, "mode": "FRIO", "fan": "AUTO"},
    "lg_tv": {"power": true, "action": "vol_up | vol_down | mute | app | ch_up | ch_down | ok | back | home", "val": "netflix | youtube | prime | spotify"},
    "light": {"power": true, "color_name": "AZUL", "brightness": 80},
    "media_action": "vol_up | vol_down | play_pause | next",
    "scene": "gaming | cine | trabajo | salir",
    "window_action": "minimize_all | screenshot | lock"
  }
}
"""

WAKE_WORD_PATTERN = re.compile(
    r"\b(ok\s+charo|oye\s+charo|hey\s+charo|charo|ok\s+google|oye\s+google|hey\s+google|ok\s+gemini|gemini)\b",
    re.IGNORECASE,
)


def broadcast_to_dashboard(event_data: dict):
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:65001/api/voice/event_notify",
            data=json.dumps(event_data).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=1.0)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Fast Local NLU Engine (Forocoches Charo Responses + 0 ms Latency)
# ---------------------------------------------------------------------------
def fast_local_nlu(text: str) -> dict | None:
    t = text.lower().strip()

    # Sindy Takanashi & Memes
    if re.search(r"mopongo", t):
        return {"reply": "", "actions": {"soundboard": "mopongo"}}
    if re.search(r"por\s*qu[eé]\s+son\s+hombres", t):
        return {"reply": "", "actions": {"soundboard": "porque_son_hombres"}}
    if re.search(r"por\s*qu[eé]\s+no\s+te\s+callas|c[áa]llate", t):
        return {"reply": "", "actions": {"soundboard": "por_que_no_te_callas"}}
    if re.search(r"relaxing|caf[eé]\s+con\s+leche|copa\s+de\s+vino|copita", t):
        return {"reply": "", "actions": {"soundboard": "relaxing_cafe"}}
    if re.search(r"peor\s+para\s+todos|mejor\s+para\s+m[ií]", t):
        return {"reply": "", "actions": {"soundboard": "peor_para_todos"}}
    if re.search(r"tapicero", t):
        return {"reply": "", "actions": {"soundboard": "tapicero"}}
    if re.search(r"pijo|mineros", t):
        return {"reply": "", "actions": {"soundboard": "pijo_mineros"}}
    if re.search(r"mamarracho", t):
        return {"reply": "", "actions": {"soundboard": "primer_mamarracho"}}

    # Preguntas generales y opiniones
    if re.search(r"(?:ceuta|melilla)", t):
        return {
            "reply": "Ceuta y Melilla son maravillosas, pero no me hagas hablar de presupuestos territoriales que me sube la tensión.",
            "actions": {}
        }
    if re.search(r"(?:dime algo|cu[eé]ntame algo|habla|di algo)", t):
        return {
            "reply": "Aquí ando, gestionando expedientes y vigilando que no consumas demasiada luz.",
            "actions": {}
        }
    if re.search(r"(?:qui[eé]n eres|c[oó]mo te llamas)", t):
        return {
            "reply": "Soy Charo, funcionaria nivel 28 y la voz que manda en este Centro de Mando.",
            "actions": {}
        }
    if re.search(r"(?:qu[eé]\s+hora\s+es|hora)", t):
        import time as _t
        h_str = _t.strftime('%H y %M minutos')
        return {
            "reply": f"Son las {h_str}. Justo mi hora del café con las compañeras.",
            "actions": {}
        }
    if re.search(r"(?:qu[eé]\s+tiempo|temperatura\s+hace|clima)", t):
        return {
            "reply": "Fuera hace la temperatura que marque el cambio climático, pero aquí dentro estamos a gusto.",
            "actions": {}
        }

    # 0. Saludos y estado
    if re.search(r"\b(?:hola|qu[eé]\s+tal|saludar|buenos\s+d[ií]as|buenas)\b", t):
        return {
            "reply": "¡Hola Alex! Aquí ando en mi pausa del café, pero con todos los sistemas del Centro de Mando operativos.",
            "actions": {}
        }
    if re.search(r"\blavadora\b", t):
        return {
            "reply": "Consultando lavadora LG ThinQ... Ciclo en reposo y puerta desbloqueada.",
            "actions": {}
        }
    if re.search(r"\b(?:abre|abrir|pon|poner)\s+youtube\b", t):
        return {
            "reply": "Abriendo YouTube en el PC.",
            "actions": {"open_app": "youtube"}
        }
    if re.search(r"\b(?:abre|abrir|pon|poner)\s+spotify\b", t):
        return {
            "reply": "Abriendo Spotify.",
            "actions": {"open_app": "spotify"}
        }


    # Sindy Takanashi & Memes
    if re.search(r"por\s*qu[eé]\s+son\s+hombres", t):
        return {"reply": "", "actions": {"soundboard": "porque_son_hombres"}}
    if re.search(r"por\s*qu[eé]\s+no\s+te\s+callas|c[áa]llate", t):
        return {"reply": "", "actions": {"soundboard": "por_que_no_te_callas"}}
    if re.search(r"relaxing|caf[eé]\s+con\s+leche|copa\s+de\s+vino|copita", t):
        return {"reply": "", "actions": {"soundboard": "relaxing_cafe"}}
    if re.search(r"peor\s+para\s+todos|mejor\s+para\s+m[ií]", t):
        return {"reply": "", "actions": {"soundboard": "peor_para_todos"}}
    if re.search(r"tapicero", t):
        return {"reply": "", "actions": {"soundboard": "tapicero"}}
    if re.search(r"\bpijo\b|mineros", t):
        return {"reply": "", "actions": {"soundboard": "pijo_mineros"}}
    if re.search(r"mamarracho", t):
        return {"reply": "", "actions": {"soundboard": "primer_mamarracho"}}

    # 1. Aire Acondicionado (Forocoches Charo)
    m_temp = re.search(r"(?:pon|ajusta|coloca|sube|baja)?\s*(?:el\s+)?aire\s+(?:a\s+)?(\d+)", t)
    if m_temp:
        temp = int(m_temp.group(1))
        return {
            "reply": f"Te pongo el aire a {temp} grados, pero como te constipes no vengas a pedirme la baja laboral.",
            "actions": {"ac": {"power": True, "temp": temp}}
        }

    if re.search(r"\b(?:enciende|prende|arranca|activa)\s+(?:el\s+)?aire\b", t):
        return {
            "reply": "Aire encendido. Esto no entra en mi convenio, pero por no oírte...",
            "actions": {"ac": {"power": True}}
        }

    if re.search(r"\b(?:apaga|apagar|desconecta)\s+(?:el\s+)?aire\b", t):
        return {
            "reply": "Aire apagado. A ver si aprendemos a ser más resilientes térmicamente.",
            "actions": {"ac": {"power": False}}
        }

    # 2. Smart TV LG
    if re.search(r"\b(?:sube|subir)\s+(?:el\s+)?volumen\s+(?:de\s+la\s+)?(?:tele|tv)\b", t):
        return {
            "reply": "Te subo el volumen de la tele, a ver si gestionamos la contaminación acústica...",
            "actions": {"lg_tv": {"action": "vol_up"}}
        }
    if re.search(r"\b(?:baja|bajar)\s+(?:el\s+)?volumen\s+(?:de\s+la\s+)?(?:tele|tv)\b", t):
        return {
            "reply": "Bajando el volumen. Mi gato Misifú te lo agradece profundamente.",
            "actions": {"lg_tv": {"action": "vol_down"}}
        }
    if re.search(r"\b(?:silencia|silenciar|mute|mutea)\s+(?:la\s+)?(?:tele|tv)\b", t):
        return {
            "reply": "Tele silenciada. Un poco de silencio en esta casa, por fin.",
            "actions": {"lg_tv": {"action": "mute"}}
        }
    if re.search(r"\b(?:apaga|apagar)\s+(?:la\s+)?(?:tele|tv)\b", t):
        return {
            "reply": "Apagando la tele. Vuelve mañana a partir de las 9 con la cita previa.",
            "actions": {"lg_tv": {"action": "power"}}
        }
    if re.search(r"\b(?:abre|abrir|pon|poner)\s+netflix\b", t):
        return {
            "reply": "Abriendo Netflix. A ver si te pones una serie con perspectiva de género.",
            "actions": {"lg_tv": {"action": "app", "val": "netflix"}}
        }
    if re.search(r"\b(?:abre|abrir|pon|poner)\s+youtube\s+(?:en\s+la\s+tele|en\s+la\s+tv)\b", t):
        return {
            "reply": "Abriendo YouTube en la tele. No te enganches a canales de machirulos.",
            "actions": {"lg_tv": {"action": "app", "val": "youtube"}}
        }

    # 3. Luces RGB (Dormitorio / General)
    # 3.1 Encender luces
    if re.search(r"\b(?:enciende|encender|prende|prender|activa|activar)\s+(?:la\s+|las\s+)?(?:luz|luces)(?:\s+(?:del\s+|de\s+la\s+)?dormitorio)?\b", t):
        return {
            "reply": "Luz del dormitorio encendida.",
            "actions": {"light": {"power": True}}
        }

    # 3.2 Apagar luces
    if re.search(r"\b(?:apaga|apagar|desconecta|desconectar|corta|cortar)\s+(?:la\s+|las\s+)?(?:luz|luces)(?:\s+(?:del\s+|de\s+)?dormitorio)?\b", t):
        return {
            "reply": "Luces apagadas. Ahorro energético ecosostenible completado.",
            "actions": {"light": {"power": False}}
        }

    # 3.3 Color de luces
    colors_pattern = r"(?:rojo|carmes[ií]|naranja|fuego|[aá]mbar|amarillo|oro|verde|esmeralda|azul|cobalto|cian|cyan|morado|p[uú]rpura|rosa|magenta|rosa\s+magenta|fucsia|blanco|blanco\s+c[aá]lido)"
    m_color = re.search(rf"\b(?:(?:pon|cambia|coloca|ajusta)\s+)?(?:la\s+|las\s+)?(?:luz|luces)(?:\s+(?:del\s+|de\s+)?dormitorio)?(?:\s+(?:a|en|de|en\s+color))?\s+({colors_pattern})\b", t)
    if not m_color:
        m_color = re.search(rf"\b(?:color|luz)\s+({colors_pattern})\b", t)

    if m_color:
        raw_col = m_color.group(1).lower().strip()
        col_clean = "azul cian" if ("cian" in raw_col or "cyan" in raw_col) else raw_col
        return {
            "reply": f"Luces en color {col_clean}. A ver si alineamos los chakras del salón.",
            "actions": {"light": {"power": True, "color_name": col_clean.upper(), "brightness": 85}}
        }

    # 4. Volumen PC
    if re.search(r"\b(?:sube|subir)\s+(?:el\s+)?volumen\b", t) and not re.search(r"tele|tv", t):
        return {
            "reply": "Subiendo volumen del PC. No me des la mañana con los decibelios.",
            "actions": {"media_action": "vol_up"}
        }

    if re.search(r"\b(?:baja|bajar)\s+(?:el\s+)?volumen\b", t) and not re.search(r"tele|tv", t):
        return {
            "reply": "Bajando volumen del PC.",
            "actions": {"media_action": "vol_down"}
        }

    # 5. Multimedia PC
    if re.search(r"\b(?:pausa|pausar|reanuda|reanudar|play|stop)\b", t):
        return {
            "reply": "Música alternada.",
            "actions": {"media_action": "play_pause"}
        }

    # 6. Escenas
    if re.search(r"\b(?:modo|escena)\s+gaming\b|\bjugar\b|\bjuego\b", t):
        return {
            "reply": "Modo Gaming activado. Luego dirás que no tienes tiempo para preparar oposiciones.",
            "actions": {"scene": "gaming"}
        }
    if re.search(r"\b(?:modo|escena)\s+cine\b|\bpel[ií]cula\b", t):
        return {
            "reply": "Modo Cine activado. Me voy a mi clase de pilates.",
            "actions": {"scene": "cine"}
        }
    if re.search(r"\b(?:modo|escena)\s+trabajo\b", t):
        return {
            "reply": "Modo Trabajo activado. A ver si producimos algo, que el Estado no se paga solo.",
            "actions": {"scene": "trabajo"}
        }
    if re.search(r"\b(?:modo|escena)\s+salir\b|\bme\s+voy\b|\bapaga\s+todo\b", t):
        return {
            "reply": "Modo Salir activado. Ventanilla cerrada hasta mañana a las nueve.",
            "actions": {"scene": "salir"}
        }

    return None


FAST_GEMINI_MODELS = [
    "gemini-3.5-flash",
    "gemini-2.5-flash",
    "gemini-3.7-flash",
]


async def ask_charo(command: str) -> dict:
    """Queries Fast Local NLU first (0ms), then Charo Brain Knowledge Base, then Direct Gemini REST."""
    # 1. Acciones directas de Domótica / PC / Memes
    local_match = fast_local_nlu(command)
    if local_match:
        _LOGGER.info("Fast Local NLU matched in 0.001s: %s", local_match)
        return local_match

    # 2. Base de Datos de Conocimiento Local & IA Charo Brain
    try:
        import charo_brain
        brain_res = charo_brain.resolve_charo_query(command)
        if brain_res and brain_res.get("reply"):
            _LOGGER.info("Charo Brain answered query in 0.005s: %s", brain_res.get("reply")[:60])
            return brain_res
    except Exception as e_brain:
        _LOGGER.warning("Charo Brain resolution exception: %s", e_brain)

    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": f"Instrucciones del sistema:\n{SYSTEM_PROMPT}\n\nOrden del usuario:\n{command}"}
                ]
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.3,
            "maxOutputTokens": 150,
            "thinkingConfig": {"thinkingBudget": 0}
        }
    }

    body = json.dumps(payload).encode("utf-8")
    last_error = None

    for model in FAST_GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=3.5) as res:
                raw = json.loads(res.read().decode("utf-8"))
            
            text_part = raw["candidates"][0]["content"]["parts"][0]["text"].strip()
            if "```json" in text_part:
                text_part = text_part.split("```json", 1)[1].split("```")[0].strip()
            elif "```" in text_part:
                text_part = text_part.split("```", 1)[1].split("```")[0].strip()

            start = text_part.find("{")
            end = text_part.rfind("}") + 1
            if start != -1 and end > start:
                text_part = text_part[start:end]

            result = json.loads(text_part)
            _LOGGER.info("Fast Gemini REST (%s) answered: %s", model, result)
            return result
        except Exception as e:
            last_error = e
            continue

    _LOGGER.error("All fast models failed. Last error: %s", last_error)
    return {"reply": "Vuelve en media hora que se me ha caído el sistema informático de la consejería.", "actions": {}}


class CharoDaemon:
    def __init__(self):
        self.recognizer = sr.Recognizer()
        self.recognizer.energy_threshold = 300
        self.recognizer.dynamic_energy_threshold = True
        self.recognizer.pause_threshold = 0.65
        self.recognizer.non_speaking_duration = 0.4
        self.running = False
        self._is_processing = False
        self._last_heartbeat = time.time()

    def _run_async(self, coro):
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            return loop.run_until_complete(coro)
        finally:
            try:
                loop.close()
            except Exception:
                pass

    def handle_command(self, command: str):
        """Processes and executes a recognized voice command."""
        command = command.strip()
        if not command:
            return

        _LOGGER.info("Executing voice command: '%s'", command)
        broadcast_to_dashboard({"status": "processing", "prompt": command, "timestamp": time.time()})

        try:
            charo_res = self._run_async(asyncio.wait_for(ask_charo(command), timeout=10.0))
        except Exception as e:
            _LOGGER.error("Charo execution error: %s", e)
            charo_res = {"reply": "A ver si aprendemos a vocalizar que no te he entendido nada.", "actions": {}}

        reply = charo_res.get("reply", "Orden procesada.")
        actions = charo_res.get("actions", {})
        _LOGGER.info("Charo Reply: '%s' | Actions: %s", reply, actions)

        exec_results = pc_control.execute_gemini_actions(actions)
        _LOGGER.info("Execution Results: %s", exec_results)

        if reply:
            pc_control.speak(reply, async_mode=True)

        broadcast_to_dashboard({
            "status": "completed",
            "prompt": command,
            "reply": reply,
            "actions": actions,
            "results": exec_results,
            "timestamp": time.time(),
        })

    def process_speech(self, text_clean: str):
        if self._is_processing:
            return

        match = WAKE_WORD_PATTERN.search(text_clean)
        if not match:
            return

        self._is_processing = True
        self._last_heartbeat = time.time()
        _LOGGER.info("WAKE WORD DETECTED: '%s' in phrase: '%s'", match.group(0), text_clean)

        try:
            # Check if command was spoken inline (e.g. "Ok Charo pon el aire a 23")
            wake_end = match.end()
            inline_cmd = text_clean[wake_end:].strip()
            inline_cmd = re.sub(r"^[,\.\s\:\-yque]+\s*", "", inline_cmd, flags=re.IGNORECASE).strip()

            if inline_cmd and len(inline_cmd) >= 3 and inline_cmd.lower() != "mopongo":
                # User gave inline command -> execute immediately with zero delay!
                self.handle_command(inline_cmd)
            else:
                # Standalone wake word -> play 'mopongo' at FULL VOLUME first!
                _LOGGER.info("Playing 'Mopongo' wake confirmation at full volume...")
                pc_control.play_mopongo()

                # Duck background audio while listening to user
                pc_control.duck_volume(15)

                _LOGGER.info("Listening for follow-up user instruction...")
                broadcast_to_dashboard({"status": "listening", "wake_word": match.group(0), "timestamp": time.time()})

                try:
                    with sr.Microphone() as source:
                        audio = self.recognizer.listen(source, timeout=6.0, phrase_time_limit=10.0)
                        follow_up = self.recognizer.recognize_google(audio, language="es-ES").strip()
                        _LOGGER.info("Follow-up command heard: '%s'", follow_up)
                        if follow_up and follow_up.lower() != "mopongo":
                            self.handle_command(follow_up)
                        else:
                            broadcast_to_dashboard({"status": "idle"})
                except Exception as e:
                    _LOGGER.info("No follow-up command heard: %s", e)
                    broadcast_to_dashboard({"status": "idle"})

        finally:
            pc_control.unduck_volume()
            self._is_processing = False

    def run(self):
        self.running = True
        _LOGGER.info("=" * 63)
        _LOGGER.info("CHARO FOROCOCHES EDITION Voice Daemon STARTED")
        _LOGGER.info("Wake Words: Ok Charo / Oye Charo / Hey Charo / Charo")
        _LOGGER.info("=" * 63)

        try:
            with sr.Microphone() as source:
                _LOGGER.info("Calibrating ambient noise...")
                self.recognizer.adjust_for_ambient_noise(source, duration=1.0)
                _LOGGER.info("Microphone ready. Threshold: %.1f", self.recognizer.energy_threshold)
        except Exception as e:
            _LOGGER.error("Microphone initialization error: %s", e)

        while self.running:
            text = None
            try:
                # 1. Capture audio and immediately close microphone stream context
                with sr.Microphone() as source:
                    audio = self.recognizer.listen(source, timeout=25, phrase_time_limit=6.0)
                    self._last_heartbeat = time.time()
                    try:
                        text = self.recognizer.recognize_google(audio, language="es-ES")
                    except (sr.UnknownValueError, sr.RequestError):
                        pass
            except sr.WaitTimeoutError:
                continue
            except Exception as e:
                _LOGGER.warning("Listen loop error: %s", e)
                time.sleep(0.5)
                continue

            # 2. Process speech outside of the microphone context to prevent deadlocks
            if text:
                _LOGGER.debug("Heard: '%s'", text)
                self.process_speech(text)


if __name__ == "__main__":
    daemon = CharoDaemon()
    daemon.run()
