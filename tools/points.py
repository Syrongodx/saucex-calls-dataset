#!/usr/bin/env python3
"""Puntuacion de calls al estilo Phanes.

Cada call se mide contra la media de lo que suele hacer un token del mismo
tamano (baseline por market cap de entrada). La nota es log2(multiplo / baseline):
cada doblada suma ~1 punto, una call muerta resta como mucho -1 y una locura
puede sumar hasta +8.

    points = log2(peak / baseline(mcap0))
    points = max(-1, min(8, points))
"""

import math

BASELINES = (
    (25_000, 1.38),
    (50_000, 1.57),
    (1_000_000, 1.43),
    (float("inf"), 1.29),
)
MIN_POINTS = -1.0
MAX_POINTS = 8.0


def baseline(mcap0):
    """Baseline a batir segun el market cap al que se llamo."""
    mcap = float(mcap0 or 0)
    for limit, value in BASELINES:
        if mcap < limit:
            return value
    return BASELINES[-1][1]


def points(mcap0, peak):
    """Puntos de una call. Sin pico o sin mcap, 0."""
    peak = float(peak or 1.0)
    if peak <= 0 or not mcap0:
        return 0.0
    raw = math.log2(peak / baseline(mcap0))
    return round(max(MIN_POINTS, min(MAX_POINTS, raw)), 3)


def tier(mcap0):
    mcap = float(mcap0 or 0)
    if mcap < 25_000:
        return "<$25K"
    if mcap < 50_000:
        return "$25K-$50K"
    if mcap < 1_000_000:
        return "$50K-$1M"
    return ">$1M"
