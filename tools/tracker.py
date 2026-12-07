#!/usr/bin/env python3
"""Tracker: actualiza el precio actual y el pico (ratchet) de cada call.

El pico nunca baja: `peak` es el maximo multiplo alcanzado desde la call.
Con --send avisa una sola vez por hito (x2, x3, x5, x10) en Telegram, con el
mismo GIF que usa la extension. Los hitos enviados se guardan en `ms`.

    python tools/tracker.py                     # solo muestra
    python tools/tracker.py --write             # actualiza calls.jsonl y attest.json
    python tools/tracker.py --write --send      # ademas avisa hitos (requiere entorno)
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

DEX_TOKENS = "https://api.dexscreener.com/latest/dex/tokens/"
MILESTONES = (2, 3, 5, 10)
GIF_DIR = os.path.join(common.ROOT, "gifs")

TITLES = {
    2: "🏆 x2! ACHIEVEMENT UNLOCKED",
    3: "🔥 x3! DESPEGANDO",
    5: "🚀 x5! BRUTAL",
    10: "🌕 x10! LA LOCURA",
}


def milestone_text(row, m):
    peak = float(row.get("peak") or m)
    return "\n".join([
        TITLES.get(m, "x%s!" % m) + " ⚡",
        "Saucex Calls · %s ya va por x%.2f" % (row.get("sym") or row["mint"][:6], peak),
        "MC at call: %s · profit: +%s%%" % (common.fmt_usd(row.get("mc")), round((m - 1) * 100)),
        "View Call: https://dexscreener.com/solana/" + row["mint"],
        "CA: " + row["mint"],
    ])


def _multipart(fields, files):
    boundary = "----saucex" + uuid.uuid4().hex
    chunks = []
    for key, value in fields.items():
        chunks.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                       % (boundary, key, value)).encode("utf-8"))
    for key, (filename, payload, ctype) in files.items():
        chunks.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
                       "Content-Type: %s\r\n\r\n" % (boundary, key, filename, ctype)).encode("utf-8"))
        chunks.append(payload)
        chunks.append(b"\r\n")
    chunks.append(("--%s--\r\n" % boundary).encode("utf-8"))
    return boundary, b"".join(chunks)


def _telegram(base, token, method, payload=None, files=None):
    url = base.rstrip("/") + "/bot%s/%s" % (token, method)
    try:
        if files:
            fields = payload or {}
            boundary, body = _multipart(fields, files)
            req = urllib.request.Request(url, data=body, headers={
                "Content-Type": "multipart/form-data; boundary=" + boundary,
                "User-Agent": common.USER_AGENT,
            })
        else:
            req = urllib.request.Request(
                url, data=json.dumps(payload or {}).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": common.USER_AGENT})
        with urllib.request.urlopen(req, timeout=25) as res:
            return json.loads(res.read().decode("utf-8", "replace")).get("ok", False)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        print("aviso: Telegram %s fallo: %s" % (method, exc), file=sys.stderr)
        return False


def send_milestone(row, m, token, chat, base):
    caption = milestone_text(row, m)
    path = os.path.join(GIF_DIR, "x%s.gif" % m)
    if os.path.exists(path):
        with open(path, "rb") as fh:
            gif = fh.read()
        ok = _telegram(base, token, "sendAnimation",
                       {"chat_id": chat, "caption": caption},
                       {"animation": ("x%s.gif" % m, gif, "image/gif")})
        if ok:
            return True
    return _telegram(base, token, "sendMessage",
                     {"chat_id": chat, "text": caption, "disable_web_page_preview": True})


def new_milestones(row, old_peak, peak, send_enabled):
    """Marca (y avisa) los hitos nuevos. Devuelve True si cambio el estado.

    La primera vez que una call pasa por --send no se avisa nada retroactivo:
    se marcan como enviados los hitos ya alcanzados para no spamear el grupo.
    """
    if not send_enabled:
        return False
    sent = row.get("ms")
    if not isinstance(sent, list):
        row["ms"] = [m for m in MILESTONES if peak >= m]
        return True
    sent = set(m for m in sent if isinstance(m, int))
    fresh = [m for m in MILESTONES if m not in sent and old_peak < m <= peak]
    if not fresh:
        return False
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("aviso: faltan TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID; no se avisa", file=sys.stderr)
        return False
    base = os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org")
    changed = False
    for m in fresh:
        if send_milestone(row, m, token, chat, base):
            sent.add(m)
            changed = True
            print("  hito x%s avisado: %s" % (m, row.get("sym") or row["mint"][:6]))
        else:
            print("  hito x%s NO avisado (se reintentara): %s"
                  % (m, row.get("sym") or row["mint"][:6]), file=sys.stderr)
    if changed:
        row["ms"] = sorted(sent)
    return changed


def current_mcap(mint):
    data = common.fetch_json(DEX_TOKENS + mint)
    pairs = [p for p in (data.get("pairs") or []) if (p.get("chainId") or "").lower() == "solana"]
    if not pairs:
        return None
    pairs.sort(key=lambda p: ((p.get("liquidity") or {}).get("usd") or 0), reverse=True)
    return float(pairs[0].get("marketCap") or pairs[0].get("fdv") or 0) or None


def summary(rows):
    peaks = [r.get("peak") for r in rows if isinstance(r.get("peak"), (int, float))]
    lasts = [r.get("last_mult") for r in rows if isinstance(r.get("last_mult"), (int, float))]
    n = len(peaks)
    if not n:
        return "Sin calls medidas."
    lines = [
        "Calls: %s" % n,
        "Pico mediano: x%.2f" % common.median(peaks),
        "Llegaron a 2x: %.0f%%" % (100 * sum(1 for p in peaks if p >= 2) / n),
        "Llegaron a 5x: %.0f%%" % (100 * sum(1 for p in peaks if p >= 5) / n),
        "Perdedoras (<1x de pico): %s" % sum(1 for p in peaks if p < 1),
        "Maximo: x%.2f" % max(peaks),
    ]
    if lasts:
        lines.append("Media actual (no pico): x%.2f" % common.median(lasts))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Actualiza pico y precio actual de las calls.")
    ap.add_argument("--write", action="store_true", help="guarda los cambios y regenera attest.json")
    ap.add_argument("--calls", default=common.CALLS)
    ap.add_argument("--attest", default=common.ATTEST)
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--sleep", type=float, default=0.4)
    ap.add_argument("--send", action="store_true",
                    help="avisa por Telegram los hitos nuevos (x2/x3/x5/x10)")
    args = ap.parse_args()

    rows = common.read_calls(args.calls)
    if not rows:
        print("No hay calls todavia. Genera alguna con tools/caller.py --write.")
        return 0

    changed = 0
    state_changed = 0
    for row in rows[: args.limit]:
        try:
            mcap = current_mcap(row["mint"])
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            print("  %s  error: %s" % (row["mint"][:10], exc))
            continue
        common.sleep(args.sleep)
        if not mcap or not row.get("mc"):
            continue
        old_peak = float(row.get("peak") or 1)
        mult = mcap / float(row["mc"])
        peak = max(old_peak, mult)
        if (row.get("last_mult") != mult) or (row.get("peak") != peak):
            changed += 1
        row["last_mc"] = round(mcap, 2)
        row["last_mult"] = round(mult, 4)
        row["peak"] = round(peak, 4)
        row["updated"] = common.utc()
        if new_milestones(row, old_peak, peak, args.send):
            state_changed += 1

    print(summary(rows))
    if args.write and (changed or state_changed):
        common.write_calls(rows, args.calls)
        doc = common.write_attest(rows, args.calls, args.attest)
        print("\nActualizadas %s calls (%s con hitos). attest.json sha256=%s..."
              % (changed, state_changed, doc["sha256"][:16]))
    elif changed:
        print("\n%s calls cambiarian. Usa --write para guardar." % changed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
