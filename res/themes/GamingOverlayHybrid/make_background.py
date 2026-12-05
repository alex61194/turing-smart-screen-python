# Genera background.png para el tema GamingOverlayHybrid (480x320): estilo "acabado visual" de
# RoomStatusHybrid aplicado al overlay de juego, con letra grande.
# Uso (desde la raiz del proyecto): py res/themes/GamingOverlayHybrid/make_background.py
# Las formas se dibujan a 4x y se reducen (bordes suaves); los textos fijos se dibujan a 1x (nitidos).
# Todas las etiquetas fijas van aqui: theme.yaml solo pinta valores.
import math
import os
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.environ.get("TURING_FONTS", os.path.join(HERE, "..", "..", "fonts"))


def font(rel, size):
    return ImageFont.truetype(os.path.join(FONTS, rel), size)


COND = "roboto-condensed/RobotoCondensed-Bold.ttf"
MONO = "jetbrains-mono/JetBrainsMono-Bold.ttf"
F8, F10, F11, F12 = font(COND, 8), font(COND, 10), font(COND, 11), font(COND, 12)
M13 = font(MONO, 13)

# Nombres de tu hardware (cabeceras de panel)
GPU_NAME = "GPU · RTX 4070"
CPU_NAME = "CPU · i7-12700K"

# Lineas de referencia del grafico de frametime: (FPS objetivo, color)
FRAMETIME_TARGETS = [(60, (150, 110, 40)), (144, (40, 90, 110))]
FT_GRAPH = (174, 190, 116, 42)   # x, y, ancho, alto: = GamingFrametimeGraph en theme.yaml
FT_MAX_MS = 40                   # = MAX_VALUE del grafico

W_, H_ = 480, 320
S = 4

BG = (6, 8, 15)
PANEL = (11, 16, 27)
HEAD = (16, 22, 36)
BORDER = (28, 36, 54)
SEP = (22, 29, 44)
TRACK = (24, 30, 46)
DIM = (148, 163, 184)
MUTED = (139, 155, 180)
SLATE = (71, 85, 105)
V = (168, 85, 247)     # CPU
VL = (167, 139, 250)   # RAM
BL = (96, 165, 250)    # SSD
C = (0, 240, 255)      # FPS
G = (16, 185, 129)     # GPU
A = (245, 158, 11)     # potencia


def mix(c1, c2, t):
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2))


hi = Image.new("RGB", (W_ * S, H_ * S), BG)
d = ImageDraw.Draw(hi)


def box(x0, y0, x1, y1):
    return [x0 * S, y0 * S, x1 * S + S - 1, y1 * S + S - 1]


def rect(x0, y0, x1, y1, fill):
    d.rectangle(box(x0, y0, x1, y1), fill=fill)


def rrect(x0, y0, x1, y1, r, fill=None, outline=None, width=1):
    d.rounded_rectangle(box(x0, y0, x1, y1), radius=r * S, fill=fill, outline=outline, width=width * S)


def P(x, y):
    return ((x + 0.5) * S, (y + 0.5) * S)


def circle(cx, cy, r, fill=None, outline=None, width=1):
    X, Y = P(cx, cy)
    d.ellipse([X - r * S, Y - r * S, X + r * S, Y + r * S], fill=fill, outline=outline, width=int(width * S))


def seg(x0, y0, x1, y1, col, w=1.0):
    d.line([P(x0, y0), P(x1, y1)], fill=col, width=max(1, int(w * S)))


def poly(pts, col):
    d.polygon([P(x, y) for x, y in pts], fill=col)


def hgrad(x0, x1, y, c_mid, c_end, h=1):
    n = x1 - x0
    for i in range(n + 1):
        t = abs(i - n / 2) / (n / 2)
        rect(x0 + i, y, x0 + i, y + h - 1, mix(c_mid, c_end, t ** 2.2))


def dotted(x0, x1, y, col=SEP, step=3):
    for x in range(x0, x1 + 1, step):
        rect(x, y, x, y, col)


# ------------------------------------------------------------------ cabecera
for y in range(26):
    rect(0, y, W_ - 1, y, mix((12, 17, 29), BG, y / 25))
hgrad(0, 479, 25, (24, 60, 78), (16, 21, 32))
# mando de juego
rrect(8, 8, 22, 17, 4, fill=C)
rect(11, 12, 13, 12, BG)
rect(12, 11, 12, 13, BG)
circle(18, 11, 0.9, fill=BG)
circle(19.5, 13.5, 0.9, fill=BG)
for x in (258, 352):
    rect(x, 8, x, 17, SEP)
# indicador de cuello de botella: mini velocimetro
X, Y = P(270, 15)
d.arc([X - 6 * S, Y - 6 * S, X + 6 * S, Y + 6 * S], 180, 360, fill=A, width=int(1.6 * S))
seg(270, 15, 274, 11, A, 1.3)
circle(270, 15, 1.2, fill=A)
# ping: barras de senal
for i, hgt in enumerate((3, 6, 9)):
    rrect(358 + i * 4, 17 - hgt, 360 + i * 4, 17, 0.5, fill=G)


# ------------------------------------------------------------------ paneles
def panel(x0, y0, x1, y1, accent, head=True):
    rrect(x0, y0, x1, y1, 7, fill=PANEL, outline=BORDER)
    if head:
        for i, y in enumerate(range(y0 + 1, y0 + 19)):
            inset = 6 if i < 2 else (3 if i < 5 else 1)
            rect(x0 + inset, y, x1 - inset, y, mix(HEAD, PANEL, i / 18))
        rect(x0 + 8, y0 + 19, x1 - 8, y0 + 19, SEP)
    hgrad(x0 + 8, x1 - 8, y0, accent, mix(accent, PANEL, 0.75), h=2)


panel(10, 30, 158, 238, G)
panel(166, 30, 314, 238, C)
panel(322, 30, 470, 238, V)
panel(10, 246, 470, 312, SLATE, head=False)


# ------------------------------------------------------------------ iconos
def ico_bolt(x, y, col):
    poly([(x + 4, y), (x, y + 6), (x + 3, y + 6), (x + 2, y + 10), (x + 6, y + 4), (x + 3, y + 4)], col)


def ico_chip(x, y, col):
    rrect(x + 2, y + 2, x + 8, y + 8, 1, outline=col)
    rect(x + 4, y + 4, x + 6, y + 6, col)
    for k in (3, 5, 7):
        rect(x + k, y, x + k, y + 1, col)
        rect(x + k, y + 9, x + k, y + 10, col)
        rect(x, y + k, x + 1, y + k, col)
        rect(x + 9, y + k, x + 10, y + k, col)


def ico_ssd(x, y, col):
    rrect(x, y, x + 11, y + 8, 2, outline=col)
    rect(x + 3, y + 3, x + 7, y + 3, col)
    rect(x + 3, y + 5, x + 5, y + 5, col)
    circle(x + 9, y + 6, 0.9, fill=col)


def ico_thermo(x, y, col):
    rrect(x + 2, y, x + 4, y + 9, 1, outline=col)
    circle(x + 3, y + 11, 2.6, fill=col)
    rect(x + 3, y + 5, x + 3, y + 10, col)


def ico_fan(cx, cy, col):
    for k in range(3):
        a = math.radians(k * 120 - 90)
        pts = [(cx + 1.4 * math.cos(a - 0.9), cy + 1.4 * math.sin(a - 0.9))]
        for j in range(9):
            u = a - 0.55 + j * 0.12
            pts.append((cx + 5.3 * math.cos(u), cy + 5.3 * math.sin(u)))
        pts.append((cx + 1.4 * math.cos(a + 1.3), cy + 1.4 * math.sin(a + 1.3)))
        poly(pts, col)
    circle(cx, cy, 2.2, fill=PANEL)
    circle(cx, cy, 1.2, fill=col)


def ico_clock(cx, cy, col):
    circle(cx, cy, 5, outline=col, width=1.2)
    seg(cx, cy, cx, cy - 3, col, 1.1)
    seg(cx, cy, cx + 2.5, cy + 1, col, 1.1)


def ico_core(x, y, col):  # nucleo destacado: 2x2 con uno relleno
    for i in (0, 1):
        for j in (0, 1):
            if i == 1 and j == 0:
                rrect(x + i * 6, y + j * 6, x + i * 6 + 4, y + j * 6 + 4, 1, fill=col)
            else:
                rrect(x + i * 6, y + j * 6, x + i * 6 + 4, y + j * 6 + 4, 1, outline=col)


def ico_plug(x, y, col):  # enchufe: PC total
    rect(x + 3, y, x + 3, y + 3, col)
    rect(x + 7, y, x + 7, y + 3, col)
    rrect(x + 1, y + 3, x + 9, y + 7, 2, fill=col)
    rect(x + 5, y + 7, x + 5, y + 10, col)


def ico_vram(x, y, col):  # modulo de memoria
    rrect(x, y + 2, x + 11, y + 7, 1, outline=col)
    for k in (2, 5, 8):
        rect(x + k, y + 4, x + k + 1, y + 5, col)
    for k in range(1, 11, 2):
        rect(x + k, y + 8, x + k, y + 9, col)


def ico_arrow(cx, cy, col, up):
    s = -1 if up else 1
    seg(cx, cy - 4 * s, cx, cy + 3 * s, col, 1.4)
    poly([(cx - 3.5, cy + 1 * s), (cx + 3.5, cy + 1 * s), (cx, cy + 5 * s)], col)


def ico_timer(cx, cy, col):
    circle(cx, cy + 1, 5, outline=col, width=1.2)
    rect(cx - 1, cy - 6, cx + 1, cy - 5, col)
    seg(cx, cy + 1, cx, cy - 2, col, 1.1)


# ------------------------------------------------------------------ GPU / CPU
# Coordenadas compartidas con theme.yaml (ver gen en el comentario de cabecera del yaml)
ROWS = [108, 134, 160, 186, 212]   # filas de 26 px; linea base = fila + 19
GRAPH_Y, GRAPH_H = 84, 18
for x0, col, icons in ((18, G, ("thermo", "vram", "clock", "bolt", "fan")),
                       (330, V, ("thermo", "clock", "bolt", "core", "plug"))):
    x1 = x0 + 132
    # area del historial de carga: base y rejilla tenue al 50 %
    rect(x0, GRAPH_Y + GRAPH_H, x1 - 1, GRAPH_Y + GRAPH_H, BORDER)
    dotted(x0, x1 - 1, GRAPH_Y + GRAPH_H // 2, (18, 24, 37), 4)
    for y in ROWS:
        dotted(x0, x1, y - 2)
    for y, ic in zip(ROWS, icons):
        cy = y + 13
        if ic == "thermo":
            ico_thermo(x0 + 2, cy - 7, col)
        elif ic == "vram":
            ico_vram(x0, cy - 5, col)
        elif ic == "clock":
            ico_clock(x0 + 5, cy, MUTED)
        elif ic == "bolt":
            ico_bolt(x0 + 2, cy - 5, A)
        elif ic == "fan":
            ico_fan(x0 + 5, cy, MUTED)
        elif ic == "core":
            ico_core(x0, cy - 5, col)
        elif ic == "plug":
            ico_plug(x0, cy - 5, A)

# ------------------------------------------------------------------ FPS
glow = Image.new("RGB", (W_ * S, H_ * S), (0, 0, 0))
gd = ImageDraw.Draw(glow)
for i in range(16):
    t = i / 15
    rx, ry = (62 - 30 * t) * S, (28 - 13 * t) * S
    X, Y = P(240, 82)
    gd.ellipse([X - rx, Y - ry, X + rx, Y + ry], fill=(0, int(1 + 9 * t), int(2 + 12 * t)))
from PIL import ImageChops  # noqa: E402

hi = ImageChops.add(hi, glow)
d = ImageDraw.Draw(hi)

rect(174, 114, 306, 114, BORDER)
rect(174, 150, 306, 150, SEP)
rect(174, 186, 306, 186, BORDER)
rect(240, 118, 240, 182, SEP)
gx, gy, gw, gh = FT_GRAPH
rect(gx, gy + gh, 306, gy + gh, BORDER)

# ------------------------------------------------------------------ barra inferior
for x in (128, 248, 356):
    rect(x, 254, x, 304, SEP)
ico_chip(18, 254, VL)
ico_ssd(136, 255, BL)
for x0, x1 in ((18, 119), (136, 239)):
    rrect(x0, 274, x1, 278, 2, fill=TRACK)
    for q in (1, 2, 3):
        x = x0 + round((x1 - x0 + 1) * q / 4)
        rect(x, 274, x, 278, PANEL)
ico_arrow(262, 279, G, up=False)
ico_arrow(262, 297, C, up=True)
ico_timer(370, 259, MUTED)
# encendido: simbolo de power antes del tiempo de uso del PC
Xp, Yp = P(369, 300)
d.arc([Xp - 4 * S, Yp - 4 * S, Xp + 4 * S, Yp + 4 * S], -50, 230, fill=MUTED, width=int(1.3 * S))
seg(369, 295, 369, 299, MUTED, 1.3)

# ------------------------------------------------------------------ 4x -> 1x y textos fijos
im = hi.resize((W_, H_), Image.LANCZOS)
d = ImageDraw.Draw(im)


def tracked(x, y, text, fnt, fill, spacing=0.6, anchor="l"):
    widths = [d.textlength(ch, font=fnt) for ch in text]
    total = sum(widths) + spacing * (len(text) - 1)
    if anchor == "r":
        x -= total
    elif anchor == "m":
        x -= total / 2
    for ch, w in zip(text, widths):
        d.text((round(x), y), ch, font=fnt, fill=fill, anchor="ls")
        x += w + spacing
    return total


HEAD_BASE = 45
tracked(18, HEAD_BASE, GPU_NAME, F11, G, 1)
tracked(240, HEAD_BASE, "FPS EN JUEGO", F11, C, 1, anchor="m")
tracked(330, HEAD_BASE, CPU_NAME, F11, V, 1)
for x0 in (18, 330):
    d.text((x0, 75), "CARGA", font=F12, fill=DIM, anchor="ls")
    labels = ("TEMP", "VRAM", "RELOJ", "POTENCIA", "VENT.") if x0 == 18 else \
             ("TEMP", "RELOJ", "POTENCIA", "NÚCLEO MÁX", "PC TOTAL")
    for y, lab in zip(ROWS, labels):
        d.text((x0 + 16, y + 19), lab, font=F12, fill=DIM, anchor="ls")
# FPS: titulos de la rejilla 2x2
for (cx, y), lab in zip(((207, 127), (273, 127), (207, 163), (273, 163)),
                        ("FRAMETIME", "1% LOW", "PROMEDIO", "FLUIDEZ")):
    d.text((cx, y), lab, font=F11, fill=DIM, anchor="ms")
for fps, col in FRAMETIME_TARGETS:
    y = round(gy + gh - 1000.0 / fps / FT_MAX_MS * gh)
    for x in range(gx, gx + gw, 4):
        d.line([x, y, x + 1, y], fill=col)
    d.text((306, y + 3), str(fps), font=F8, fill=col, anchor="rs")
# barra inferior
d.text((32, 266), "RAM", font=M13, fill=VL, anchor="ls")
d.text((151, 266), "SSD", font=M13, fill=BL, anchor="ls")
d.text((256, 266), "RED", font=F11, fill=DIM, anchor="ls")
d.text((380, 264), "SESIÓN DE JUEGO", font=F11, fill=DIM, anchor="ls")

im.save(os.path.join(HERE, "background.png"))
print("background.png generado")
