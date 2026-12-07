#!/usr/bin/env python3
"""Verificador: comprueba el hash de attest.json y valida cada fila.

    python verify.py
    python verify.py --calls otra.jsonl --attest otro-attest.json
"""

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))


def fail(errors, msg):
    errors.append(msg)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--calls", default=os.path.join(HERE, "calls.jsonl"))
    ap.add_argument("--attest", default=os.path.join(HERE, "attest.json"))
    args = ap.parse_args()

    if not os.path.exists(args.calls):
        print("Falta %s" % args.calls)
        return 1
    if not os.path.exists(args.attest):
        print("Falta %s (generalo con tools/tracker.py --write o tools/caller.py --write)" % args.attest)
        return 1

    with open(args.attest, "r", encoding="utf-8") as fh:
        attest = json.load(fh)
    with open(args.calls, "rb") as fh:
        raw = fh.read()
    digest = hashlib.sha256(raw).hexdigest()

    errors = []
    if attest.get("sha256") != digest:
        fail(errors, "hash distinto: attest=%s archivo=%s" % (attest.get("sha256"), digest))

    rows = []
    for n, line in enumerate(raw.decode("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append((n, json.loads(line)))
        except json.JSONDecodeError as exc:
            fail(errors, "linea %s: JSON invalido (%s)" % (n, exc))

    if attest.get("rows") != len(rows):
        fail(errors, "attest dice %s filas, hay %s" % (attest.get("rows"), len(rows)))

    seen = set()
    for n, row in rows:
        for key, kind in (("mint", str), ("sym", str), ("t", int), ("utc", str),
                          ("mc", (int, float)), ("peak", (int, float))):
            if not isinstance(row.get(key), kind) or (kind is not bool and row.get(key) is None):
                fail(errors, "linea %s: campo %s invalido" % (n, key))
        if row.get("mint") in seen:
            fail(errors, "linea %s: mint duplicado" % n)
        seen.add(row.get("mint"))
        if isinstance(row.get("mc"), (int, float)) and row["mc"] <= 0:
            fail(errors, "linea %s: mc debe ser > 0" % n)
        if isinstance(row.get("peak"), (int, float)) and row["peak"] < 1:
            fail(errors, "linea %s: peak nunca puede ser < 1" % n)
        if isinstance(row.get("t"), int):
            expect = datetime.fromtimestamp(row["t"], tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if row.get("utc") != expect:
                fail(errors, "linea %s: utc no coincide con t (esperado %s)" % (n, expect))
        if row.get("tg") is not None and not isinstance(row.get("tg"), int):
            fail(errors, "linea %s: tg debe ser entero o null" % n)

    if errors:
        print("FALLO: %s problema(s)" % len(errors))
        for err in errors[:20]:
            print(" - " + err)
        return 1

    print("OK: %s filas, hash %s..." % (len(rows), digest[:16]))
    print("Periodo: %s -> %s" % (
        (attest.get("period") or {}).get("from"), (attest.get("period") or {}).get("to")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
