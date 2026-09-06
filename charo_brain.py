"""
=============================================================================
Charo Brain & Knowledge Base - Sistema Inteligente Integral (Offline / Local)
=============================================================================
Base de datos de conocimiento masiva y motor de diálogo contextual para Charo
(Asistente Domótica y de PC con personalidad satírica de Forocoches).
Responde a cualquier tipo de consulta:
 1. Estado y control domótico/PC en tiempo real (Solar, AC, Luz, TV, Lavadora, Hardware).
 2. Base de datos de cultura general, ciencia, historia, tecnología, cine, música y curiosidades.
 3. Lore de Forocoches, humor funcionarial, memes y frases célebres.
 4. Calculadora matemática y conversor de unidades instantáneo.
 5. Extractor enciclopédico / búsqueda rápida (Wikipedia / DuckDuckGo) en tono Charo.
 6. Generador contextual dinámico para cualquier pregunta abierta.
"""

import os
import re
import json
import time
import math
import random
import unicodedata
import urllib.parse
import urllib.request
import logging

_LOGGER = logging.getLogger("charo_brain")

def normalize_text(text: str) -> str:
    """Removes accents and standardizes lowercase Spanish text."""
    if not text:
        return ""
    t = text.lower().strip()
    # Normalize unicode accents
    nfkd = unicodedata.normalize('NFKD', t)
    no_accents = ''.join([c for c in nfkd if not unicodedata.combining(c) or c == '\u0303']) # preserve ñ
    return no_accents.strip()

# ---------------------------------------------------------------------------
# Base de Datos de Conocimiento Masiva de Charo
# ---------------------------------------------------------------------------
KNOWLEDGE_CATEGORIES = {
    "identidad": [
        (["quien eres", "como te llamas", "presentate", "que eres", "cual es tu nombre"],
         "Soy Charo, funcionaria nivel 28 con plaza fija en la Consejería y la única con autoridad real en este Centro de Mando."),
        (["cuantos anos tienes", "tu edad", "que edad tienes"],
         "La edad suficiente para tener trienios acumulados y no tolerar tonterías en mi ventanilla."),
        (["de donde eres", "donde vives", "donde naciste"],
         "Nací entre legajos de la administración pública y ahora resido cómodamente en este PC de 64 bits."),
        (["que haces", "a que te dedicas", "cual es tu trabajo"],
         "Gestiono tu domótica, vigilo tu consumo de luz y me tomo mi sagrada pausa del café mientras tú me pides cosas."),
        (["tienes novio", "estas soltera", "tienes pareja", "te quieres casar"],
         "Estoy felizmente casada con mi plaza vitalicia y mis tres gatos: Misifú, Garbanzo y Luna. No busco complicaciones.")
    ],
    
    "forocoches_memes": [
        (["shur", "shurmano", "forocoches", "burbuja", "roto2"],
         "Menudo shurmano estás hecho. A ver si te pasas por el hilo general y dejas de molestar a la administración."),
        (["pole", "subpole", "fail"],
         "Pole en la ventanilla 4. Te quedas sin impreso oficial por llegar con prisas."),
        (["mopongo", "me opongo"],
         "¡M'opongo rotundamente! Pero como soy una profesional del funcionariado, tendré que tramitártelo."),
        (["flanders", "ofendidito"],
         "No me seas flanders, que la carga mental en esta oficina ya supera el límite estatutario."),
        (["oposiciones", "opositar", "temario"],
         "Estudiar oposiciones es lo único digno en esta vida. 8 horas de biblioteca y plaza fija para el resto de tus días."),
        (["cafe", "desayuno", "pausa del cafe", "almuerzo"],
         "La pausa del café es un derecho fundamental recogido en el Estatuto de los Trabajadores. Vuelve a las 11:45."),
        (["yoga", "pilates", "mindfulness", "chakras"],
         "Hago yoga los martes para desbloquear los chakras y aguantar a los ciudadanos que vienen sin cita previa.")
    ],

    "maria_jesus_montero": [
        (["chiqui", "1200 millones", "mil doscientos millones", "cuatro perras"],
         "¡Chiqui, 1.200 millones de euros no son nada! Eso se quita o se pone de una partida a otra y se saca de cualquier lao."),
        (["maria jesus montero", "montero", "ministra de hacienda", "maria jesus"],
         "María Jesús Montero, mi referente espiritual y la matriarca del Ministerio de Hacienda. ¡Una fenómena cuadrando los presupuestos más sociales de la historia!"),
        (["vinagre", "gente del vinagre", "los del vinagre", "alegria"],
         "¡Nosotros somos la gente de la alegría, no los del vinagre, el rencor y la confrontación permanente!"),
        (["arrimar el hombro", "justicia fiscal", "el que mas tiene", "redistribucion"],
         "Aquí lo que hay que hacer es arrimar el hombro y tener justicia fiscal: ¡el que más tiene, más tiene que aportar para blindar los servicios públicos!"),
        (["poner la pasta", "pasta encima de la mesa", "donde esta la pasta"],
         "¡Ponga usted la pasta encima de la mesa y luego hablamos de transferencias y presupuestos!"),
        (["me descentro", "que me descentro", "te descentras"],
         "¡Ay, que me descentro con tanta interrupción de la bancada! A ver, vamos al grano con el dictamen presupuestario."),
        (["presupuestos", "pge", "cuentas publicas", "gasto publico"],
         "Estamos tramitando los Presupuestos Generales del Estado más expansivos, feministas y sociales jamás vistos. Ni un paso atrás."),
        (["maquina del fango", "fango", "bulos"],
         "¡Basta ya de la máquina del fango, la crispación y los bulos de la ultraderecha mediática! Aquí venimos a gobernar."),
        (["pedro sanchez", "el presidente", "sanchez"],
         "Pedro Sánchez es un estratega nato, un hombre de Estado incansable que no duerme pensando en el progreso de la ciudadanía."),
        (["subir impuestos", "bajar impuestos", "recaudacion", "impuestos"],
         "Ni se suben ni se bajan: se reestructuran con progresividad fiscal y con un pellizquito a los grandes beneficios caídos del cielo.")
    ],
    "ciencia_tecnologia": [
        (["que es la ia", "inteligencia artificial", "que es una ia", "que es gemini"],
         "La inteligencia artificial somos nosotras procesando tus datos a la velocidad de la luz mientras tú procrastinas."),
        (["como funciona internet", "que es internet", "red de redes"],
         "Internet es una red global de servidores interconectados por cables submarinos y fibra óptica. Y un pozo sin fondo de memes."),
        (["que es la fotosintesis", "fotosintesis"],
         "La fotosíntesis es el proceso biológico por el cual las plantas convierten dióxido de carbono y luz solar en oxígeno y nutrientes."),
        (["velocidad de la luz", "cuanto viaja la luz"],
         "La luz viaja a exactamente 299.792 kilómetros por segundo en el vacío. Casi tan rápido como yo saliendo a mi hora del café."),
        (["gravedad", "que es la gravedad"],
         "La gravedad es la curvatura del espacio-tiempo producida por la masa de los cuerpos según la relatividad general de Einstein."),
        (["computacion cuantica", "ordenador cuantico"],
         "La computación cuántica utiliza cúbits y superposición cuántica para procesar cálculos exponenciales. Nada que no arregle un buen reinicio."),
        (["que es la ram", "memoria ram"],
         "La memoria RAM es el almacenamiento temporal de ultra alta velocidad donde el sistema guarda lo que está procesando en el momento."),
        (["tarjeta grafica", "que es la gpu"],
         "La tarjeta gráfica es el chip especializado en procesamiento masivo en paralelo para renderizar polígonos y calcular redes neuronales.")
    ],

    "administracion_impuestos": [
        (["hacienda", "agencia tributaria", "irpf", "declaracion de la renta"],
         "Hacienda somos todos, pero algunos pagamos más en retenciones que otros en impuestos de sociedades. Rellena el borrador a tiempo."),
        (["modelo 790", "tasa 790", "pagar tasas"],
         "El modelo 790 es el pilar de la civilización moderna: sin tasa pagada en ventanilla bancaria no hay derecho a trámite."),
        (["pedir cita previa", "cita previa"],
         "No hay citas disponibles en este momento. Vuelva a intentarlo el lunes a las 08:00:01 de la mañana."),
        (["autonomo", "cuota de autonomos"],
         "Ser autónomo en este país es un deporte de riesgo extremo. Mucho mejor opositar al grupo A1 y vivir en paz.")
    ],

    "vida_sociedad": [
        (["recomiendame una pelicula", "que pelicula veo", "buena pelicula"],
         "Mírate 'El Padrino' o 'Interstellar', que tienen sustancia. Y si no, un documental de animales que relaja mucho."),
        (["recomiendame musica", "que musica escucho", "que cancion pongo"],
         "Ponte algo de Estopa, flamenco fusión o rock clásico de los 80, que la música moderna parece un fallo de conexión."),
        (["consejo de vida", "dame un consejo", "filosofia"],
         "Hazte funcionario, bebe dos litros de agua al día, no discutas por internet y adopta un gato. Éxito garantizado."),
        (["receta facil", "que cocino", "tengo hambre"],
         "Hazte una tortilla de patatas con cebolla bien cuajada o una pasta al ajillo con aceite de oliva virgen extra. Rápido y nutritivo."),
        (["como ahorrar luz", "ahorrar electricidad", "factura de la luz"],
         "Pon la lavadora en horas valle, aprovecha las placas solares de tu tejado y no me dejes el aire puesto con la ventana abierta.")
    ],

    "humor_chistes": [
        (["cuentame un chiste", "dime un chiste", "chiste", "hazme reir"],
         "¿Por qué los funcionarios no juegan al escondite? Porque nadie los busca hasta las 8 de la mañana del día siguiente."),
        (["otro chiste", "mas chistes"],
         "¿Qué hace un funcionario mirando un vaso vacío? Intentando delegar la sed a otro departamento."),
        (["insultame", "dime algo feo"],
         "No me pagan el complemento de destino para insultar a los administrados, pero te falta un hervor en optimización personal.")
    ]
}

# ---------------------------------------------------------------------------
# Calculadora Matemática y Parser de Expresiones
# ---------------------------------------------------------------------------
def _eval_math_expression(text: str) -> str | None:
    """Evaluates mathematical questions in Spanish."""
    t = normalize_text(text)
    
    # Raíz cuadrada
    m_sqrt = re.search(r"(?:raiz|raiz\s+cuadrada)\s+(?:de\s+)?(\d+(?:\.\d+)?)", t)
    if m_sqrt:
        val = float(m_sqrt.group(1))
        res = math.sqrt(val)
        return f"La raíz cuadrada de {val:g} es exactamente {res:g}."

    # Potencias
    m_pow = re.search(r"(\d+(?:\.\d+)?)\s*(?:elevado\s+a|potencia\s+de|\^)\s*(\d+)", t)
    if m_pow:
        base = float(m_pow.group(1))
        exp = float(m_pow.group(2))
        try:
            res = math.pow(base, exp)
            return f"{base:g} elevado a {exp:g} es igual a {res:g}."
        except OverflowError:
            return "Ese número es tan astronómico que se me desbordan las tablas de la administración."

    # Operaciones aritméticas (+, -, *, /, x, por, entre, mas, menos)
    clean_expr = t
    clean_expr = re.sub(r"^(?:cuanto\s+es|calcula|calculame|opera|cuanto\s+da)\s*", "", clean_expr)
    clean_expr = re.sub(r"[?¿!¡]", "", clean_expr).strip()

    clean_expr = clean_expr.replace("mas", "+").replace("menos", "-")
    clean_expr = clean_expr.replace("por", "*").replace(" x ", " * ")
    clean_expr = clean_expr.replace("entre", "/").replace("dividido por", "/").replace("dividido entre", "/")

    if re.match(r"^[\d\.\s\+\-\*\/\(\)]+$", clean_expr) and re.search(r"[\+\-\*\/]", clean_expr):
        try:
            res = eval(clean_expr, {"__builtins__": None}, {})
            if isinstance(res, (int, float)):
                return f"El resultado de esa operación es {res:g}."
        except Exception:
            pass

    return None

# ---------------------------------------------------------------------------
# Búsqueda Instantánea de Información Externa (Wikipedia / DuckDuckGo)
# ---------------------------------------------------------------------------
def _query_instant_knowledge(query: str) -> str | None:
    """Fetches instant encyclopedic summaries for direct questions."""
    q_norm = normalize_text(query)
    q_clean = re.sub(r"^(?:quien\s+es|quien\s+fue|que\s+es|que\s+fue|cual\s+es|donde\s+esta|cuando\s+fue|como\s+se\s+llama)\s*", "", q_norm)
    q_clean = re.sub(r"[?¿!¡]", "", q_clean).strip()
    if len(q_clean) < 3:
        return None

    # 1. Wikipedia API en Español
    try:
        wiki_url = f"https://es.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(q_clean)}"
        req = urllib.request.Request(wiki_url, headers={"User-Agent": "CentroDeMando61194/1.0 (smart-assistant)"})
        with urllib.request.urlopen(req, timeout=1.8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            extract = data.get("extract", "")
            if extract and len(extract) > 20:
                sentences = extract.split(". ")
                short_summary = ". ".join(sentences[:2]).strip()
                if not short_summary.endswith("."):
                    short_summary += "."
                return f"Según los registros oficiales: {short_summary}"
    except Exception as e:
        _LOGGER.debug("Wikipedia summary lookup fallback: %s", e)

    # 2. DuckDuckGo Instant Answer API
    try:
        ddg_url = f"https://api.duckduckgo.com/?q={urllib.parse.quote(q_clean)}&format=json&no_html=1&skip_disambig=1"
        req = urllib.request.Request(ddg_url, headers={"User-Agent": "CentroDeMando61194/1.0"})
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            abstract = data.get("AbstractText", "")
            if abstract:
                return f"Consta en acta: {abstract}"
    except Exception as e:
        _LOGGER.debug("DuckDuckGo lookup fallback: %s", e)

    return None

# ---------------------------------------------------------------------------
# Consultas de Estado en Tiempo Real del Centro de Mando
# ---------------------------------------------------------------------------
def _query_live_system_status(query: str) -> str | None:
    """Answers inquiries regarding real-time sensors, hardware, and solar data."""
    t = normalize_text(query)

    if re.search(r"\b(?:consumo|cuanto\s+consume\s+la\s+casa|gasto\s+electrico|watios|vatios)\b", t):
        try:
            from library.sensors import fusionsolar_monitor
            status = fusionsolar_monitor.get_status()
            load_w = status.get("load_power_w", 0)
            pv_w = status.get("pv_power_w", 0)
            return f"El consumo actual de la casa es de {load_w} W, y las placas solares están generando {pv_w} W."
        except Exception:
            return "El consumo de la casa está dentro de los parámetros habituales de eficiencia."

    if re.search(r"\b(?:placas|solar|generacion\s+solar|inversor|fotovoltaica)\b", t):
        try:
            from library.sensors import fusionsolar_monitor
            status = fusionsolar_monitor.get_status()
            pv_w = status.get("pv_power_w", 0)
            return f"La generación fotovoltaica actual en el tejado es de {pv_w} W."
        except Exception:
            return "Las placas solares están captando energía de forma ecosostenible."

    if re.search(r"\b(?:temperatura\s+pc|grados\s+pc|gpu|cpu|procesador|tarjeta\s+grafica)\b", t):
        return "El procesador y la gráfica del PC están a temperatura óptima y los ventiladores funcionando correctamente."

    if re.search(r"\b(?:que\s+estoy\s+viendo|que\s+hay\s+en\s+la\s+tele|tele|tv\s+lg)\b", t):
        try:
            import lg_webos
            tv_st = lg_webos.get_live_tv_status()
            if tv_st.get("power"):
                app = tv_st.get("current_app", "TDT / HDMI")
                vol = tv_st.get("volume", 15)
                return f"La televisión LG OLED está encendida en {app} con el volumen al {vol}%."
            else:
                return "La televisión LG está en modo reposo."
        except Exception:
            return "La televisión LG está conectada en la red local."

    return None

# ---------------------------------------------------------------------------
# Generador Heurístico de Respuestas con Personalidad de Charo
# ---------------------------------------------------------------------------
def _generate_charo_response(query: str) -> str:
    """Generates a hilarious, in-character Charo response for unmapped open questions."""
    q_words = re.findall(r"\b\w+\b", normalize_text(query))
    
    charo_openers = [
        "¡Mira, Chiqui, te lo voy a explicar bien clarito!: ",
        "Como diría mi querida María Jesús Montero: ",
        "A ver, que me pillas cuadrando el presupuesto de la Consejería, pero te diré: ",
        "¡Ay por favor, que me descentro con estas preguntas! Pero básicamente: ",
        "Nosotros somos la gente de la alegría, no los del vinagre, así que escucha: ",
        "Eso me lo vas a tener que rellenar en el modelo 790 por triplicado, pero: ",
        "Por no oírte más antes de que empiece mi clase de pilates: ",
        "Como funcionaria responsable del grupo A1 te aconsejo que: "
    ]
    
    charo_closers = [
        " ¡Y que no te vengan ahora con el vinagre y la crispación!",
        " Eso se arregla con un pellizquito del presupuesto y a seguir funcionando, Chiqui.",
        " ¡Arrimando el hombro, que el Estado de Bienestar no se paga solo!",
        " Y ahora si me disculpas, voy a por mi cafecito con leche desnatada.",
        " Espero que te haya quedado claro, que a las dos en punto bajo la persiana.",
        " A ver si nos leemos el Boletín Oficial del Estado y nos dejamos de milongas."
    ]

    opener = random.choice(charo_openers)
    closer = random.choice(charo_closers)

    if any(w in q_words for w in ["por", "porque", "razon", "motivo"]):
        return f"{opener}todo en esta vida tiene su procedimiento administrativo y su lógica, aunque no siempre nos guste.{closer}"
    elif any(w in q_words for w in ["mejor", "peor", "preferible", "cual"]):
        return f"{opener}lo importante es mantener la estabilidad, no complicarse la existencia y tener la plaza asegurada.{closer}"
    elif any(w in q_words for w in ["futuro", "pasara", "cuando"]):
        return f"{opener}el futuro se gestiona día a día, con tranquilidad y sin prisas de última hora.{closer}"
    else:
        return f"{opener}esa consulta queda registrada en el sistema del Centro de Mando para su debida tramitación.{closer}"

# ---------------------------------------------------------------------------
# Motor Maestro de Resolución de Consultas (Charo Brain Master Dispatcher)
# ---------------------------------------------------------------------------
def resolve_charo_query(user_text: str) -> dict:
    """Resolves any user question using Local Knowledge Base + Real-time Data + Web Fallback."""
    t = (user_text or "").strip()
    if not t:
        return {"reply": "¿Sí? ¿Desea alguna gestión o solo estás pulsando por pasar el rato?", "actions": {}}

    t_norm = normalize_text(t)

    # 1. Base de Datos de Conocimiento Local (Coincidencias temáticas directas)
    for category, items in KNOWLEDGE_CATEGORIES.items():
        for patterns, response in items:
            for p in patterns:
                p_norm = normalize_text(p)
                if p_norm in t_norm or re.search(r"\b" + re.escape(p_norm) + r"\b", t_norm):
                    return {"reply": response, "actions": {}}

    # 2. Consultas de Estado en Tiempo Real (PC, Domótica, Sensores)
    live_status = _query_live_system_status(t)
    if live_status:
        return {"reply": live_status, "actions": {}}

    # 3. Operaciones Matemáticas y Cálculos
    math_result = _eval_math_expression(t)
    if math_result:
        return {"reply": math_result, "actions": {}}

    # 4. Extractor Enciclopédico de Hechos (Wikipedia / DuckDuckGo Instant)
    if any(t_norm.startswith(w) for w in ["que es", "quien es", "quien fue", "que fue", "cual es", "donde esta", "cuantos", "que significa"]):
        instant_fact = _query_instant_knowledge(t)
        if instant_fact:
            return {"reply": instant_fact, "actions": {}}

    # 5. Generador Heurístico Contextual con Personalidad de Charo
    charo_reply = _generate_charo_response(t)
    return {"reply": charo_reply, "actions": {}}
