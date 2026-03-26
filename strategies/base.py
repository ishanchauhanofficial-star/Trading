"""
Base Strategy interface.

All strategies inherit from BaseStrategy and implement generate_signal().
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

import pandas as pd


class SignalType(str, Enum):
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"
    EXIT_LONG = "EXIT_LONG"
    EXIT_SHORT = "EXIT_SHORT"


@dataclass
class Signal:
    type: SignalType
    instrument_key: str
    price: float
    quantity: int = 0
    stop_loss: float = 0.0
    target: float = 0.0
    reason: str = ""
    timestamp: datetime = field(default_factory=datetime.now)

    @property
    def is_entry(self) -> bool:
        return self.type in (SignalType.BUY, SignalType.SELL)

    @property
    def is_exit(self) -> bool:
        return self.type in (SignalType.EXIT_LONG, SignalType.EXIT_SHORT)

    def __str__(self) -> str:
        return (
            f"[{self.timestamp.strftime('%H:%M:%S')}] {self.type.value} "
            f"{self.instrument_key} @ {self.price:.2f} | {self.reason}"
        )


class BaseStrategy(ABC):
    """Abstract base class for trading strategies."""

    def __init__(self, name: str):
        self.name = name

    @abstractmethod
    def generate_signal(self, df: pd.DataFrame, instrument_key: str) -> Signal:
        """
        Analyze OHLCV DataFrame and return a trading signal.

        Args:
            df             : DataFrame with columns [datetime, open, high, low, close, volume]
            instrument_key : Upstox instrument key for the asset

        Returns:
            A Signal object.
        """
        ...

    def calculate_position_size(self, capital: float, price: float, risk_pct: float) -> int:
        """
        Calculate the number of shares to buy based on available capital.

        Uses simple fixed-fraction sizing.
        """
        if price <= 0:
            return 0
        risk_amount = capital * (risk_pct / 100)
        qty = int(risk_amount / price)
        return max(qty, 1)
