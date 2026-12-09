#!/usr/bin/env python3
"""Registro de calls hechas por miembros del grupo (para el ranking).

Lee los mensajes del grupo con getUpdates y anota quien pego cada mint en
calls_log.jsonl. Solo guarda datos; no envia nada.

    python tools/calls_log.py --read              # lee novedades de Telegram
    python tools/calls_log.py --file updates.json # prueba con una captura
    python tools/leaderboard.py                   # ranking

Requiere TELEGRAM_BOT_TOKEN en el entorno y que el bot vea los mensajes del
grupo (modo privacidad desactivado en BotFather, o mensajes que sean comandos).
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

LOG = os.path.join(common.ROOT, "calls_log.jsonl")
OFFSET = os.path.join(common.ROOT, "calls_log.offset")
CALLS = common.CALLS

# Mint de Solana: base58, 32-44 caracteres. Se exige que acabe en "pump" o que
# ya exista en calls.jsonl para no confundirlo con una palabra cualquiera.
MINT_RE = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")


def api(method, token, params=None, timeout=25):
    url = "https://api.telegram.org/bot%s/%s" % (token, method)
    if params:
        url += "?" + "&".join("%s=%s" % (k, v) for k, v in params.items())
    with urllib.request.urlopen(url, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8", "replace"))


def known_mints():
    return {r.get("mint") for r in common.read_calls() if r.get("mint")}


def extract_mints(text, known):
    out = []
    for cand in MINT_RE.findall(text or ""):
        if cand.endswith("pump") or cand in known:
            if cand not in out:
                out.append(cand)
    return out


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


def append_log(rows, path=LOG):
    seen = {(r.get("chat_id"), r.get("msg_id"), r.get("mint")) for r in read_log(path)}
    written = []
    with open(path, "a", encoding="utf-8") as fh:
        for r in rows:
            key = (r.get("chat_id"), r.get("msg_id"), r.get("mint"))
            if key in seen:
                continue
            seen.add(key)
            fh.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
            written.append(r)
    return written


def parse_updates(updates, known, bot_id=None, chat_id=None):
    """Convierte mensajes de getUpdates en filas de calls_log.

    Solo mira grupos y canales: nunca chats privados con el bot. Si se indica
    chat_id, se limita a ese grupo.
    """
    rows = []
    for upd in updates:
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if chat.get("type") not in ("group", "supergroup", "channel"):
            continue
        if chat_id is not None and chat.get("id") != chat_id:
            continue
        frm = msg.get("from") or {}
        if bot_id and frm.get("id") == bot_id:
            continue
        text = msg.get("text") or msg.get("caption") or ""
        mints = extract_mints(text, known)
        if not mints:
            continue
        for mint in mints:
            rows.append({
                "t": msg.get("date"),
                "chat_id": chat.get("id"),
                "msg_id": msg.get("message_id"),
                "user_id": frm.get("id"),
                "username": frm.get("username") or frm.get("first_name"),
                "mint": mint,
            })
    return rows


def read_offset(path=OFFSET):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return int(fh.read().strip() or 0)
    except (OSError, ValueError):
        return 0


def write_offset(value, path=OFFSET):
    common._atomic_write(path, ("%d\n" % value).encode("utf-8"))


def read_from_telegram(token, timeout=0):
    offset = read_offset()
    res = api("getUpdates", token, {"offset": offset, "timeout": timeout})
    updates = res.get("result") or []
    if updates:
        write_offset(max(u.get("update_id") or 0 for u in updates) + 1)
    return updates


def main():
    ap = argparse.ArgumentParser(description="Registra calls de miembros del grupo.")
    ap.add_argument("--read", action="store_true", help="lee novedades de Telegram")
    ap.add_argument("--file", help="captura de getUpdates en JSON (prueba)")
    ap.add_argument("--timeout", type=int, default=0, help="espera larga de getUpdates")
    args = ap.parse_args()

    if args.file:
        with open(args.file, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
        updates = payload.get("result", payload) if isinstance(payload, dict) else payload
        bot_id = None
    elif args.read:
        token = os.environ.get("TELEGRAM_BOT_TOKEN")
        if not token:
            sys.exit("falta TELEGRAM_BOT_TOKEN")
        me = api("getMe", token).get("result") or {}
        bot_id = me.get("id")
        updates = read_from_telegram(token, args.timeout)
    else:
        ap.error("usa --read o --file")
        return 2

    known = known_mints()
    chat_env = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    chat_id = int(chat_env) if chat_env.lstrip("-").isdigit() else None
    rows = parse_updates(updates, known, bot_id, chat_id)
    written = append_log(rows)
    if written:
        print("Registradas %d calls:" % len(written))
        for r in written:
            print("  @%s  %s" % (r.get("username") or "?", r["mint"][:12]))
    else:
        print("Sin calls nuevas en %d mensajes." % len(updates))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
