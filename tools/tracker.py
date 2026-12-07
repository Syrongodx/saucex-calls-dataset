#!/usr/bin/env python3
"""Tracker: actualiza el precio actual y el pico (ratchet) de cada call.

El pico nunca baja: `peak` es el maximo multiplo alcanzado desde la call.

    python tools/tracker.py            # solo muestra
    python tools/tracker.py --write    # actualiza calls.jsonl y attest.json
"""

import argparse
import os
import sys
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

DEX_TOKENS = "https://api.dexscreener.com/latest/dex/tokens/"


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
    args = ap.parse_args()

    rows = common.read_calls(args.calls)
    if not rows:
        print("No hay calls todavia. Genera alguna con tools/caller.py --write.")
        return 0

    changed = 0
    for row in rows[: args.limit]:
        try:
            mcap = current_mcap(row["mint"])
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            print("  %s  error: %s" % (row["mint"][:10], exc))
            continue
        common.sleep(args.sleep)
        if not mcap or not row.get("mc"):
            continue
        mult = mcap / float(row["mc"])
        peak = max(float(row.get("peak") or 1), mult)
        if (row.get("last_mult") != mult) or (row.get("peak") != peak):
            changed += 1
        row["last_mc"] = round(mcap, 2)
        row["last_mult"] = round(mult, 4)
        row["peak"] = round(peak, 4)
        row["updated"] = common.utc()

    print(summary(rows))
    if args.write and changed:
        common.write_calls(rows, args.calls)
        doc = common.write_attest(rows, args.calls, args.attest)
        print("\nActualizadas %s calls. attest.json sha256=%s..." % (changed, doc["sha256"][:16]))
    elif changed:
        print("\n%s calls cambiarian. Usa --write para guardar." % changed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
