#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Renders synthetic previews (preview.png) for RoomStatus and GamingOverlay."""

# Resolve resources from the Turing project, independently of the caller directory.
from pathlib import Path as _DesignPath
import os as _design_os
_design_os.chdir(_DesignPath(__file__).resolve().parents[2])

from PIL import Image, ImageDraw, ImageFont

def render_preview(theme_name, sample_data):
    bg_path = f"res/themes/{theme_name}/background.png"
    img = Image.open(bg_path).convert("RGBA")
    draw = ImageDraw.Draw(img)

    font_dir = "res/fonts/jetbrains-mono"
    bold_font_path = f"{font_dir}/JetBrainsMono-Bold.ttf"

    def get_font(size):
        try:
            return ImageFont.truetype(bold_font_path, size)
        except Exception:
            return ImageFont.load_default()

    for item in sample_data:
        # Handle line graph simulation if item has graph
        if "graph" in item:
            gx, gy, gw, gh = item["gx"], item["gy"], item["gw"], item["gh"]
            import random
            random.seed(42)
            pts = []
            steps = 40
            for i in range(steps):
                px = gx + int(i * (gw / (steps - 1)))
                py = gy + int(gh * 0.45 + random.uniform(-gh * 0.15, gh * 0.15))
                pts.append((px, py))
            # Draw fill polygon
            poly = [(gx, gy + gh)] + pts + [(gx + gw, gy + gh)]
            draw.polygon(poly, fill=(0, 240, 255, 35))
            draw.line(pts, fill=(0, 240, 255), width=2)
            continue

        # Handle progress bars if item is a bar
        if "bar" in item:
            bx, by, bw, bh = item["bx"], item["by"], item["bw"], item["bh"]
            bcolor = item["bcolor"]
            pct = item["pct"]
            draw.rounded_rectangle((bx, by, bx + int(bw * pct), by + bh), radius=bh//2, fill=bcolor)
            continue

        text = item["text"]
        font = get_font(item["size"])
        color = item["color"]
        x, y = item["x"], item["y"]
        anchor = item.get("anchor", "lt")
        draw.text((x, y), text, fill=color, font=font, anchor=anchor)

    out_path = f"res/themes/{theme_name}/preview.png"
    img.save(out_path, "PNG")
    print(f"Rendered: {out_path}")

room_sample = [
    {"text": "ROOMSTATUS", "x": 14, "y": 8, "size": 10, "color": (0, 240, 255), "anchor": "lt"},
    {"text": "6 sept 2026", "x": 160, "y": 8, "size": 9, "color": (139, 155, 180), "anchor": "mt"},
    {"text": "PING", "x": 236, "y": 8, "size": 9, "color": (78, 93, 120), "anchor": "lt"},
    {"text": "12ms", "x": 268, "y": 8, "size": 9, "color": (16, 185, 129), "anchor": "lt"},

    # Card 1: Exterior
    {"text": "EXTERIOR", "x": 16, "y": 34, "size": 9, "color": (0, 240, 255), "anchor": "lt"},
    {"text": "24°C", "x": 160, "y": 42, "size": 38, "color": (0, 240, 255), "anchor": "mt"},
    {"text": "SENSACIÓN", "x": 80, "y": 88, "size": 9, "color": (139, 155, 180), "anchor": "mt"},
    {"text": "23.5°C", "x": 80, "y": 102, "size": 14, "color": (0, 240, 255), "anchor": "mt"},
    {"text": "HUMEDAD", "x": 240, "y": 88, "size": 9, "color": (139, 155, 180), "anchor": "mt"},
    {"text": "55%", "x": 240, "y": 102, "size": 14, "color": (59, 130, 246), "anchor": "mt"},

    # Card 2: Solar
    {"text": "ENERGÍA SOLAR", "x": 16, "y": 138, "size": 9, "color": (16, 185, 129), "anchor": "lt"},
    {"text": "PLACAS", "x": 80, "y": 154, "size": 9, "color": (139, 155, 180), "anchor": "mt"},
    {"text": "3.85 kW", "x": 80, "y": 168, "size": 16, "color": (245, 158, 11), "anchor": "mt"},
    {"text": "CONSUMO CASA", "x": 240, "y": 154, "size": 9, "color": (139, 155, 180), "anchor": "mt"},
    {"text": "0.92 kW", "x": 240, "y": 168, "size": 16, "color": (16, 185, 129), "anchor": "mt"},
    {"text": "AHORRO / BALANCE", "x": 80, "y": 198, "size": 9, "color": (139, 155, 180), "anchor": "mt"},
    {"text": "+2.93 kW", "x": 80, "y": 212, "size": 14, "color": (16, 185, 129), "anchor": "mt"},
    {"text": "GENERADO HOY", "x": 240, "y": 198, "size": 9, "color": (139, 155, 180), "anchor": "mt"},
    {"text": "24.6 kWh", "x": 240, "y": 212, "size": 14, "color": (240, 246, 252), "anchor": "mt"},

    # Card 3: Hardware
    {"text": "SISTEMA & HARDWARE", "x": 16, "y": 256, "size": 9, "color": (168, 85, 247), "anchor": "lt"},
    {"text": "CPU", "x": 18, "y": 274, "size": 11, "color": (139, 155, 180), "anchor": "lt"},
    {"text": "28%", "x": 52, "y": 274, "size": 11, "color": (240, 246, 252), "anchor": "lt"},
    {"text": "48°C", "x": 100, "y": 274, "size": 11, "color": (240, 246, 252), "anchor": "lt"},
    {"bar": True, "bx": 178, "by": 280, "bw": 120, "bh": 6, "bcolor": (168, 85, 247), "pct": 0.28},

    {"text": "GPU", "x": 18, "y": 298, "size": 11, "color": (139, 155, 180), "anchor": "lt"},
    {"text": "14%", "x": 52, "y": 298, "size": 11, "color": (240, 246, 252), "anchor": "lt"},
    {"text": "42°C", "x": 100, "y": 298, "size": 11, "color": (240, 246, 252), "anchor": "lt"},
    {"bar": True, "bx": 178, "by": 304, "bw": 120, "bh": 6, "bcolor": (16, 185, 129), "pct": 0.14},

    {"text": "RAM", "x": 18, "y": 322, "size": 11, "color": (139, 155, 180), "anchor": "lt"},
    {"text": "45%", "x": 52, "y": 322, "size": 11, "color": (240, 246, 252), "anchor": "lt"},
    {"bar": True, "bx": 178, "by": 328, "bw": 120, "bh": 6, "bcolor": (0, 240, 255), "pct": 0.45},

    # Card 4: Clima Midea
    {"text": "CLIMATIZACIÓN MIDEA", "x": 16, "y": 358, "size": 9, "color": (59, 130, 246), "anchor": "lt"},
    {"text": "22°C", "x": 160, "y": 366, "size": 34, "color": (0, 240, 255), "anchor": "mt"},
    {"text": "MODO", "x": 80, "y": 404, "size": 9, "color": (139, 155, 180), "anchor": "mt"},
    {"text": "FRÍO", "x": 80, "y": 418, "size": 13, "color": (0, 240, 255), "anchor": "mt"},
    {"text": "VENTILADOR", "x": 240, "y": 404, "size": 9, "color": (139, 155, 180), "anchor": "mt"},
    {"text": "AUTO", "x": 240, "y": 418, "size": 13, "color": (139, 155, 180), "anchor": "mt"},
    {"text": "POTENCIA", "x": 80, "y": 436, "size": 9, "color": (139, 155, 180), "anchor": "mt"},
    {"text": "450 W", "x": 80, "y": 450, "size": 13, "color": (245, 158, 11), "anchor": "mt"},
    {"text": "CONSUMO HOY", "x": 240, "y": 436, "size": 9, "color": (139, 155, 180), "anchor": "mt"},
    {"text": "1.8 kWh", "x": 240, "y": 450, "size": 13, "color": (240, 246, 252), "anchor": "mt"},

    # Footer
    {"text": "▶ Daft Punk - Giorgio by Moroder", "x": 18, "y": 467, "size": 9, "color": (0, 240, 255), "anchor": "lt"},
    {"text": "01:45 / 09:04", "x": 302, "y": 467, "size": 8, "color": (139, 155, 180), "anchor": "rt"},
]

game_sample = [
    # Card 1: Gaming Engine & Frametime
    {"text": "GAME HUD", "x": 14, "y": 12, "size": 9, "color": (0, 240, 255), "anchor": "lt"},
    {"text": "PING", "x": 235, "y": 12, "size": 9, "color": (78, 93, 120), "anchor": "lt"},
    {"text": "8ms", "x": 268, "y": 12, "size": 10, "color": (16, 185, 129), "anchor": "lt"},

    # FPS + Sub label
    {"text": "144", "x": 80, "y": 22, "size": 36, "color": (0, 240, 255), "anchor": "mt"},
    {"text": "FPS ACTUAL", "x": 80, "y": 54, "size": 8, "color": (139, 155, 180), "anchor": "mt"},

    # Frametime + 1% Low
    {"text": "TIEMPO", "x": 230, "y": 23, "size": 7, "color": (78, 93, 120), "anchor": "mt"},
    {"text": "6.9 ms", "x": 230, "y": 33, "size": 11, "color": (16, 185, 129), "anchor": "mt"},
    {"text": "1% LOW", "x": 230, "y": 45, "size": 7, "color": (78, 93, 120), "anchor": "mt"},
    {"text": "118 FPS", "x": 230, "y": 55, "size": 11, "color": (245, 158, 11), "anchor": "mt"},

    # Line Graph Simulation
    {"graph": True, "gx": 20, "gy": 70, "gw": 280, "gh": 44},

    # Card 2: GPU Telemetry
    {"text": "GPU TELEMETRY", "x": 14, "y": 136, "size": 10, "color": (16, 185, 129), "anchor": "lt"},
    {"text": "PWR", "x": 232, "y": 136, "size": 9, "color": (78, 93, 120), "anchor": "lt"},
    {"text": "285 W", "x": 285, "y": 136, "size": 11, "color": (245, 158, 11), "anchor": "mt"},

    {"text": "98%", "x": 58, "y": 152, "size": 18, "color": (16, 185, 129), "anchor": "mt"},
    {"text": "CARGA", "x": 58, "y": 174, "size": 9, "color": (139, 155, 180), "anchor": "mt"},

    {"text": "64°C", "x": 160, "y": 152, "size": 18, "color": (240, 246, 252), "anchor": "mt"},
    {"text": "TEMP", "x": 160, "y": 174, "size": 9, "color": (139, 155, 180), "anchor": "mt"},

    {"text": "11.2/16.0GB", "x": 262, "y": 154, "size": 11, "color": (0, 240, 255), "anchor": "mt"},
    {"text": "VRAM USADA", "x": 262, "y": 174, "size": 9, "color": (139, 155, 180), "anchor": "mt"},

    {"bar": True, "bx": 18, "by": 214, "bw": 284, "bh": 8, "bcolor": (16, 185, 129), "pct": 0.70},

    # Card 3: CPU Telemetry
    {"text": "CPU TELEMETRY", "x": 14, "y": 240, "size": 10, "color": (168, 85, 247), "anchor": "lt"},
    {"text": "PWR", "x": 232, "y": 240, "size": 9, "color": (78, 93, 120), "anchor": "lt"},
    {"text": "65 W", "x": 285, "y": 240, "size": 11, "color": (245, 158, 11), "anchor": "mt"},

    {"text": "42%", "x": 58, "y": 256, "size": 18, "color": (168, 85, 247), "anchor": "mt"},
    {"text": "USO", "x": 58, "y": 278, "size": 9, "color": (139, 155, 180), "anchor": "mt"},

    {"text": "58°C", "x": 160, "y": 256, "size": 18, "color": (240, 246, 252), "anchor": "mt"},
    {"text": "TEMP", "x": 160, "y": 278, "size": 9, "color": (139, 155, 180), "anchor": "mt"},

    {"text": "4.85 GHz", "x": 262, "y": 258, "size": 13, "color": (0, 240, 255), "anchor": "mt"},
    {"text": "RELOJ", "x": 262, "y": 278, "size": 9, "color": (139, 155, 180), "anchor": "mt"},

    {"bar": True, "bx": 18, "by": 318, "bw": 284, "bh": 8, "bcolor": (168, 85, 247), "pct": 0.42},

    # Card 4: Sistema, Red & Media
    {"text": "SISTEMA & RED", "x": 14, "y": 344, "size": 10, "color": (245, 158, 11), "anchor": "lt"},
    {"text": "22:45:00", "x": 304, "y": 344, "size": 11, "color": (0, 240, 255), "anchor": "rt"},

    {"text": "RAM", "x": 18, "y": 359, "size": 9, "color": (139, 155, 180), "anchor": "lt"},
    {"text": "22.5/61.0 GB (37%)", "x": 304, "y": 358, "size": 9, "color": (245, 158, 11), "anchor": "rt"},
    {"bar": True, "bx": 18, "by": 372, "bw": 284, "bh": 8, "bcolor": (245, 158, 11), "pct": 0.37},

    {"text": "DESCARGA", "x": 18, "y": 393, "size": 8, "color": (78, 93, 120), "anchor": "lt"},
    {"text": "112.5 MB/s", "x": 18, "y": 406, "size": 12, "color": (16, 185, 129), "anchor": "lt"},

    {"text": "SUBIDA", "x": 172, "y": 393, "size": 8, "color": (78, 93, 120), "anchor": "lt"},
    {"text": "14.2 MB/s", "x": 172, "y": 406, "size": 12, "color": (244, 63, 94), "anchor": "lt"},

    {"text": "▶ Cyberpunk 2077 - Rebel Path", "x": 18, "y": 436, "size": 10, "color": (0, 240, 255), "anchor": "lt"},
    {"text": "02:15 / 04:30", "x": 18, "y": 452, "size": 8, "color": (139, 155, 180), "anchor": "lt"},
    {"text": "4d 18h 22m", "x": 304, "y": 452, "size": 8, "color": (139, 155, 180), "anchor": "rt"},
]

if __name__ == "__main__":
    render_preview("RoomStatus", room_sample)
    render_preview("GamingOverlay", game_sample)
