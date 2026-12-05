# Genera background.png para el tema RoomStatusHybrid (version de letra grande, sin red).
# Uso (desde la raiz del proyecto): py res/themes/RoomStatusHybrid/make_background.py
import math
import os
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.environ.get("TURING_FONTS", os.path.join(HERE, "..", "..", "fonts"))
COND9 = ImageFont.truetype(os.path.join(FONTS, "roboto-condensed", "RobotoCondensed-Bold.ttf"), 9)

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
d.line([0, 25, 479, 25], fill=(20, 26, 38))


def panel(x, y, w, h, accent):
    d.rounded_rectangle([x, y, x + w, y + h], radius=7, fill=PANEL, outline=BORDER)
    d.line([x + 8, y, x + w - 8, y], fill=accent, width=2)


panel(10, 30, 148, 208, P)
panel(166, 30, 148, 208, G)
panel(322, 30, 148, 208, C)
panel(10, 246, 460, 66, C)

# --- Sistema: etiquetas dentro de los indicadores (el radial recorta el fondo, asi que van aqui)
d.text((47, 91), "CPU", font=COND9, fill=P, anchor="mt")
d.text((121, 91), "GPU", font=COND9, fill=B, anchor="mt")
d.line([18, 135, 150, 135], fill=BORDER)
# Carriles RAM / SSD
d.rectangle([18, 160, 149, 165], fill=TRACK)
d.line([18, 185, 150, 185], fill=(20, 26, 40))
d.rectangle([18, 208, 149, 213], fill=TRACK)


# --- Energia: diagrama de flujo placas -> casa / red
def node(cx, cy, col):
    d.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill=NODE, outline=col, width=2)


node(240, 63, A)  # sol
d.ellipse([235, 58, 245, 68], fill=A)
for k in range(8):
    a = math.radians(k * 45)
    d.line([240 + 8 * math.cos(a), 63 + 8 * math.sin(a), 240 + 11 * math.cos(a), 63 + 11 * math.sin(a)], fill=A)
node(198, 137, W)  # casa
d.polygon([(190, 138), (198, 130), (206, 138)], fill=W)
d.rectangle([192, 138, 204, 145], fill=W)
node(282, 137, G)  # red
d.polygon([(284, 127), (277, 138), (282, 138), (279, 147), (287, 135), (282, 135)], fill=G)


def flow(x1, y1, x2, y2, col):
    for i in range(6):
        t = i / 5
        x, y = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
        d.ellipse([x - 1.2, y - 1.2, x + 1.2, y + 1.2], fill=col)
    ang = math.atan2(y2 - y1, x2 - x1)
    d.polygon([(x2 + 4 * math.cos(ang), y2 + 4 * math.sin(ang)),
               (x2 + 4 * math.cos(ang + 2.5), y2 + 4 * math.sin(ang + 2.5)),
               (x2 + 4 * math.cos(ang - 2.5), y2 + 4 * math.sin(ang - 2.5))], fill=col)


flow(226, 106, 210, 119, A)
flow(254, 106, 270, 119, G)
d.line([176, 190, 304, 190], fill=BORDER)

# --- Clima: separador bajo la temperatura
d.line([330, 115, 462, 115], fill=BORDER)

# --- Reproductor: marco de la caratula y carril de progreso
d.rectangle([15, 251, 71, 307], outline=C)
d.rectangle([78, 297, 463, 300], fill=TRACK)

im.save(os.path.join(HERE, "background.png"))
print("background.png generado")
