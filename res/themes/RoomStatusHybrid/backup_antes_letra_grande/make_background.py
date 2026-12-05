# Genera background.png para el tema RoomStatusHybrid.
# Uso (desde la raiz del proyecto): py res/themes/RoomStatusHybrid/make_background.py
# Todo lo que no cambia (paneles, iconos del flujo de energia, carriles de barras)
# va en el fondo; los valores los pinta theme.yaml encima.
import math
import os
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.path.join(HERE, "..", "..", "fonts")
COND = ImageFont.truetype(os.path.join(FONTS, "roboto-condensed", "RobotoCondensed-Bold.ttf"), 8)

BG = (6, 8, 15)
PANEL = (12, 17, 28)
BORDER = (26, 33, 48)
TRACK = (22, 28, 42)
NODE = (14, 20, 32)
P = (168, 85, 247)
B = (59, 130, 246)
C = (0, 240, 255)
G = (16, 185, 129)
A = (245, 158, 11)
W = (240, 246, 252)

im = Image.new("RGB", (480, 320), BG)
d = ImageDraw.Draw(im)

# Cabecera
d.line([0, 25, 479, 25], fill=(20, 26, 38))


def panel(x, y, w, h, accent):
    d.rounded_rectangle([x, y, x + w, y + h], radius=7, fill=PANEL, outline=BORDER)
    d.line([x + 8, y, x + w - 8, y], fill=accent, width=2)


panel(10, 30, 148, 208, P)
panel(166, 30, 148, 208, G)
panel(322, 30, 148, 208, C)
panel(10, 246, 460, 66, C)

# --- Sistema: etiquetas dentro de los indicadores (el radial recorta el fondo, asi que van aqui)
d.text((48, 88), "CPU", font=COND, fill=P, anchor="mt")
d.text((120, 88), "GPU", font=COND, fill=B, anchor="mt")
# Carriles RAM / SSD
d.rectangle([18, 147, 149, 150], fill=TRACK)
d.rectangle([18, 170, 149, 173], fill=TRACK)
d.line([18, 180, 150, 180], fill=BORDER)
# Linea base de los graficos de red
d.line([18, 231, 81, 231], fill=BORDER)
d.line([86, 231, 149, 231], fill=BORDER)


# --- Energia: diagrama de flujo placas -> casa / red
def node(cx, cy, col):
    d.ellipse([cx - 15, cy - 15, cx + 15, cy + 15], fill=NODE, outline=col, width=2)


node(240, 64, A)  # sol
d.ellipse([235, 59, 245, 69], fill=A)
for k in range(8):
    a = math.radians(k * 45)
    d.line([240 + 8 * math.cos(a), 64 + 8 * math.sin(a), 240 + 11 * math.cos(a), 64 + 11 * math.sin(a)], fill=A)
node(198, 140, W)  # casa
d.polygon([(190, 141), (198, 133), (206, 141)], fill=W)
d.rectangle([192, 141, 204, 148], fill=W)
node(282, 140, G)  # red
d.polygon([(284, 130), (277, 141), (282, 141), (279, 150), (287, 138), (282, 138)], fill=G)


def flow(x1, y1, x2, y2, col):
    for i in range(7):
        t = i / 6
        x, y = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
        d.ellipse([x - 1.2, y - 1.2, x + 1.2, y + 1.2], fill=col)
    ang = math.atan2(y2 - y1, x2 - x1)
    d.polygon([(x2 + 4 * math.cos(ang), y2 + 4 * math.sin(ang)),
               (x2 + 4 * math.cos(ang + 2.5), y2 + 4 * math.sin(ang + 2.5)),
               (x2 + 4 * math.cos(ang - 2.5), y2 + 4 * math.sin(ang - 2.5))], fill=col)


flow(228, 103, 208, 121, A)
flow(252, 103, 272, 121, G)
d.line([176, 184, 304, 184], fill=BORDER)
d.rectangle([176, 224, 303, 228], fill=TRACK)  # carril autoconsumo

# --- Clima: linea base del grafico de temperatura y separador
d.line([330, 119, 461, 119], fill=BORDER)
d.line([330, 124, 462, 124], fill=BORDER)

# --- Reproductor: marco de la caratula y carril de progreso
d.rectangle([15, 251, 71, 307], outline=C)
d.rectangle([78, 298, 463, 300], fill=TRACK)

im.save(os.path.join(HERE, "background.png"))
print("background.png generado")
