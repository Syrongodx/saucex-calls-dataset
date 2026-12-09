#!/usr/bin/env python3
"""Registro de calls hechas por miembros del grupo (para el ranking).

Lee los mensajes del grupo con getUpdates y anota quien pego cada mint en
calls_log.jsonl. Cualquier mint real de Solana vale (se comprueba en la cadena),
no solo los que acaban en "pump".

    python tools/calls_log.py --read              # lee novedades de Telegram
    python tools/calls_log.py --read --reply      # y contesta en el grupo
    python tools/calls_log.py --file updates.json # prueba con una captura
    python tools/leaderboard.py                   # ranking

Requiere TELEGRAM_BOT_TOKEN en el entorno y que el bot vea los mensajes del
grupo (modo privacidad desactivado en BotFather).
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

# Mint de Solana: base58, 32-44 caracteres. Un candidato se acepta si acaba en
# "pump", ya existe en calls.jsonl, o resulta ser un token real en la cadena.
MINT_RE = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")

RPC = os.environ.get("SOLANA_RPC", "https://api.mainnet-beta.solana.com")
TOKEN_PROGRAMS = {
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",  # SPL Token
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",  # Token-2022
}


def check_mint(mint, timeout=15):
    """True si es un token SPL real, False si la cadena dice que no, None si no se pudo comprobar."""
    body = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "getAccountInfo",
        "params": [mint, {"encoding": "jsonParsed"}],
    }).encode()
    try:
        req = urllib.request.Request(RPC, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as res:
            doc = json.loads(res.read().decode("utf-8", "replace"))
        value = (doc.get("result") or {}).get("value")
        if value is None:
            return False
        return value.get("owner") in TOKEN_PROGRAMS
    except Exception:
        pass
    try:
        doc = common.fetch_json("https://api.dexscreener.com/latest/dex/tokens/%s" % mint)
        if doc.get("pairs"):
            return True
    except Exception:
        pass
    return None


def api(method, token, params=None, timeout=25):
    url = "https://api.telegram.org/bot%s/%s" % (token, method)
    if params:
        url += "?" + "&".join("%s=%s" % (k, v) for k, v in params.items())
    with urllib.request.urlopen(url, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8", "replace"))


def known_mints():
    return {r.get("mint") for r in common.read_calls() if r.get("mint")}


def extract_mints(text, known, check=None):
    """Candidatos que parecen un mint de verdad.

    Con `check` se consulta la cadena para los que no acaban en "pump": si no
    se puede comprobar (None), se acepta igual, para no perder una call por un
    fallo de red.
    """
    out = []
    for cand in MINT_RE.findall(text or ""):
        if cand in out:
            continue
        ok = cand.endswith("pump") or cand in known
        if not ok and check:
            ok = check(cand) is not False
        if ok:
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


def parse_updates(updates, known, bot_id=None, chat_id=None, check=None):
    """Convierte mensajes de getUpdates en filas de calls_log.

    Solo mira grupos y canales: nunca chats privados con el bot. Si se indica
    chat_id, se limita a ese grupo. Devuelve (filas, avisos), donde cada aviso
    lleva el mensaje de Telegram al que responder y lo que se hizo con él.
    """
    rows, notes = [], []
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
        cands = []
        for cand in MINT_RE.findall(text or ""):
            if cand not in cands:
                cands.append(cand)
        if not cands:
            continue
        accepted = extract_mints(text, known, check)
        rejected = [c for c in cands if c not in accepted]
        for mint in accepted:
            rows.append({
                "t": msg.get("date"),
                "chat_id": chat.get("id"),
                "msg_id": msg.get("message_id"),
                "user_id": frm.get("id"),
                "username": frm.get("username") or frm.get("first_name"),
                "mint": mint,
            })
        notes.append({
            "chat_id": chat.get("id"),
            "msg_id": msg.get("message_id"),
            "username": frm.get("username") or frm.get("first_name"),
            "accepted": accepted,
            "rejected": rejected,
        })
    return rows, notes


def reply_text(note):
    user = "@%s" % note["username"] if note.get("username") else "la call"
    parts = []
    if note["accepted"]:
        parts.append("✅ Apuntada de %s: %s" % (user, ", ".join(m[:6] + "…" for m in note["accepted"])))
    if note["rejected"]:
        parts.append("❌ No parece un token de Solana: %s" % ", ".join(m[:6] + "…" for m in note["rejected"]))
    return "\n".join(parts)


def send_reply(token, note):
    if not (note["accepted"] or note["rejected"]):
        return
    params = {
        "chat_id": note["chat_id"],
        "text": reply_text(note),
        "reply_to_message_id": note["msg_id"],
        "disable_web_page_preview": "true",
    }
    try:
        api("sendMessage", token, params)
        print("  aviso enviado a %s" % note["msg_id"])
    except Exception as exc:
        print("  no se pudo avisar a %s: %s" % (note["msg_id"], exc))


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
    return res.get("result") or []


def main():
    ap = argparse.ArgumentParser(description="Registra calls de miembros del grupo.")
    ap.add_argument("--read", action="store_true", help="lee novedades de Telegram")
    ap.add_argument("--file", help="captura de getUpdates en JSON (prueba)")
    ap.add_argument("--timeout", type=int, default=0, help="espera larga de getUpdates")
    ap.add_argument("--reply", action="store_true", help="responde en el grupo que se apunto o no")
    args = ap.parse_args()

    token = None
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
    check = check_mint if token else None
    rows, notes = parse_updates(updates, known, bot_id, chat_id, check)
    written = append_log(rows)
    if written:
        print("Registradas %d calls:" % len(written))
        for r in written:
            print("  @%s  %s" % (r.get("username") or "?", r["mint"][:12]))
    else:
        print("Sin calls nuevas en %d mensajes." % len(updates))
    if args.reply and token:
        for note in notes:
            send_reply(token, note)
    if updates:
        write_offset(max(u.get("update_id") or 0 for u in updates) + 1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
