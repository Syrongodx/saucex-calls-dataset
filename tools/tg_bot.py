#!/usr/bin/env python3
"""Bot del grupo de Telegram: calls, ranking con puntos, PNL y alertas.

Proceso siempre encendido con long polling de Telegram: responde al instante,
guarda todo en SQLite y actualiza los multiplos en segundo plano.

    python tools/tg_bot.py                 # bucle principal
    python tools/tg_bot.py --once          # una pasada (prueba)
    python tools/tg_bot.py --no-track      # sin hilo de picos

Comandos en el grupo:
    /lb [1d|7d|30d|all] [top]   ranking de callers con puntos
    /lb me | /lb @usuario      estadisticas de un caller
    /calls [periodo] [Nx]      ultimas calls o screener en vivo
    /fc <ca>                   quien llamo primero un token
    /check <ca>                todas las calls de un proyecto
    /kol [@usuario]            ficha completa de un caller y sus logros
    /pnl <ca>                  tarjeta PNL de una call
    /gpnl [periodo]            tarjeta resumen del grupo
    /elb [periodo]             exportar el ranking a Excel
    /th <ca>                   top holders
    /dev <ca>                  creador del token
    /soc <ca>                  redes sociales
    /price <ca>                ficha del token
    /me                        tus calls
    /help                      ayuda

Variables de entorno: TELEGRAM_BOT_TOKEN (obligatoria), TELEGRAM_CHAT_ID
(opcional: limita el bot a ese grupo).
"""

import argparse
import html
import io
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import calls_log  # noqa: E402
import caller  # noqa: E402
import cards  # noqa: E402
import points  # noqa: E402

API = "https://api.telegram.org/bot%s/%s"
DB = os.path.join(common.ROOT, "calls.db")
TMP = os.path.join(common.ROOT, "tmp")
TRACK_SECONDS = 60
TRACK_DAYS = 30
X_MILESTONES = (2, 3, 5, 10, 20, 50, 100)
DD_BAND = (60, 70)
DD_MIN_ATH = 100_000


def esc(text):
    return html.escape(str(text or ""))


def tmp_path(name):
    os.makedirs(TMP, exist_ok=True)
    return os.path.join(TMP, name)


SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id  INTEGER,
    msg_id   INTEGER,
    user_id  INTEGER,
    username TEXT,
    mint     TEXT,
    t        INTEGER,
    sym      TEXT,
    p0       REAL,
    peak     REAL DEFAULT 1.0,
    last     REAL,
    last_t   INTEGER,
    ms       TEXT,
    UNIQUE(chat_id, msg_id, mint)
);
CREATE INDEX IF NOT EXISTS calls_user ON calls(user_id);
CREATE INDEX IF NOT EXISTS calls_mint ON calls(mint);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

EXTRA_COLUMNS = {
    "mcap0": "REAL",
    "peak_mc": "REAL",
    "last_mc": "REAL",
    "ath_t": "INTEGER",
    "name": "TEXT",
    "liq0": "REAL",
    "mig_sent": "INTEGER DEFAULT 0",
    "dd_sent": "TEXT",
    "image": "TEXT",
}


def load_dotenv(path):
    """Carga KEY=VALUE de un .env local sin pisar el entorno."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    except OSError:
        pass


def db_open(path=DB):
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    for column, kind in EXTRA_COLUMNS.items():
        try:
            conn.execute("ALTER TABLE calls ADD COLUMN %s %s" % (column, kind))
        except sqlite3.OperationalError:
            pass
    conn.commit()
    return conn


def meta_get(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def meta_set(conn, key, value):
    conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
    conn.commit()


def style_get(conn, chat_id):
    """Estilo de tarjetas guardado para este grupo (dict vacio = el de por defecto)."""
    try:
        return json.loads(meta_get(conn, "card_style:%s" % chat_id, "{}") or "{}")
    except ValueError:
        return {}


def style_set(conn, chat_id, style):
    meta_set(conn, "card_style:%s" % chat_id, json.dumps(style))


def style_buttons():
    return [
        [{"text": "Neón", "callback_data": "style:neon"},
         {"text": "Oro", "callback_data": "style:gold"},
         {"text": "Hielo", "callback_data": "style:ice"}],
        [{"text": "Mono", "callback_data": "style:mono"},
         {"text": "Sangre", "callback_data": "style:blood"},
         {"text": "Reset", "callback_data": "style:reset"}],
    ]


def style_text(conn, chat_id):
    st = cards.resolve_style(style_get(conn, chat_id))
    return ("<b>Estilo de las tarjetas</b>\n"
            "Acento: <code>%s</code> · Números: <code>%s</code>\n"
            "Textos: <code>%s</code> · Fondo: %s\n\n"
            "<b>Presets:</b> /style neon · gold · ice · mono · blood\n"
            "<b>Colores:</b> /style accent #ff5500\n"
            "         /style number gold\n"
            "         /style text #ffffff\n"
            "<b>Fondo:</b> /style bg skull|chrome\n"
            "<b>Reset:</b> /style reset" % (
                st["accent"], st["number"], st["text"], st["bg"]))


def style_command(conn, token, chat_id, args, reply_to=None):
    st = style_get(conn, chat_id)
    if not args:
        send_html(token, chat_id, style_text(conn, chat_id), reply_to, style_buttons())
        return
    sub = args[0].lower()
    msg = None
    if sub == "reset":
        st = {}
        msg = "Estilo restaurado al de por defecto."
    elif sub in cards.PRESETS:
        st = dict(st)
        st["preset"] = sub
        msg = "Preset aplicado: <b>%s</b>" % sub
    elif sub in ("accent", "number", "text") and len(args) > 1:
        col = cards.parse_color(args[1])
        if not col:
            send_html(token, chat_id, "Color no válido. Usa <code>#ff5500</code> o un nombre "
                      "(gold, red, ice...).", reply_to)
            return
        st = dict(st)
        st[sub] = "#%02x%02x%02x" % col
        msg = "Color <b>%s</b> cambiado a <code>%s</code>" % (sub, st[sub])
    elif sub == "bg" and len(args) > 1 and args[1].lower() in ("skull", "chrome"):
        st = dict(st)
        st["bg"] = args[1].lower()
        msg = "Fondo cambiado a <b>%s</b>" % st["bg"]
    else:
        send_html(token, chat_id, "Uso:\n" + style_text(conn, chat_id), reply_to)
        return
    style_set(conn, chat_id, st)
    send_html(token, chat_id, msg + "\n\n" + style_text(conn, chat_id), reply_to, style_buttons())


VIP_DEFAULT = {
    "price": "0.1 SOL / mes",
    "channel": "",
    "perks": [
        "Calls en privado antes que en el grupo",
        "Tarjeta PNL con tu estilo propio",
        "Ranking completo y export a Excel",
        "Avisos extra de x2/x3/x5/x10",
    ],
}


def vip_config(conn):
    try:
        cfg = json.loads(meta_get(conn, "vip_config", "{}") or "{}")
    except ValueError:
        cfg = {}
    out = dict(VIP_DEFAULT)
    out.update(cfg)
    return out


def _vip_users(conn):
    try:
        return json.loads(meta_get(conn, "vip_users", "{}") or "{}")
    except ValueError:
        return {}


def vip_status(conn, user_id):
    """(activo, hasta_ts, nombre). until 0 = para siempre."""
    u = _vip_users(conn).get(str(user_id))
    if not u:
        return False, 0, None
    until = int(u.get("until") or 0)
    return (until == 0 or until > time.time()), until, u.get("name")


def vip_grant(conn, user_id, name=None, days=30):
    users = _vip_users(conn)
    until = 0 if not days else int(time.time()) + int(days) * 86400
    users[str(user_id)] = {"until": until, "name": name or ""}
    meta_set(conn, "vip_users", json.dumps(users))
    return until


def vip_revoke(conn, user_id):
    users = _vip_users(conn)
    if str(user_id) not in users:
        return False
    users.pop(str(user_id))
    meta_set(conn, "vip_users", json.dumps(users))
    return True


def vip_text(conn, user_id):
    cfg = vip_config(conn)
    active, until, _ = vip_status(conn, user_id)
    if active:
        estado = "VIP hasta el %s" % time.strftime("%d/%m/%Y", time.localtime(until)) \
            if until else "VIP de por vida"
    else:
        estado = "Todavía no eres VIP"
    perks = "\n".join("· %s" % p for p in cfg.get("perks") or [])
    canal = "\n<b>Canal VIP:</b> %s" % esc(cfg["channel"]) if cfg.get("channel") else ""
    return ("💎 <b>Saucex VIP</b>\n"
            "Tu estado: <b>%s</b>\n\n"
            "<b>Precio:</b> %s%s\n\n"
            "<b>Qué incluye</b>\n%s\n\n"
            "<i>Pago y alta en el canal privado se gestionan con el admin.</i>"
            % (estado, esc(cfg.get("price") or "s/d"), canal, perks))


def vip_command(conn, token, chat_id, args, frm, msg, is_admin=False, reply_to=None):
    sub = (args[0].lower() if args else "").strip()
    if not sub:
        send_html(token, chat_id, vip_text(conn, frm.get("id")), reply_to)
        return
    if sub not in ("add", "grant", "del", "revoke", "price", "channel", "list"):
        send_html(token, chat_id, vip_text(conn, frm.get("id")), reply_to)
        return
    if not is_admin:
        send_html(token, chat_id, "Solo un admin del grupo puede usar <code>/vip %s</code>." % sub,
                  reply_to)
        return
    if sub in ("add", "grant", "del", "revoke"):
        reply = msg.get("reply_to_message") or {}
        target = reply.get("from") or {}
        if not target.get("id"):
            send_html(token, chat_id, "Responde al mensaje de la persona: <code>/vip %s</code>." % sub,
                      reply_to)
            return
        uid, name = target["id"], target.get("username") or target.get("first_name") or ""
        if sub in ("add", "grant"):
            days = next((int(a) for a in args[1:] if a.isdigit()), 30)
            until = vip_grant(conn, uid, name, days)
            when = "para siempre" if not until else "hasta el %s" % time.strftime(
                "%d/%m/%Y", time.localtime(until))
            send_html(token, chat_id, "💎 <b>%s</b> ahora es VIP %s." % (esc(name or uid), when),
                      reply_to)
        else:
            ok = vip_revoke(conn, uid)
            send_html(token, chat_id, ("VIP retirado a <b>%s</b>." if ok else
                                       "<b>%s</b> no era VIP.") % esc(name or uid), reply_to)
    elif sub == "price":
        if not args[1:]:
            send_html(token, chat_id, "Uso: <code>/vip price 0.1 SOL / mes</code>", reply_to)
            return
        cfg = vip_config(conn)
        cfg["price"] = " ".join(args[1:])
        meta_set(conn, "vip_config", json.dumps(cfg))
        send_html(token, chat_id, "Precio VIP: <b>%s</b>" % esc(cfg["price"]), reply_to)
    elif sub == "channel":
        cfg = vip_config(conn)
        cfg["channel"] = args[1] if len(args) > 1 else ""
        meta_set(conn, "vip_config", json.dumps(cfg))
        send_html(token, chat_id, "Canal VIP: <b>%s</b>" % (esc(cfg["channel"]) or "ninguno"),
                  reply_to)
    elif sub == "list":
        users = _vip_users(conn)
        lines = ["💎 <b>VIPs (%d)</b>" % len(users)]
        for uid, u in list(users.items())[:40]:
            until = int(u.get("until") or 0)
            when = "para siempre" if not until else time.strftime("%d/%m/%Y", time.localtime(until))
            lines.append("· %s (%s) · %s" % (esc(u.get("name") or uid), uid, when))
        send_html(token, chat_id, "\n".join(lines) or "Sin VIPs todavía.", reply_to)


def api(method, token, params=None, timeout=70):
    url = API % (token, method)
    data = None
    if params:
        data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return json.loads(res.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError("%s %s: %s" % (method, exc.code, detail)) from None


def _multipart(fields, files):
    boundary = "----saucex" + uuid.uuid4().hex
    chunks = []
    for key, value in fields.items():
        chunks.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                       % (boundary, key, value)).encode("utf-8"))
    for key, (name, payload, ctype) in files.items():
        chunks.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
                       "Content-Type: %s\r\n\r\n" % (boundary, key, name, ctype)).encode("utf-8"))
        chunks.append(payload)
        chunks.append(b"\r\n")
    chunks.append(("--%s--\r\n" % boundary).encode("utf-8"))
    return boundary, b"".join(chunks)


def _send_file(method, token, chat_id, field, path, caption, reply_to=None, buttons=None):
    with open(path, "rb") as fh:
        payload = fh.read()
    ext = os.path.splitext(path)[1].lower()
    ctype = {".png": "image/png", ".gif": "image/gif", ".xlsx":
             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}.get(ext, "application/octet-stream")
    fields = {"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"}
    if reply_to:
        fields["reply_to_message_id"] = reply_to
    if buttons:
        fields["reply_markup"] = json.dumps({"inline_keyboard": buttons})
    boundary, body = _multipart(fields, {field: (os.path.basename(path), payload, ctype)})
    req = urllib.request.Request(API % (token, method), data=body,
                                 headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(req, timeout=90) as res:
        return json.loads(res.read().decode("utf-8", "replace"))


def send(token, chat_id, text, reply_to=None):
    send_html(token, chat_id, text, reply_to)


def send_html(token, chat_id, text, reply_to=None, buttons=None):
    text = text or " "
    if len(text) > 4000:
        text = text[:3990] + "\n…"
    params = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
              "disable_web_page_preview": "true"}
    if reply_to:
        params["reply_to_message_id"] = reply_to
    if buttons:
        params["reply_markup"] = json.dumps({"inline_keyboard": buttons})
    try:
        api("sendMessage", token, params)
        return True
    except Exception as exc:
        print("no se pudo enviar a %s: %s" % (chat_id, exc))
        return False


def send_photo(token, chat_id, photo, caption, reply_to=None, buttons=None):
    params = {"chat_id": chat_id, "photo": photo, "caption": caption[:1020],
              "parse_mode": "HTML"}
    if reply_to:
        params["reply_to_message_id"] = reply_to
    if buttons:
        params["reply_markup"] = json.dumps({"inline_keyboard": buttons})
    try:
        api("sendPhoto", token, params)
    except Exception as exc:
        print("sendPhoto fallo (%s), mando texto" % exc)
        send_html(token, chat_id, caption, reply_to, buttons)


def send_photo_file(token, chat_id, path, caption, reply_to=None, buttons=None):
    try:
        _send_file("sendPhoto", token, chat_id, "photo", path, caption[:1020],
                   reply_to, buttons)
    except Exception as exc:
        print("sendPhoto file fallo: %s" % exc)
        send_html(token, chat_id, caption, reply_to, buttons)


def send_animation(token, chat_id, path, caption, reply_to=None):
    with open(path, "rb") as fh:
        payload = fh.read()
    fields = {"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"}
    if reply_to:
        fields["reply_to_message_id"] = reply_to
    boundary, body = _multipart(fields, {"animation": (os.path.basename(path), payload, "image/gif")})
    req = urllib.request.Request(API % (token, "sendAnimation"), data=body,
                                 headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(req, timeout=60) as res:
        return json.loads(res.read().decode("utf-8", "replace"))


# ---------------------------------------------------------------- mercado

def market(mint):
    """Datos del mejor par: precio, mcap, liquidez, simbolo, imagen, socials..."""
    try:
        doc = common.fetch_json("https://api.dexscreener.com/latest/dex/tokens/%s" % mint)
    except Exception:
        return {}
    pairs = [p for p in (doc.get("pairs") or []) if (p.get("chainId") or "").lower() == "solana"]
    pairs = [p for p in pairs if p.get("priceUsd")]
    if not pairs:
        return {}
    pairs.sort(key=lambda p: (p.get("liquidity") or {}).get("usd") or 0, reverse=True)
    best = pairs[0]
    info = best.get("info") or {}
    prices = [float(p.get("priceUsd") or 0) for p in pairs]
    mcaps = [float(p.get("marketCap") or p.get("fdv") or 0) for p in pairs]
    return {
        "pair": best,
        "price": float(best.get("priceUsd") or 0) or None,
        "mcap": float(best.get("marketCap") or best.get("fdv") or 0) or None,
        # El pico se mide con el precio mas alto de todos los pares: al migrar
        # de pump.fun a otra DEX cambia el par "mejor" y si no, se queda corto.
        "price_high": max(prices) or None,
        "mcap_high": max(mcaps) or None,
        "liq": float((best.get("liquidity") or {}).get("usd") or 0),
        "sym": (best.get("baseToken") or {}).get("symbol"),
        "name": (best.get("baseToken") or {}).get("name"),
        "image": info.get("imageUrl") or caller.token_image(mint),
        "url": best.get("url"),
        "dex": best.get("dexId"),
        "created": best.get("pairCreatedAt"),
        "chg24": (best.get("priceChange") or {}).get("h24"),
        "vol24": (best.get("volume") or {}).get("h24"),
        "socials": info.get("socials") or [],
    }


def record(conn, chat_id, msg_id, user_id, username, mint, t):
    data = market(mint)
    sym, price, mcap = data.get("sym"), data.get("price"), data.get("mcap")
    cur = conn.execute(
        "INSERT OR IGNORE INTO calls(chat_id,msg_id,user_id,username,mint,t,sym,p0,peak,last,last_t,"
        "mcap0,peak_mc,last_mc,name,liq0,image) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (chat_id, msg_id, user_id, username, mint, t, sym, price, 1.0, price,
         int(time.time()) if price else None, mcap, mcap, mcap,
         data.get("name"), data.get("liq"), data.get("image")))
    conn.commit()
    return cur.rowcount > 0, sym, cur.lastrowid


# ---------------------------------------------------------------- tracking

def send_milestone(token, chat_id, row, m):
    path = os.path.join(common.ROOT, "gifs", "x%s.gif" % m)
    mult = float(row["peak"] or m)
    p = points.points(row["mcap0"], mult)
    text = "🔥 <b>%s</b> ya va por <b>x%.2f</b>\nCall de @%s · %s puntos" % (
        esc(row["sym"] or row["mint"][:6]), mult, esc(row["username"] or "anon"),
        ("+%.2f" % p) if p >= 0 else ("%.2f" % p))
    if row["mcap0"]:
        text += "\nMC al llamar %s · ahora %s" % (
            common.fmt_usd(row["mcap0"]), common.fmt_usd(row["peak_mc"] or row["mcap0"] * mult))
    text += "\nCA: <code>%s</code>" % row["mint"]
    gif = None
    try:
        gif = cards.milestone_gif(mult, row["sym"] or row["mint"][:6],
                                  tmp_path("x_%s.gif" % row["mint"][:8]))
    except Exception as exc:
        print("gif exacto fallo: %s" % exc)
    try:
        if gif and os.path.exists(gif):
            send_animation(token, chat_id, gif, text)
            ok = True
        elif m in (2, 3, 5, 10) and os.path.exists(path):
            send_animation(token, chat_id, path, text)
            ok = True
        else:
            ok = send_html(token, chat_id, text)
        if ok:
            print("hito x%s enviado: %s" % (m, row["mint"][:8]))
        else:
            print("hito x%s fallo, se reintenta: %s" % (m, row["mint"][:8]))
        return ok
    except Exception as exc:
        print("hito x%s fallo: %s" % (m, exc))
        return False


def send_migration(token, chat_id, row):
    text = ("🚀 <b>MIGRACIÓN</b>: <b>%s</b> ya salió a DEX\n"
            "Call de @%s · MC ahora %s\nCA: <code>%s</code>" % (
                esc(row["sym"] or row["mint"][:6]), esc(row["username"] or "anon"),
                common.fmt_usd(row.get("last_mc")), row["mint"]))
    try:
        return send_html(token, chat_id, text)
    except Exception as exc:
        print("migracion fallo: %s" % exc)
        return False


def send_drawdown(token, chat_id, row, dd):
    text = ("📉 <b>%s</b> ha caído un %.0f%% desde su ATH (x%.2f → x%.2f)\n"
            "ATH %s · ahora %s · call de @%s\nCA: <code>%s</code>" % (
                esc(row["sym"] or row["mint"][:6]), dd,
                float(row["peak"] or 1), float(row["last_mc"] or 0) / (row["mcap0"] or 1),
                common.fmt_usd(row["peak_mc"]), common.fmt_usd(row["last_mc"]),
                esc(row["username"] or "anon"), row["mint"]))
    try:
        return send_html(token, chat_id, text)
    except Exception as exc:
        print("drawdown fallo: %s" % exc)
        return False


def track(conn, limit=25, token=None, chat_id=None):
    """Actualiza precio, pico y avisa hitos, migraciones y drawdowns."""
    cut = int(time.time()) - TRACK_DAYS * 86400
    rows = conn.execute(
        "SELECT * FROM calls WHERE t >= ? AND (peak < 10000) "
        "ORDER BY last_t IS NOT NULL, last_t LIMIT ?", (cut, limit)).fetchall()
    n = 0
    alerting = bool(token and chat_id)
    handled = {}  # mint -> hitos ya gestionados en esta pasada (varias calls del mismo token)
    for r in rows:
        data = market(r["mint"])
        price, mcap = data.get("price"), data.get("mcap")
        if not price and not mcap:
            continue
        p0 = r["p0"] or price
        mcap0 = r["mcap0"]
        if not mcap0 and mcap:
            mcap0 = mcap / max(1.0, float(r["peak"] or 1.0))
        # El múltiplo se mide con el precio más alto de todos los pares y también
        # con el precio de entrada: tras migrar cambia el par principal.
        mults = []
        if data.get("mcap_high") and mcap0:
            mults.append(data["mcap_high"] / mcap0)
        if data.get("price_high") and p0:
            mults.append(data["price_high"] / p0)
        mult = max(mults) if mults else 1.0
        old_peak = float(r["peak"] or 1.0)
        peak = max(old_peak, mult)
        peak_mc = max(float(r["peak_mc"] or 0),
                      (mcap0 * peak) if mcap0 else (mcap or 0)) or None
        last_mc = mcap or (mcap0 * mult if mcap0 else None)
        ath_t = r["ath_t"]
        if peak > old_peak:
            ath_t = int(time.time())

        legacy = r["mcap0"] is None
        sent = json.loads(r["ms"]) if r["ms"] else []
        sent = [m for m in sent if isinstance(m, int)]
        reached = [m for m in X_MILESTONES if peak >= m and m not in sent]
        # Una call antigua sin historial no spamea hitos ya alcanzados.
        fresh = [] if (legacy and not sent) else reached

        mig_sent = int(r["mig_sent"] or 0)
        migrate = (not mig_sent and r["liq0"] is not None and float(r["liq0"]) < 1000
                   and data.get("liq", 0) >= 5000)
        dd_sent = json.loads(r["dd_sent"]) if r["dd_sent"] else []
        dd_fresh = None
        if peak_mc and peak_mc >= DD_MIN_ATH and last_mc:
            dd = 100 * (1 - last_mc / peak_mc)
            if DD_BAND[0] <= dd < DD_BAND[1] and "60-70" not in dd_sent:
                dd_fresh = dd

        row = dict(r)
        row.update({"peak": peak, "peak_mc": peak_mc, "mcap0": mcap0,
                    "last_mc": last_mc, "sym": data.get("sym") or r["sym"]})

        # Un aviso solo se marca como enviado si Telegram lo acepta: si falla,
        # se reintenta en la siguiente pasada. Y si dos usuarios llaman el mismo
        # token, el hito se avisa una sola vez.
        sent_ok = set()
        if alerting:
            seen = handled.setdefault(r["mint"], set())
            # Si entre dos medidas cruzó varios hitos, se manda solo el más alto
            # con el x exacto: no una ráfaga de GIFs.
            todo = [m for m in fresh if m not in seen]
            top = max(todo) if todo else None
            lower = [m for m in fresh if m != top]
            sent_ok.update(lower)
            seen.update(lower)
            if top is not None and send_milestone(token, chat_id, row, top):
                sent_ok.add(top)
                seen.add(top)
            elif top is None:
                sent_ok.update(fresh)
            if migrate and send_migration(token, chat_id, row):
                mig_sent = 1
            if dd_fresh is not None and send_drawdown(token, chat_id, row, dd_fresh):
                dd_sent.append("60-70")

        # Sin canal de avisos no se marca nada como enviado: otro proceso
        # (o el bot de Telegram) podrá avisarlo más tarde.
        new_ms = json.dumps(sorted(set(sent) | sent_ok)) if alerting else r["ms"]
        new_mig = mig_sent if alerting else r["mig_sent"]
        new_dd = json.dumps(dd_sent) if alerting else r["dd_sent"]

        conn.execute(
            "UPDATE calls SET p0=?, mcap0=?, peak=?, peak_mc=?, last=?, last_mc=?, last_t=?, "
            "ath_t=?, ms=?, mig_sent=?, dd_sent=? WHERE id=?",
            (p0, mcap0, peak, peak_mc, price, last_mc, int(time.time()), ath_t,
             new_ms, new_mig, new_dd, r["id"]))
        conn.commit()
        n += 1
        time.sleep(0.3)
    conn.commit()
    return n


# ---------------------------------------------------------------- ranking

PERIODS = {
    "1h": (1 / 24, "1 hora"), "12h": (0.5, "12 horas"), "1d": (1, "1 día"),
    "7d": (7, "7 días"), "1w": (7, "1 semana"), "2w": (14, "2 semanas"),
    "30d": (30, "30 días"), "1mo": (30, "1 mes"), "3mo": (90, "3 meses"),
    "all": (None, "todo el histórico"),
}


def parse_period(args, default=7):
    for a in args:
        key = a.lower()
        if key in PERIODS:
            return PERIODS[key]
        if key.endswith("d") and key[:-1].isdigit():
            return int(key[:-1]), "%s días" % key[:-1]
        if key.endswith("h") and key[:-1].isdigit():
            return int(key[:-1]) / 24, "%s horas" % key[:-1]
    return PERIODS["7d"] if default == 7 else (default, "%s días" % default)


def period_rows(conn, days=None):
    if days is None:
        return conn.execute("SELECT * FROM calls ORDER BY t").fetchall()
    cut = int(time.time()) - days * 86400
    return conn.execute("SELECT * FROM calls WHERE t >= ? ORDER BY t", (cut,)).fetchall()


def label(row):
    if row["username"]:
        return "@" + row["username"] if not str(row["username"]).startswith("@") else row["username"]
    return "anon %s" % str(row["user_id"] or "?")[-4:]


def _row(row, key, default=None):
    try:
        return row[key]
    except (IndexError, KeyError):
        return default


def call_mult(row):
    mcap0, last = _row(row, "mcap0"), _row(row, "last_mc")
    if mcap0 and last:
        return max(0.0, last / mcap0)
    return float(_row(row, "peak", 1.0) or 1.0)


def call_peak(row):
    return float(_row(row, "peak", 1.0) or 1.0)


def user_stats(rows):
    """Una entrada por usuario, con dedupe por mint (la mejor call de cada token)."""
    per = {}
    for r in rows:
        key = r["user_id"] or r["username"] or "?"
        s = per.setdefault(key, {"label": label(r), "calls": {}, "rows": []})
        s["label"] = label(r)
        s["rows"].append(r)
        best = s["calls"].get(r["mint"])
        item = {"peak": call_peak(r), "now": call_mult(r), "mcap0": _row(r, "mcap0") or 0,
                "sym": r["sym"], "t": r["t"], "mint": r["mint"]}
        if best is None or item["peak"] > best["peak"]:
            s["calls"][r["mint"]] = item
    out = []
    for s in per.values():
        calls = list(s["calls"].values())
        peaks = [c["peak"] for c in calls]
        pts = [points.points(c["mcap0"], c["peak"]) for c in calls]
        out.append({
            "label": s["label"], "calls": len(calls), "peaks": peaks,
            "median": common.median(peaks) or 1.0, "best": max(peaks) if peaks else 1.0,
            "avg": sum(peaks) / len(peaks) if peaks else 1.0,
            "hit": sum(1 for p in peaks if p >= 2) / len(peaks) if peaks else 0,
            "points": sum(pts), "items": calls,
        })
    out.sort(key=lambda s: (s["points"], s["median"], s["best"]), reverse=True)
    return out


def group_stats(rows):
    table = user_stats(rows)
    peaks = [p for s in table for p in s["peaks"]]
    return {
        "calls": len(peaks), "callers": len(table),
        "median": common.median(peaks) or 1.0, "best": max(peaks) if peaks else 1.0,
        "hit": sum(1 for p in peaks if p >= 2) / len(peaks) if peaks else 0,
        "points": sum(s["points"] for s in table),
        "top_callers": table,
    }


def leaderboard_text(conn, days=7, period_label="7 días", top=10):
    rows = period_rows(conn, days)
    table = user_stats(rows)
    if not table:
        return "🏆 <b>RANKING</b> · %s\nAún no hay calls." % esc(period_label)
    g = group_stats(rows)
    lines = ["🏆 <b>RANKING</b> · %s · Saucex Calls" % esc(period_label), ""]
    for i, s in enumerate(table[:top], 1):
        lines.append("%2d. %s · <b>%.1f pts</b> · %d calls · hit %.0f%% · mediana x%.2f · mejor x%.2f" % (
            i, esc(s["label"]), s["points"], s["calls"], 100 * s["hit"], s["median"], s["best"]))
    lines += ["", "📊 Grupo: %d calls de %d callers · mediana x%.2f · hit %.0f%% · mejor x%.2f" % (
        g["calls"], g["callers"], g["median"], 100 * g["hit"], g["best"])]
    return "\n".join(lines)


def lb_buttons(days):
    labels = [("1D", 1), ("1W", 7), ("1M", 30), ("ALL", None)]
    return [[{"text": ("· %s ·" % name) if days == d else name, "callback_data": "lb:%s" % (d or "all")}
             for name, d in labels]]


def caller_profile_text(conn, user_id=None, username=None, days=None):
    rows = period_rows(conn, days)
    if user_id is None and username:
        rows = [r for r in rows if (r["username"] or "").lstrip("@").lower() == username.lstrip("@").lower()]
    else:
        rows = [r for r in rows if r["user_id"] == user_id]
    if not rows:
        return "Sin calls de ese usuario todavía."
    s = user_stats(rows)[0]
    g = group_stats(period_rows(conn, days))
    rank = next((i for i, x in enumerate(g["top_callers"], 1) if x["label"] == s["label"]), "?")
    lines = [
        "🧠 <b>%s</b> · #%s del grupo" % (esc(s["label"]), rank),
        "",
        "<b>%.1f puntos</b> · %d calls · hit %.0f%% · mediana x%.2f · media x%.2f · mejor x%.2f" % (
            s["points"], s["calls"], 100 * s["hit"], s["median"], s["avg"], s["best"]),
        "Consistencia: %.0f%% de las calls dieron X (2x o más)" % (100 * s["hit"]),
    ]
    top = sorted(s["items"], key=lambda c: c["peak"], reverse=True)[:3]
    lines += ["", "<b>Top 3 calls</b>"]
    for i, c in enumerate(top, 1):
        lines.append("%d. %s · ATH x%.2f · ahora x%.2f · %s" % (
            i, esc(c["sym"] or c["mint"][:6]), c["peak"], c["now"], common.utc(c["t"])[:10]))
    lines += ["", "<b>Últimas 5</b>"]
    for c in sorted(s["items"], key=lambda c: c["t"] or 0, reverse=True)[:5]:
        lines.append("  %s · x%.2f · %s" % (
            esc(c["sym"] or c["mint"][:6]), c["peak"], common.utc(c["t"])[:10]))
    ach = achievements(rows, period_rows(conn, None), s)
    if ach:
        lines += ["", "🎖 " + " · ".join(ach)]
    return "\n".join(lines)


def achievements(rows, all_rows, stat):
    out = []
    calls = stat["calls"]
    if calls >= 1:
        out.append("🌱 primera call")
    if calls >= 10:
        out.append("📚 10 calls")
    if stat["best"] >= 5:
        out.append("🏆 x5 hunter")
    if stat["best"] >= 10:
        out.append("🌕 x10 hunter")
    if calls >= 5 and stat["hit"] >= 0.5:
        out.append("🧠 consistente")
    if calls >= 5 and stat["median"] >= 2:
        out.append("🎯 francotirador")

    # Alpha caller: primera call de un token que luego llamaron 3+ personas.
    firsts = {}
    for r in all_rows:
        firsts.setdefault(r["mint"], []).append(r)
    alpha = 0
    for group in firsts.values():
        users = {r["user_id"] for r in group}
        if len(users) >= 3:
            earliest = min(group, key=lambda r: r["t"] or 0)
            if earliest["label"] == stat["label"] or (earliest["username"] and
                                                     "@" + earliest["username"] == stat["label"]):
                alpha += 1
    if alpha:
        out.append("🥇 alpha caller · %d" % alpha)
    return out


def calls_text(conn, days=1, period_label="1 día", min_mult=None, top=20):
    rows = period_rows(conn, days)
    if not rows:
        return "📞 Sin calls en ese periodo."
    if min_mult:
        rows = [r for r in rows if call_mult(r) >= min_mult]
        if not rows:
            return "📞 Ninguna call del periodo está ahora por encima de x%s." % min_mult
        lines = ["📈 <b>SCREENER</b> · %s · ahora ≥ x%s" % (esc(period_label), min_mult), ""]
        rows.sort(key=lambda r: call_mult(r), reverse=True)
        for r in rows[:50]:
            lines.append("%s · %s · entra %s → ahora %s · <b>x%.2f</b>" % (
                esc(r["sym"] or r["mint"][:6]), esc(label(r)),
                common.fmt_usd(r["mcap0"]), common.fmt_usd(r["last_mc"]), call_mult(r)))
        return "\n".join(lines)

    peaks = [call_peak(r) for r in rows]
    nows = [call_mult(r) for r in rows]
    best = max(rows, key=call_peak)
    lines = [
        "📞 <b>ÚLTIMAS CALLS</b> · %s" % esc(period_label),
        "PNL ahora: media x%.2f 🟢 %d / 🔴 %d" % (
            sum(nows) / len(nows), sum(1 for x in nows if x >= 1), sum(1 for x in nows if x < 1)),
        "ATH medio: x%.2f · mejor: %s x%.2f · hit 2x: %.0f%%" % (
            sum(peaks) / len(peaks), esc(best["sym"] or best["mint"][:6]), call_peak(best),
            100 * sum(1 for p in peaks if p >= 2) / len(peaks)),
        "",
    ]
    for r in sorted(rows, key=lambda r: r["t"] or 0, reverse=True)[:top]:
        lines.append("%s · %s · ahora x%.2f · ATH x%.2f · %s" % (
            esc(r["sym"] or r["mint"][:6]), esc(label(r)), call_mult(r), call_peak(r),
            common.utc(r["t"])[:10]))
    return "\n".join(lines)


def first_call_text(conn, mint):
    rows = conn.execute("SELECT * FROM calls WHERE mint=? ORDER BY t", (mint,)).fetchall()
    if not rows:
        return "No tengo calls de <code>%s</code>." % mint
    first = rows[0]
    others = []
    seen = {first["user_id"]}
    for r in rows[1:]:
        if r["user_id"] not in seen:
            seen.add(r["user_id"])
            others.append(label(r))
    lines = [
        "🥇 <b>Primera call de %s</b>: %s" % (esc(first["sym"] or mint[:6]), esc(label(first))),
        "hace %s · ATH x%.2f · ahora x%.2f" % (
            _age_text(time.time() - (first["t"] or 0)), call_peak(first), call_mult(first)),
        "CA: <code>%s</code>" % mint,
    ]
    if others:
        lines.append("Después la llamaron %d más: %s" % (len(others), esc(", ".join(others[:8]))))
    return "\n".join(lines)


def project_calls_text(conn, mint):
    rows = conn.execute("SELECT * FROM calls WHERE mint=? ORDER BY t", (mint,)).fetchall()
    if not rows:
        return "No tengo calls de <code>%s</code>." % mint
    sym = rows[0]["sym"] or mint[:6]
    lines = ["🔎 <b>CALLS DE %s</b> (%d)" % (esc(sym), len(rows)), ""]
    for i, r in enumerate(rows, 1):
        lines.append("%d. %s · %s · ATH x%.2f · ahora x%.2f" % (
            i, esc(label(r)), common.utc(r["t"])[:16].replace("T", " "),
            call_peak(r), call_mult(r)))
    lines += ["", "Primera: %s · CA: <code>%s</code>" % (esc(label(rows[0])), mint)]
    return "\n".join(lines)


# ---------------------------------------------------------------- token info

def _price(v):
    if not v:
        return "s/d"
    if v >= 0.01:
        return "$%.4f" % v
    if v >= 0.0001:
        return "$%.6f" % v
    return "$%.8f" % v


def _age_text(seconds):
    seconds = max(0, int(seconds))
    if seconds >= 86400:
        return "%dd %dh" % (seconds // 86400, seconds % 86400 // 3600)
    if seconds >= 3600:
        return "%dh %dm" % (seconds // 3600, seconds % 3600 // 60)
    return "%dm" % (seconds // 60)


def _age(ms):
    if not ms:
        return None
    return _age_text(time.time() - ms / 1000)


def token_card(mint):
    """Ficha del token: caption HTML, imagen y botones, listos para sendPhoto."""
    data = market(mint)
    try:
        rug = caller.rug_data(mint)
    except Exception:
        rug = {}
    pair = data.get("pair") or {}
    base = pair.get("baseToken") or {}
    meta = rug.get("tokenMeta") or {}
    sym = esc(base.get("symbol") or meta.get("symbol") or mint[:6])
    name = base.get("name") or meta.get("name")
    lines = ["📣 <b>%s</b>%s" % (sym, " (%s)" % esc(name) if name else "")]
    price, mc = data.get("price"), data.get("mcap")
    if price or mc:
        lines.append("Precio: <b>%s</b> · MC: %s" % (_price(price), common.fmt_usd(mc)))
    if data.get("liq") or data.get("vol24"):
        lines.append("Liquidez: %s · Vol 24h: %s" % (
            common.fmt_usd(data.get("liq")), common.fmt_usd(data.get("vol24"))))
    chg, age = data.get("chg24"), _age(data.get("created"))
    if chg is not None or age:
        bits = []
        if chg is not None:
            bits.append("24h: %+.1f%%" % float(chg))
        if age:
            bits.append("par: %s" % age)
        lines.append(" · ".join(bits))
    top10 = caller.top10_pct(rug) if rug else None
    if top10 is not None and rug.get("topHolders"):
        lines.append("Top10: %.1f%% · Holders: %s · Mint/Freeze: %s/%s" % (
            top10, rug.get("totalHolders") or "s/d",
            "sí" if rug.get("mintAuthority") else "no",
            "sí" if rug.get("freezeAuthority") else "no"))
    risks = [r.get("name") for r in (rug.get("risks") or []) if r.get("name")]
    if rug:
        lines.append("Riesgos: %s" % (esc(", ".join(risks[:3])) if risks else "ninguno detectado"))
    lines.append("CA: <code>%s</code>" % mint)
    buttons = [[
        {"text": "Axiom", "url": "https://axiom.trade/token/%s?chain=sol" % mint},
        {"text": "DexScreener", "url": data.get("url") or "https://dexscreener.com/solana/%s" % mint},
    ], [{"text": "RugCheck", "url": "https://rugcheck.xyz/tokens/%s" % mint}]]
    for soc in (data.get("socials") or [])[:2]:
        if soc.get("url"):
            buttons.append([{"text": str(soc.get("type") or "web").capitalize(), "url": soc["url"]}])
    return {"caption": "\n".join(lines), "image": data.get("image"), "buttons": buttons}


def card_message(token, chat_id, mint, status, reply_to=None):
    card = token_card(mint)
    caption = card["caption"] + "\n\n" + status
    if len(caption) > 1024:
        caption = caption[:1020] + "…"
    if card["image"]:
        send_photo(token, chat_id, card["image"], caption, reply_to, card["buttons"])
    else:
        send_html(token, chat_id, caption, reply_to, card["buttons"])


def holders_text(mint):
    rug = caller.rug_data(mint)
    if not rug:
        return "No pude leer los holders ahora mismo."
    known = rug.get("knownAccounts") or {}
    holders = [h for h in (rug.get("topHolders") or []) if h.get("address") not in known]
    total = rug.get("totalHolders")
    lines = ["💎 <b>HOLDERS</b> · %s" % esc((rug.get("tokenMeta") or {}).get("symbol") or mint[:6])]
    top10 = caller.top10_pct(rug)
    lines.append("Top10 (sin pools): %.1f%% · Total holders: %s" % (top10, total or "s/d"))
    for i, h in enumerate(holders[:10], 1):
        owner = h.get("owner") or h.get("address")
        lines.append("%2d. <code>%s…</code> · %.2f%%%s" % (
            i, owner[:6], float(h.get("pct") or 0), " · insider" if h.get("insider") else ""))
    if not holders:
        lines.append("Sin datos de holders.")
    return "\n".join(lines)


def deployer_text(mint):
    rug = caller.rug_data(mint)
    if not rug:
        return "No pude leer el creador ahora mismo."
    creator = rug.get("creator")
    tokens = rug.get("creatorTokens") or []
    lines = ["👷 <b>DEV</b> · %s" % esc((rug.get("tokenMeta") or {}).get("symbol") or mint[:6])]
    if creator:
        lines.append("Creador: <code>%s</code>" % creator)
        lines.append("Solscan: https://solscan.io/account/%s" % creator)
    else:
        lines.append("Creador: no registrado en la cadena.")
    if isinstance(tokens, list) and tokens:
        lines.append("Tokens lanzados: %d" % len(tokens))
        for tk in tokens[:5]:
            if isinstance(tk, dict):
                lines.append("  · %s · %s" % (
                    esc(tk.get("symbol") or tk.get("mint") or "?"),
                    common.fmt_usd(tk.get("marketCap") or tk.get("mcap"))))
    bal = rug.get("creatorBalance")
    if bal:
        lines.append("Balance del creador: %s" % bal)
    return "\n".join(lines)


def socials_text(mint):
    data = market(mint)
    socials = data.get("socials") or []
    if not socials:
        return "No hay redes sociales publicadas para ese token."
    lines = ["🌐 <b>REDES</b> · %s" % esc(data.get("sym") or mint[:6])]
    for soc in socials:
        lines.append("· %s: %s" % (esc(str(soc.get("type") or "web").capitalize()), esc(soc.get("url"))))
    return "\n".join(lines)


def export_leaderboard(conn, days, period_label, path):
    from openpyxl import Workbook
    rows = period_rows(conn, days)
    table = user_stats(rows)
    wb = Workbook()
    sh = wb.active
    sh.title = "Calls"
    sh.append(["hora", "caller", "token", "CA", "mcap al llamar", "ATH multiple",
               "multiple ahora", "puntos"])
    for r in rows:
        sh.append([common.utc(r["t"]), label(r), r["sym"], r["mint"], r["mcap0"],
                   round(call_peak(r), 4), round(call_mult(r), 4),
                   points.points(r["mcap0"], call_peak(r))])
    sm = wb.create_sheet("Resumen")
    g = group_stats(rows)
    for key, value in (("periodo", period_label), ("calls", g["calls"]),
                       ("callers", g["callers"]), ("mediana", round(g["median"], 4)),
                       ("mejor", round(g["best"], 4)), ("hit 2x", round(g["hit"], 4)),
                       ("puntos", round(g["points"], 2))):
        sm.append([key, value])
    top = wb.create_sheet("Top Callers")
    top.append(["#", "caller", "puntos", "calls", "hit rate", "mediana", "mejor"])
    for i, s in enumerate(table, 1):
        top.append([i, s["label"], round(s["points"], 2), s["calls"],
                    round(s["hit"], 4), round(s["median"], 4), round(s["best"], 4)])
    wb.save(path)
    return path


# ---------------------------------------------------------------- comandos

def _reply_mint(conn, msg, args):
    if args:
        return args[0]
    reply = msg.get("reply_to_message") or {}
    text = reply.get("text") or reply.get("caption") or ""
    cands = calls_log.MINT_RE.findall(text)
    return cands[0] if cands else None


HELP = ("🤖 <b>Saucex Calls Bot</b>\n\n"
        "<b>Ranking</b>\n"
        "/lb [1d|7d|30d|all] [top] · ranking con puntos\n"
        "/lb me · /lb @usuario · tus estadísticas\n"
        "/calls [periodo] [Nx] · últimas calls o screener\n"
        "/fc &lt;ca&gt; · quién llamó primero\n"
        "/check &lt;ca&gt; · todas las calls de un token\n"
        "/kol [@usuario] · ficha del caller y logros\n\n"
        "<b>Tarjetas y datos</b>\n"
        "/pnl &lt;ca&gt; · tarjeta PNL\n"
        "/gpnl [periodo] · resumen del grupo\n"
        "/elb [periodo] · exportar a Excel\n"
        "/th &lt;ca&gt; · top holders\n"
        "/dev &lt;ca&gt; · creador del token\n"
        "/soc &lt;ca&gt; · redes sociales\n"
        "/price &lt;ca&gt; · ficha del token\n"
        "/style · colores y fondo de las tarjetas\n"
        "/vip · membresía VIP y sus ventajas\n\n"
        "Pega un contrato de token y lo apunto solo. "
        "Los avisos x2/x3/x5/x10, migración y drawdown salen solos.")


def command(text):
    if not text or not text.startswith("/"):
        return None, []
    parts = text.split()
    name = parts[0].split("@")[0].lower()
    return name, parts[1:]


def group_name(conn, token, chat_id):
    key = "chat_title:%s" % chat_id
    cached = meta_get(conn, key)
    if cached:
        return cached
    try:
        title = (api("getChat", token, {"chat_id": chat_id}).get("result") or {}).get("title")
        if title:
            meta_set(conn, key, title)
            return title
    except Exception:
        pass
    return "Saucex Calls"


def pnl_command(conn, token, chat_id, mint, reply_to):
    rows = conn.execute("SELECT * FROM calls WHERE mint=? ORDER BY t", (mint,)).fetchall()
    if not rows:
        send_html(token, chat_id, "No tengo esa call. Pega primero el contrato en el grupo.", reply_to)
        return
    r = rows[0]
    data = market(mint)
    call = dict(r)
    call.update({"mcap0": r["mcap0"] or (data.get("mcap") or 0),
                 "peak_mc": r["peak_mc"] or 0, "last_mc": r["last_mc"] or data.get("mcap"),
                 "name": r["name"] or data.get("name")})
    path = tmp_path("pnl_%s_%s.png" % (mint[:8], int(time.time())))
    try:
        cards.share_card(call, path, data.get("image"), style=style_get(conn, chat_id))
        send_photo_file(token, chat_id, path, "💸 <b>%s</b> · call de %s" % (
            esc(call["sym"] or mint[:6]), esc(label(r))), reply_to)
    except Exception as exc:
        print("pnl card fallo: %s" % exc)
        send_html(token, chat_id, "No pude generar la tarjeta: %s" % esc(str(exc)[:80]), reply_to)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def gpnl_command(conn, token, chat_id, args, reply_to):
    days, period_label = parse_period(args)
    rows = period_rows(conn, days)
    if not rows:
        send_html(token, chat_id, "Sin calls en ese periodo.", reply_to)
        return
    g = group_stats(rows)
    path = tmp_path("gpnl_%s.png" % int(time.time()))
    try:
        cards.group_card(g, period_label, group_name(conn, token, chat_id), path,
                         style=style_get(conn, chat_id))
        send_photo_file(token, chat_id, path, "📊 Resumen del grupo · %s" % esc(period_label), reply_to)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def elb_command(conn, token, chat_id, args, reply_to):
    days, period_label = parse_period(args)
    path = tmp_path("ranking_%s.xlsx" % int(time.time()))
    try:
        export_leaderboard(conn, days, period_label, path)
        _send_file("sendDocument", token, chat_id, "document", path,
                   "📊 Ranking · %s" % esc(period_label), reply_to)
    except ImportError:
        send_html(token, chat_id, "Falta openpyxl en el PC para exportar a Excel.", reply_to)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def handle(conn, token, upd, chat_id, bot_id):
    msg = upd.get("message") or upd.get("channel_post") or {}
    chat = msg.get("chat") or {}
    if chat.get("type") not in ("group", "supergroup", "channel"):
        return
    if chat_id is not None and chat.get("id") != chat_id:
        return
    frm = msg.get("from") or {}
    if bot_id and frm.get("id") == bot_id:
        return
    text = msg.get("text") or msg.get("caption") or ""
    name, args = command(text)
    cid, mid = chat["id"], msg.get("message_id")
    if name:
        if name in ("/lb", "/ranking", "/rank", "/top"):
            if args and args[0].lower() == "me":
                send_html(token, cid, caller_profile_text(conn, user_id=frm.get("id")), mid)
            elif args and args[0].startswith("@"):
                send_html(token, cid, caller_profile_text(conn, username=args[0]), mid)
            else:
                days, period_label = parse_period(args)
                top = next((int(a) for a in args if a.isdigit()), 10)
                send_html(token, cid, leaderboard_text(conn, days, period_label, top), mid,
                          lb_buttons(days))
        elif name in ("/stats", "/kol", "/profile"):
            if args and args[0].startswith("@"):
                send_html(token, cid, caller_profile_text(conn, username=args[0]), mid)
            elif args and args[0].lower() == "me":
                send_html(token, cid, caller_profile_text(conn, user_id=frm.get("id")), mid)
            else:
                send_html(token, cid, caller_profile_text(conn, user_id=frm.get("id")), mid)
        elif name == "/me":
            send_html(token, cid, caller_profile_text(conn, user_id=frm.get("id")), mid)
        elif name in ("/calls", "/last"):
            days, period_label = parse_period(args, default=1)
            min_mult = None
            for a in args:
                if a.lower().endswith("x") and a[:-1].replace(".", "").isdigit():
                    min_mult = float(a[:-1])
            send_html(token, cid, calls_text(conn, days, period_label, min_mult), mid)
        elif name == "/fc":
            mint = _reply_mint(conn, msg, args)
            if mint:
                send_html(token, cid, first_call_text(conn, mint), mid)
            else:
                send(token, cid, "Uso: /fc <contrato> o responde a una call.", mid)
        elif name == "/check":
            mint = _reply_mint(conn, msg, args)
            if mint:
                send_html(token, cid, project_calls_text(conn, mint), mid)
            else:
                send(token, cid, "Uso: /check <contrato> o responde a una call.", mid)
        elif name in ("/pnl", "/gpnl", "/elb"):
            if name == "/gpnl":
                gpnl_command(conn, token, cid, args, mid)
            elif name == "/elb":
                elb_command(conn, token, cid, args, mid)
            else:
                mint = _reply_mint(conn, msg, args)
                if mint:
                    pnl_command(conn, token, cid, mint, mid)
                else:
                    send(token, cid, "Uso: /pnl <contrato> o responde a una call.", mid)
        elif name == "/th":
            mint = _reply_mint(conn, msg, args)
            if mint:
                send_html(token, cid, holders_text(mint), mid)
            else:
                send(token, cid, "Uso: /th <contrato>.", mid)
        elif name == "/dev":
            mint = _reply_mint(conn, msg, args)
            if mint:
                send_html(token, cid, deployer_text(mint), mid)
            else:
                send(token, cid, "Uso: /dev <contrato>.", mid)
        elif name == "/soc":
            mint = _reply_mint(conn, msg, args)
            if mint:
                send_html(token, cid, socials_text(mint), mid)
            else:
                send(token, cid, "Uso: /soc <contrato>.", mid)
        elif name in ("/price", "/p"):
            mint = _reply_mint(conn, msg, args)
            if mint:
                card_message(token, cid, mint, "📈 Datos de DexScreener", mid)
            else:
                send(token, cid, "Uso: /price <contrato>.", mid)
        elif name == "/style":
            style_command(conn, token, cid, args, mid)
        elif name == "/vip":
            admin = False
            if args and args[0].lower() in ("add", "grant", "del", "revoke", "price",
                                            "channel", "list"):
                try:
                    member = (api("getChatMember", token, {
                        "chat_id": cid, "user_id": frm.get("id")}).get("result") or {})
                    admin = member.get("status") in ("creator", "administrator")
                except Exception:
                    admin = False
            vip_command(conn, token, cid, args, frm, msg, admin, mid)
        elif name == "/alerts":
            send_html(token, cid,
                      "🔔 Avisos activos: x%s, migración a DEX y caída %s%% desde el ATH." % (
                          "/x".join(str(m) for m in X_MILESTONES), DD_BAND[0]), mid)
        elif name in ("/help", "/start"):
            send_html(token, cid, HELP, mid)
        return

    known = calls_log.known_mints()
    accepted = calls_log.extract_mints(text, known, calls_log.check_mint)
    user = frm.get("username") or "anon"
    if not accepted:
        cands = calls_log.MINT_RE.findall(text or "")
        if cands:
            send(token, cid, "❌ No parece un token de Solana: %s" % cands[0][:8], mid)
        return
    for mint in accepted:
        ok, sym, row_id = record(conn, cid, mid, frm.get("id"),
                                 frm.get("username") or frm.get("first_name"), mint,
                                 msg.get("date") or int(time.time()))
        status = "✅ Apuntada de @%s" % user if ok else "ℹ️ Ya estaba apuntada"
        buttons = [[{"text": "🙈 Solo estaba mirando", "callback_data": "scan:%s" % row_id}]] if ok else None
        try:
            card = token_card(mint)
            caption = card["caption"] + "\n\n" + status
            if card["image"]:
                send_photo(token, cid, card["image"], caption[:1024], mid, buttons or card["buttons"])
            else:
                send_html(token, cid, caption, mid, buttons or card["buttons"])
        except Exception as exc:
            print("ficha fallo %s: %s" % (mint[:8], exc))
            send(token, cid, "📣 %s\n%s" % (sym or mint[:6], status), mid)


def handle_callback(conn, token, upd, bot_id):
    cq = upd.get("callback_query") or {}
    data = cq.get("data") or ""
    msg = cq.get("message") or {}
    cid = (msg.get("chat") or {}).get("id")
    mid = msg.get("message_id")
    frm = cq.get("from") or {}
    if not cid:
        return
    if data.startswith("scan:"):
        row_id = data.split(":", 1)[1]
        row = conn.execute("SELECT * FROM calls WHERE id=?", (row_id,)).fetchone()
        if not row or row["user_id"] != frm.get("id"):
            api("answerCallbackQuery", token, {"callback_query_id": cq.get("id"),
                                               "text": "Solo quien hizo la call puede retirarla."})
            return
        if time.time() - (row["t"] or 0) > 120:
            api("answerCallbackQuery", token, {"callback_query_id": cq.get("id"),
                                               "text": "Ya pasaron los 2 minutos."})
            return
        conn.execute("DELETE FROM calls WHERE id=?", (row_id,))
        conn.commit()
        api("answerCallbackQuery", token, {"callback_query_id": cq.get("id"), "text": "Call retirada."})
        try:
            api("editMessageReplyMarkup", token, {"chat_id": cid, "message_id": mid,
                                                 "reply_markup": json.dumps({"inline_keyboard": []})})
        except Exception:
            pass
    elif data.startswith("lb:"):
        raw = data.split(":", 1)[1]
        days = None if raw == "all" else int(raw)
        period_label = PERIODS["all"][1] if days is None else "%s días" % days
        api("answerCallbackQuery", token, {"callback_query_id": cq.get("id")})
        try:
            api("editMessageText", token, {
                "chat_id": cid, "message_id": mid, "parse_mode": "HTML",
                "text": leaderboard_text(conn, days, period_label),
                "reply_markup": json.dumps({"inline_keyboard": lb_buttons(days)}),
                "disable_web_page_preview": "true"})
        except Exception as exc:
            print("editar ranking fallo: %s" % exc)
    elif data.startswith("style:"):
        name = data.split(":", 1)[1]
        style_set(conn, cid, {} if name == "reset" else {"preset": name})
        api("answerCallbackQuery", token, {"callback_query_id": cq.get("id"),
                                           "text": "Estilo: %s" % name})
        try:
            api("editMessageText", token, {
                "chat_id": cid, "message_id": mid, "parse_mode": "HTML",
                "text": style_text(conn, cid),
                "reply_markup": json.dumps({"inline_keyboard": style_buttons()}),
                "disable_web_page_preview": "true"})
        except Exception as exc:
            print("editar estilo fallo: %s" % exc)


def tracker_loop(db_path, token, chat_id):
    conn = db_open(db_path)
    while True:
        time.sleep(TRACK_SECONDS)
        try:
            n = track(conn, token=token, chat_id=chat_id)
            if n:
                print("tracker: %d picos medidos" % n)
        except Exception as exc:
            print("tracker error: %s" % exc)


def main():
    ap = argparse.ArgumentParser(description="Bot del grupo con ranking de calls.")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--chat", type=int, help="solo este grupo")
    ap.add_argument("--once", action="store_true", help="una pasada y salir")
    ap.add_argument("--no-track", action="store_true", help="sin hilo de picos")
    ap.add_argument("--log", help="escribe la salida en este archivo (para arranque oculto)")
    args = ap.parse_args()

    if args.log:
        fh = open(args.log, "a", encoding="utf-8", buffering=1)
        sys.stdout = fh
        sys.stderr = fh

    load_dotenv(os.path.join(common.ROOT, ".env"))

    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        sys.exit("falta TELEGRAM_BOT_TOKEN")
    chat_env = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    chat_id = args.chat if args.chat is not None else (
        int(chat_env) if chat_env.lstrip("-").isdigit() else None)

    conn = db_open(args.db)
    bot_id = (api("getMe", token).get("result") or {}).get("id")
    print("bot @%s en marcha (grupo %s)" % (bot_id, chat_id or "cualquiera"))

    if not args.no_track:
        threading.Thread(target=tracker_loop, args=(args.db, token, chat_id),
                         daemon=True).start()

    while True:
        offset = int(meta_get(conn, "offset", 0))
        try:
            res = api("getUpdates", token, {"offset": offset, "timeout": 50})
            updates = res.get("result") or []
        except Exception as exc:
            print("getUpdates fallo: %s" % exc)
            time.sleep(5)
            continue
        for upd in updates:
            try:
                if upd.get("callback_query"):
                    handle_callback(conn, token, upd, bot_id)
                else:
                    handle(conn, token, upd, chat_id, bot_id)
            except Exception as exc:
                print("error con update %s: %s" % (upd.get("update_id"), exc))
            offset = max(offset, (upd.get("update_id") or 0) + 1)
            meta_set(conn, "offset", offset)
        if args.once:
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
