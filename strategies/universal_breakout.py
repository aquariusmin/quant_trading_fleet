import time
import datetime
import sys
import signal
import asyncio
from typing import Union
from brokers.kis_broker import KISBroker
from brokers.binance_broker import BinanceBroker
from config.settings import config
from core.logger import get_logger
from backend.database.db import SessionLocal

logger = get_logger("universal_breakout")

class UniversalBreakoutBot:
    def __init__(self, broker_type: str, symbol: str, is_overseas: bool = False, bot_name: str = "breakout_bot"):
        """
        broker_type: 'kis' or 'binance'
        symbol: e.g., '005930' or '005930,000660,005380'
        """
        self.broker_type = broker_type
        # Parse comma-separated symbols into a list
        self.symbols = [s.strip() for s in symbol.split(",") if s.strip()]
        self.is_overseas = is_overseas
        self.bot_name = bot_name
        self.target_prices = {}
        self.last_calculated_date = None
        self.running = True
        self.max_positions = min(5, len(self.symbols)) if self.symbols else 1
        
        # Setup signal handlers for graceful shutdown
        signal.signal(signal.SIGINT, self.handle_exit)
        signal.signal(signal.SIGTERM, self.handle_exit)
        
        # Load settings from DB
        with SessionLocal() as db:
            self.k = config.get_dynamic_setting(db, "SHORT_TERM_K", config.SHORT_TERM_K)
            if broker_type == 'kis':
                self.broker = KISBroker()
                self.investment_amount = config.get_dynamic_setting(
                    db,
                    "INVESTMENT_USD_STOCK" if is_overseas else "INVESTMENT_KRW",
                    config.INVESTMENT_USD_STOCK if is_overseas else config.INVESTMENT_KRW
                )
            else:
                self.broker = BinanceBroker()
                self.investment_amount = config.get_dynamic_setting(
                    db,
                    "INVESTMENT_USDT_CRYPTO",
                    config.INVESTMENT_USDT_CRYPTO
                )
        
        # Sync holdings from broker for all symbols
        self.holdings = {}
        for sym in self.symbols:
            try:
                if self.broker_type == 'kis':
                    self.holdings[sym] = self.broker.get_position_qty(sym, is_overseas=self.is_overseas)
                else:
                    self.holdings[sym] = self.broker.get_position_qty(sym)
            except Exception as e:
                logger.error(f"[{self.bot_name}] Error syncing holdings on init for {sym}: {e}")
                self.holdings[sym] = 0.0
            
        logger.info(f"[{self.bot_name}] Initialized for {self.symbols}. Current holdings: {self.holdings}. Max positions: {self.max_positions}.")

    def handle_exit(self, signum, frame):
        logger.info(f"[{self.bot_name}] Received signal {signum}. Shutting down gracefully...")
        self.running = False

    def calculate_target_prices(self):
        """
        Calculate target price based on yesterday's range for all symbols.
        """
        try:
            with SessionLocal() as db:
                self.k = config.get_dynamic_setting(db, "SHORT_TERM_K", config.SHORT_TERM_K)
                
            self.target_prices = {}
            for sym in self.symbols:
                try:
                    if self.broker_type == 'kis':
                        today = datetime.datetime.now().strftime("%Y%m%d")
                        df = self.broker.get_ohlcv(sym, "20240101", today, is_overseas=self.is_overseas)
                    else:
                        df = self.broker.get_ohlcv(sym, timeframe='1d', limit=2)
                        
                    if df is None or len(df) < 2:
                        logger.error(f"[{self.bot_name}] Not enough historical data for {sym}.")
                        continue
                    
                    yesterday = df.iloc[-2]
                    today_open = df.iloc[-1]['open']
                    
                    range_val = yesterday['high'] - yesterday['low']
                    target = today_open + (range_val * self.k)
                    self.target_prices[sym] = target
                    logger.info(f"[{self.bot_name}] [{sym}] Target Price: {target} (K={self.k})")
                except Exception as e:
                    logger.error(f"[{self.bot_name}] Error calculating target price for {sym}: {e}")
            
            if self.target_prices:
                self.last_calculated_date = datetime.datetime.now().date()
            return self.target_prices
        except Exception as e:
            logger.error(f"[{self.bot_name}] Error calculating target prices: {e}")
            return None

    def get_max_quantity(self, symbol: str, price: float) -> Union[int, float]:
        # Divide total investment amount equally among max_positions
        capital_per_position = self.investment_amount / self.max_positions
        if self.broker_type == 'kis':
            return int(capital_per_position // price)
        else:
            return capital_per_position / price

    def flatten_position(self, symbol: str = None):
        """
        Flatten positions. If a symbol is specified, flatten only that symbol.
        Otherwise, flatten all symbols.
        """
        symbols_to_flatten = [symbol] if symbol else self.symbols
        for sym in symbols_to_flatten:
            qty = self.holdings.get(sym, 0.0)
            if qty > 0:
                logger.info(f"[{self.bot_name}] Flattening {qty} of {sym}...")
                try:
                    if self.broker_type == 'kis':
                        self.broker.place_market_order(sym, "sell", int(qty), is_overseas=self.is_overseas, bot_name=self.bot_name)
                    else:
                        self.broker.place_market_order(sym, "sell", qty, bot_name=self.bot_name)
                    self.holdings[sym] = 0.0
                except Exception as e:
                    logger.error(f"[{self.bot_name}] Failed to flatten position for {sym}: {e}")

    async def run_async(self):
        logger.info(f"Starting {self.broker_type.upper()} Breakout Bot ({self.bot_name}) for {self.symbols}...")
        
        # Initial target calculations. A failure here is usually a transient
        # data-provider error (e.g. KIS mock 500s); don't kill the bot — the
        # main loop recalculates each cycle and always sleeps between passes,
        # so it self-heals once data is available again.
        if not self.calculate_target_prices():
            logger.warning(f"[{self.bot_name}] Initial target price calculation failed for {self.symbols}; will retry in the main loop.")

        while self.running:
            try:
                now = datetime.datetime.now()
                current_date = now.date()
                
                # Update settings from DB dynamically
                with SessionLocal() as db:
                    self.k = config.get_dynamic_setting(db, "SHORT_TERM_K", config.SHORT_TERM_K)
                    if self.broker_type == 'kis':
                        self.investment_amount = config.get_dynamic_setting(
                            db,
                            "INVESTMENT_USD_STOCK" if self.is_overseas else "INVESTMENT_KRW",
                            config.INVESTMENT_USD_STOCK if self.is_overseas else config.INVESTMENT_KRW
                        )
                    else:
                        self.investment_amount = config.get_dynamic_setting(
                            db,
                            "INVESTMENT_USDT_CRYPTO",
                            config.INVESTMENT_USDT_CRYPTO
                        )
                
                # Check if daily target price recalculation is needed
                need_recalc = False
                if self.last_calculated_date != current_date:
                    if self.broker_type == 'kis':
                        if not self.is_overseas:
                            # Domestic market open
                            if now.hour >= 9:
                                need_recalc = True
                        else:
                            # US market open (after 22:30 KST)
                            if (now.hour == 22 and now.minute >= 30) or now.hour >= 23:
                                need_recalc = True
                    else:
                        # Binance daily candle rolls at 00:00 UTC (09:00 KST)
                        if now.hour >= 9:
                            need_recalc = True
                            
                if need_recalc:
                    logger.info(f"New day detected ({current_date}). Recalculating target prices for {self.symbols}...")
                    self.calculate_target_prices()
                
                # Market Hours Logic (Specific to KIS Domestic/US)
                if self.broker_type == 'kis':
                    weekday = now.weekday()
                    
                    if not self.is_overseas:
                        # Domestic weekend check
                        if weekday >= 5:
                            logger.info("Domestic Market is closed for the weekend. Sleeping...")
                            await asyncio.sleep(1800)
                            continue
                            
                        # Domestic: 09:00 ~ 15:20
                        if now.hour > 15 or (now.hour == 15 and now.minute >= 20):
                            self.flatten_position()
                            logger.info("Domestic Market closed. Sleeping...")
                            await asyncio.sleep(1800)
                            continue
                            
                        if now.hour < 9: 
                            logger.info("Domestic Market not open yet. Sleeping...")
                            await asyncio.sleep(60)
                            continue
                    else:
                        # US Market active hours: 22:30 to 05:00 KST next day
                        is_us_trading_time = False
                        is_hours = (now.hour == 22 and now.minute >= 30) or (now.hour >= 23) or (now.hour < 5)
                        
                        if is_hours:
                            if weekday == 0 and now.hour >= 22:
                                is_us_trading_time = True
                            elif weekday in [1, 2, 3, 4]:
                                is_us_trading_time = True
                            elif weekday == 5 and now.hour < 5:
                                is_us_trading_time = True
                                
                        if not is_us_trading_time:
                            self.flatten_position()
                            if weekday == 6 or (weekday == 5 and now.hour >= 5) or (weekday == 0 and now.hour < 22):
                                logger.info("US Market is closed for the weekend. Sleeping...")
                                await asyncio.sleep(1800)
                            else:
                                logger.info("US Market is closed. Sleeping...")
                                await asyncio.sleep(300)
                            continue

                # Count currently held positions
                open_positions_count = sum(1 for sym in self.symbols if self.holdings.get(sym, 0.0) > 0)

                # Price check and Breakout execution for each symbol
                for sym in self.symbols:
                    if not self.running:
                        break
                        
                    target = self.target_prices.get(sym)
                    if not target:
                        continue
                        
                    current_qty = self.holdings.get(sym, 0.0)
                    
                    try:
                        if current_qty == 0.0:
                            # If we have free slots in our portfolio, consider buying the breakout
                            if open_positions_count < self.max_positions:
                                current_price = self.broker.get_ticker_price(sym, is_overseas=self.is_overseas) if self.broker_type == 'kis' else self.broker.get_ticker_price(sym)
                                
                                if current_price >= target:
                                    qty = self.get_max_quantity(sym, current_price)
                                    if qty > 0:
                                        logger.info(f"[{self.bot_name}] [{sym}] Breakout! Price: {current_price} >= Target: {target}")
                                        if self.broker_type == 'kis':
                                            self.broker.place_market_order(sym, "buy", int(qty), is_overseas=self.is_overseas, bot_name=self.bot_name)
                                        else:
                                            self.broker.place_market_order(sym, 'buy', qty, bot_name=self.bot_name)
                                        
                                        await asyncio.sleep(2)
                                        # Re-sync holdings
                                        new_qty = self.broker.get_position_qty(sym, is_overseas=self.is_overseas) if self.broker_type == 'kis' else self.broker.get_position_qty(sym)
                                        self.holdings[sym] = new_qty
                                        if new_qty > 0:
                                            open_positions_count += 1
                                    else:
                                        logger.warning(f"[{self.bot_name}] [{sym}] Investment amount too low to buy.")
                        
                    except Exception as e:
                        logger.error(f"[{self.bot_name}] Error executing breakout logic for {sym}: {e}")

                await asyncio.sleep(10)
                
            except asyncio.CancelledError:
                logger.info(f"Async loop for {self.symbols} cancelled.")
                raise
            except Exception as e:
                logger.error(f"Loop error for {self.symbols}: {e}")
                await asyncio.sleep(30)
                
        # Graceful shutdown flattening
        self.flatten_position()

    def run(self):
        # Compatibility wrapper for synchronous execution
        asyncio.run(self.run_async())

if __name__ == "__main__":
    # Usage: python strategies/universal_breakout.py [kis|binance] [symbol] [is_overseas: true|false]
    b_type = sys.argv[1] if len(sys.argv) > 1 else 'kis'
    sym = sys.argv[2] if len(sys.argv) > 2 else '005930'
    overseas = sys.argv[3].lower() == 'true' if len(sys.argv) > 3 else False
    
    bot = UniversalBreakoutBot(b_type, sym, overseas)
    bot.run()
