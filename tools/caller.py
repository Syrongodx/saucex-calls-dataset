#!/usr/bin/env python3
"""Caller: descubre tokens de Solana, aplica filtros de calidad y apunta calls.

Sin dependencias externas. Uso:

    python tools/caller.py                 # solo muestra candidatos (no guarda)
    python tools/caller.py --write         # guarda las calls que pasan
    python tools/caller.py --write --send  # ademas publica en Telegram

Telegram se configura solo con variables de entorno (nunca en el repo):
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

DEX_TOKENS = "https://api.dexscreener.com/latest/dex/tokens/"
RUG_REPORT = "https://api.rugcheck.xyz/v1/tokens/%s/report"
SOURCES = [
    "https://api.dexscreener.com/token-profiles/latest/v1",
    "https://api.dexscreener.com/token-boosts/latest/v1",
]

HARD_RISK_WORDS = (
    "mint authority", "freeze authority", "honeypot", "can be minted",
    "transfer fee", "rugged", "scam", "blacklist",
)


def candidates(limit):
    mints = []
    seen = set()
    for url in SOURCES:
        try:
            items = common.fetch_json(url)
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            print("aviso: no se pudo leer %s: %s" % (url, exc), file=sys.stderr)
            continue
        for it in items or []:
            if (it.get("chainId") or "").lower() != "solana":
                continue
            mint = it.get("tokenAddress")
            if mint and mint not in seen:
                seen.add(mint)
                mints.append(mint)
            if len(mints) >= limit:
                return mints
    return mints


def best_pair(mint):
    data = common.fetch_json(DEX_TOKENS + mint)
    pairs = [p for p in (data.get("pairs") or []) if (p.get("chainId") or "").lower() == "solana"]
    if not pairs:
        return None
    pairs.sort(key=lambda p: ((p.get("liquidity") or {}).get("usd") or 0), reverse=True)
    return pairs[0]


def rug_data(mint):
    last = None
    for attempt in range(2):
        try:
            return common.fetch_json(RUG_REPORT % mint)
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            last = exc
            if attempt == 0:
                common.sleep(1.5)
    print("aviso: RugCheck fallo para %s: %s" % (mint[:10], last), file=sys.stderr)
    return {}


def top10_pct(rug):
    known = rug.get("knownAccounts") or {}
    total = 0.0
    counted = 0
    for holder in rug.get("topHolders") or []:
        if holder.get("address") in known:
            continue
        total += float(holder.get("pct") or 0)
        counted += 1
        if counted >= 10:
            break
    return total


def evaluate(mint, pair, rug, args):
    """Devuelve (fila o None, motivos de descarte, nota)."""
    reasons = []
    note = []
    liq = float((pair.get("liquidity") or {}).get("usd") or 0)
    mcap = float(pair.get("marketCap") or pair.get("fdv") or 0)
    vol24 = float((pair.get("volume") or {}).get("h24") or 0)
    price = float(pair.get("priceUsd") or 0)
    created = pair.get("pairCreatedAt")
    age_min = (time.time() * 1000 - created) / 60000 if created else None
    sym = ((pair.get("baseToken") or {}).get("symbol") or mint[:4])[:40]

    if not mcap or not price:
        reasons.append("sin precio/mcap")
    if mcap < args.min_mcap:
        reasons.append("mcap %s < %s" % (common.fmt_usd(mcap), common.fmt_usd(args.min_mcap)))
    if mcap > args.max_mcap:
        reasons.append("mcap %s > %s" % (common.fmt_usd(mcap), common.fmt_usd(args.max_mcap)))
    if liq < args.min_liq:
        reasons.append("liquidez %s < %s" % (common.fmt_usd(liq), common.fmt_usd(args.min_liq)))
    if vol24 < args.min_vol:
        reasons.append("volumen 24h %s < %s" % (common.fmt_usd(vol24), common.fmt_usd(args.min_vol)))
    if age_min is not None and age_min < args.min_age:
        reasons.append("edad %.0f min < %s" % (age_min, args.min_age))

    token = rug.get("token") or {}
    if rug.get("rugged"):
        reasons.append("marcado como rug")
    if token.get("mintAuthority"):
        reasons.append("mint authority activo")
    if token.get("freezeAuthority"):
        reasons.append("freeze authority activo")

    top10 = top10_pct(rug)
    if rug.get("topHolders") and top10 > args.max_top10:
        reasons.append("top10 %.0f%% > %s%%" % (top10, args.max_top10))

    risk_names = []
    for risk in rug.get("risks") or []:
        name = (risk.get("name") or "").strip()
        low = name.lower()
        risk_names.append(name)
        if any(word in low for word in HARD_RISK_WORDS):
            reasons.append("riesgo: %s" % name)
        elif (risk.get("level") or "").lower() == "danger" and not args.allow_danger:
            reasons.append("riesgo grave: %s" % name)

    rug_score = rug.get("score_normalised")
    score = 0.0
    score += 25 * min(1.0, liq / 100_000) if liq else 0
    score += 20 * min(1.0, (vol24 / liq) / 5) if liq else 0
    score += 15 * min(1.0, (age_min or 0) / 120)
    score += 20 * max(0.0, 1 - top10 / 60) if rug.get("topHolders") else 10
    score += 20 * (1 - min(100, float(rug_score or 0)) / 100) if rug_score is not None else 10
    score = round(score)
    if score < args.min_score:
        reasons.append("nota %s < %s" % (score, args.min_score))

    if reasons:
        return None, reasons, score

    row = {
        "mint": mint,
        "sym": sym,
        "t": int(time.time()),
        "utc": common.utc(),
        "mc": round(mcap, 2),
        "peak": 1.0,
        "tg": None,
        "p0": price,
        "score": score,
        "liq": round(liq, 2),
        "top10": round(top10, 2) if rug.get("topHolders") else None,
        "rug": rug_score,
        "src": "dexscreener",
        "notes": note,
    }
    return row, [], score


def telegram_text(row):
    return "\n".join([
        "📣 NEW CALL",
        "Saucex Calls flagged %s." % row["sym"],
        "MC at call: %s · nota %s/100" % (common.fmt_usd(row["mc"]), row["score"]),
        "Liquidez: %s%s" % (common.fmt_usd(row.get("liq")),
                           " · top10 %s%%" % row["top10"] if row.get("top10") is not None else ""),
        "View Call: https://dexscreener.com/solana/" + row["mint"],
        "View Stats: https://axiom.trade/token/" + row["mint"] + "?chain=sol",
        "CA: " + row["mint"],
    ])


def token_image(mint):
    return "https://dd.dexscreener.com/ds-data/tokens/solana/%s.png?size=lg" % mint


def _telegram_post(base, token, method, payload):
    req = urllib.request.Request(base + "/bot%s/%s" % (token, method),
                                 data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": common.USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=25) as res:
            return json.loads(res.read().decode("utf-8", "replace")).get("ok", False)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        print("aviso: Telegram %s fallo: %s" % (method, exc), file=sys.stderr)
        return False


def send_telegram(row):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("aviso: faltan TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID; no se envia", file=sys.stderr)
        return False
    base = os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/")
    caption = telegram_text(row)
    if _telegram_post(base, token, "sendPhoto", {
            "chat_id": chat, "photo": token_image(row["mint"]), "caption": caption}):
        return True
    return _telegram_post(base, token, "sendMessage", {
        "chat_id": chat, "text": caption, "disable_web_page_preview": True})


def main():
    ap = argparse.ArgumentParser(description="Genera calls de Solana con filtros de calidad.")
    ap.add_argument("--limit", type=int, default=40, help="maximo de tokens a evaluar")
    ap.add_argument("--min-mcap", type=float, default=15_000)
    ap.add_argument("--max-mcap", type=float, default=2_000_000)
    ap.add_argument("--min-liq", type=float, default=15_000)
    ap.add_argument("--min-vol", type=float, default=5_000)
    ap.add_argument("--min-age", type=float, default=10, help="edad minima del par en minutos")
    ap.add_argument("--max-top10", type=float, default=45)
    ap.add_argument("--min-score", type=int, default=60)
    ap.add_argument("--allow-danger", action="store_true", help="no descarta avisos de nivel danger")
    ap.add_argument("--write", action="store_true", help="guarda las calls que pasan")
    ap.add_argument("--send", action="store_true", help="publica en Telegram (requiere variables de entorno)")
    ap.add_argument("--sleep", type=float, default=0.4, help="pausa entre peticiones")
    args = ap.parse_args()

    rows = common.read_calls()
    known = {r.get("mint") for r in rows}
    mints = candidates(args.limit)
    if not mints:
        print("No hay candidatos nuevos ahora mismo.")
        return 0

    accepted = []
    rejected = 0
    print("Evaluando %s tokens...\n" % len(mints))
    for mint in mints:
        if mint in known:
            continue
        try:
            pair = best_pair(mint)
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            print("  %s  error de precio: %s" % (mint[:10], exc))
            continue
        if not pair:
            continue
        rug = rug_data(mint)
        row, reasons, score = evaluate(mint, pair, rug, args)
        common.sleep(args.sleep)
        if row:
            accepted.append(row)
            print("  OK   %-10s nota %3s  mcap %-9s liq %-8s %s" % (
                row["sym"], score, common.fmt_usd(row["mc"]), common.fmt_usd(row["liq"]), mint[:10]))
        else:
            rejected += 1
            print("  --   %-10s nota %3s  %s" % (
                ((pair.get("baseToken") or {}).get("symbol") or mint[:4])[:10], score, "; ".join(reasons[:3])))

    print("\n%s aceptadas, %s descartadas, %s ya conocidas." % (
        len(accepted), rejected, len(mints) - len(accepted) - rejected))

    if args.write and accepted:
        common.write_calls(rows + accepted)
        doc = common.write_attest(rows + accepted)
        print("Guardadas. attest.json sha256=%s..." % doc["sha256"][:16])
    elif accepted:
        print("Modo demo: usa --write para guardarlas.")

    if args.send:
        for row in accepted:
            if send_telegram(row):
                print("Enviada a Telegram: %s" % row["sym"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
