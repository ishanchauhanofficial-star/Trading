"""
Moving Average Crossover Strategy.

Logic:
  BUY  signal : Short MA crosses above Long MA (golden cross)
  SELL signal : Short MA crosses below Long MA (death cross)

Default periods: 9-EMA / 21-EMA (configurable via StrategyConfig).
"""

from __future__ import annotations

import pandas as pd
from loguru import logger

from config import config
from .base import BaseStrategy, Signal, SignalType


class MovingAverageCrossStrategy(BaseStrategy):
    """
    Exponential Moving Average (EMA) crossover strategy.

    Generates BUY when the short EMA crosses above the long EMA,
    and EXIT_LONG (or SELL for short) when it crosses below.
    """

    def __init__(
        self,
        short_period: int | None = None,
        long_period: int | None = None,
        use_ema: bool = True,
    ):
        super().__init__("MovingAverageCross")
        self.short_period = short_period or config.strategy.ma_short
        self.long_period = long_period or config.strategy.ma_long
        self.use_ema = use_ema
        assert self.short_period < self.long_period, "short_period must be < long_period"

    def _compute_ma(self, series: pd.Series, period: int) -> pd.Series:
        if self.use_ema:
            return series.ewm(span=period, adjust=False).mean()
        return series.rolling(window=period).mean()

    def generate_signal(self, df: pd.DataFrame, instrument_key: str) -> Signal:
        if df.empty or len(df) < self.long_period + 1:
            return Signal(
                type=SignalType.HOLD,
                instrument_key=instrument_key,
                price=0.0,
                reason="Insufficient data",
            )

        df = df.copy()
        df["ma_short"] = self._compute_ma(df["close"], self.short_period)
        df["ma_long"] = self._compute_ma(df["close"], self.long_period)

        # Drop NaNs
        df = df.dropna(subset=["ma_short", "ma_long"]).reset_index(drop=True)
        if len(df) < 2:
            return Signal(type=SignalType.HOLD, instrument_key=instrument_key, price=0.0)

        prev = df.iloc[-2]
        curr = df.iloc[-1]
        ltp = float(curr["close"])

        ma_type = "EMA" if self.use_ema else "SMA"

        # Golden cross: short crosses above long
        if prev["ma_short"] <= prev["ma_long"] and curr["ma_short"] > curr["ma_long"]:
            sl = ltp * (1 - config.trading.stop_loss_pct / 100)
            tgt = ltp * (1 + config.trading.target_pct / 100)
            logger.debug(f"[MA Cross] BUY signal for {instrument_key} @ {ltp:.2f}")
            return Signal(
                type=SignalType.BUY,
                instrument_key=instrument_key,
                price=ltp,
                stop_loss=round(sl, 2),
                target=round(tgt, 2),
                reason=f"{ma_type}({self.short_period}) crossed above {ma_type}({self.long_period})",
            )

        # Death cross: short crosses below long
        if prev["ma_short"] >= prev["ma_long"] and curr["ma_short"] < curr["ma_long"]:
            logger.debug(f"[MA Cross] SELL/EXIT signal for {instrument_key} @ {ltp:.2f}")
            return Signal(
                type=SignalType.EXIT_LONG,
                instrument_key=instrument_key,
                price=ltp,
                reason=f"{ma_type}({self.short_period}) crossed below {ma_type}({self.long_period})",
            )

        # No crossover
        trend = "bullish" if curr["ma_short"] > curr["ma_long"] else "bearish"
        return Signal(
            type=SignalType.HOLD,
            instrument_key=instrument_key,
            price=ltp,
            reason=f"No crossover – trend {trend} | "
                   f"{ma_type}s: {curr['ma_short']:.2f} / {curr['ma_long']:.2f}",
        )
