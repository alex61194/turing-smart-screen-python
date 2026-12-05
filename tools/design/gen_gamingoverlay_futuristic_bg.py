#!/usr/bin/env python3
"""Generador de fondo de última generación (Next-Gen Cyberpunk HUD v9) para el tema GamingOverlay en 320x480."""

# Resolve resources from the Turing project, independently of the caller directory.
from pathlib import Path as _DesignPath
import os as _design_os
_design_os.chdir(_DesignPath(__file__).resolve().parents[2])

from PIL import Image, ImageDraw
import math

W, H = 320, 480

img = Image.new('RGB', (W, H), (10, 12, 20))
draw = ImageDraw.Draw(img)

# 1. Fondo con degradado atmosférico cibernético
for y in range(H):
    ratio = y / H
    r = int(12 + 10 * math.sin(ratio * math.pi))
    g = int(14 + 11 * math.sin(ratio * math.pi))
    b = int(24 + 18 * math.sin(ratio * math.pi))
    draw.line([(0, y), (W - 1, y)], fill=(r, g, b))

# 2. Función para dibujar tarjetas glassmorphism con acento neón
def draw_glass_card(draw, box, accent_color, radius=8, bg_color=(18, 20, 32), border_color=(42, 48, 74)):
    x1, y1, x2, y2 = box
    draw.rounded_rectangle([x1, y1, x2, y2], radius=radius, fill=bg_color, outline=border_color, width=1)
    draw.line([(x1 + radius, y1 + 1), (x2 - radius, y1 + 1)], fill=accent_color, width=2)

# Card 1: FPS ENGINE & FRAMETIME (Y: 6 a 120)
draw_glass_card(draw, (6, 6, W - 6, 120), accent_color=(139, 233, 253), radius=8, bg_color=(16, 18, 28), border_color=(50, 60, 92))

# Card 2: GPU TELEMETRY (Y: 126 a 226)
draw_glass_card(draw, (6, 126, W - 6, 226), accent_color=(80, 250, 123))
# Divisores verticales para 3 columnas (Carga, Temp, W)
draw.line([(108, 142), (108, 178)], fill=(32, 38, 58), width=1)
draw.line([(212, 142), (212, 178)], fill=(32, 38, 58), width=1)
# Track de VRAM
draw.rounded_rectangle([(20, 205), (300, 215)], radius=5, fill=(12, 14, 24), outline=(40, 46, 70), width=1)

# Card 3: CPU TELEMETRY (Y: 232 a 332)
draw_glass_card(draw, (6, 232, W - 6, 332), accent_color=(189, 147, 249))
# Divisores verticales para 3 columnas (Uso, Temp, Reloj)
draw.line([(108, 248), (108, 284)], fill=(32, 38, 58), width=1)
draw.line([(212, 248), (212, 284)], fill=(32, 38, 58), width=1)
# Track de CPU
draw.rounded_rectangle([(20, 310), (300, 320)], radius=5, fill=(12, 14, 24), outline=(40, 46, 70), width=1)

# Card 4: SYSTEM & NETWORK (Y: 338 a 472)
draw_glass_card(draw, (6, 338, W - 6, 472), accent_color=(241, 250, 140))
# Track de RAM
draw.rounded_rectangle([(20, 395), (300, 405)], radius=5, fill=(12, 14, 24), outline=(40, 46, 70), width=1)
# Divisor horizontal red
draw.line([(14, 412), (W - 14, 412)], fill=(32, 38, 58), width=1)

# Guardar background.png
bg_path = "res/themes/GamingOverlay/background.png"
img.save(bg_path, "PNG")
print(f"Fondo Next-Gen Cyberpunk HUD generado exitosamente en {bg_path}")
