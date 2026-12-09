#!/usr/bin/env python3
"""Tarjetas PNG del bot: PNL de una call y resumen del grupo.

Se generan en local con Pillow y se envian a Telegram como foto. No dependen
de ningun servicio de imagenes.
"""

import math
import os
import time
import urllib.request

from PIL import Image, ImageDraw, ImageFont

FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
FONT_SETS = {
    "bold": ("impact.ttf", "arialbd.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf"),
    "regular": ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"),
    "mono": ("consola.ttf", "cour.ttf", "DejaVuSansMono.ttf"),
}
W, H = 1200, 675
BG_TOP = (13, 17, 28)
BG_BOTTOM = (24, 12, 38)
ACCENT = (52, 235, 156)
RED = (255, 86, 103)
GOLD = (255, 200, 87)
MUTED = (150, 158, 175)
WHITE = (245, 247, 250)
BRAND = "SAUCEX CALLS"

# Estilos de las tarjetas. Se guardan por grupo/servidor y se aplican al dibujar.
STYLE_DEFAULT = {"accent": "#34eb9c", "number": "#cfd4de", "text": "#a0a5b2", "bg": "skull"}
PRESETS = {
    "neon": {"accent": "#34eb9c", "number": "#cfd4de", "text": "#a0a5b2", "bg": "skull"},
    "gold": {"accent": "#ffc857", "number": "#ffd88a", "text": "#c9b48a", "bg": "skull"},
    "ice": {"accent": "#57c8ff", "number": "#d6ecff", "text": "#9fb4c9", "bg": "chrome"},
    "mono": {"accent": "#f5f7fa", "number": "#f5f7fa", "text": "#b9bdc7", "bg": "chrome"},
    "blood": {"accent": "#ff5667", "number": "#ffd0d5", "text": "#c99aa0", "bg": "skull"},
}
NAMED_COLORS = {
    "green": "#34eb9c", "verde": "#34eb9c", "gold": "#ffc857", "oro": "#ffc857",
    "red": "#ff5667", "rojo": "#ff5667", "ice": "#57c8ff", "azul": "#57c8ff",
    "white": "#f5f7fa", "blanco": "#f5f7fa", "purple": "#b46bff", "morado": "#b46bff",
    "orange": "#ff8a3d", "naranja": "#ff8a3d", "pink": "#ff6fd8", "rosa": "#ff6fd8",
}


def parse_color(value):
    """Acepta '#rrggbb', 'rrggbb', un nombre ('gold') o una tupla RGB."""
    if not value:
        return None
    if isinstance(value, (tuple, list)) and len(value) >= 3:
        return tuple(max(0, min(255, int(v))) for v in value[:3])
    v = str(value).strip().lower()
    v = NAMED_COLORS.get(v, v).lstrip("#")
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    if len(v) != 6:
        return None
    try:
        return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return None


def resolve_style(style):
    """Aplica el preset (si lo hay) y luego los colores sueltos sobre el estilo base."""
    style = style or {}
    out = dict(STYLE_DEFAULT)
    preset = style.get("preset")
    if preset in PRESETS:
        out.update(PRESETS[preset])
    for key in ("accent", "number", "text", "bg"):
        if style.get(key):
            out[key] = style[key]
    if out.get("bg") not in ("skull", "chrome"):
        out["bg"] = "skull"
    return out


def _shade(color, factor):
    """factor > 1 aclara hacia blanco; factor < 1 oscurece."""
    if factor >= 1:
        return tuple(min(255, int(c + (255 - c) * (factor - 1))) for c in color)
    return tuple(max(0, int(c * factor)) for c in color)


def _tint_stops(color):
    return ((0.0, _shade(color, 1.55)), (0.45, _shade(color, 1.18)),
            (0.55, _shade(color, 0.7)), (0.75, _shade(color, 1.12)),
            (1.0, _shade(color, 0.85)))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
GOTHIC = os.path.join(ASSETS, "fonts", "UnifrakturMaguntia-Book.ttf")


def brand_mark(d, x, y, size, color=ACCENT, wordmark=True, word_size=None):
    """Marca de la casa: monograma SX en caja redondeada y, si cabe, el nombre."""
    d.rounded_rectangle((x, y, x + size, y + size), radius=max(4, size // 4),
                        outline=color, width=max(2, size // 18))
    f = font("bold", int(size * 0.52))
    d.text((x + size / 2, y + size / 2 - size * 0.02), "SX", font=f, fill=color, anchor="mm")
    if wordmark:
        fw = font("bold", word_size or int(size * 0.55))
        d.text((x + size + int(size * 0.35), y + size / 2), BRAND, font=fw, fill=WHITE,
               anchor="lm")
    return x + size


def font(kind, size):
    for name in FONT_SETS.get(kind, FONT_SETS["regular"]):
        path = os.path.join(FONT_DIR, name)
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _gradient():
    img = Image.new("RGB", (W, H), BG_TOP)
    px = img.load()
    for y in range(H):
        f = y / (H - 1)
        row = tuple(int(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * f) for i in range(3))
        for x in range(W):
            px[x, y] = row
    glow = Image.new("RGB", (W, H), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((W - 620, -260, W + 260, 520), fill=(18, 60, 48))
    gd.ellipse((-320, H - 380, 380, H + 340), fill=(40, 20, 60))
    img = Image.blend(img, glow, 0.45)
    return img


def _fetch_image(url, timeout=15):
    if not url:
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "saucex-calls/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as res:
            data = res.read()
        tmp = Image.open(__import__("io").BytesIO(data)).convert("RGBA")
        return tmp
    except Exception:
        return None


def _round_image(img, size):
    if img is None:
        return None
    img = img.resize((size, size), Image.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    return out


def _text(draw, xy, text, f, fill=WHITE, anchor=None):
    draw.text(xy, str(text), font=f, fill=fill, anchor=anchor)


def _mult_color(mult):
    if mult >= 5:
        return GOLD
    if mult >= 2:
        return ACCENT
    if mult >= 1:
        return WHITE
    return RED


def _fmt_usd(v):
    if not v:
        return "s/d"
    v = float(v)
    if v >= 1_000_000:
        return "$%.2fM" % (v / 1_000_000)
    if v >= 1_000:
        return "$%.1fK" % (v / 1_000)
    return "$%.0f" % v


def _age(seconds):
    seconds = max(0, int(seconds))
    if seconds >= 86400:
        return "%dd %dh" % (seconds // 86400, seconds % 86400 // 3600)
    if seconds >= 3600:
        return "%dh %dm" % (seconds // 3600, seconds % 3600 // 60)
    return "%dm" % (seconds // 60)


def pnl_card(call, group_name, out_path, image_url=None):
    """Tarjeta de una call. `call` es un dict con sym, name, mint, mcap0,
    peak_mc, last_mc, peak, t, username."""
    img = _gradient()
    d = ImageDraw.Draw(img)
    mult = float(call.get("peak") or 1.0)
    color = _mult_color(mult)
    sym = str(call.get("sym") or call.get("mint", "")[:6])
    name = str(call.get("name") or "")

    # Marco
    d.rounded_rectangle((36, 36, W - 36, H - 36), radius=28, outline=(45, 52, 70), width=2)
    d.rectangle((36, 36, W - 36, 42), fill=color)

    # Logo
    logo = _round_image(_fetch_image(image_url), 150) if image_url else None
    if logo:
        img.paste(logo, (72, 76), logo)
    else:
        d.ellipse((72, 76, 222, 226), fill=(45, 52, 70))
        _text(d, (147, 151), sym[:3].upper(), font("bold", 54), color, anchor="mm")

    f_sym = font("bold", 62)
    f_name = font("regular", 30)
    _text(d, (256, 92), sym, f_sym)
    if name:
        _text(d, (258, 168), name[:34], f_name, MUTED)

    # Multiplicador
    f_mult = font("bold", 190)
    _text(d, (W - 80, 250), "x%.2f" % mult, f_mult, color, anchor="rm")
    _text(d, (W - 84, 340), "desde la call", font("regular", 30), MUTED, anchor="rm")

    # Datos
    mcap0 = float(call.get("mcap0") or 0)
    peak_mc = float(call.get("peak_mc") or (mcap0 * mult if mcap0 else 0))
    last_mc = float(call.get("last_mc") or 0)
    rows = [
        ("Call MC", _fmt_usd(mcap0)),
        ("ATH MC", _fmt_usd(peak_mc)),
        ("Ahora", _fmt_usd(last_mc)),
    ]
    x = 80
    for label, value in rows:
        d.rounded_rectangle((x, 380, x + 300, 490), radius=18, fill=(28, 33, 48))
        _text(d, (x + 24, 400), label.upper(), font("regular", 22), MUTED)
        _text(d, (x + 24, 432), value, font("bold", 40))
        x += 330

    # Pie
    d.line((72, 540, W - 72, 540), fill=(45, 52, 70), width=2)
    who = "@" + str(call.get("username") or "anon")
    _text(d, (72, 566), "Call de %s" % who, font("bold", 30), WHITE)
    _text(d, (72, 610), "%s · hace %s" % (group_name, _age(__import__("time").time() - (call.get("t") or 0))),
          font("regular", 24), MUTED)
    _text(d, (W - 72, 622), "DexScreener · no es asesoramiento financiero",
          font("regular", 20), MUTED, anchor="rm")
    fw = font("bold", 30)
    tw = d.textlength(BRAND, font=fw)
    brand_mark(d, W - 72 - tw - 46, 571, 34, color, wordmark=True, word_size=30)

    img.convert("RGB").save(out_path, "PNG")
    return out_path


def _size_gradient(size):
    w, h = size
    col = Image.new("RGB", (1, h))
    px = col.load()
    for y in range(h):
        f = y / max(1, h - 1)
        px[0, y] = tuple(int(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * f) for i in range(3))
    return col.resize((w, h))


def milestone_gif(mult, sym, out_path, size=(720, 405), frames=16):
    """GIF con el múltiplo exacto: el número entra, late y se queda con la marca."""
    mult = float(mult or 1)
    color = _mult_color(mult)
    w, h = size
    base = _size_gradient(size)
    label = str(sym or "")[:14].upper()
    imgs, durations = [], []
    cx, cy = w // 2, int(h * 0.52)
    for i in range(frames):
        t = i / (frames - 1)
        ease = 1 - (1 - t) ** 3
        pulse = math.sin(t * math.pi)
        scale = 0.55 + 0.45 * ease + 0.05 * pulse

        glow = Image.new("RGBA", size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        rad = int((80 + 160 * ease) * (1 + 0.06 * pulse))
        for k in range(4):
            rr = int(rad * (1 - k * 0.18))
            gd.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=color + (10,))
        frame = Image.alpha_composite(base.convert("RGBA"), glow).convert("RGB")

        d = ImageDraw.Draw(frame)
        brand_mark(d, 26, 22, 34, color, wordmark=True, word_size=20)
        if label:
            d.text((w - 26, 40), label, font=font("bold", 22), fill=WHITE, anchor="rm")
        f = font("bold", max(10, int(150 * scale)))
        d.text((cx, cy), "x%.2f" % mult, font=f, fill=color, anchor="mm",
               stroke_width=max(1, int(4 * scale)), stroke_fill=(8, 10, 16))
        d.text((cx, h - 50), "desde la call", font=font("regular", 20), fill=MUTED,
               anchor="mm")
        imgs.append(frame)
        durations.append(120 if i == frames - 1 else 55)
    imgs[0].save(out_path, "GIF", save_all=True, append_images=imgs[1:],
                 duration=durations, loop=0, optimize=True)
    return out_path


# ---------------------------------------------------------------- share card

def _cover(img, size):
    tw, th = size
    w, h = img.size
    s = max(tw / w, th / h)
    img = img.resize((int(w * s + 0.5), int(h * s + 0.5)), Image.LANCZOS)
    x = (img.width - tw) // 2
    y = (img.height - th) // 2
    return img.crop((x, y, x + tw, y + th))


def _spaced(text, gap=" "):
    return gap.join(str(text))


def _custom_font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return font("bold", size)


def _metal_text(base, xy, text, f, anchor="mm", stroke_width=4, color=None,
                stops=((0.0, (252, 252, 255)), (0.42, (198, 204, 216)),
                       (0.54, (108, 114, 128)), (0.72, (206, 211, 222)),
                       (1.0, (92, 97, 110)))):
    """Texto con relleno de degradado metálico, contorno oscuro y sombra.

    Con `color` se usa un degradado de ese color en vez del cromo.
    """
    tint = parse_color(color) if color else None
    if tint:
        stops = _tint_stops(tint)
    d = ImageDraw.Draw(base)
    bbox = d.textbbox(xy, text, font=f, anchor=anchor, stroke_width=stroke_width)
    x0, y0, x1, y1 = (int(v) for v in bbox)
    x0, y0, x1, y1 = x0 - 2, y0 - 2, x1 + 2, y1 + 2
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    grad = Image.new("RGB", (w, h))
    gp = grad.load()
    for yy in range(h):
        t = yy / max(1, h - 1)
        a = stops[0]
        b = stops[-1]
        for k in range(1, len(stops)):
            if t <= stops[k][0] or k == len(stops) - 1:
                b = stops[k]
                break
            a = stops[k]
        u = min(1.0, max(0.0, (t - a[0]) / max(1e-6, b[0] - a[0])))
        col = tuple(int(a[1][i] + (b[1][i] - a[1][i]) * u) for i in range(3))
        for xx in range(w):
            gp[xx, yy] = col
    shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).text((xy[0] + 3, xy[1] + 5), text, font=f, anchor=anchor,
                                stroke_width=stroke_width, stroke_fill=(0, 0, 0, 170))
    if base.mode == "RGBA":
        base.alpha_composite(shadow)
    else:
        base.paste(shadow, (0, 0), shadow)
    stroke = Image.new("L", (w, h), 0)
    ImageDraw.Draw(stroke).text((-x0, -y0), text, font=f, fill=255, anchor=anchor,
                               stroke_width=stroke_width)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).text((-x0, -y0), text, font=f, fill=255, anchor=anchor)
    base.paste((14, 14, 18), (x0, y0), stroke)
    base.paste(grad, (x0, y0), mask)


def share_card(call, out_path, image_url=None, bg_path=None, layout=None, style=None):
    """Card de PNL sobre un marco de la marca (1920x1080).

    layout "center" deja los datos en el centro (fondo simetrico) y "right" a la
    derecha, para fondos con un personaje a la izquierda. `style` elige colores y
    fondo (ver PRESETS y resolve_style).
    """
    st = resolve_style(style)
    bg_path = bg_path or os.path.join(
        ASSETS, "pnl_bg.jpg" if st.get("bg") == "chrome" else "pnl_bg_skull.jpg")
    if layout is None:
        layout = "right" if "skull" in os.path.basename(bg_path) else "center"
    accent = parse_color(st.get("accent")) or ACCENT
    number = st.get("number")
    textc = parse_color(st.get("text")) or (160, 165, 178)
    label_c = textc + (255,)
    dim_c = _shade(textc, 0.92) + (255,)
    foot_c = _shade(textc, 0.8) + (255,)
    sym_c = parse_color(number) or (225, 228, 236)
    try:
        bg = Image.open(bg_path)
    except OSError:
        return pnl_card(call, "Saucex Calls", out_path, image_url)
    W2, H2 = 1920, 1080
    img = _cover(bg.convert("RGB"), (W2, H2)).convert("RGBA")

    mult = float(call.get("peak") or 1.0)
    sym = str(call.get("sym") or call.get("mint", "")[:6])
    cx = W2 // 2 if layout == "center" else 1330

    glow = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for k in range(5):
        rr = 420 - k * 70
        gd.ellipse((cx - rr, 520 - rr * 0.55, cx + rr, 520 + rr * 0.55),
                   fill=accent + (6,))
    img = Image.alpha_composite(img, glow)
    d = ImageDraw.Draw(img)

    logo = _round_image(_fetch_image(image_url), 112) if image_url else None
    if layout == "center":
        if logo:
            img.alpha_composite(logo, (150, 118))
        else:
            d.ellipse((150, 118, 262, 230), fill=(30, 32, 40, 200),
                      outline=(150, 155, 170, 120), width=2)
            d.text((206, 174), sym[:3].upper(), font=font("bold", 40),
                   fill=sym_c, anchor="mm")
        _metal_text(img, (286, 146), sym, font("bold", 54), anchor="lm", stroke_width=3)
        d.text((288, 200), _spaced("CALL DE @%s" % str(call.get("username") or "anon").upper()),
               font=font("regular", 21), fill=label_c, anchor="lm")
        _metal_text(img, (1772, 140), "Saucex Calls", _custom_font(GOTHIC, 62),
                    anchor="rm", stroke_width=3)
        d.text((1772, 204), _spaced("PNL SHARE"), font=font("regular", 21),
               fill=label_c, anchor="rm")
    else:
        _metal_text(img, (1772, 128), "Saucex Calls", _custom_font(GOTHIC, 62),
                    anchor="rm", stroke_width=3)
        d.text((1772, 192), _spaced("PNL SHARE"), font=font("regular", 21),
               fill=label_c, anchor="rm")
        if logo:
            img.alpha_composite(logo, (1600, 226))
            d.text((1660, 350), sym.upper()[:14], font=font("bold", 34),
                   fill=sym_c, anchor="mm")
        else:
            d.text((1772, 260), sym.upper()[:14], font=font("bold", 44),
                   fill=sym_c, anchor="rm")
            d.ellipse((1580, 230, 1650, 300), fill=(30, 32, 40, 200),
                      outline=(150, 155, 170, 120), width=2)
            d.text((1615, 265), sym[:2].upper(), font=font("bold", 26),
                   fill=sym_c, anchor="mm")
        d.text((1772, 372 if logo else 312),
               _spaced("CALL DE @%s" % str(call.get("username") or "anon").upper()),
               font=font("regular", 21), fill=label_c, anchor="rm")

    _metal_text(img, (cx, 500), "x%.2f" % mult, font("bold", 250 if layout == "right" else 270),
                anchor="mm", stroke_width=6, color=number)
    d.text((cx, 655), _spaced("MULTIPLO DESDE LA CALL"), font=font("regular", 25),
           fill=label_c, anchor="mm")

    mcap0 = float(call.get("mcap0") or 0)
    peak_mc = float(call.get("peak_mc") or (mcap0 * mult if mcap0 else 0))
    last_mc = float(call.get("last_mc") or 0)
    tiles = [("CALL MC", _fmt_usd(mcap0)), ("ATH MC", _fmt_usd(peak_mc)),
             ("AHORA", _fmt_usd(last_mc))]
    if layout == "right":
        x0, tw2, th2 = 1030, 700, 84
        y = 700
        for label, value in tiles:
            d.rounded_rectangle((x0, y, x0 + tw2, y + th2), radius=16,
                                fill=(8, 9, 13, 120), outline=(170, 175, 190, 70), width=2)
            d.text((x0 + 26, y + th2 // 2), _spaced(label), font=font("regular", 20),
                   fill=dim_c, anchor="lm")
            _metal_text(img, (x0 + tw2 - 26, y + th2 // 2), value, font("bold", 42),
                        anchor="rm", stroke_width=2, color=number)
            y += th2 + 14
    else:
        tw2, gap = 400, 40
        x = (W2 - (tw2 * 3 + gap * 2)) // 2
        for label, value in tiles:
            d.rounded_rectangle((x, 706, x + tw2, 856), radius=18, fill=(8, 9, 13, 130),
                                outline=(170, 175, 190, 80), width=2)
            d.text((x + tw2 // 2, 744), _spaced(label), font=font("regular", 22),
                   fill=dim_c, anchor="mm")
            _metal_text(img, (x + tw2 // 2, 800), value, font("bold", 48),
                        anchor="mm", stroke_width=2, color=number)
            x += tw2 + gap

    age = _age(time.time() - (call.get("t") or time.time()))
    d.text((cx - (0 if layout == "right" else 0), 1002),
           "HACE %s · NO ES ASESORAMIENTO FINANCIERO" % age.upper(),
           font=font("regular", 19), fill=foot_c, anchor="mm")

    img.convert("RGB").save(out_path, "PNG")
    return out_path


def group_card(stats, period, group_name, out_path, style=None):
    """Resumen del grupo: calls, callers, mediana, mejor, hit rate y top 3."""
    st = resolve_style(style)
    accent = parse_color(st.get("accent")) or ACCENT
    number = parse_color(st.get("number")) or WHITE
    textc = parse_color(st.get("text")) or MUTED
    img = _gradient()
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((36, 36, W - 36, H - 36), radius=28, outline=(45, 52, 70), width=2)
    d.rectangle((36, 36, W - 36, 42), fill=accent)

    _text(d, (72, 76), group_name, font("bold", 46))
    _text(d, (74, 136), "Resumen · %s" % period, font("regular", 28), textc)

    metrics = [
        ("CALLS", str(stats.get("calls", 0))),
        ("CALLERS", str(stats.get("callers", 0))),
        ("MEDIANA", "x%.2f" % (stats.get("median") or 1.0)),
        ("MEJOR", "x%.2f" % (stats.get("best") or 1.0)),
        ("HIT 2X", "%.0f%%" % (100 * (stats.get("hit") or 0))),
        ("PUNTOS", "%.1f" % (stats.get("points") or 0)),
    ]
    x, y = 72, 200
    for i, (label, value) in enumerate(metrics):
        if i == 3:
            x, y = 72, 340
        d.rounded_rectangle((x, y, x + 330, y + 110), radius=18, fill=(28, 33, 48))
        _text(d, (x + 22, y + 18), label, font("regular", 20), textc)
        _text(d, (x + 22, y + 48), value, font("bold", 42), number)
        x += 360

    top = stats.get("top_callers") or []
    _text(d, (72, 480), "TOP CALLERS", font("regular", 20), textc)
    line = "  ·  ".join("%s  %.0f pts" % (c["label"], c["points"]) for c in top[:3]) or "sin calls"
    _text(d, (72, 510), line, font("bold", 30), accent)

    _text(d, (W - 72, 610), "Saucex Calls · datos de DexScreener", font("regular", 22), textc, anchor="rm")
    img.convert("RGB").save(out_path, "PNG")
    return out_path
