import ccxt
import pandas as pd
import datetime
import time
from config.settings import config
from core.logger import get_logger
from backend.database.db import SessionLocal
from backend.models import models
from backend.api.websocket_manager import manager

logger = get_logger("binance_broker")

class BinanceBroker:
    _instance = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        # Re-read mode on every construction so a runtime mode switch (e.g. via
        # the Settings UI) is picked up. Reuse the existing exchange only when
        # the mode is unchanged, since apiKey/sandbox depend on it.
        new_mode = config.CRYPTO_MODE
        if getattr(self, "_initialized", False) and getattr(self, "mode", None) == new_mode:
            return

        self.mode = new_mode
        exchange_params = {
            'enableRateLimit': True,
            'options': {
                'defaultType': 'future'  # Typically volatility breakout is traded on futures
            }
        }
        if self.mode != "paper":
            exchange_params['apiKey'] = config.BINANCE_API_KEY
            exchange_params['secret'] = config.BINANCE_SECRET_KEY
            
        self.exchange = ccxt.binance(exchange_params)
        
        if self.mode == "testnet":
            self.exchange.set_sandbox_mode(True)
            logger.info("Binance Broker initialized in TESTNET mode.")
        elif self.mode == "paper":
            logger.info("Binance Broker initialized in LOCAL PAPER TRADING mode. Simulated orders will be used.")
        else:
            logger.warning("Binance Broker initialized in REAL mode. Real money will be used.")
            
        try:
            self.exchange.load_markets()
        except Exception as e:
            logger.warning(f"Failed to load markets on init: {e}. Public features will try to fetch dynamically.")
        
        self._initialized = True

    def get_usdt_balance(self) -> float:
        """
        Get USDT balance. Bypasses live API if in paper trading mode.
        """
        if self.mode == "paper":
            db = SessionLocal()
            val = config.get_dynamic_setting(db, "PAPER_USDT_BALANCE", 10000.0)
            db.close()
            return float(val)
        else:
            balance = self.exchange.fetch_balance()
            return float(balance.get('USDT', {}).get('free', 0.0))

    def get_ohlcv(self, symbol: str, timeframe: str = '1d', limit: int = 100) -> pd.DataFrame:
        """
        Fetch OHLCV data and return as a Pandas DataFrame.
        """
        try:
            bars = self.exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
            df = pd.DataFrame(bars, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
            df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
            df.set_index('timestamp', inplace=True)
            return df
        except Exception as e:
            logger.error(f"Error fetching OHLCV for {symbol}: {e}")
            raise

    def get_ticker_price(self, symbol: str) -> float:
        """
        Get the current price of a symbol.
        """
        try:
            ticker = self.exchange.fetch_ticker(symbol)
            return ticker['last']
        except Exception as e:
            logger.error(f"Error fetching ticker for {symbol}: {e}")
            raise

    def get_position_qty(self, symbol: str) -> float:
        """
        Get the current position quantity for a symbol.
        """
        if self.mode == "paper":
            db = SessionLocal()
            key = f"PAPER_POSITION_{symbol.replace('/', '_')}"
            val = config.get_dynamic_setting(db, key, 0.0)
            db.close()
            return float(val)

        try:
            positions = self.exchange.fetch_positions(symbols=[symbol])
            for pos in positions:
                if pos['symbol'] == symbol:
                    return float(pos['info']['positionAmt'])
            return 0.0
        except Exception as e:
            logger.error(f"Error fetching position for {symbol}: {e}")
            return 0.0

    def place_market_order(self, symbol: str, side: str, amount: float, bot_name: str = "binance_bot"):
        """
        Place a market order.
        side: 'buy' or 'sell'
        """
        if self.mode == "paper":
            try:
                price = self.get_ticker_price(symbol)
                # Apply the same exchange precision/min-amount filters the live
                # path enforces, so paper fills are realistic. Fall back to the
                # raw amount if market metadata isn't available.
                precision_amount = float(amount)
                try:
                    precision_amount = float(self.exchange.amount_to_precision(symbol, amount))
                    market = self.exchange.market(symbol)
                    min_amount = market.get('limits', {}).get('amount', {}).get('min')
                    if min_amount is not None and side == "buy" and precision_amount < min_amount:
                        logger.warning(f"Paper Trading: amount {precision_amount} for {symbol} below minimum {min_amount}.")
                        return None
                except Exception as norm_e:
                    logger.debug(f"Paper Trading: could not normalize amount for {symbol}: {norm_e}")

                db = SessionLocal()
                balance_key = "PAPER_USDT_BALANCE"
                pos_key = f"PAPER_POSITION_{symbol.replace('/', '_')}"
                
                current_balance = float(config.get_dynamic_setting(db, balance_key, 10000.0))
                current_pos = float(config.get_dynamic_setting(db, pos_key, 0.0))
                
                notional = price * precision_amount
                
                if side == "buy":
                    if current_balance < notional:
                        logger.warning(f"Paper Trading: Insufficient balance {current_balance} to buy {notional} of {symbol}.")
                        db.close()
                        return None
                    new_balance = current_balance - notional
                    new_pos = current_pos + precision_amount
                else:  # sell
                    # Stop out / sell what we have
                    if current_pos < precision_amount:
                        precision_amount = current_pos
                        notional = price * precision_amount
                    new_balance = current_balance + notional
                    new_pos = current_pos - precision_amount
                    if new_pos < 1e-6:
                        new_pos = 0.0
                
                # Helper to update or insert app setting
                def set_setting(db_session, k, v):
                    setting = db_session.query(models.AppSetting).filter(models.AppSetting.key == k).first()
                    if setting:
                        setting.value = str(v)
                    else:
                        new_s = models.AppSetting(key=k, value=str(v), description="Paper trading mock state")
                        db_session.add(new_s)
                        
                set_setting(db, balance_key, new_balance)
                set_setting(db, pos_key, new_pos)
                
                # Log trade to DB
                new_trade = models.TradeHistory(
                    bot_name=bot_name,
                    symbol=symbol,
                    side=side,
                    price=price,
                    qty=precision_amount,
                    total_amount=notional,
                    broker_type="binance"
                )
                db.add(new_trade)
                db.commit()
                trade_id = new_trade.id
                trade_timestamp = new_trade.timestamp.isoformat() if new_trade.timestamp else datetime.datetime.utcnow().isoformat()
                db.close()
                
                # Broadcast to WebSocket
                try:
                    manager.broadcast_sync({
                        "type": "trade_executed",
                        "trade": {
                            "id": trade_id,
                            "bot_name": bot_name,
                            "symbol": symbol,
                            "side": side,
                            "price": price,
                            "qty": precision_amount,
                            "total_amount": notional,
                            "broker_type": "binance",
                            "timestamp": trade_timestamp
                        }
                    })
                except Exception as ws_e:
                    logger.error(f"Failed to broadcast Paper Binance trade: {ws_e}")
                
                logger.info(f"Paper Order successful: {side} {precision_amount} {symbol} @ {price}")
                return {
                    "id": f"paper_{int(time.time())}",
                    "symbol": symbol,
                    "side": side,
                    "price": price,
                    "amount": precision_amount,
                    "cost": notional
                }
            except Exception as e:
                logger.error(f"Error placing Paper order for {symbol}: {e}")
                return None

        # Live / Testnet execution
        try:
            market = self.exchange.market(symbol)
            precision_amount = float(self.exchange.amount_to_precision(symbol, amount))
            
            if 'limits' in market and 'amount' in market['limits']:
                min_amount = market['limits']['amount']['min']
                if precision_amount < min_amount:
                    logger.warning(f"Order amount {precision_amount} for {symbol} is below minimum {min_amount}.")
                    return None
                    
            logger.info(f"Placing {side} market order for {precision_amount} {symbol}...")
            order = self.exchange.create_market_order(symbol, side, precision_amount)
            
            # Log trade to DB
            try:
                price = order.get('price') or self.get_ticker_price(symbol)
                db = SessionLocal()
                new_trade = models.TradeHistory(
                    bot_name=bot_name,
                    symbol=symbol,
                    side=side,
                    price=price,
                    qty=precision_amount,
                    total_amount=price * precision_amount,
                    broker_type="binance"
                )
                db.add(new_trade)
                db.commit()
                trade_id = new_trade.id
                trade_timestamp = new_trade.timestamp.isoformat() if new_trade.timestamp else datetime.datetime.utcnow().isoformat()
                db.close()
                
                # Send WebSocket notification
                try:
                    manager.broadcast_sync({
                        "type": "trade_executed",
                        "trade": {
                            "id": trade_id,
                            "bot_name": bot_name,
                            "symbol": symbol,
                            "side": side,
                            "price": price,
                            "qty": precision_amount,
                            "total_amount": price * precision_amount,
                            "broker_type": "binance",
                            "timestamp": trade_timestamp
                        }
                    })
                except Exception as ws_e:
                    logger.error(f"Failed to broadcast Binance trade: {ws_e}")
            except Exception as log_e:
                logger.error(f"Failed to log trade to DB: {log_e}")

            logger.info(f"Order successful: {order['id']}")
            return order
        except Exception as e:
            logger.error(f"Error placing {side} order for {symbol}: {e}")
            raise

    def close_all_positions(self, symbol: str, bot_name: str = "binance_bot"):
        """
        Close all active positions for a given symbol.
        """
        try:
            qty = self.get_position_qty(symbol)
            if qty > 0:
                self.place_market_order(symbol, 'sell', qty, bot_name=bot_name)
            elif qty < 0:
                self.place_market_order(symbol, 'buy', abs(qty), bot_name=bot_name)
            logger.info(f"All positions for {symbol} closed.")
        except Exception as e:
            logger.error(f"Error closing positions for {symbol}: {e}")
            raise
