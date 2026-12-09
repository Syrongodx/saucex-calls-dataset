#!/usr/bin/env python3
"""Bot del grupo de Telegram: registra calls, mide picos y publica el ranking.

Proceso siempre encendido con long polling de Telegram: responde al instante,
guarda todo en SQLite y actualiza los multiples en segundo plano.

    python tools/tg_bot.py                 # bucle principal
    python tools/tg_bot.py --once          # una pasada (prueba)
    python tools/tg_bot.py --db calls.db --chat -1005711621836

Comandos en el grupo:
    /ranking [7d|30d|all]   ranking de callers
    /me                     tus calls
    /help                   ayuda

Variables de entorno: TELEGRAM_BOT_TOKEN (obligatoria), TELEGRAM_CHAT_ID
(opcional: limita el bot a ese grupo).
"""

import argparse
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import calls_log  # noqa: E402
import caller  # noqa: E402

API = "https://api.telegram.org/bot%s/%s"
DB = os.path.join(common.ROOT, "calls.db")
TRACK_SECONDS = 600
TRACK_DAYS = 7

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
    UNIQUE(chat_id, msg_id, mint)
);
CREATE INDEX IF NOT EXISTS calls_user ON calls(user_id);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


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
    return conn


def meta_get(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def meta_set(conn, key, value):
    conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
    conn.commit()


def api(method, token, params=None, timeout=70):
    url = API % (token, method)
    data = None
    if params:
        data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8", "replace"))


def send(token, chat_id, text, reply_to=None):
    params = {"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}
    if reply_to:
        params["reply_to_message_id"] = reply_to
    try:
        api("sendMessage", token, params)
    except Exception as exc:
        print("no se pudo enviar a %s: %s" % (chat_id, exc))


def token_info(mint):
    """(simbolo, precio) de DexScreener, o (None, None) si aun no hay par."""
    try:
        doc = common.fetch_json("https://api.dexscreener.com/latest/dex/tokens/%s" % mint)
        pairs = [p for p in (doc.get("pairs") or []) if p.get("priceUsd")]
        if not pairs:
            return None, None
        pairs.sort(key=lambda p: p.get("liquidity", {}).get("usd") or 0, reverse=True)
        best = pairs[0]
        return (best.get("baseToken") or {}).get("symbol"), float(best["priceUsd"])
    except Exception:
        return None, None


def record(conn, chat_id, msg_id, user_id, username, mint, t):
    sym, price = token_info(mint)
    cur = conn.execute(
        "INSERT OR IGNORE INTO calls(chat_id,msg_id,user_id,username,mint,t,sym,p0,peak,last,last_t) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (chat_id, msg_id, user_id, username, mint, t, sym, price,
         1.0, price, int(time.time()) if price else None))
    conn.commit()
    return cur.rowcount > 0, sym


def track(conn, limit=25):
    """Actualiza precio y pico de las calls recientes. Devuelve cuantas midio."""
    cut = int(time.time()) - TRACK_DAYS * 86400
    rows = conn.execute(
        "SELECT id, mint, p0, peak FROM calls WHERE t >= ? AND (peak < 1000) "
        "ORDER BY last_t IS NOT NULL, last_t LIMIT ?", (cut, limit)).fetchall()
    n = 0
    for r in rows:
        _, price = token_info(r["mint"])
        if not price:
            continue
        p0 = r["p0"] or price
        peak = max(r["peak"] or 1.0, price / p0)
        conn.execute("UPDATE calls SET p0=?, peak=?, last=?, last_t=? WHERE id=?",
                     (p0, peak, price, int(time.time()), r["id"]))
        n += 1
        time.sleep(0.3)
    conn.commit()
    return n


def period_calls(conn, days=None):
    if days is None:
        return conn.execute("SELECT * FROM calls").fetchall()
    cut = int(time.time()) - days * 86400
    return conn.execute("SELECT * FROM calls WHERE t >= ?", (cut,)).fetchall()


def ranking_text(conn, days=7, top=10):
    rows = period_calls(conn, days)
    title = "todo el historico" if days is None else ("%s dias" % days)
    if not rows:
        return "🏆 Ranking (%s)\nAun no hay calls." % title
    per = {}
    for r in rows:
        label = "@" + r["username"] if r["username"] else "anon %s" % str(r["user_id"] or "?")[-4:]
        s = per.setdefault(r["user_id"], {"label": label, "mults": []})
        s["label"] = label
        s["mults"].append(float(r["peak"] or 1.0))
    table = sorted(per.values(), key=lambda s: (sum(min(m, 10) for m in s["mults"]),
                                                common.median(s["mults"]),
                                                max(s["mults"])), reverse=True)
    lines = ["🏆 RANKING · %s" % title, ""]
    for i, s in enumerate(table[:top], 1):
        m = s["mults"]
        lines.append("%2d. %s · %d calls · mediana x%.2f · mejor x%.2f" % (
            i, s["label"], len(m), common.median(m), max(m)))
    mults = [float(r["peak"] or 1.0) for r in rows]
    lines += ["", "%d calls de %d callers · mediana x%.2f · maxima x%.2f" % (
        len(rows), len(table), common.median(mults), max(mults))]
    return "\n".join(lines)


def user_text(conn, user_id, username=None):
    rows = conn.execute("SELECT * FROM calls WHERE user_id=? ORDER BY t DESC LIMIT 10",
                        (user_id,)).fetchall()
    if not rows:
        return "@%s aun no tiene calls." % (username or user_id)
    mults = [float(r["peak"] or 1.0) for r in rows]
    lines = ["📊 @%s · %d calls · mediana x%.2f · mejor x%.2f" % (
        username or user_id, len(rows), common.median(mults), max(mults))]
    for r in rows[:5]:
        lines.append("  %s · x%.2f · %s" % (
            (r["sym"] or r["mint"][:6]), float(r["peak"] or 1.0),
            common.utc(r["t"])[:10]))
    return "\n".join(lines)


def _price(v):
    if not v:
        return "s/d"
    if v >= 0.01:
        return "$%.4f" % v
    if v >= 0.0001:
        return "$%.6f" % v
    return "$%.8f" % v


def _age(ms):
    if not ms:
        return None
    secs = max(0, int(time.time() - ms / 1000))
    if secs >= 86400:
        return "%dd %dh" % (secs // 86400, secs % 86400 // 3600)
    if secs >= 3600:
        return "%dh %dm" % (secs // 3600, secs % 3600 // 60)
    return "%dm" % (secs // 60)


def token_card(mint):
    """Ficha del token: precio, liquidez, holders, seguridad y enlaces."""
    try:
        pair = caller.best_pair(mint) or {}
    except Exception:
        pair = {}
    try:
        rug = caller.rug_data(mint)
    except Exception:
        rug = {}
    base = pair.get("baseToken") or {}
    meta = rug.get("tokenMeta") or {}
    sym = base.get("symbol") or meta.get("symbol") or mint[:6]
    name = base.get("name") or meta.get("name")
    lines = ["📣 %s%s" % (sym, " (%s)" % name if name else "")]
    price = float(pair.get("priceUsd") or 0) or None
    mc = pair.get("marketCap") or pair.get("fdv")
    if price or mc:
        lines.append("Precio: %s · MC: %s" % (_price(price), common.fmt_usd(mc)))
    liq = (pair.get("liquidity") or {}).get("usd")
    vol = (pair.get("volume") or {}).get("h24")
    if liq or vol:
        lines.append("Liquidez: %s · Vol 24h: %s" % (common.fmt_usd(liq), common.fmt_usd(vol)))
    chg = (pair.get("priceChange") or {}).get("h24")
    age = _age(pair.get("pairCreatedAt"))
    if chg is not None or age:
        bits = []
        if chg is not None:
            bits.append("24h: %+.1f%%" % float(chg))
        if age:
            bits.append("par: %s" % age)
        lines.append(" · ".join(bits))
    top10 = caller.top10_pct(rug) if rug else None
    if top10 is not None:
        lines.append("Top10: %.1f%% · Holders: %s · Mint/Freeze: %s/%s" % (
            top10, rug.get("totalHolders") or "s/d",
            "sí" if rug.get("mintAuthority") else "no",
            "sí" if rug.get("freezeAuthority") else "no"))
    risks = [r.get("name") for r in (rug.get("risks") or []) if r.get("name")]
    if rug:
        lines.append("Riesgos: %s" % (", ".join(risks[:3]) if risks else "ninguno detectado"))
    links = []
    links.append("DexScreener: %s" % (pair.get("url") or "https://dexscreener.com/solana/%s" % mint))
    links.append("Axiom: https://axiom.trade/token/%s?chain=sol" % mint)
    if rug:
        links.append("RugCheck: https://rugcheck.xyz/tokens/%s" % mint)
    for soc in ((pair.get("info") or {}).get("socials") or [])[:2]:
        links.append("%s: %s" % ((soc.get("type") or "web").lower(), soc.get("url")))
    lines.append("")
    lines.extend(links)
    lines.append("CA: %s" % mint)
    return "\n".join(lines)


HELP = ("🤖 Bot del grupo\n"
        "/ranking [7d|30d|all] · ranking de callers\n"
        "/me · tus calls\n"
        "/help · esta ayuda\n"
        "Pega un contrato de token y lo apunto solo.")


def command(text):
    if not text or not text.startswith("/"):
        return None, []
    parts = text.split()
    name = parts[0].split("@")[0].lower()
    return name, parts[1:]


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
    if name:
        if name in ("/ranking", "/rank", "/top"):
            days = 7
            if args:
                a = args[0].lower()
                days = None if a in ("all", "todo", "historico") else (
                    int(a[:-1]) if a.endswith("d") and a[:-1].isdigit() else 7)
            send(token, chat["id"], ranking_text(conn, days), msg.get("message_id"))
        elif name == "/me":
            send(token, chat["id"], user_text(conn, frm.get("id"), frm.get("username")),
                 msg.get("message_id"))
        elif name in ("/help", "/start"):
            send(token, chat["id"], HELP, msg.get("message_id"))
        return
    known = calls_log.known_mints()
    accepted = calls_log.extract_mints(text, known, calls_log.check_mint)
    user = frm.get("username") or "anon"
    if not accepted:
        cands = calls_log.MINT_RE.findall(text or "")
        if cands:
            send(token, chat["id"], "❌ No parece un token de Solana: %s" % cands[0][:8],
                 msg.get("message_id"))
        return
    for mint in accepted:
        ok, sym = record(conn, chat["id"], msg.get("message_id"), frm.get("id"),
                         frm.get("username") or frm.get("first_name"), mint,
                         msg.get("date") or int(time.time()))
        try:
            card = token_card(mint)
        except Exception as exc:
            print("ficha fallo %s: %s" % (mint[:8], exc))
            card = "📣 %s" % (sym or mint[:6])
        status = "✅ Apuntada de @%s" % user if ok else "ℹ️ Ya estaba apuntada"
        send(token, chat["id"], card + "\n\n" + status, msg.get("message_id"))


def tracker_loop(db_path):
    conn = db_open(db_path)
    while True:
        time.sleep(TRACK_SECONDS)
        try:
            n = track(conn)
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
        threading.Thread(target=tracker_loop, args=(args.db,), daemon=True).start()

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
