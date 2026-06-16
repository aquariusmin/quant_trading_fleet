from typing import Literal, Any
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.orm import Session
import os

class Settings(BaseSettings):
    # Environment Modes
    CRYPTO_MODE: Literal["testnet", "real", "paper"] = "paper"
    STOCK_MODE: Literal["mock", "real"] = "mock"

    # Binance Credentials
    BINANCE_API_KEY: str = ""
    BINANCE_SECRET_KEY: str = ""

    # KIS Credentials
    KIS_APP_KEY: str = ""
    KIS_APP_SECRET: str = ""
    KIS_CANO: str = ""
    KIS_ACNT_PRDT_CD: str = "01"

    # KIS Mock Credentials
    KIS_MOCK_APP_KEY: str = ""
    KIS_MOCK_APP_SECRET: str = ""
    KIS_MOCK_CANO: str = ""
    KIS_MOCK_ACNT_PRDT_CD: str = "01"

    # Strategy Parameters (Default values)
    SHORT_TERM_K: float = 0.5
    INVESTMENT_KRW: float = 1000000.0
    INVESTMENT_USD_STOCK: float = 1000.0
    INVESTMENT_USDT_CRYPTO: float = 1000.0
    LONG_TERM_LOOKBACK_DAYS: int = 90

    # Discord Alerts
    DISCORD_WEBHOOK_URL: str = ""
    DISCORD_ALERTS_ENABLED: bool = True
    DISCORD_DAILY_SUMMARY_HOUR: int = 8
    DISCORD_BOT_TOKEN: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    def get_dynamic_setting(self, db: Session, key: str, default: Any):
        """
        Fetch a setting from the database, falling back to the provided default.
        """
        from backend.models.models import AppSetting
        db_setting = db.query(AppSetting).filter(AppSetting.key == key).first()
        if db_setting:
            try:
                # Basic type conversion based on default's type.
                # bool must be checked before int, since bool is a subclass of int.
                if isinstance(default, bool):
                    return db_setting.value.strip().lower() in ("true", "1", "yes", "on")
                if isinstance(default, float):
                    return float(db_setting.value)
                if isinstance(default, int):
                    return int(db_setting.value)
                return db_setting.value
            except:
                return default
        return default

config = Settings()
