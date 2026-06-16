import requests
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from backend.database.db import get_db
from backend.models import models
from brokers.kis_broker import KISBroker
from brokers.binance_broker import BinanceBroker
from config.settings import config
from core.logger import get_logger

logger = get_logger("portfolio_api")

router = APIRouter(prefix="/portfolio", tags=["portfolio"])


def fetch_portfolio_snapshot():
    """
    Fetch current KIS (KRW) and Binance (USDT) balances.

    Standalone helper (no request context) so it can be reused by the Discord
    daily summary task and the interactive command bot.
    """
    portfolio_data = {
        "kis_broker": {"mode": config.STOCK_MODE, "balance_krw": "0.0"},
        "binance_broker": {"mode": config.CRYPTO_MODE, "balance_usdt": "0.0"}
    }

    try:
        kis = KISBroker()
        url = f"{kis.base_url}/uapi/domestic-stock/v1/trading/inquire-psbl-order"
        tr_id = "VTTC8908R" if kis.mode == "mock" else "TTTC8908R"
        headers = kis._get_headers(tr_id=tr_id)
        params = {
            "CANO": kis.cano,
            "ACNT_PRDT_CD": kis.acnt_prdt_cd,
            "PDNO": "005930",  # Dummy symbol for balance inquiry
            "ORD_UNPR": "0",
            "ORD_DVSN": "01",
            "CMA_EVLU_AMT_ICLD_YN": "Y",
            "OVRS_ICLD_YN": "N"
        }
        res = requests.get(url, headers=headers, params=params)
        if res.status_code == 200:
            data = res.json()
            if data.get("rt_cd") == "0":
                portfolio_data["kis_broker"]["balance_krw"] = data["output"]["ord_psbl_cash"]
    except Exception as e:
        logger.error(f"Failed to fetch KIS balance: {e}")

    try:
        binance = BinanceBroker()
        portfolio_data["binance_broker"]["balance_usdt"] = f"{binance.get_usdt_balance():.2f}"
    except Exception as e:
        logger.error(f"Failed to fetch Binance balance: {e}")

    return portfolio_data


@router.get("/")
def get_portfolio_summary(db: Session = Depends(get_db)):
    """
    Get a summary of all balances and holdings.
    """
    return fetch_portfolio_snapshot()

@router.get("/trades")
def get_trade_history(limit: int = 100, db: Session = Depends(get_db)):
    return db.query(models.TradeHistory).order_by(models.TradeHistory.timestamp.desc()).limit(limit).all()
