#!/usr/bin/env python3
"""Generador de fondo ultra-moderno para el tema RoomStatus en pantallas 3.5" (320x480).
Estructura centrada con los valores principales (44°C exterior y 25°C/24°C interior) justo en el medio.
"""

# Resolve resources from the Turing project, independently of the caller directory.
from pathlib import Path as _DesignPath
import os as _design_os
_design_os.chdir(_DesignPath(__file__).resolve().parents[2])

from PIL import Image, ImageDraw, ImageFont
import math

W, H = 320, 480

# Crear lienzo con degradado radial suave oscuro
img = Image.new('RGB', (W, H), (15, 16, 26))
draw = ImageDraw.Draw(img)

# === 1. FONDO CON DEGRADADO SUAVE ===
for y in range(H):
    ratio = y / H
    r = int(17 + 8 * math.sin(ratio * math.pi))
    g = int(18 + 9 * math.sin(ratio * math.pi))
    b = int(29 + 12 * math.sin(ratio * math.pi))
    draw.line([(0, y), (W - 1, y)], fill=(r, g, b))

# === 2. FUNCIÓN PARA DIBUJAR TARJETAS REDONDEADAS CON BORDE SUTIL ===
def draw_card(draw, box, radius=8, bg_color=(22, 24, 38), border_color=(45, 50, 78)):
    x1, y1, x2, y2 = box
    draw.rounded_rectangle([x1, y1, x2, y2], radius=radius, fill=bg_color, outline=border_color, width=1)

# === 3. SECCIONES DE TARJETAS (CARDS LAYOUT) ===
# Card 1: HEADER & CLIMA EXTERIOR (Y: 6 a 132)
draw_card(draw, (8, 6, W - 8, 132), radius=10)

# Card 2: PLACAS Y ENERGÍA (Y: 138 a 236)
draw_card(draw, (8, 138, W - 8, 236), radius=10)

# Card 3: TELEMETRÍA DEL SISTEMA (CPU/GPU/RAM) (Y: 242 a 328)
draw_card(draw, (8, 242, W - 8, 328), radius=10)

# Card 4: CLIMATIZACIÓN (AIRE ACONDICIONADO) (Y: 334 a 466)
draw_card(draw, (8, 334, W - 8, 466), radius=10)

# === 4. DIVISORES VISUALES INTERNOS ===
# Card 1: Divisor horizontal para Sensación / Humedad en la parte inferior
draw.line([(16, 72), (W - 16, 72)], fill=(34, 37, 58), width=1)
draw.line([(160, 74), (160, 124)], fill=(34, 37, 58), width=1)

# Card 2: Divisores para Placas/Consumo y Excedente/Ahorro
draw.line([(160, 144), (160, 228)], fill=(34, 37, 58), width=1)
draw.line([(16, 184), (W - 16, 184)], fill=(34, 37, 58), width=1)

# Card 4: Divisores para Modo/Fan y Power W
draw.line([(16, 392), (W - 16, 392)], fill=(34, 37, 58), width=1)
draw.line([(160, 394), (160, 426)], fill=(34, 37, 58), width=1)

# Guardar la imagen de fondo
bg_path = "res/themes/RoomStatus/background.png"
img.save(bg_path, "PNG")
print(f"Fondo generado exitosamente en {bg_path}")
