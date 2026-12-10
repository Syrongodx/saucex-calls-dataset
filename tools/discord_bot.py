#!/usr/bin/env python3
"""Bot del grupo de Discord: las mismas calls y el mismo ranking que en Telegram.

Comparte la base SQLite (calls.db) con el bot de Telegram, así que una call
pegada en cualquiera de los dos aparece en el ranking de ambos.

    python tools/discord_bot.py                 # bucle principal
    python tools/discord_bot.py --no-track      # sin hilo de picos

Variables de entorno (.env): DISCORD_BOT_TOKEN (obligatoria),
DISCORD_GUILD_ID (opcional: sincroniza los comandos solo en ese servidor).

Comandos (con / o con !): lb, calls, fc, check, kol, pnl, gpnl, elb, th, dev,
price, style, vip, alerts, help. También apunta cualquier contrato que peguen en un canal.
"""

import argparse
import asyncio
import html as html_lib
import json
import os
import re
import sys
import time
import traceback

import discord
from discord.ext import commands, tasks

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import calls_log  # noqa: E402
import caller  # noqa: E402
import cards  # noqa: E402
import common  # noqa: E402
import tg_bot as core  # noqa: E402

DB = core.DB
DB_LOCK = asyncio.Lock()
conn = None
ACCENT = 0x34EB9C
TRACK_ENABLED = True


def plain(text):
    """Quita el HTML del bot de Telegram para mostrarlo en Discord."""
    return html_lib.unescape(re.sub(r"<[^>]+>", "", text or ""))


def split_text(text, limit=1990):
    text = text or ""
    return [text[i:i + limit] for i in range(0, len(text), limit)] or [""]


BRAND_FOOTER = "Saucex Calls · t.me/saucexcalls"
OK_COLOR = ACCENT
INFO_COLOR = 0x4AA3FF
WARN_COLOR = 0xF0B232
ERROR_COLOR = 0xED4245


def brand_embed(title=None, description=None, color=ACCENT, fields=None,
                footer=BRAND_FOOTER):
    """Embed con la misma marca en todos los comandos."""
    embed = discord.Embed(title=title, description=description, color=color)
    for name, value, inline in fields or []:
        embed.add_field(name=name, value=value or "—", inline=inline)
    if footer:
        embed.set_footer(text=footer)
    return embed


async def send_embed_text(ctx, text, title=None, color=ACCENT, limit=4000):
    """Manda texto largo en uno o varios embeds, sin cortar el contenido."""
    text = (text or "").strip() or "Sin datos."
    for i, part in enumerate(split_text(text, limit)):
        t = title if i == 0 else ("%s · cont." % title if title else None)
        await ctx.send(embed=brand_embed(title=t, description=part, color=color))


async def db_call(fn, *args):
    async with DB_LOCK:
        return await asyncio.to_thread(fn, *args)


# ---------------------------------------------------------------- estilo

def _style_key(ctx):
    return "dc:%s" % (ctx.guild.id if ctx.guild else ctx.channel.id)


def _style_load(key):
    try:
        return json.loads(core.meta_get(conn, "card_style:%s" % key, "{}") or "{}")
    except ValueError:
        return {}


def _style_save(key, style):
    core.meta_set(conn, "card_style:%s" % key, json.dumps(style))


def _style_menu_embed(st):
    return brand_embed(
        title="🎨 Estilo de las tarjetas",
        description="Así se ven tus cards en este servidor.",
        fields=[
            ("Acento", st["accent"], True),
            ("Números", st["number"], True),
            ("Textos", st["text"], True),
            ("Fondo", st["bg"], True),
            ("Presets", "`/style neon` · `gold` · `ice` · `mono` · `blood`", False),
            ("Colores", "`/style accent #ff5500` · `number gold` · `text #ffffff`", False),
            ("Fondo", "`/style bg skull|chrome` · `/style reset` para volver", False),
        ])


# ---------------------------------------------------------------- embeds

def _token_fields(data, rug):
    pair = data.get("pair") or {}
    lines = []
    if data.get("price") or data.get("mcap"):
        lines.append("Precio: **%s** · MC: %s" % (
            core._price(data.get("price")), common.fmt_usd(data.get("mcap"))))
    if data.get("liq") or data.get("vol24"):
        lines.append("Liquidez: %s · Vol 24h: %s" % (
            common.fmt_usd(data.get("liq")), common.fmt_usd(data.get("vol24"))))
    chg = data.get("chg24")
    if chg is not None:
        lines.append("24h: %+.1f%%" % float(chg))
    if rug:
        top10 = caller.top10_pct(rug)
        if rug.get("topHolders"):
            lines.append("Top10: %.1f%% · Holders: %s · Mint/Freeze: %s/%s" % (
                top10, rug.get("totalHolders") or "s/d",
                "sí" if rug.get("mintAuthority") else "no",
                "sí" if rug.get("freezeAuthority") else "no"))
        risks = [r.get("name") for r in (rug.get("risks") or []) if r.get("name")]
        lines.append("Riesgos: %s" % (", ".join(risks[:3]) if risks else "ninguno detectado"))
    return "\n".join(lines) or "Sin datos de mercado todavía."


def token_embed(mint, data, rug, status=None):
    sym = data.get("sym") or mint[:6]
    name = data.get("name")
    embed = discord.Embed(
        title="📣 %s%s" % (sym, " (%s)" % name if name else ""),
        color=ACCENT, url=data.get("url") or "https://dexscreener.com/solana/%s" % mint)
    embed.description = _token_fields(data, rug)
    if data.get("image"):
        embed.set_thumbnail(url=data["image"])
    if status:
        embed.add_field(name="Estado", value=status, inline=False)
    embed.set_footer(text="CA: %s · Saucex Calls" % mint)
    return embed


def token_view(mint, data):
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label="Axiom", style=discord.ButtonStyle.link,
                                   url="https://axiom.trade/token/%s?chain=sol" % mint))
    view.add_item(discord.ui.Button(label="DexScreener", style=discord.ButtonStyle.link,
                                   url=data.get("url") or "https://dexscreener.com/solana/%s" % mint))
    view.add_item(discord.ui.Button(label="RugCheck", style=discord.ButtonStyle.link,
                                   url="https://rugcheck.xyz/tokens/%s" % mint))
    return view


TICKET_INTRO = {
    "buy": "Quieres entrar en **Premium**. Deja aquí tu método de pago o tu TXID "
           "y el staff te dice el precio actual y los siguientes pasos.",
    "support": "Cuéntanos qué necesitas. Si es un problema, pega el comando, "
               "la address y lo que esperabas ver.",
    "bug": "Pega lo que se rompió: el comando, la address y el error si lo hay. "
           "Con eso lo puedo mirar al momento.",
}


class TicketView(discord.ui.View):
    """Botones persistentes del panel de tickets (custom_id fijos)."""

    def __init__(self):
        super().__init__(timeout=None)

    async def _open(self, interaction, kind):
        await interaction.response.defer(ephemeral=True)
        channel = interaction.channel
        name = "%s-%s" % (kind, interaction.user.name.lower()[:20])
        try:
            thread = await channel.create_thread(
                name=name, type=discord.ChannelType.public_thread,
                auto_archive_duration=1440)
        except Exception as exc:
            await interaction.followup.send(
                "No pude abrir el ticket: %s" % exc, ephemeral=True)
            return
        try:
            await thread.add_user(interaction.user)
        except Exception:
            pass
        try:
            await thread.send(
                content=interaction.user.mention,
                embed=brand_embed(
                    title="🎟️ Ticket abierto",
                    description=TICKET_INTRO[kind],
                    fields=[("Usuario", interaction.user.mention, True),
                            ("Siguiente paso", "Un miembro del staff te responderá aquí.", False)]))
        except Exception as exc:
            await interaction.followup.send(
                "El ticket se creó pero no pude escribir: %s" % exc, ephemeral=True)
            return
        await interaction.followup.send(
            "Ticket abierto: %s" % thread.mention, ephemeral=True)

    @discord.ui.button(label="Buy Premium", style=discord.ButtonStyle.success,
                       emoji="👑", custom_id="ticket:buy")
    async def buy(self, interaction, button):
        await self._open(interaction, "buy")

    @discord.ui.button(label="Support", style=discord.ButtonStyle.secondary,
                       emoji="🎟️", custom_id="ticket:support")
    async def support(self, interaction, button):
        await self._open(interaction, "support")

    @discord.ui.button(label="Report a Bug", style=discord.ButtonStyle.secondary,
                       emoji="🐛", custom_id="ticket:bug")
    async def bug(self, interaction, button):
        await self._open(interaction, "bug")


class ScanView(discord.ui.View):
    def __init__(self, row_id, author_id, called_at):
        super().__init__(timeout=120)
        self.row_id, self.author_id, self.called_at = row_id, author_id, called_at

    @discord.ui.button(label="🙈 Solo estaba mirando", style=discord.ButtonStyle.secondary)
    async def scan(self, interaction, button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Solo quien hizo la call puede retirarla.", ephemeral=True)
            return
        if time.time() - self.called_at > 120:
            await interaction.response.send_message("Ya pasaron los 2 minutos.", ephemeral=True)
            return
        async with DB_LOCK:
            await asyncio.to_thread(conn.execute, "DELETE FROM calls WHERE id=?", (self.row_id,))
            await asyncio.to_thread(conn.commit)
        button.disabled = True
        await interaction.response.edit_message(view=self)


# ---------------------------------------------------------------- bot

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)
bot.add_view(TicketView())


async def resolve_mint(ctx, ca):
    if ca:
        return ca.strip()
    ref = getattr(ctx.message, "reference", None)
    if ref:
        try:
            msg = await ctx.channel.fetch_message(ref.message_id)
        except Exception:
            return None
        cands = calls_log.MINT_RE.findall(msg.content or "")
        return cands[0] if cands else None
    return None


@bot.event
async def on_ready():
    print("Discord: conectado como %s (%s servidores)" % (bot.user, len(bot.guilds)))
    guild_id = os.environ.get("DISCORD_GUILD_ID", "").strip()
    try:
        if guild_id.isdigit():
            guild = discord.Object(id=int(guild_id))
            bot.tree.copy_global_to(guild=guild)
            await bot.tree.sync(guild=guild)
        else:
            # Sincronizar por servidor es instantáneo; el global tarda hasta una hora.
            for guild in bot.guilds:
                bot.tree.copy_global_to(guild=guild)
                await bot.tree.sync(guild=guild)
        print("Discord: comandos sincronizados")
    except Exception as exc:
        print("Discord: no pude sincronizar comandos: %s" % exc)
    if TRACK_ENABLED and not tracker.is_running():
        tracker.start()


@bot.event
async def on_message(message):
    if message.author.bot or message.guild is None:
        return
    ctx = await bot.get_context(message)
    if ctx.valid:
        await bot.invoke(ctx)
        return
    text = message.content or ""
    accepted = await asyncio.to_thread(calls_log.extract_mints, text,
                                       calls_log.known_mints(), calls_log.check_mint)
    if not accepted:
        cands = calls_log.MINT_RE.findall(text)
        if cands:
            await message.reply(embed=brand_embed(
                title="❌ No parece un token de Solana",
                description="`%s`" % cands[0][:8], color=ERROR_COLOR),
                mention_author=False)
        return
    for mint in accepted:
        ok, sym, row_id = await db_call(
            core.record, conn, message.channel.id, message.id, message.author.id,
            message.author.display_name, mint, int(message.created_at.timestamp()))
        data = await asyncio.to_thread(core.market, mint)
        rug = await asyncio.to_thread(caller.rug_data, mint)
        status = "✅ Apuntada de %s" % message.author.mention if ok else "ℹ️ Ya estaba apuntada"
        view = ScanView(row_id, message.author.id, time.time()) if ok else token_view(mint, data)
        await message.reply(embed=token_embed(mint, data, rug, status),
                            view=view, mention_author=False)


@tasks.loop(minutes=10)
async def tracker():
    try:
        # Conexión propia: medir picos hace llamadas de red y no debe bloquear
        # los comandos que usan la conexión principal (Discord corta a los 3 s).
        tconn = await asyncio.to_thread(core.db_open, DB)
        try:
            n = await asyncio.to_thread(core.track, tconn, 25)
        finally:
            tconn.close()
        if n:
            print("tracker Discord: %d picos medidos" % n)
    except Exception as exc:
        print("tracker Discord error: %s" % exc)


@bot.hybrid_command(name="lb", description="Ranking de callers con puntos")
async def lb(ctx, periodo: str = "7d", top: int = 10):
    days, label = core.parse_period([periodo])
    rows = core.period_rows(conn, days)
    table = core.user_stats(rows)
    g = core.group_stats(rows)
    embed = discord.Embed(title="🏆 Ranking · %s" % label, color=ACCENT)
    if not table:
        embed.description = "Aún no hay calls."
    for i, s in enumerate(table[:max(1, min(top, 25))], 1):
        embed.add_field(
            name="%d. %s · %.1f pts" % (i, s["label"], s["points"]),
            value="%d calls · hit %.0f%% · mediana x%.2f · mejor x%.2f" % (
                s["calls"], 100 * s["hit"], s["median"], s["best"]),
            inline=False)
    embed.set_footer(text="Grupo: %d calls · %d callers · mediana x%.2f · mejor x%.2f" % (
        g["calls"], g["callers"], g["median"], g["best"]))
    await ctx.send(embed=embed)


@bot.hybrid_command(name="calls", description="Últimas calls o screener (ej: 1d 5x)")
async def calls_cmd(ctx, periodo: str = "1d", multiple: str = ""):
    days, label = core.parse_period([periodo], default=1)
    min_mult = None
    if multiple.lower().endswith("x") and multiple[:-1].replace(".", "").isdigit():
        min_mult = float(multiple[:-1])
    text = core.calls_text(conn, days, label, min_mult)
    title = "📞 Calls · %s" % label + (" · desde x%s" % multiple[:-1] if min_mult else "")
    await send_embed_text(ctx, plain(text), title=title)


@bot.hybrid_command(name="fc", description="Quién llamó primero un token")
async def fc(ctx, ca: str = ""):
    mint = await resolve_mint(ctx, ca)
    if not mint:
        return await ctx.send(embed=brand_embed(
            title="Falta el contrato",
            description="Uso: `/fc <contrato>` o responde a una call.",
            color=WARN_COLOR))
    await send_embed_text(ctx, plain(core.first_call_text(conn, mint)), title="🥇 First call")


@bot.hybrid_command(name="check", description="Todas las calls de un proyecto")
async def check(ctx, ca: str = ""):
    mint = await resolve_mint(ctx, ca)
    if not mint:
        return await ctx.send(embed=brand_embed(
            title="Falta el contrato",
            description="Uso: `/check <contrato>` o responde a una call.",
            color=WARN_COLOR))
    await send_embed_text(ctx, plain(core.project_calls_text(conn, mint)),
                          title="🔎 Calls del proyecto · `%s`" % mint[:6])


@bot.hybrid_command(name="kol", description="Ficha de un caller")
async def kol(ctx, usuario: str = ""):
    if usuario.startswith("@"):
        usuario = usuario[1:]
    if usuario:
        text = core.caller_profile_text(conn, username=usuario)
    else:
        text = core.caller_profile_text(conn, user_id=ctx.author.id)
    await send_embed_text(ctx, plain(text), title="👤 Caller")


@bot.hybrid_command(name="pnl", description="Tarjeta PNL de una call")
async def pnl(ctx, ca: str = ""):
    mint = await resolve_mint(ctx, ca)
    if not mint:
        return await ctx.send(embed=brand_embed(
            title="Falta el contrato",
            description="Uso: `/pnl <contrato>` o responde a una call.",
            color=WARN_COLOR))
    if ctx.interaction:
        await ctx.defer()
    row = conn.execute("SELECT * FROM calls WHERE mint=? ORDER BY t", (mint,)).fetchone()
    if not row:
        return await ctx.send(embed=brand_embed(
            title="No tengo esa call",
            description="Pega primero el contrato en el canal.", color=WARN_COLOR))
    data = await asyncio.to_thread(core.market, mint)
    call = dict(row)
    call.update({"mcap0": row["mcap0"] or (data.get("mcap") or 0),
                 "peak_mc": row["peak_mc"] or 0,
                 "last_mc": row["last_mc"] or data.get("mcap"),
                 "name": row["name"] or data.get("name")})
    path = core.tmp_path("dc_pnl_%s_%s.png" % (mint[:8], int(time.time())))
    style = await db_call(_style_load, _style_key(ctx))
    await asyncio.to_thread(cards.share_card, call, path, data.get("image"), style=style)
    try:
        entry = call.get("mcap0") or 0
        mult = (call.get("peak_mc") or 0) / entry if entry else 0
        embed = brand_embed(
            title="📈 PNL · %s" % (call.get("sym") or mint[:6]),
            description="**x%.2f** desde la call\nEntrada %s → pico %s · ahora %s" % (
                mult, common.fmt_usd(entry), common.fmt_usd(call.get("peak_mc")),
                common.fmt_usd(call.get("last_mc"))),
            fields=[("Caller", "@%s" % (call.get("username") or "s/d"), True),
                    ("Contrato", "`%s`" % mint, False)])
        await ctx.send(embed=embed, file=discord.File(path, filename="pnl.png"))
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


@bot.hybrid_command(name="gpnl", description="Resumen del grupo en imagen")
async def gpnl(ctx, periodo: str = "7d"):
    days, label = core.parse_period([periodo])
    rows = core.period_rows(conn, days)
    if not rows:
        return await ctx.send(embed=brand_embed(
            title="Sin calls", description="No hay calls en %s." % label,
            color=WARN_COLOR))
    g = core.group_stats(rows)
    path = core.tmp_path("dc_gpnl_%s.png" % int(time.time()))
    style = await db_call(_style_load, _style_key(ctx))
    await asyncio.to_thread(cards.group_card, g, label,
                            ctx.guild.name if ctx.guild else "Saucex Calls", path, style)
    try:
        embed = brand_embed(
            title="📊 Resumen del grupo · %s" % label,
            description="**%d calls** de **%d callers** · mediana **x%.2f** · mejor **x%.2f**" % (
                g["calls"], g["callers"], g["median"], g["best"]),
            fields=[("Calls ≥ x2", "%d%% pasaron de x2" % round(100 * g["hit"]), True),
                    ("Puntos del grupo", "%.1f" % g["points"], True)])
        await ctx.send(embed=embed, file=discord.File(path, filename="grupo.png"))
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


@bot.hybrid_command(name="elb", description="Exportar el ranking a Excel")
async def elb(ctx, periodo: str = "7d"):
    days, label = core.parse_period([periodo])
    path = core.tmp_path("dc_ranking_%s.xlsx" % int(time.time()))
    await asyncio.to_thread(core.export_leaderboard, conn, days, label, path)
    try:
        await ctx.send(
            embed=brand_embed(title="📄 Ranking en Excel · %s" % label,
                              description="Listo para abrir en Excel o Sheets."),
            file=discord.File(path, filename="ranking.xlsx"))
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


@bot.hybrid_command(name="th", description="Top holders de un token")
async def th(ctx, ca: str = ""):
    mint = await resolve_mint(ctx, ca)
    if not mint:
        return await ctx.send(embed=brand_embed(
            title="Falta el contrato", description="Uso: `/th <contrato>`.",
            color=WARN_COLOR))
    if ctx.interaction:
        await ctx.defer()
    text = await asyncio.to_thread(core.holders_text, mint)
    await send_embed_text(ctx, "```\n%s\n```" % plain(text), title="🐋 Top holders")


@bot.hybrid_command(name="dev", description="Creador de un token")
async def dev(ctx, ca: str = ""):
    mint = await resolve_mint(ctx, ca)
    if not mint:
        return await ctx.send(embed=brand_embed(
            title="Falta el contrato", description="Uso: `/dev <contrato>`.",
            color=WARN_COLOR))
    if ctx.interaction:
        await ctx.defer()
    text = await asyncio.to_thread(core.deployer_text, mint)
    await send_embed_text(ctx, plain(text), title="🛠 Creador del token")


@bot.hybrid_command(name="price", description="Ficha de un token")
async def price(ctx, ca: str = ""):
    mint = await resolve_mint(ctx, ca)
    if not mint:
        return await ctx.send(embed=brand_embed(
            title="Falta el contrato", description="Uso: `/price <contrato>`.",
            color=WARN_COLOR))
    if ctx.interaction:
        await ctx.defer()
    data = await asyncio.to_thread(core.market, mint)
    rug = await asyncio.to_thread(caller.rug_data, mint)
    await ctx.send(embed=token_embed(mint, data, rug), view=token_view(mint, data))


@bot.hybrid_command(name="style", description="Colores y fondo de las tarjetas")
async def style(ctx, opcion: str = "", valor: str = ""):
    key = _style_key(ctx)
    st = await db_call(_style_load, key)
    if not opcion:
        return await ctx.send(embed=_style_menu_embed(cards.resolve_style(st)))
    sub = opcion.lower()
    if sub == "reset":
        st, msg = {}, "Estilo restaurado al de por defecto."
    elif sub in cards.PRESETS:
        st = dict(st)
        st["preset"] = sub
        msg = "Preset aplicado: **%s**" % sub
    elif sub in ("accent", "number", "text") and valor:
        col = cards.parse_color(valor)
        if not col:
            return await ctx.send(embed=brand_embed(
                title="Color no válido",
                description="Usa `#ff5500` o un nombre (`gold`, `red`, `ice`...).",
                color=ERROR_COLOR))
        st = dict(st)
        st[sub] = "#%02x%02x%02x" % col
        msg = "Color **%s** cambiado a `%s`" % (sub, st[sub])
    elif sub == "bg" and valor.lower() in ("skull", "chrome"):
        st = dict(st)
        st["bg"] = valor.lower()
        msg = "Fondo cambiado a **%s**" % st["bg"]
    else:
        return await ctx.send(embed=_style_menu_embed(cards.resolve_style(st)))
    await db_call(_style_save, key, st)
    menu = _style_menu_embed(cards.resolve_style(st))
    menu.title = "✅ " + msg
    await ctx.send(embed=menu)


@bot.hybrid_command(name="vip", description="Membresía VIP y sus ventajas")
async def vip(ctx, accion: str = "", miembro: discord.Member = None,
              valor: str = "", dias: int = 30):
    sub = accion.lower().strip()
    if not sub or sub not in ("add", "grant", "del", "revoke", "price", "channel", "list"):
        text = await db_call(core.vip_text, conn, ctx.author.id)
        return await ctx.send(embed=brand_embed(
            title="💎 Membresía VIP", description=plain(text),
            fields=[("Comandos admin", "`/vip add @miembro [días]` · `/vip del @miembro` · "
                     "`/vip list` · `/vip price <texto>` · `/vip channel <texto>`", False)]))
    admin = bool(ctx.guild and ctx.author.guild_permissions.administrator)
    if not admin:
        return await ctx.send(embed=brand_embed(
            title="Solo admins",
            description="Solo un admin del servidor puede usar `/vip %s`." % sub,
            color=ERROR_COLOR))
    if sub in ("add", "grant", "del", "revoke"):
        if not miembro:
            return await ctx.send(embed=brand_embed(
                title="Falta el miembro",
                description="Uso: `/vip %s @miembro %s`" % (
                    sub, "[días]" if sub in ("add", "grant") else ""),
                color=WARN_COLOR))
        if sub in ("add", "grant"):
            until = await db_call(core.vip_grant, conn, miembro.id,
                                  miembro.display_name, dias)
            when = "para siempre" if not until else "hasta el %s" % time.strftime(
                "%d/%m/%Y", time.localtime(until))
            return await ctx.send(embed=brand_embed(
                title="💎 VIP activado",
                description="**%s** ahora es VIP %s." % (miembro.display_name, when)))
        ok = await db_call(core.vip_revoke, conn, miembro.id)
        return await ctx.send(embed=brand_embed(
            title="💎 VIP retirado" if ok else "💎 No era VIP",
            description=("VIP retirado a **%s**." if ok else "**%s** no era VIP.")
            % miembro.display_name,
            color=OK_COLOR if ok else WARN_COLOR))
    if sub == "price":
        if not valor:
            return await ctx.send(embed=brand_embed(
                title="Falta el precio", description="Uso: `/vip price 0.1 SOL / mes`",
                color=WARN_COLOR))
        cfg = await db_call(core.vip_config, conn)
        cfg["price"] = valor
        await db_call(core.meta_set, conn, "vip_config", json.dumps(cfg))
        return await ctx.send(embed=brand_embed(
            title="💎 Precio VIP actualizado", description="**%s**" % valor))
    if sub == "channel":
        cfg = await db_call(core.vip_config, conn)
        cfg["channel"] = valor
        await db_call(core.meta_set, conn, "vip_config", json.dumps(cfg))
        return await ctx.send(embed=brand_embed(
            title="💎 Canal VIP actualizado", description="**%s**" % (valor or "ninguno")))
    users = await db_call(core._vip_users, conn)
    if not users:
        return await ctx.send(embed=brand_embed(
            title="💎 VIPs", description="Sin VIPs todavía.", color=WARN_COLOR))
    fields = []
    for uid, u in list(users.items())[:24]:
        until = int(u.get("until") or 0)
        when = "para siempre" if not until else time.strftime("%d/%m/%Y", time.localtime(until))
        fields.append((u.get("name") or str(uid), "%s · `%s`" % (when, uid), True))
    await ctx.send(embed=brand_embed(
        title="💎 VIPs (%d)" % len(users), fields=fields,
        description=("Mostrando 24 de %d." % len(users)) if len(users) > 24 else None))


@bot.hybrid_command(name="alerts", description="Avisos activos")
async def alerts(ctx):
    await ctx.send(embed=brand_embed(
        title="🔔 Avisos activos",
        fields=[("Hitos de múltiplo", "x%s" % "/x".join(str(m) for m in core.X_MILESTONES), True),
                ("Caída desde ATH", "%s%%" % core.DD_BAND[0], True),
                ("Migración a DEX", "sí, aviso automático", True)],
        description="Los picos y las calls se actualizan con el mismo bot en Telegram y Discord."))


@bot.hybrid_command(name="help", description="Ayuda")
async def help_cmd(ctx):
    embed = discord.Embed(title="🤖 Saucex Calls Bot", color=ACCENT)
    embed.description = (
        "**Ranking**\n"
        "`/lb [1d|7d|30d|all] [top]` · ranking con puntos\n"
        "`/calls [periodo] [Nx]` · últimas calls o screener\n"
        "`/fc <ca>` · quién llamó primero\n"
        "`/check <ca>` · calls de un proyecto\n"
        "`/kol [@usuario]` · ficha del caller\n\n"
        "**Datos y tarjetas**\n"
        "`/pnl <ca>` · tarjeta PNL\n"
        "`/gpnl [periodo]` · resumen del grupo\n"
        "`/elb [periodo]` · Excel del ranking\n"
        "`/th <ca>` · holders\n"
        "`/dev <ca>` · creador\n"
        "`/price <ca>` · ficha del token\n"
        "`/vip` · membresía VIP y ventajas\n\n"
        "Pega un contrato en el canal y lo apunto solo. También funciona con `!`.")
    embed.set_footer(text=BRAND_FOOTER)
    await ctx.send(embed=embed)


@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        return
    print("Discord error: %s" % error)
    traceback.print_exception(type(error), error, error.__traceback__)
    try:
        await ctx.send(embed=brand_embed(
            title="⚠️ Algo falló", description="`%s`" % str(error)[:200],
            color=ERROR_COLOR, footer=None))
    except Exception:
        pass


def main():
    global conn, TRACK_ENABLED
    ap = argparse.ArgumentParser(description="Bot de Discord para calls y ranking.")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--no-track", action="store_true", help="sin hilo de picos")
    ap.add_argument("--log")
    args = ap.parse_args()
    TRACK_ENABLED = not args.no_track

    if args.log:
        fh = open(args.log, "a", encoding="utf-8", buffering=1)
        sys.stdout = fh
        sys.stderr = fh

    core.load_dotenv(os.path.join(common.ROOT, ".env"))
    token = os.environ.get("DISCORD_BOT_TOKEN")
    if not token:
        sys.exit("falta DISCORD_BOT_TOKEN (en .env o en el entorno)")
    conn = core.db_open(args.db)
    bot.run(token, log_handler=None)


if __name__ == "__main__":
    raise SystemExit(main())
