#!/usr/bin/env python3
"""Ranking de callers a partir de calls_log.jsonl.

    python tools/leaderboard.py            # ultimos 7 dias
    python tools/leaderboard.py --all      # todo el historico
    python tools/leaderboard.py --days 30

Sin red: solo lee el registro local.
"""

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

LOG = os.path.join(common.ROOT, "calls_log.jsonl")


def read_log(path=LOG):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def label(row):
    user = row.get("username")
    if user:
        return "@" + user
    return "anon %s" % str(row.get("user_id") or "?")[-4:]


def peaks_by_mint():
    """Pico actual de cada mint segun calls.jsonl (lo mantiene el tracker)."""
    out = {}
    for r in common.read_calls():
        mint = r.get("mint")
        peak = r.get("peak")
        if mint and isinstance(peak, (int, float)):
            out[mint] = max(out.get(mint, 0.0), float(peak))
    return out


def mult(row, peaks=None):
    if peaks and row.get("mint") in peaks:
        return peaks[row["mint"]]
    return float(row.get("peak") or row.get("mult") or 1.0)


def period_rows(rows, days=7):
    if days is None:
        return rows
    cut = time.time() - days * 86400
    return [r for r in rows if (r.get("t") or 0) >= cut]


def stats(rows, days=7, peaks=None):
    """Una entrada por usuario, ordenada por puntos."""
    per = {}
    for r in period_rows(rows, days):
        key = str(r.get("user_id") or r.get("username") or "?")
        s = per.setdefault(key, {"label": label(r), "mults": []})
        s["label"] = label(r)
        s["mults"].append(mult(r, peaks))
    out = []
    for s in per.values():
        m = s["mults"]
        out.append({
            "label": s["label"],
            "calls": len(m),
            "median": common.median(m),
            "best": max(m),
            "wins": sum(1 for x in m if x >= 1.2),
            "points": round(sum(min(x, 10.0) for x in m), 2),
        })
    out.sort(key=lambda s: (s["points"], s["median"], s["best"]), reverse=True)
    return out


def format_leaderboard(rows, days=7, top=10, peaks=None):
    title = "todo el historico" if days is None else ("%s dias" % days)
    table = stats(rows, days, peaks)
    if not table:
        return "🏆 Ranking (%s)\nAun no hay calls registradas." % title
    lines = ["🏆 RANKING · %s · Saucex Calls" % title, ""]
    for i, s in enumerate(table[:top], 1):
        lines.append("%2d. %s · %d calls · mediana x%.2f · mejor x%.2f" % (
            i, s["label"], s["calls"], s["median"], s["best"]))
    calls = period_rows(rows, days)
    mults = [mult(r, peaks) for r in calls]
    lines += [
        "",
        "%d calls de %d callers · mediana x%.2f · maxima x%.2f" % (
            len(calls), len(table), common.median(mults) or 1.0, max(mults) if mults else 1.0),
    ]
    return "\n".join(lines)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description="Ranking de callers.")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--all", action="store_true", help="todo el historico")
    ap.add_argument("--top", type=int, default=10)
    args = ap.parse_args()
    rows = read_log()
    peaks = peaks_by_mint()
    print(format_leaderboard(rows, None if args.all else args.days, args.top, peaks))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
