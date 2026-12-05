# Genera background.png para el tema GamingOverlayPro.
# Uso (desde la raiz del proyecto): py res/themes/GamingOverlayPro/make_background.py
# Paneles, separadores, lineas base de los graficos y las referencias de frametime van en el fondo;
# los valores los pinta theme.yaml encima.
import os
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.path.join(HERE, "..", "..", "fonts")
TINY = ImageFont.truetype(os.path.join(FONTS, "roboto-condensed", "RobotoCondensed-Bold.ttf"), 7)

# Lineas de referencia del grafico de frametime: (FPS objetivo, color). Cambia o anade las de tu monitor.
FRAMETIME_TARGETS = [(60, (120, 90, 30)), (144, (40, 70, 90))]
FT_GRAPH = (172, 192, 136, 38)   # x, y, ancho, alto: debe coincidir con GamingFrametimeGraph en theme.yaml
FT_MAX_MS = 40                   # debe coincidir con MAX_VALUE del grafico

BG = (6, 8, 15)
PANEL = (12, 17, 28)
BORDER = (26, 33, 48)
LINE = (20, 26, 40)
G = (16, 185, 129)
C = (0, 240, 255)
P = (168, 85, 247)
SL = (51, 65, 85)
L = (100, 116, 139)

im = Image.new("RGB", (480, 320), BG)
d = ImageDraw.Draw(im)
d.line([0, 25, 479, 25], fill=(20, 26, 38))


def panel(x, y, w, h, accent):
    d.rounded_rectangle([x, y, x + w, y + h], radius=7, fill=PANEL, outline=BORDER)
    d.line([x + 8, y, x + w - 8, y], fill=accent, width=2)


panel(10, 30, 148, 208, G)
panel(166, 30, 148, 208, C)
panel(322, 30, 148, 208, P)
panel(10, 246, 460, 66, SL)

# GPU / CPU: linea base del historial de carga y separadores de filas
for x0 in (18, 330):
    d.line([x0, 89, x0 + 131, 89], fill=BORDER)
    for y in (118, 144, 170, 196):
        d.line([x0, y, x0 + 131, y], fill=LINE)

# FPS: rejilla 2x2 y grafico de frametime
d.line([176, 116, 304, 116], fill=BORDER)
d.line([176, 150, 304, 150], fill=LINE)
d.line([176, 184, 304, 184], fill=BORDER)
d.line([240, 120, 240, 180], fill=LINE)
gx, gy, gw, gh = FT_GRAPH
for fps, col in FRAMETIME_TARGETS:
    ms = 1000.0 / fps
    y = round(gy + gh - ms / FT_MAX_MS * gh)
    for x in range(gx, gx + gw, 4):
        d.line([x, y, x + 1, y], fill=col)
    d.text((gx + gw - 1, y - 1), str(fps), font=TINY, fill=col, anchor="rb")
d.line([gx, gy + gh, gx + gw - 1, gy + gh], fill=BORDER)

# Barra inferior: separadores de columnas y carriles de RAM / disco
for x in (125, 245, 355):
    d.line([x, 254, x, 304], fill=LINE)
d.rectangle([18, 273, 116, 277], fill=(22, 28, 42))
d.rectangle([136, 273, 236, 277], fill=(22, 28, 42))

im.save(os.path.join(HERE, "background.png"))
print("background.png generado")
