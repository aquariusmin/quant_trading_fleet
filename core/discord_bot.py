"""
Optional interactive Discord bot (gateway).

This is the *pull* side of the Discord integration: it connects to Discord with a
Bot Token and lets you query and control the fleet with chat commands. It is
entirely optional — if no DISCORD_BOT_TOKEN is configured, or discord.py is not
installed, this module no-ops and the webhook alerts in core.discord_notifier keep
working on their own.

Commands (prefix `!`):
  !status            — show each bot's running state
  !balance           — show KIS / Binance balances
  !trades [n]        — show the last n trades (default 5)
  !start <bot_name>  — start a bot
  !stop  <bot_name>  — stop a bot
  !help              — list commands

Runs inside the FastAPI event loop as a background task (see backend/main.py).
"""

import asyncio

from core.logger import get_logger

logger = get_logger("discord_bot")

_BOT_NAMES = ["kospi_bot", "us_stock_bot", "crypto_breakout_bot", "long_term_bot"]


async def start_command_bot(token: str):
    """Connect the gateway bot. Returns the client task, or None if unavailable."""
    try:
        import discord
        from discord.ext import commands
    except ImportError:
        logger.warning(
            "DISCORD_BOT_TOKEN is set but discord.py is not installed; "
            "interactive commands disabled. Run `pip install discord.py`."
        )
        return None

    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

    @bot.event
    async def on_ready():
        logger.info(f"Discord command bot connected as {bot.user}")

    @bot.command(name="help")
    async def help_cmd(ctx):
        await ctx.send(
            "**Quant Trading Fleet — Commands**\n"
            "`!status` — bot running states\n"
            "`!balance` — KIS / Binance balances\n"
            "`!trades [n]` — last n trades (default 5)\n"
            "`!start <bot_name>` — start a bot\n"
            "`!stop <bot_name>` — stop a bot\n"
            f"Bots: {', '.join(_BOT_NAMES)}"
        )

    @bot.command(name="status")
    async def status_cmd(ctx):
        from backend.database.db import SessionLocal
        from backend.models import models
        with SessionLocal() as db:
            bots = db.query(models.BotState).all()
            lines = [f"{'🟢' if b.is_running else '⚪'} **{b.name}** — {b.symbol}" for b in bots]
        await ctx.send("**Fleet Status**\n" + ("\n".join(lines) or "No bots configured."))

    @bot.command(name="balance")
    async def balance_cmd(ctx):
        from backend.api.portfolio import fetch_portfolio_snapshot
        snap = await asyncio.to_thread(fetch_portfolio_snapshot)
        kis = snap["kis_broker"]
        bn = snap["binance_broker"]
        await ctx.send(
            "**Balances**\n"
            f"KIS ({kis['mode']}): `{kis['balance_krw']}` KRW\n"
            f"Binance ({bn['mode']}): `{bn['balance_usdt']}` USDT"
        )

    @bot.command(name="trades")
    async def trades_cmd(ctx, n: int = 5):
        from backend.database.db import SessionLocal
        from backend.models import models
        n = max(1, min(n, 20))
        with SessionLocal() as db:
            trades = (db.query(models.TradeHistory)
                      .order_by(models.TradeHistory.timestamp.desc())
                      .limit(n).all())
            lines = [
                f"`{t.side.upper():>4}` {t.symbol} x{t.qty} @ {t.price} ({t.broker_type})"
                for t in trades
            ]
        await ctx.send(f"**Last {n} Trades**\n" + ("\n".join(lines) or "No trades yet."))

    @bot.command(name="start")
    async def start_cmd(ctx, bot_name: str):
        if bot_name not in _BOT_NAMES:
            await ctx.send(f"Unknown bot. Choose from: {', '.join(_BOT_NAMES)}")
            return
        from backend.api.bot_manager import bot_manager
        ok = await bot_manager.start_bot(bot_name)
        await ctx.send(f"{'✅ Started' if ok else '⚠️ Could not start (already running?)'} **{bot_name}**")

    @bot.command(name="stop")
    async def stop_cmd(ctx, bot_name: str):
        if bot_name not in _BOT_NAMES:
            await ctx.send(f"Unknown bot. Choose from: {', '.join(_BOT_NAMES)}")
            return
        from backend.api.bot_manager import bot_manager
        ok = await bot_manager.stop_bot(bot_name)
        await ctx.send(f"{'🛑 Stopped' if ok else '⚠️ Could not stop (not running?)'} **{bot_name}**")

    @bot.event
    async def on_command_error(ctx, error):
        await ctx.send(f"⚠️ {error}")

    try:
        # Run the gateway client as a background task on the existing event loop.
        task = asyncio.create_task(bot.start(token))
        logger.info("Discord command bot starting...")
        return task
    except Exception as e:
        logger.error(f"Failed to start Discord command bot: {e}")
        return None
