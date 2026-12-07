#!/usr/bin/env python3
"""Estadisticas honestas del dataset, sin red.

    python tools/stats.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def main():
    rows = common.read_calls()
    if not rows:
        print("No hay calls todavia.")
        return 0
    peaks = [r["peak"] for r in rows if isinstance(r.get("peak"), (int, float))]
    lasts = [r["last_mult"] for r in rows if isinstance(r.get("last_mult"), (int, float))]
    n = len(peaks)
    if not n:
        print("Hay %s calls pero ninguna medida." % len(rows))
        return 0

    print("CALLS: %s  (medidas: %s)" % (len(rows), n))
    print("Pico mediano:      x%.2f" % common.median(peaks))
    print("Pico medio:        x%.2f" % (sum(peaks) / n))
    print("Llegaron a 2x:     %.1f%%" % (100 * sum(1 for p in peaks if p >= 2) / n))
    print("Llegaron a 3x:     %.1f%%" % (100 * sum(1 for p in peaks if p >= 3) / n))
    print("Llegaron a 5x:     %.1f%%" % (100 * sum(1 for p in peaks if p >= 5) / n))
    print("Llegaron a 10x:    %.1f%%" % (100 * sum(1 for p in peaks if p >= 10) / n))
    print("Perdedoras (<1x):  %s" % sum(1 for p in peaks if p < 1))
    print("Maximo:            x%.2f" % max(peaks))
    if lasts:
        print("Mediana actual:    x%.2f  (no es el pico)" % common.median(lasts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
