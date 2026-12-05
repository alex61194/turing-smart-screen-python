#!/usr/bin/env python3
"""Generador de fondo de última generación (Next-Gen Sci-Fi Glass UI) para el tema RoomStatus en pantallas 3.5" (320x480).
Estética: Dark Obsidian Glassmorphism con tarjetas con acentos neón, rieles de progreso para CPU/GPU/RAM e indicadores visuales de flujo.
"""

# Resolve resources from the Turing project, independently of the caller directory.
from pathlib import Path as _DesignPath
import os as _design_os
_design_os.chdir(_DesignPath(__file__).resolve().parents[2])

from PIL import Image, ImageDraw, ImageFont
import math

W, H = 320, 480

img = Image.new('RGB', (W, H), (12, 13, 22))
draw = ImageDraw.Draw(img)

# === 1. FONDO CON DEGRADADO ATMOSFÉRICO ===
for y in range(H):
    ratio = y / H
    r = int(14 + 10 * math.sin(ratio * math.pi))
    g = int(15 + 11 * math.sin(ratio * math.pi))
    b = int(24 + 16 * math.sin(ratio * math.pi))
    draw.line([(0, y), (W - 1, y)], fill=(r, g, b))

# === 2. BARRA DE ESTADO SUPERIOR (TIME & HEADER) ===
draw.rectangle([(0, 0), (W - 1, 26)], fill=(18, 20, 32))
draw.line([(0, 26), (W - 1, 26)], fill=(40, 45, 68), width=1)

# === 3. FUNCIÓN PARA DIBUJAR TARJETAS CON ACENTO NEÓN Y ENCABEZADOS ===
def draw_neon_card(draw, box, accent_color, radius=8, bg_color=(20, 22, 36), border_color=(42, 47, 72)):
    x1, y1, x2, y2 = box
    # Fondo y borde de tarjeta
    draw.rounded_rectangle([x1, y1, x2, y2], radius=radius, fill=bg_color, outline=border_color, width=1)
    # Barra de acento neón superior
    draw.line([(x1 + radius, y1 + 1), (x2 - radius, y1 + 1)], fill=accent_color, width=2)

# === 4. TARJETAS PRINCIPALES (BENTO LAYOUT) ===
# Card 1: EXTERIOR & CLIMA (Y: 32 a 132)
draw_neon_card(draw, (6, 32, W - 6, 132), accent_color=(139, 233, 253))  # Accent Cyan

# Card 2: ENERGÍA SOLAR & RED (Y: 138 a 244)
draw_neon_card(draw, (6, 138, W - 6, 244), accent_color=(241, 250, 140))  # Accent Gold

# Card 3: HARDWARE TELEMETRÍA (Y: 250 a 344)
draw_neon_card(draw, (6, 250, W - 6, 344), accent_color=(189, 147, 249))  # Accent Purple

# Card 4: CLIMATIZACIÓN HABITACIÓN (Y: 350 a 474)
draw_neon_card(draw, (6, 350, W - 6, 474), accent_color=(80, 250, 123))   # Accent Mint Green

# === 5. DIVISORES Y RIELES DE PROGRESO DE HARDWARE ===
# Card 1: Divisor horizontal para Sensación / Humedad
draw.line([(14, 88), (W - 14, 88)], fill=(32, 36, 56), width=1)
draw.line([(160, 90), (160, 126)], fill=(32, 36, 56), width=1)

# Card 2: Divisores para Placas/Consumo y Excedente/Ahorro
draw.line([(160, 144), (160, 238)], fill=(32, 36, 56), width=1)
draw.line([(14, 192), (W - 14, 192)], fill=(32, 36, 56), width=1)

# Card 3: Rieles de fondo para barras de progreso (CPU, GPU, RAM)
# CPU Progress Bar Track (X: 180 a 304, Y: 270)
draw.rounded_rectangle([(180, 270), (304, 278)], radius=4, fill=(12, 14, 24), outline=(40, 44, 68), width=1)
# GPU Progress Bar Track (X: 180 a 304, Y: 294)
draw.rounded_rectangle([(180, 294), (304, 302)], radius=4, fill=(12, 14, 24), outline=(40, 44, 68), width=1)
# RAM Progress Bar Track (X: 180 a 304, Y: 318)
draw.rounded_rectangle([(180, 318), (304, 326)], radius=4, fill=(12, 14, 24), outline=(40, 44, 68), width=1)

# Card 4: Divisores para Modo/Fan y Power/Consumo
draw.line([(14, 404), (W - 14, 404)], fill=(32, 36, 56), width=1)
draw.line([(160, 408), (160, 470)], fill=(32, 36, 56), width=1)

# Guardar la imagen de fondo
bg_path = "res/themes/RoomStatus/background.png"
img.save(bg_path, "PNG")
print(f"Fondo Sci-Fi Glass generado exitosamente en {bg_path}")
