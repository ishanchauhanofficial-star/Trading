"""
Configuration management for Upstox Trading Bot.
Loads settings from .env file and provides a central config object.
"""

import os
from dataclasses import dataclass, field
from dotenv import load_dotenv

load_dotenv()


@dataclass
class UpstoxConfig:
    api_key: str = field(default_factory=lambda: os.getenv("UPSTOX_API_KEY", ""))
    api_secret: str = field(default_factory=lambda: os.getenv("UPSTOX_API_SECRET", ""))
    redirect_uri: str = field(
        default_factory=lambda: os.getenv("UPSTOX_REDIRECT_URI", "http://localhost:5000/callback")
    )
    access_token: str = field(default_factory=lambda: os.getenv("UPSTOX_ACCESS_TOKEN", ""))

    # Upstox API v2 base URL
    base_url: str = "https://api.upstox.com/v2"
    auth_url: str = "https://api.upstox.com/v2/login/authorization/dialog"
    token_url: str = "https://api.upstox.com/v2/login/authorization/token"
    ws_url: str = "wss://api.upstox.com/v2/feed/market-data-feed"


@dataclass
class TradingConfig:
    mode: str = field(default_factory=lambda: os.getenv("TRADING_MODE", "paper"))
    max_capital: float = field(default_factory=lambda: float(os.getenv("MAX_CAPITAL", 50000)))
    max_position_size: float = field(
        default_factory=lambda: float(os.getenv("MAX_POSITION_SIZE", 10000))
    )
    max_open_positions: int = field(
        default_factory=lambda: int(os.getenv("MAX_OPEN_POSITIONS", 5))
    )
    stop_loss_pct: float = field(
        default_factory=lambda: float(os.getenv("STOP_LOSS_PCT", 2.0))
    )
    target_pct: float = field(
        default_factory=lambda: float(os.getenv("TARGET_PCT", 4.0))
    )
    trailing_stop_pct: float = field(
        default_factory=lambda: float(os.getenv("TRAILING_STOP_PCT", 1.5))
    )
    exchange: str = field(default_factory=lambda: os.getenv("EXCHANGE", "NSE"))
    product_type: str = field(default_factory=lambda: os.getenv("PRODUCT_TYPE", "D"))
    market_open: str = field(default_factory=lambda: os.getenv("MARKET_OPEN_TIME", "09:15"))
    market_close: str = field(default_factory=lambda: os.getenv("MARKET_CLOSE_TIME", "15:30"))
    square_off_time: str = field(
        default_factory=lambda: os.getenv("SQUARE_OFF_TIME", "15:15")
    )


@dataclass
class StrategyConfig:
    name: str = field(default_factory=lambda: os.getenv("STRATEGY", "moving_average"))
    ma_short: int = field(default_factory=lambda: int(os.getenv("MA_SHORT_PERIOD", 9)))
    ma_long: int = field(default_factory=lambda: int(os.getenv("MA_LONG_PERIOD", 21)))
    rsi_period: int = field(default_factory=lambda: int(os.getenv("RSI_PERIOD", 14)))
    rsi_overbought: float = field(
        default_factory=lambda: float(os.getenv("RSI_OVERBOUGHT", 70))
    )
    rsi_oversold: float = field(
        default_factory=lambda: float(os.getenv("RSI_OVERSOLD", 30))
    )


@dataclass
class LogConfig:
    level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))
    file: str = field(default_factory=lambda: os.getenv("LOG_FILE", "logs/trading.log"))


class Config:
    """Central configuration object."""

    def __init__(self):
        self.upstox = UpstoxConfig()
        self.trading = TradingConfig()
        self.strategy = StrategyConfig()
        self.log = LogConfig()

    def validate(self) -> bool:
        """Validate that required configuration values are present."""
        errors = []
        if not self.upstox.api_key:
            errors.append("UPSTOX_API_KEY is not set")
        if not self.upstox.api_secret:
            errors.append("UPSTOX_API_SECRET is not set")
        if not self.upstox.redirect_uri:
            errors.append("UPSTOX_REDIRECT_URI is not set")
        if self.trading.mode not in ("paper", "live"):
            errors.append(f"TRADING_MODE must be 'paper' or 'live', got: {self.trading.mode}")
        if errors:
            for err in errors:
                print(f"[Config Error] {err}")
            return False
        return True

    def is_paper_trading(self) -> bool:
        return self.trading.mode == "paper"


# Singleton
config = Config()
