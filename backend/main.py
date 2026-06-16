from fastapi import FastAPI, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from backend.database.db import engine, Base, get_db, SessionLocal
from backend.models import models
from backend.api import portfolio, bots, settings
from backend.api.websocket_manager import manager
from backend.api.bot_manager import bot_manager
from backend.api.portfolio import fetch_portfolio_snapshot
from core.logger import get_logger
from core.discord_notifier import notifier as discord_notifier
from config.settings import config as app_config
import asyncio
import datetime
import os
import uvicorn

logger = get_logger("main")

# Create database tables
Base.metadata.create_all(bind=engine)

app = FastAPI(title="Quant Trading Fleet API")

app.include_router(portfolio.router, prefix="/api")
app.include_router(bots.router, prefix="/api")
app.include_router(settings.router, prefix="/api")

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            # Keep the connection alive
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)

# Serve Frontend
if os.path.exists("frontend/dist"):
    app.mount("/assets", StaticFiles(directory="frontend/dist/assets"), name="assets")

    @app.get("/{full_path:path}")
    async def serve_frontend(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404)
        return FileResponse("frontend/dist/index.html")

@app.on_event("startup")
async def startup_event():
    # Seed initial bot configurations if not present
    with SessionLocal() as db:
        initial_bots = [
            {"name": "kospi_bot", "symbol": "005930,000660,005380,035420,035720", "broker_type": "kis", "is_overseas": False},
            {"name": "us_stock_bot", "symbol": "AAPL,MSFT,GOOGL,AMZN,NVDA", "broker_type": "kis", "is_overseas": True},
            {"name": "crypto_breakout_bot", "symbol": "BTC/USDT,ETH/USDT,SOL/USDT,XRP/USDT,BNB/USDT", "broker_type": "binance", "is_overseas": False},
            {"name": "long_term_bot", "symbol": "PORTFOLIO", "broker_type": "binance", "is_overseas": False},
        ]
        for bot_data in initial_bots:
            exists = db.query(models.BotState).filter(models.BotState.name == bot_data["name"]).first()
            if not exists:
                new_bot = models.BotState(**bot_data)
                db.add(new_bot)
            else:
                # Upgrade existing single-symbol bots to the new multi-symbol list
                if "," not in exists.symbol and exists.symbol != "PORTFOLIO":
                    exists.symbol = bot_data["symbol"]
                    logger.info(f"Migrated bot {bot_data['name']} to multi-symbol Watch List: {exists.symbol}")
                
        # Seed initial settings
        initial_settings = [
            {"key": "SHORT_TERM_K", "value": str(app_config.SHORT_TERM_K), "description": "K-value for volatility breakout strategy"},
            {"key": "INVESTMENT_KRW", "value": str(app_config.INVESTMENT_KRW), "description": "Investment amount for domestic stocks (KRW)"},
            {"key": "INVESTMENT_USD_STOCK", "value": str(app_config.INVESTMENT_USD_STOCK), "description": "Investment amount for overseas stocks (USD)"},
            {"key": "INVESTMENT_USDT_CRYPTO", "value": str(app_config.INVESTMENT_USDT_CRYPTO), "description": "Investment amount for crypto (USDT)"},
            {"key": "DISCORD_WEBHOOK_URL", "value": app_config.DISCORD_WEBHOOK_URL, "description": "Discord Incoming Webhook URL for automated alerts"},
            {"key": "DISCORD_ALERTS_ENABLED", "value": str(app_config.DISCORD_ALERTS_ENABLED).lower(), "description": "Enable/disable Discord alerts (true/false)"},
        ]
        for s_data in initial_settings:
            exists = db.query(models.AppSetting).filter(models.AppSetting.key == s_data["key"]).first()
            if not exists:
                new_setting = models.AppSetting(**s_data)
                db.add(new_setting)
                
        db.commit()

        # Auto-resume bots that were marked as running before server restart
        running_bots = db.query(models.BotState).filter(models.BotState.is_running == True).all()
        for bot_info in running_bots:
            logger.info(f"Auto-resuming bot: {bot_info.name} on startup...")
            # Temporarily turn off is_running so start_bot can start it successfully
            bot_info.is_running = False
            db.commit()
            await bot_manager.start_bot(bot_info.name)

    # --- Discord integration -------------------------------------------------
    if discord_notifier.is_configured:
        discord_notifier.notify_system(
            "Fleet Online",
            "Quant Trading Fleet has started. You'll receive alerts for trades, "
            "bot status changes and a daily portfolio summary.",
        )

    # Daily portfolio summary loop.
    asyncio.create_task(_daily_summary_loop())

    # Optional interactive command bot (only if a bot token is configured).
    if app_config.DISCORD_BOT_TOKEN:
        from core.discord_bot import start_command_bot
        # Keep a strong reference; an unreferenced Task can be garbage-collected
        # mid-run, silently killing the bot.
        app.state.discord_bot_task = await start_command_bot(app_config.DISCORD_BOT_TOKEN)


@app.on_event("shutdown")
async def shutdown_event():
    task = getattr(app.state, "discord_bot_task", None)
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def _daily_summary_loop():
    """Push a portfolio summary to Discord once per day at the configured hour (KST)."""
    sent_today = None
    while True:
        try:
            now = datetime.datetime.now()  # container TZ is Asia/Seoul
            target_hour = app_config.DISCORD_DAILY_SUMMARY_HOUR
            if now.hour == target_hour and sent_today != now.date() and discord_notifier.is_configured:
                sent_today = now.date()
                await _send_daily_summary()
        except Exception as e:
            logger.error(f"Daily summary loop error: {e}")
        await asyncio.sleep(300)  # check every 5 minutes


async def _send_daily_summary():
    snap = await asyncio.to_thread(fetch_portfolio_snapshot)
    with SessionLocal() as db:
        running = [b.name for b in db.query(models.BotState).filter(models.BotState.is_running == True).all()]
        since = datetime.datetime.utcnow() - datetime.timedelta(hours=24)
        recent = (db.query(models.TradeHistory)
                  .filter(models.TradeHistory.timestamp >= since)
                  .order_by(models.TradeHistory.timestamp.desc()).limit(10).all())
        recent_trades = [{"side": t.side, "symbol": t.symbol, "price": t.price} for t in recent]
    discord_notifier.notify_portfolio_summary(
        kis_krw=snap["kis_broker"]["balance_krw"],
        binance_usdt=snap["binance_broker"]["balance_usdt"],
        kis_mode=snap["kis_broker"]["mode"],
        binance_mode=snap["binance_broker"]["mode"],
        recent_trades=recent_trades,
        running_bots=running,
    )

@app.get("/")
def read_root():
    return {"message": "Quant Trading Fleet API is running"}

@app.get("/api/health")
def health_check():
    return {"status": "healthy"}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
