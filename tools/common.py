"""Utilidades compartidas: rutas, red, lectura/escritura y atestación."""

import hashlib
import json
import os
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CALLS = os.path.join(ROOT, "calls.jsonl")
ATTEST = os.path.join(ROOT, "attest.json")
USER_AGENT = "saucex-calls-dataset/1.0 (+https://t.me/saucexcalls)"


def utc(ts=None):
    dt = datetime.fromtimestamp(ts, tz=timezone.utc) if ts is not None else datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_json(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8", "replace"))


def read_calls(path=CALLS):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, "r", encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise SystemExit("%s:%s no es JSON valido: %s" % (path, n, exc))
    return rows


def write_calls(rows, path=CALLS):
    rows = sorted(rows, key=lambda r: (r.get("t") or 0, r.get("mint") or ""))
    data = "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows)
    _atomic_write(path, data.encode("utf-8"))


def write_attest(rows, path=CALLS, attest_path=ATTEST):
    with open(path, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    doc = {
        "sha256": digest,
        "rows": len(rows),
        "schema": 1,
        "generated_at": utc(),
        "period": {
            "from": min((r.get("utc") for r in rows), default=None),
            "to": max((r.get("utc") for r in rows), default=None),
        },
    }
    _atomic_write(attest_path, (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    return doc


def _atomic_write(path, payload):
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def fmt_usd(v):
    if v is None:
        return "s/d"
    a = abs(v)
    if a >= 1_000_000:
        return "$%.2fM" % (v / 1_000_000)
    if a >= 1_000:
        return "$%.1fK" % (v / 1_000)
    return "$%.0f" % v


def median(values):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2


def sleep(seconds):
    time.sleep(seconds)
