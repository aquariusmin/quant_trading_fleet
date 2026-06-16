"""
Discord alerting for the Quant Trading Fleet.

Sends automated alerts to a Discord channel via an Incoming Webhook. This is the
push side of the Discord integration (no gateway connection required), which makes
it robust for a personal-scale deployment: trades, bot start/stop, errors and the
daily portfolio summary are delivered as rich embeds.

Design notes:
- Non-blocking: every send runs on a daemon thread so the trading event loop is
  never blocked by Discord network latency or rate limiting.
- Live-configurable: the webhook URL and the enabled flag are read from the
  AppSetting table (editable from the web UI) with a short cache, falling back to
  the values in .env / config.
- Single integration point: `dispatch_event()` understands the same payloads that
  are broadcast over the WebSocket, so wiring it into ConnectionManager.broadcast
  is enough to cover every broker and the bot manager.
"""

import time
import threading

import requests

from core.logger import get_logger

logger = get_logger("discord_notifier")

# Discord embed colors (decimal)
COLOR_BUY = 0x2ECC71      # green
COLOR_SELL = 0xE74C3C     # red
COLOR_INFO = 0x3498DB     # blue
COLOR_WARNING = 0xF1C40F  # yellow
COLOR_ERROR = 0xC0392B    # dark red
COLOR_SUMMARY = 0x9B59B6  # purple

# Broker display helpers
_BROKER_LABEL = {"kis": "KIS (Stocks)", "binance": "Binance (Crypto)"}
_BOT_LABEL = {
    "kospi_bot": "KOSPI Breakout",
    "us_stock_bot": "US Stock Breakout",
    "crypto_breakout_bot": "Crypto Breakout",
    "long_term_bot": "Long-Term Momentum",
}

# How long to trust the cached webhook config before re-reading from the DB.
_CONFIG_TTL_SECONDS = 10


class DiscordNotifier:
    def __init__(self):
        self._cache = {"ts": 0.0, "url": None, "enabled": False}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ config
    def _load_config(self):
        """Return (webhook_url, enabled), cached briefly and read from DB/env."""
        now = time.time()
        with self._lock:
            if now - self._cache["ts"] < _CONFIG_TTL_SECONDS:
                return self._cache["url"], self._cache["enabled"]

        url = ""
        enabled = True
        try:
            # Imported lazily to avoid import cycles at module load time.
            from backend.database.db import SessionLocal
            from backend.models.models import AppSetting
            from config.settings import config

            url = config.DISCORD_WEBHOOK_URL
            enabled = config.DISCORD_ALERTS_ENABLED
            with SessionLocal() as db:
                url_row = db.query(AppSetting).filter(AppSetting.key == "DISCORD_WEBHOOK_URL").first()
                if url_row and url_row.value:
                    url = url_row.value
                en_row = db.query(AppSetting).filter(AppSetting.key == "DISCORD_ALERTS_ENABLED").first()
                if en_row is not None:
                    enabled = str(en_row.value).strip().lower() in ("true", "1", "yes", "on")
        except Exception as e:
            logger.debug(f"Falling back to env Discord config: {e}")

        with self._lock:
            self._cache = {"ts": now, "url": url, "enabled": enabled}
        return url, enabled

    @property
    def is_configured(self) -> bool:
        url, _ = self._load_config()
        return bool(url)

    # -------------------------------------------------------------- low level
    def _post(self, payload: dict):
        """Blocking webhook POST. Always called on a background thread."""
        url, enabled = self._load_config()
        if not url:
            logger.debug("Discord webhook URL not configured; skipping alert.")
            return
        if not enabled:
            return
        try:
            resp = requests.post(url, json=payload, timeout=10)
            if resp.status_code == 429:
                # Respect Discord rate limiting with a single retry.
                retry_after = 1.0
                try:
                    retry_after = float(resp.json().get("retry_after", 1.0))
                except Exception:
                    pass
                time.sleep(min(retry_after, 5.0))
                requests.post(url, json=payload, timeout=10)
            elif resp.status_code >= 400:
                logger.error(f"Discord webhook returned {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            logger.error(f"Failed to send Discord alert: {e}")

    def _send_async(self, payload: dict):
        """Fire-and-forget the webhook POST so callers never block."""
        threading.Thread(target=self._post, args=(payload,), daemon=True).start()

    def _send_embed(self, title: str, description: str, color: int, fields=None, footer=None):
        embed = {"title": title, "description": description, "color": color}
        if fields:
            embed["fields"] = fields
        if footer:
            embed["footer"] = {"text": footer}
        self._send_async({"username": "Quant Trading Fleet", "embeds": [embed]})

    # --------------------------------------------------------------- dispatch
    def dispatch_event(self, data: dict):
        """Translate a WebSocket broadcast payload into a Discord alert.

        Safe to call for every broadcast: unrecognized event types are ignored.
        """
        try:
            event_type = data.get("type")
            if event_type == "trade_executed":
                self.notify_trade(data.get("trade", {}))
            elif event_type == "bot_status_changed":
                self.notify_bot_status(data.get("bot_name", ""), data.get("is_running", False))
        except Exception as e:
            logger.error(f"Error dispatching Discord event: {e}")

    # ----------------------------------------------------------- alert types
    def notify_trade(self, trade: dict):
        if not trade:
            return
        side = str(trade.get("side", "")).lower()
        is_buy = side == "buy"
        emoji = "🟢" if is_buy else "🔴"
        color = COLOR_BUY if is_buy else COLOR_SELL
        broker = trade.get("broker_type", "")
        broker_label = _BROKER_LABEL.get(broker, broker)
        bot_label = _BOT_LABEL.get(trade.get("bot_name", ""), trade.get("bot_name", ""))

        price = trade.get("price") or 0
        qty = trade.get("qty") or 0
        total = trade.get("total_amount") or 0
        currency = "KRW" if broker == "kis" and not _is_overseas_symbol(trade.get("symbol", "")) else "USD"

        fields = [
            {"name": "Symbol", "value": str(trade.get("symbol", "?")), "inline": True},
            {"name": "Side", "value": side.upper() or "?", "inline": True},
            {"name": "Bot", "value": bot_label or "?", "inline": True},
            {"name": "Price", "value": _fmt_num(price), "inline": True},
            {"name": "Quantity", "value": _fmt_num(qty), "inline": True},
            {"name": "Notional", "value": f"{_fmt_num(total)} {currency}", "inline": True},
        ]
        self._send_embed(
            title=f"{emoji} Trade Executed — {side.upper()}",
            description=f"**{broker_label}**",
            color=color,
            fields=fields,
            footer=str(trade.get("timestamp", "")),
        )

    def notify_bot_status(self, bot_name: str, is_running: bool):
        bot_label = _BOT_LABEL.get(bot_name, bot_name)
        if is_running:
            self._send_embed(
                title="🚀 Bot Activated",
                description=f"**{bot_label}** is now running.",
                color=COLOR_INFO,
            )
        else:
            self._send_embed(
                title="🛑 Bot Stopped",
                description=f"**{bot_label}** has stopped.",
                color=COLOR_WARNING,
            )

    def notify_error(self, source: str, message: str):
        self._send_embed(
            title="⚠️ Error",
            description=f"**{source}**\n```\n{str(message)[:1500]}\n```",
            color=COLOR_ERROR,
        )

    def notify_system(self, title: str, message: str):
        self._send_embed(title=f"ℹ️ {title}", description=message, color=COLOR_INFO)

    def notify_portfolio_summary(self, kis_krw, binance_usdt, kis_mode, binance_mode,
                                 recent_trades=None, running_bots=None):
        fields = [
            {"name": "KIS Balance", "value": f"{_fmt_num(kis_krw)} KRW  ({kis_mode})", "inline": True},
            {"name": "Binance Balance", "value": f"{_fmt_num(binance_usdt)} USDT  ({binance_mode})", "inline": True},
        ]
        if running_bots is not None:
            running_label = ", ".join(_BOT_LABEL.get(b, b) for b in running_bots) if running_bots else "None"
            fields.append({"name": "Active Bots", "value": running_label, "inline": False})
        if recent_trades:
            lines = []
            for t in recent_trades[:10]:
                side = str(t.get("side", "")).upper()
                lines.append(f"`{side:>4}` {t.get('symbol', '?')} @ {_fmt_num(t.get('price', 0))}")
            fields.append({"name": "Recent Trades (24h)", "value": "\n".join(lines) or "None", "inline": False})

        self._send_embed(
            title="📊 Daily Portfolio Summary",
            description="Snapshot of balances, active bots and recent activity.",
            color=COLOR_SUMMARY,
            fields=fields,
        )

    def send_test(self) -> bool:
        """Send a test alert immediately (blocking) and report success."""
        url, _ = self._load_config()
        if not url:
            return False
        payload = {
            "username": "Quant Trading Fleet",
            "embeds": [{
                "title": "✅ Test Alert",
                "description": "Discord alerts are wired up correctly. You'll receive "
                               "automated notifications for trades, bot status and daily summaries.",
                "color": COLOR_BUY,
            }],
        }
        try:
            resp = requests.post(url, json=payload, timeout=10)
            return resp.status_code < 400
        except Exception as e:
            logger.error(f"Discord test alert failed: {e}")
            return False


def _fmt_num(value) -> str:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    if num == int(num) and abs(num) < 1e9:
        return f"{int(num):,}"
    if abs(num) >= 1000:
        return f"{num:,.2f}"
    return f"{num:,.6f}".rstrip("0").rstrip(".")


def _is_overseas_symbol(symbol: str) -> bool:
    """Heuristic: US tickers are alphabetic; KOSPI codes are numeric."""
    return bool(symbol) and not str(symbol).split(".")[0].isdigit()


# Singleton used across the app.
notifier = DiscordNotifier()
