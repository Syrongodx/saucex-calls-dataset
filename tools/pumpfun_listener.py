#!/usr/bin/env python3
"""Listener de tokens nuevos de pump.fun (via feed publico de PumpPortal).

Escucha el feed, guarda los tokens nuevos en watchlist.jsonl y, cuando cada
token ya tiene par en DexScreener y edad minima, lo evalua con los mismos
filtros del caller y apunta la call.

Sin dependencias externas salvo `websockets` (pip install websockets).

Uso:
    python tools/pumpfun_listener.py --seconds 120                 # observar solo
    python tools/pumpfun_listener.py --seconds 300 --write         # guardar calls
    python tools/pumpfun_listener.py --seconds 300 --write --send  # y publicar en TG
"""

import argparse
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import caller  # noqa: E402
import common  # noqa: E402

try:
    import websockets
except ImportError:  # pragma: no cover
    websockets = None

FEED = os.environ.get("PUMPPORTAL_WS", "wss://pumpportal.fun/api/data")
WATCH = os.path.join(common.ROOT, "watchlist.jsonl")


def read_watch():
    rows = []
    if not os.path.exists(WATCH):
        return rows
    with open(WATCH, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def write_watch(rows):
    rows = sorted(rows, key=lambda r: (r.get("t") or 0, r.get("mint") or ""))
    data = "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows)
    common._atomic_write(WATCH, data.encode("utf-8"))


async def listen(seconds, watch, seen):
    """Escucha el feed durante `seconds` y anade tokens nuevos a watch."""
    if websockets is None:
        raise SystemExit("Falta el modulo websockets: pip install websockets")
    added = 0
    end = time.time() + seconds
    async with websockets.connect(FEED, open_timeout=20) as ws:
        await ws.send(json.dumps({"method": "subscribeNewToken"}))
        while time.time() < end:
            try:
                msg = await asyncio.wait_for(ws.recv(), timeout=max(1, end - time.time()))
            except asyncio.TimeoutError:
                break
            try:
                d = json.loads(msg)
            except json.JSONDecodeError:
                continue
            mint = d.get("mint")
            if not mint or mint in seen or d.get("txType") not in (None, "create"):
                continue
            seen.add(mint)
            watch.append({
                "mint": mint,
                "sym": (d.get("symbol") or "")[:40],
                "name": (d.get("name") or "")[:80],
                "t": int(time.time()),
                "utc": common.utc(),
                "mcap_sol": d.get("marketCapSol"),
                "src": "pumpportal",
                "done": False,
            })
            added += 1
            print("  + %-10s %s" % ((d.get("symbol") or "?")[:10], mint[:10]))
    return added


def evaluate_pending(watch, args, known, rows):
    """Evalua tokens del watchlist con edad suficiente y par disponible."""
    accepted = []
    pending = 0
    for item in watch:
        if item.get("done") or item.get("mint") in known:
            continue
        age_min = (time.time() - (item.get("t") or 0)) / 60
        if age_min < args.min_age:
            pending += 1
            continue
        mint = item["mint"]
        try:
            pair = caller.best_pair(mint)
        except Exception as exc:  # red caida, token invalido...
            print("  %s  error de precio: %s" % (mint[:10], exc))
            continue
        if not pair:
            pending += 1
            continue
        rug = caller.rug_data(mint)
        row, reasons, score = caller.evaluate(mint, pair, rug, args)
        common.sleep(args.sleep)
        if row:
            accepted.append(row)
            print("  OK   %-10s nota %3s  mcap %-9s liq %-8s %s" % (
                row["sym"], score, common.fmt_usd(row["mc"]), common.fmt_usd(row["liq"]), mint[:10]))
        else:
            print("  --   %-10s nota %3s  %s" % (
                ((pair.get("baseToken") or {}).get("symbol") or mint[:4])[:10], score, "; ".join(reasons[:3])))
        item["done"] = True
    return accepted, pending


def main():
    ap = argparse.ArgumentParser(description="Escucha pump.fun y genera calls con filtros.")
    ap.add_argument("--seconds", type=int, default=120, help="segundos de escucha del feed")
    ap.add_argument("--limit", type=int, default=200, help="maximo de tokens a evaluar por pasada")
    ap.add_argument("--min-mcap", type=float, default=15_000)
    ap.add_argument("--max-mcap", type=float, default=2_000_000)
    ap.add_argument("--min-liq", type=float, default=15_000)
    ap.add_argument("--min-vol", type=float, default=5_000)
    ap.add_argument("--min-age", type=float, default=10, help="edad minima del par en minutos")
    ap.add_argument("--max-top10", type=float, default=45)
    ap.add_argument("--min-score", type=int, default=60)
    ap.add_argument("--allow-danger", action="store_true")
    ap.add_argument("--write", action="store_true", help="guarda las calls que pasan")
    ap.add_argument("--send", action="store_true", help="publica en Telegram")
    ap.add_argument("--no-listen", action="store_true", help="solo procesa el watchlist")
    ap.add_argument("--sleep", type=float, default=0.4)
    args = ap.parse_args()

    watch = read_watch()
    seen = {w.get("mint") for w in watch}
    print("Watchlist: %s tokens (%s pendientes)." % (len(watch), sum(1 for w in watch if not w.get("done"))))

    if not args.no_listen:
        print("Escuchando el feed %s s..." % args.seconds)
        added = asyncio.run(listen(args.seconds, watch, seen))
        write_watch(watch)
        print("Tokens nuevos anotados: %s" % added)

    rows = common.read_calls()
    known = {r.get("mint") for r in rows}
    accepted, pending = evaluate_pending(watch, args, known, rows)
    write_watch(watch)

    print("\n%s aceptadas, %s pendientes (aun sin par o sin edad)." % (len(accepted), pending))

    if args.write and accepted:
        common.write_calls(rows + accepted)
        doc = common.write_attest(rows + accepted)
        print("Guardadas. attest.json sha256=%s..." % doc["sha256"][:16])
    elif accepted:
        print("Modo observacion: usa --write para guardarlas.")

    if args.send:
        for row in accepted:
            if caller.send_telegram(row):
                print("Enviada a Telegram: %s" % row["sym"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
