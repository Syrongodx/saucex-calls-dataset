#!/usr/bin/env python3
"""Pruebas en seco del bot (sin red ni Telegram).

    python tools/test_bot.py
"""

import os
import asyncio
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cards  # noqa: E402
import discord_bot  # noqa: E402
import points  # noqa: E402
import tg_bot  # noqa: E402


class PointsTest(unittest.TestCase):
    def test_baselines(self):
        self.assertEqual(points.baseline(20_000), 1.38)
        self.assertEqual(points.baseline(30_000), 1.57)
        self.assertEqual(points.baseline(200_000), 1.43)
        self.assertEqual(points.baseline(2_000_000), 1.29)

    def test_points(self):
        self.assertAlmostEqual(points.points(20_000, 2.76), 1.0, places=2)
        self.assertEqual(points.points(20_000, 1.0), -0.465)
        self.assertEqual(points.points(20_000, 1000), 8.0)
        self.assertEqual(points.points(None, 5), 0.0)

    def test_tier(self):
        self.assertEqual(points.tier(10_000), "<$25K")
        self.assertEqual(points.tier(2_000_000), ">$1M")


class BotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "calls.db")
        self.conn = tg_bot.db_open(self.db)
        now = int(time.time())
        rows = [
            # (user, mint, t, sym, mcap0, peak, last_mc)
            (1, "MintAAAA", now - 3600, "AAA", 20_000, 6.0, 120_000),
            (1, "MintAAAA", now - 1800, "AAA", 20_000, 6.0, 120_000),  # repost
            (2, "MintAAAA", now - 1700, "AAA", 20_000, 1.5, 30_000),
            (2, "MintBBBB", now - 900, "BBB", 60_000, 3.0, 180_000),
            (3, "MintCCCC", now - 100, "CCC", 200_000, 1.0, 200_000),
        ]
        for i, (uid, mint, t, sym, mcap0, peak, last) in enumerate(rows):
            self.conn.execute(
                "INSERT INTO calls(chat_id,msg_id,user_id,username,mint,t,sym,peak,mcap0,"
                "peak_mc,last_mc,ms) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (-100, i + 1, uid, "user%d" % uid, mint, t, sym, peak,
                 mcap0, mcap0 * peak, last, "[]"))
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_user_stats_dedupe(self):
        table = tg_bot.user_stats(tg_bot.period_rows(self.conn, 7))
        by = {s["label"]: s for s in table}
        self.assertEqual(by["@user1"]["calls"], 1)  # el repost no cuenta
        self.assertEqual(by["@user1"]["best"], 6.0)
        self.assertEqual(by["@user2"]["calls"], 2)
        self.assertEqual(table[0]["label"], "@user1")

    def test_leaderboard_text(self):
        text = tg_bot.leaderboard_text(self.conn, 7, "7 días")
        self.assertIn("@user1", text)
        self.assertIn("pts", text)
        self.assertIn("Grupo", text)

    def test_first_call(self):
        text = tg_bot.first_call_text(self.conn, "MintAAAA")
        self.assertIn("@user1", text)
        self.assertIn("Primera call", text)
        self.assertIn("@user2", text)

    def test_project_calls(self):
        text = tg_bot.project_calls_text(self.conn, "MintAAAA")
        self.assertIn("CALLS DE AAA", text)
        self.assertIn("@user2", text)

    def test_profile_and_achievements(self):
        text = tg_bot.caller_profile_text(self.conn, user_id=1)
        self.assertIn("@user1", text)
        self.assertIn("primera call", text)
        self.assertIn("x5 hunter", text)  # mejor x4 no; comprobamos logro real abajo
        text2 = tg_bot.caller_profile_text(self.conn, username="@user2")
        self.assertIn("@user2", text2)

    def test_calls_screener(self):
        text = tg_bot.calls_text(self.conn, 7, "7 días", min_mult=2)
        self.assertIn("SCREENER", text)
        self.assertIn("AAA", text)
        text2 = tg_bot.calls_text(self.conn, 7, "7 días")
        self.assertIn("ÚLTIMAS CALLS", text2)

    def test_pnl_card(self):
        row = dict(self.conn.execute("SELECT * FROM calls WHERE mint='MintAAAA'").fetchone())
        row.update({"name": "Token A", "username": "user1"})
        path = os.path.join(self.tmp, "pnl.png")
        cards.pnl_card(row, "Saucex Calls", path)
        self.assertTrue(os.path.getsize(path) > 1000)

    def test_group_card(self):
        stats = tg_bot.group_stats(tg_bot.period_rows(self.conn, 7))
        path = os.path.join(self.tmp, "group.png")
        cards.group_card(stats, "7 días", "Saucex Calls", path)
        self.assertTrue(os.path.getsize(path) > 1000)

    def test_export(self):
        path = os.path.join(self.tmp, "ranking.xlsx")
        tg_bot.export_leaderboard(self.conn, 7, "7 días", path)
        self.assertTrue(os.path.getsize(path) > 1000)

    def test_vip(self):
        self.assertFalse(tg_bot.vip_status(self.conn, 1)[0])
        tg_bot.vip_grant(self.conn, 1, "user1", 30)
        active, until, name = tg_bot.vip_status(self.conn, 1)
        self.assertTrue(active)
        self.assertEqual(name, "user1")
        self.assertIn("VIP hasta", tg_bot.vip_text(self.conn, 1))
        self.assertIn("0.1 SOL", tg_bot.vip_text(self.conn, 1))
        self.assertTrue(tg_bot.vip_revoke(self.conn, 1))
        self.assertFalse(tg_bot.vip_status(self.conn, 1)[0])
        self.assertIn("Todavía no eres VIP", tg_bot.vip_text(self.conn, 1))
        tg_bot.vip_grant(self.conn, 2, "user2", 0)  # para siempre
        self.assertEqual(tg_bot.vip_status(self.conn, 2)[1], 0)

    def test_period(self):
        self.assertEqual(tg_bot.parse_period(["1d"])[0], 1)
        self.assertEqual(tg_bot.parse_period(["30d"])[0], 30)
        self.assertIsNone(tg_bot.parse_period(["all"])[0])
        self.assertEqual(tg_bot.parse_period(["1w"])[0], 7)
        self.assertEqual(tg_bot.parse_period([])[0], 7)


class DiscordEmbedTest(unittest.TestCase):
    def test_brand_embed(self):
        embed = discord_bot.brand_embed(
            title="PNL", description="x2.00", fields=[("Caller", "@user1", True)])
        self.assertEqual(embed.title, "PNL")
        self.assertEqual(embed.footer.text, discord_bot.BRAND_FOOTER)
        self.assertEqual(embed.fields[0].name, "Caller")
        self.assertEqual(embed.color.value, discord_bot.ACCENT)

    def test_long_text_splits_in_embeds(self):
        class FakeCtx:
            def __init__(self):
                self.sent = []

            async def send(self, **kwargs):
                self.sent.append(kwargs)

        ctx = FakeCtx()
        asyncio.run(discord_bot.send_embed_text(ctx, "a" * 9000, title="Calls"))
        self.assertEqual(len(ctx.sent), 3)
        self.assertEqual(ctx.sent[0]["embed"].title, "Calls")
        self.assertEqual(ctx.sent[1]["embed"].title, "Calls · cont.")
        for sent in ctx.sent:
            self.assertLessEqual(len(sent["embed"].description), 4000)

    def test_style_menu_embed(self):
        st = cards.resolve_style({})
        embed = discord_bot._style_menu_embed(st)
        names = [f.name for f in embed.fields]
        self.assertIn("Acento", names)
        self.assertIn("Presets", names)


if __name__ == "__main__":
    unittest.main(verbosity=2)
