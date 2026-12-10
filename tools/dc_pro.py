# -*- coding: utf-8 -*-
"""Deja Sayron Circle con paneles pro (embeds) en los canales clave.

    python dc_pro.py            # solo muestra el plan (no toca nada)
    python dc_pro.py --apply    # publica los paneles con el bot

Necesita que el bot pueda ver y escribir en cada canal. Si ya existe un
mensaje con el mismo titulo en el canal, no lo repite.
"""
import json
import os
import sys
import urllib.error
import urllib.request

GUILD = "1567582557342535861"
TOKEN_FILE = os.path.join(os.environ.get("APPDATA", ""), "OpenBot", "agent-api-keys", ".vault",
                          "agent-aff815a1-e003-4936-b5c7-463e29c057c9", "DISCORD_BOT_TOKEN")
with open(TOKEN_FILE, "r", encoding="utf-8") as fh:
    TOKEN = fh.read().strip()

ACCENT = 0x34EB9C
GOLD = 0xF0B232
RED = 0xED4245
BLUE = 0x4AA3FF
FOOTER = "Sayron Circle · t.me/saucexcalls"


def api(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        "https://discord.com/api/v10" + path, data=data, method=method,
        headers={"Authorization": "Bot " + TOKEN,
                 "User-Agent": "DiscordBot (https://github.com/Syrongodx/saucex-calls-dataset, 1.0)",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            raw = res.read().decode("utf-8", "replace")
            return res.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")[:400]


def embed(title, description=None, color=ACCENT, fields=None, footer=FOOTER):
    data = {"title": title, "color": color}
    if description:
        data["description"] = description
    if fields:
        data["fields"] = [{"name": n, "value": v, "inline": i} for n, v, i in fields]
    if footer:
        data["footer"] = {"text": footer}
    return data


def button(label, custom_id=None, style=2, url=None, emoji=None):
    item = {"type": 2, "style": style, "label": label}
    if custom_id:
        item["custom_id"] = custom_id
    if url:
        item["url"] = url
    if emoji:
        item["emoji"] = {"name": emoji}
    return item


def row(*items):
    return {"type": 1, "components": list(items)}


# ---------------------------------------------------------------- paneles

def premium_price():
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import common
        import tg_bot
        conn = tg_bot.db_open(os.path.join(common.ROOT, "calls.db"))
        try:
            return tg_bot.vip_config(conn).get("price") or "not set"
        finally:
            conn.close()
    except Exception:
        return "not set"


PREMIUM_CALLS_URL = "https://discord.com/channels/%s/1567924088754933940" % GUILD

PANELS = [
    ("📜・rules", {
        "embeds": [embed(
            "📜 Community Rules",
            "Read before posting. Breaking them can mean a mute or a ban, no warning needed.",
            RED,
            [("❌ No hate or harassment", "No racism, sexism, trolling or personal attacks.", False),
             ("❌ No NSFW content", "Nothing explicit, suggestive or inappropriate, including in discussion.", False),
             ("❌ No unsolicited DMs", "Do not DM or add members you do not know. It is the usual scam move.", False),
             ("❌ No advertising or self-promo", "No promoting servers, services or links, in chat or by DM.", False),
             ("❌ No referral links", "No exchange, affiliate or product referral links.", False),
             ("❌ No scams or impersonation", "Fake accounts or pretending to be staff is an instant ban.", False),
             ("✅ Stay on topic", "Crypto and trading talk. Keep it useful, skip the spam.", False),
             ("⚠️ Not financial advice", "Nobody here manages your money. Always DYOR.", False)])],
    }),
    ("💎・premium", {
        "embeds": [embed(
            "💎 Premium Membership",
            "We're taking things to the next level.",
            GOLD,
            [("💲 Price", "**%s** · ask in a ticket for the current offer." % premium_price(), False),
             ("🚀 What you get",
              "• Early calls before the public feed\n"
              "• Access to <#1567924088754933940>\n"
              "• Premium role and private VC\n"
              "• Custom card style for your calls\n"
              "• Priority support in tickets", False),
             ("🎟️ How to join", "Open a ticket in <#1567924103204180111> and staff will set you up.", False),
             ("⚠️ Honest bit", "Every call is measured from entry to its real peak. No guarantees, "
              "and nothing here is financial advice.", False)], footer=FOOTER)],
        "components": [row(
            button("Buy Premium", custom_id="ticket:buy", style=3, emoji="👑"),
            button("See Calls", url=PREMIUM_CALLS_URL, style=5, emoji="🚀"),
            button("Support", custom_id="ticket:support", style=2, emoji="🎟️"))],
    }),
    ("🎟️・tickets", {
        "embeds": [embed(
            "🎟️ Support Center",
            "Pick what you need below and a ticket will open just for you.",
            BLUE,
            [("👑 Buy Premium", "Purchase or renew your Premium membership.", False),
             ("🎟️ Support", "Questions, problems or anything else.", False),
             ("🐛 Report a Bug", "Tell us what broke and we'll fix it.", False)], footer=FOOTER)],
        "components": [row(
            button("Buy Premium", custom_id="ticket:buy", style=3, emoji="👑"),
            button("Support", custom_id="ticket:support", style=2, emoji="🎟️"),
            button("Report a Bug", custom_id="ticket:bug", style=2, emoji="🐛"))],
    }),
    ("📢・announcements", {
        "embeds": [embed(
            "👋 Welcome to Sayron Circle",
            "Calls measured, not promised.",
            ACCENT,
            [("📣 What we do",
              "Solana memecoin calls. Every call is tracked from the entry to its real peak "
              "across all pairs, so the multiple is honest.", False),
             ("🚦 Start here",
              "1. Read <#1567924232925479135>\n"
              "2. Paste a contract in chat and the bot logs the call\n"
              "3. Use `/help` to see the commands", False),
             ("💎 Go Premium", "Check <#1567923818910056559> for early calls and the private feed.", False),
             ("⚠️ Not financial advice", "Memecoins can go to zero. Never risk money you can't lose.", False)])],
    }),
]


def recent_titles(channel_id):
    code, msgs = api("GET", "/channels/%s/messages?limit=50" % channel_id)
    if code != 200 or not isinstance(msgs, list):
        return set()
    return {e.get("title") for m in msgs for e in (m.get("embeds") or [])}


def main():
    apply = "--apply" in sys.argv
    code, channels = api("GET", "/guilds/%s/channels" % GUILD)
    if code != 200:
        print("No pude leer los canales:", code, channels)
        return 1
    by_name = {c.get("name"): c for c in channels}
    for name, payload in PANELS:
        ch = by_name.get(name)
        title = payload["embeds"][0]["title"]
        print("\n%s -> %s" % (name, title))
        if not ch:
            print("   canal no encontrado, salto")
            continue
        if title in recent_titles(ch["id"]):
            print("   ya publicado, salto")
            continue
        if not apply:
            print("   PLAN: %d embed, %d fila(s) de botones" % (
                len(payload["embeds"]), len(payload.get("components") or [])))
            continue
        code, res = api("POST", "/channels/%s/messages" % ch["id"], payload)
        print("   %s" % ("OK" if code == 200 else "ERROR %s %s" % (code, res)))
    if not apply:
        print("\n(Modo plan: no se ha publicado nada. Usa --apply.)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
