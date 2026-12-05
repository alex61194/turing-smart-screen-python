# Genera background.png para el tema RoomStatusHybrid (480x320, letra grande, sin red).
# Uso (desde la raiz del proyecto): py res/themes/RoomStatusHybrid/make_background.py
# Las formas se dibujan a 4x y se reducen (bordes suaves); los textos fijos se dibujan a 1x (nitidos).
# Todo lo que cae dentro de un indicador radial o de una caja de texto del theme.yaml debe ir aqui,
# porque el refresco de esos elementos recorta este fondo.
import math
import os
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.environ.get("TURING_FONTS", os.path.join(HERE, "..", "..", "fonts"))


def font(rel, size):
    return ImageFont.truetype(os.path.join(FONTS, rel), size)


COND = "roboto-condensed/RobotoCondensed-Bold.ttf"
MONO = "jetbrains-mono/JetBrainsMono-Bold.ttf"
F9, F10, F11, F12, F13 = font(COND, 9), font(COND, 10), font(COND, 11), font(COND, 12), font(COND, 13)
M12, M13 = font(MONO, 12), font(MONO, 13)

W_, H_ = 480, 320
S = 4  # supersampling

# ------------------------------------------------------------------ paleta
BG = (6, 8, 15)
PANEL = (11, 16, 27)
HEAD = (16, 22, 36)
BORDER = (28, 36, 54)
SEP = (22, 29, 44)
TRACK = (24, 30, 46)
TICK = (44, 54, 76)
NODE = (15, 21, 34)
DIM = (148, 163, 184)
MUTED = (139, 155, 180)
V = (168, 85, 247)     # CPU
VL = (167, 139, 250)   # RAM
B = (59, 130, 246)     # GPU
BL = (96, 165, 250)    # SSD
C = (0, 240, 255)      # clima / reproductor
G = (16, 185, 129)     # energia
A = (245, 158, 11)     # potencia / sol
W = (226, 232, 240)


def mix(c1, c2, t):
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2))


hi = Image.new("RGB", (W_ * S, H_ * S), BG)
d = ImageDraw.Draw(hi)


# ---- helpers en coordenadas 1x (pixeles inclusivos) -> lienzo 4x
def box(x0, y0, x1, y1):
    return [x0 * S, y0 * S, x1 * S + S - 1, y1 * S + S - 1]


def rect(x0, y0, x1, y1, fill):
    d.rectangle(box(x0, y0, x1, y1), fill=fill)


def rrect(x0, y0, x1, y1, r, fill=None, outline=None, width=1):
    d.rounded_rectangle(box(x0, y0, x1, y1), radius=r * S, fill=fill, outline=outline, width=width * S)


def P(x, y):  # centro del pixel (x, y)
    return ((x + 0.5) * S, (y + 0.5) * S)


def circle(cx, cy, r, fill=None, outline=None, width=1):
    X, Y = P(cx, cy)
    d.ellipse([X - r * S, Y - r * S, X + r * S, Y + r * S], fill=fill, outline=outline, width=int(width * S))


def seg(x0, y0, x1, y1, col, w=1.0):
    d.line([P(x0, y0), P(x1, y1)], fill=col, width=max(1, int(w * S)))


def poly(pts, col):
    d.polygon([P(x, y) for x, y in pts], fill=col)


def hgrad(x0, x1, y, c_mid, c_end, h=1):
    """Linea horizontal con degradado: intensa en el centro, se funde en los extremos."""
    n = x1 - x0
    for i in range(n + 1):
        t = abs(i - n / 2) / (n / 2)
        rect(x0 + i, y, x0 + i, y + h - 1, mix(c_mid, c_end, t ** 2.2))


# ------------------------------------------------------------------ cabecera
for y in range(26):
    rect(0, y, W_ - 1, y, mix((12, 17, 29), BG, y / 25))
hgrad(0, 479, 25, (24, 60, 78), (16, 21, 32))
# logotipo: anillo cian
circle(13, 12, 3.5, outline=C, width=1.6)
circle(13, 12, 1, fill=C)
# separadores verticales discretos
for x in (100, 404):
    rect(x, 8, x, 17, SEP)
# gota de humedad (antes del %)
poly([(189, 7), (186, 13), (192, 13)], C)
circle(189, 14, 3, fill=C)


# ------------------------------------------------------------------ paneles
def panel(x0, y0, x1, y1, accent, head=True):
    rrect(x0, y0, x1, y1, 7, fill=PANEL, outline=BORDER)
    if head:
        # franja de cabecera algo mas clara, con degradado vertical
        for i, y in enumerate(range(y0 + 1, y0 + 19)):
            col = mix(HEAD, PANEL, i / 18)
            inset = 6 if i < 2 else (3 if i < 5 else 1)
            rect(x0 + inset, y, x1 - inset, y, col)
        rect(x0 + 8, y0 + 19, x1 - 8, y0 + 19, SEP)
    hgrad(x0 + 8, x1 - 8, y0, accent, mix(accent, PANEL, 0.75), h=2)


panel(10, 30, 158, 238, V)
panel(166, 30, 314, 238, G)
panel(322, 30, 470, 238, C)
panel(10, 246, 470, 312, C, head=False)


# ------------------------------------------------------------------ iconos (1x, suavizados)
def ico_bolt(x, y, col):  # 7x11
    poly([(x + 4, y), (x, y + 6), (x + 3, y + 6), (x + 2, y + 10), (x + 6, y + 4), (x + 3, y + 4)], col)


def ico_chip(x, y, col):  # 11x11
    rrect(x + 2, y + 2, x + 8, y + 8, 1, outline=col)
    rect(x + 4, y + 4, x + 6, y + 6, col)
    for k in (3, 5, 7):
        rect(x + k, y, x + k, y + 1, col)
        rect(x + k, y + 9, x + k, y + 10, col)
        rect(x, y + k, x + 1, y + k, col)
        rect(x + 9, y + k, x + 10, y + k, col)


def ico_ssd(x, y, col):  # 12x9
    rrect(x, y, x + 11, y + 8, 2, outline=col)
    rect(x + 3, y + 3, x + 7, y + 3, col)
    rect(x + 3, y + 5, x + 5, y + 5, col)
    circle(x + 9, y + 6, 0.9, fill=col)


def ico_thermo(x, y, col):  # 7x14
    rrect(x + 2, y, x + 4, y + 9, 1, outline=col)
    circle(x + 3, y + 11, 2.6, fill=col)
    rect(x + 3, y + 5, x + 3, y + 10, col)


def ico_snow(cx, cy, col):  # ~11x11
    for k in range(6):
        a = math.radians(90 + k * 60)
        ex, ey = cx + 5 * math.cos(a), cy + 5 * math.sin(a)
        seg(cx, cy, ex, ey, col, 1.1)
        mx, my = cx + 3.2 * math.cos(a), cy + 3.2 * math.sin(a)
        for off in (0.9, -0.9):
            seg(mx, my, mx + 1.9 * math.cos(a + off), my + 1.9 * math.sin(a + off), col, 1)


def ico_fan(cx, cy, col):  # ventilador de 3 aspas, ~11x11
    for k in range(3):
        a = math.radians(k * 120 - 90)
        pts = [(cx + 1.4 * math.cos(a - 0.9), cy + 1.4 * math.sin(a - 0.9))]
        for j in range(9):  # borde exterior redondeado de la aspa
            u = a - 0.55 + j * 0.12
            pts.append((cx + 5.3 * math.cos(u), cy + 5.3 * math.sin(u)))
        pts.append((cx + 1.4 * math.cos(a + 1.3), cy + 1.4 * math.sin(a + 1.3)))
        poly(pts, col)
    circle(cx, cy, 2.2, fill=PANEL)
    circle(cx, cy, 1.2, fill=col)


def ico_meter(x, y, col):  # energia acumulada: barras crecientes 11x11
    for i, hgt in enumerate((4, 7, 10)):
        rrect(x + i * 4, y + 10 - hgt, x + i * 4 + 2, y + 10, 0.5, fill=col)


def ico_bolt_small(x, y, col):
    poly([(x + 2, y), (x, y + 3), (x + 1.5, y + 3), (x + 1, y + 5), (x + 3, y + 2), (x + 1.5, y + 2)], col)


def ico_filter(x, y, col):  # embudo 11x11
    poly([(x, y + 1), (x + 10, y + 1), (x + 6, y + 6), (x + 6, y + 10), (x + 4, y + 9), (x + 4, y + 6)], col)


def ico_target(cx, cy, col):
    circle(cx, cy, 4, outline=col, width=1)
    circle(cx, cy, 1.3, fill=col)
    for dx, dy in ((0, -6), (0, 6), (-6, 0), (6, 0)):
        seg(cx + dx * 0.55, cy + dy * 0.55, cx + dx, cy + dy, col, 1)


def ico_power(cx, cy, col):
    X, Y = P(cx, cy)
    d.arc([X - 4 * S, Y - 4 * S, X + 4 * S, Y + 4 * S], -50, 230, fill=col, width=int(1.3 * S))
    seg(cx, cy - 5, cx, cy - 1, col, 1.3)


def ico_note(cx, cy, col):
    circle(cx - 6, cy + 6, 4, fill=col)
    circle(cx + 6, cy + 3, 4, fill=col)
    rect(cx - 3, cy - 9, cx - 2, cy + 6, col)
    rect(cx + 9, cy - 12, cx + 10, cy + 3, col)
    poly([(cx - 3, cy - 9), (cx + 10, cy - 12), (cx + 10, cy - 8), (cx - 3, cy - 5)], col)


# ------------------------------------------------------------------ SISTEMA
ico_bolt(100, 36, A)  # potencia del PC (valor a la derecha)

GAUGE_Y = 85
GAUGE_R = 30  # = RADIUS del theme.yaml; centro y = GAUGE_Y
for cx, col in ((47, V), (121, B)):
    cy = GAUGE_Y
    # marcas de escala fuera del aro (0..100 % cada 10 %)
    for k in range(11):
        a = math.radians(135 + k * 27)
        r0, r1 = GAUGE_R + 2, GAUGE_R + (5 if k in (0, 5, 10) else 3.5)
        c = mix(col, PANEL, 0.35) if k in (0, 5, 10) else TICK
        seg(cx + r0 * math.cos(a), cy + r0 * math.sin(a), cx + r1 * math.cos(a), cy + r1 * math.sin(a), c, 1.2)
    # carril del aro suavizado (mismo trazado que el arco de PIL a 1x: bbox xc-R .. xc+R-1)
    d.arc(box(cx - GAUGE_R, cy - GAUGE_R, cx + GAUGE_R - 1, cy + GAUGE_R - 1), 135, 405, fill=TRACK, width=6 * S)

ico_thermo(25, 118, V)
ico_thermo(99, 118, B)
rect(18, 139, 150, 139, SEP)
ico_chip(18, 147, VL)
rect(18, 189, 150, 189, SEP)
ico_ssd(18, 198, BL)
# carriles de RAM / SSD con muescas al 25/50/75 %
for y in (162, 212):
    rrect(18, y, 149, y + 5, 2, fill=TRACK)
    for q in (1, 2, 3):
        x = 18 + round(132 * q / 4)
        rect(x, y, x, y + 5, PANEL)

# ------------------------------------------------------------------ ENERGIA
AUTO_X = 252  # mini barra de autoconsumo (debe coincidir con theme.yaml)
SUN = (188, 70)
HOUSE = (198, 140)
GRID = (282, 140)
NR = 13


def dashed_path(pts, col, step=4):
    """Recorrido ortogonal punteado (puntos de 2 px cada `step`)."""
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        n = int(max(abs(x1 - x0), abs(y1 - y0)) // step)
        for i in range(n + 1):
            t = i / max(n, 1)
            x, y = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
            X, Y = P(x, y)
            d.ellipse([X - 1.1 * S, Y - 1.1 * S, X + 1.1 * S, Y + 1.1 * S], fill=col)


def corner_path(x_from, cx_node, col_line, arrow):
    sx = x_from
    y = SUN[1]
    dashed_path([(sx, y), (cx_node, y), (cx_node, HOUSE[1] - NR - 5)], col_line)
    if arrow:
        ay = HOUSE[1] - NR - 2
        poly([(cx_node - 3.5, ay - 4), (cx_node + 3.5, ay - 4), (cx_node, ay)], col_line)


JY = 104
dashed_path([(240, 93), (240, JY)], mix(A, PANEL, 0.15))
dashed_path([(240, JY), (HOUSE[0], JY), (HOUSE[0], HOUSE[1] - NR - 5)], mix(A, PANEL, 0.15))
ay = HOUSE[1] - NR - 2
poly([(HOUSE[0] - 3.5, ay - 4), (HOUSE[0] + 3.5, ay - 4), (HOUSE[0], ay)], mix(A, PANEL, 0.15))
dashed_path([(240, JY), (GRID[0], JY), (GRID[0], GRID[1] - NR - 5)], mix(MUTED, PANEL, 0.35))


def node(cx, cy, col):
    circle(cx, cy, NR + 3, fill=mix(col, PANEL, 0.9))  # halo
    circle(cx, cy, NR, fill=NODE, outline=col, width=1.6)


# sol
circle(*SUN, 4.2, fill=A)
for k in range(8):
    a = math.radians(k * 45)
    seg(SUN[0] + 6.5 * math.cos(a), SUN[1] + 6.5 * math.sin(a), SUN[0] + 9 * math.cos(a), SUN[1] + 9 * math.sin(a), A, 1.4)
# casa
node(*HOUSE, W)
node(*GRID, MUTED)
hx, hy = HOUSE
poly([(hx - 8, hy - 1), (hx, hy - 8), (hx + 8, hy - 1)], W)
rect(hx - 6, hy - 1, hx + 6, hy + 6, W)
rect(hx - 1, hy + 2, hx + 1, hy + 6, NODE)  # puerta
rect(hx + 4, hy - 7, hx + 5, hy - 4, W)     # chimenea
# red electrica: torre de alta tension
gx, gy = GRID
tc = MUTED
seg(gx - 5, gy + 8, gx - 1, gy - 8, tc, 1.3)
seg(gx + 5, gy + 8, gx + 1, gy - 8, tc, 1.3)
seg(gx - 7, gy - 4, gx + 7, gy - 4, tc, 1.3)
seg(gx - 5, gy + 1, gx + 5, gy + 1, tc, 1.3)
seg(gx - 3, gy + 1, gx + 3, gy + 7, tc, 1)
seg(gx + 3, gy + 1, gx - 3, gy + 7, tc, 1)
for ex in (gx - 7, gx + 7):
    rect(ex, gy - 4, ex, gy - 2, tc)

rect(174, 192, 306, 192, SEP)
# carril de autoconsumo
rrect(AUTO_X, 227, AUTO_X + 15, 230, 1, fill=TRACK)

# ------------------------------------------------------------------ CLIMA
# brillo muy suave detras de la temperatura interior
glow = Image.new("RGB", (W_ * S, H_ * S), (0, 0, 0))
gd = ImageDraw.Draw(glow)
for i in range(16):
    t = i / 15
    rx, ry = (58 - 30 * t) * S, (22 - 11 * t) * S
    X, Y = P(396, 72)
    gd.ellipse([X - rx, Y - ry, X + rx, Y + ry], fill=(0, int(1 + 9 * t), int(2 + 12 * t)))
from PIL import ImageChops  # noqa: E402

hi = ImageChops.add(hi, glow)
d = ImageDraw.Draw(hi)

# pastilla del objetivo
rrect(354, 92, 437, 112, 10, fill=(15, 23, 37), outline=BORDER)
ico_target(364, 102, DIM)
rect(330, 117, 462, 117, SEP)

ROWS = [121, 144, 167, 190, 213]  # linea base de cada fila = ROWS + 14 (135, 158, ...)
ico_snow(335, ROWS[0] + 9, C)
ico_fan(335, ROWS[1] + 9, MUTED)
ico_bolt(332, ROWS[2] + 4, A)
ico_meter(330, ROWS[3] + 4, G)
ico_filter(330, ROWS[4] + 4, MUTED)
for y in ROWS[1:]:
    for x in range(330, 463, 3):
        rect(x, y - 2, x, y - 2, SEP)

# ------------------------------------------------------------------ REPRODUCTOR
rrect(14, 250, 71, 307, 4, fill=(14, 21, 34), outline=mix(C, PANEL, 0.6))
ico_note(43, 279, mix(C, PANEL, 0.65))
rrect(78, 297, 463, 300, 2, fill=TRACK)

# ------------------------------------------------------------------ reduccion 4x -> 1x
im = hi.resize((W_, H_), Image.LANCZOS)
d = ImageDraw.Draw(im)


def asc(fnt):
    return fnt.getmetrics()[0]


def tracked(x, y, text, fnt, fill, spacing=0.6, anchor="l"):
    """Texto con espaciado entre letras sobre la linea base y. anchor l / r / m sobre el ancho total."""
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


# Las lineas base se calculan a partir de la Y (anchor lt/rt/mt) de los valores del theme.yaml:
# linea base = Y + ascent(fuente del valor), para que etiqueta y valor queden alineados.
HEAD_BASE = 45                                   # titulos de panel y valores de su cabecera
tracked(20, 18, "ROOMSTATUS", F11, C, 1)       # = fecha (Y 7, 11 px)
tracked(18, HEAD_BASE, "SISTEMA", F11, V, 1)
tracked(174, HEAD_BASE, "ENERGÍA", F11, G, 1)
tracked(330, HEAD_BASE, "CLIMA", F11, C, 1)
# etiquetas en los indicadores (el radial recorta el fondo)
d.text((47, GAUGE_Y + 10), "CPU", font=F10, fill=mix(V, PANEL, 0.15), anchor="mt")
d.text((121, GAUGE_Y + 10), "GPU", font=F10, fill=mix(B, PANEL, 0.1), anchor="mt")
# RAM / SSD (= porcentaje JetBrains 16 en Y 140 / 190)
M16 = font(MONO, 16)
d.text((34, 140 + asc(font(COND, 18))), "RAM", font=M13, fill=VL, anchor="ls")
d.text((34, 190 + asc(font(COND, 18))), "SSD", font=M13, fill=BL, anchor="ls")
# energia
d.text((246, HEAD_BASE), "HOY", font=F11, fill=DIM, anchor="rs")
d.text((198, 189), "CASA", font=F11, fill=DIM, anchor="ms")
w_auto = tracked(174, 234, "AUTOCONSUMO", F11, DIM, 0)
assert 174 + w_auto < AUTO_X - 2, "AUTOCONSUMO pisa la barra"
# clima
F14 = font(COND, 14)
d.text((393, 106), "OBJ", font=F13, fill=DIM, anchor="rs")
for y, label in zip(ROWS, ("MODO", "VENT.", "POTENCIA", "TOTAL", "FILTROS")):
    d.text((345, y + 16), label, font=F12, fill=DIM, anchor="ls")

im.save(os.path.join(HERE, "background.png"))
print("background.png generado")
