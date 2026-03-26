"""
RSI (Relative Strength Index) Strategy.

Logic:
  BUY       : RSI crosses above oversold threshold (default 30) → reversal up
  EXIT_LONG : RSI crosses above overbought threshold (default 70) → take profit
  SELL      : RSI crosses below overbought (short-selling use-case)
  HOLD      : Otherwise
"""

from __future__ import annotations

import pandas as pd
from loguru import logger

from config import config
from .base import BaseStrategy, Signal, SignalType


def compute_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """Standard Wilder RSI calculation."""
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(com=period - 1, min_periods=period).mean()
    avg_loss = loss.ewm(com=period - 1, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, float("inf"))
    rsi = 100 - (100 / (1 + rs))
    return rsi


class RSIStrategy(BaseStrategy):
    """RSI mean-reversion strategy."""

    def __init__(
        self,
        period: int | None = None,
        overbought: float | None = None,
        oversold: float | None = None,
    ):
        super().__init__("RSI")
        self.period = period or config.strategy.rsi_period
        self.overbought = overbought or config.strategy.rsi_overbought
        self.oversold = oversold or config.strategy.rsi_oversold

    def generate_signal(self, df: pd.DataFrame, instrument_key: str) -> Signal:
        if df.empty or len(df) < self.period + 1:
            return Signal(
                type=SignalType.HOLD,
                instrument_key=instrument_key,
                price=0.0,
                reason="Insufficient data for RSI",
            )

        df = df.copy()
        df["rsi"] = compute_rsi(df["close"], self.period)
        df = df.dropna(subset=["rsi"]).reset_index(drop=True)

        if len(df) < 2:
            return Signal(type=SignalType.HOLD, instrument_key=instrument_key, price=0.0)

        prev_rsi = float(df.iloc[-2]["rsi"])
        curr_rsi = float(df.iloc[-1]["rsi"])
        ltp = float(df.iloc[-1]["close"])

        logger.debug(f"[RSI] {instrument_key} RSI={curr_rsi:.1f}")

        # RSI crosses above oversold → BUY signal (bullish reversal)
        if prev_rsi <= self.oversold and curr_rsi > self.oversold:
            sl = ltp * (1 - config.trading.stop_loss_pct / 100)
            tgt = ltp * (1 + config.trading.target_pct / 100)
            return Signal(
                type=SignalType.BUY,
                instrument_key=instrument_key,
                price=ltp,
                stop_loss=round(sl, 2),
                target=round(tgt, 2),
                reason=f"RSI({self.period}) crossed above oversold {self.oversold} | RSI={curr_rsi:.1f}",
            )

        # RSI crosses above overbought → EXIT long position / SELL signal
        if prev_rsi <= self.overbought and curr_rsi > self.overbought:
            return Signal(
                type=SignalType.EXIT_LONG,
                instrument_key=instrument_key,
                price=ltp,
                reason=f"RSI({self.period}) overbought ({curr_rsi:.1f} > {self.overbought})",
            )

        # RSI crosses below overbought after being above (confirmed reversal down)
        if prev_rsi >= self.overbought and curr_rsi < self.overbought:
            return Signal(
                type=SignalType.EXIT_LONG,
                instrument_key=instrument_key,
                price=ltp,
                reason=f"RSI({self.period}) dropped from overbought to {curr_rsi:.1f}",
            )

        return Signal(
            type=SignalType.HOLD,
            instrument_key=instrument_key,
            price=ltp,
            reason=f"RSI({self.period})={curr_rsi:.1f} – in neutral zone",
        )
