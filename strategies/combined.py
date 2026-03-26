"""
Combined Strategy – MA Crossover + RSI Confirmation.

Entry  : MA golden cross  AND  RSI not overbought
Exit   : MA death cross   OR   RSI overbought

This gives higher-quality signals by requiring both indicators to align.
"""

from __future__ import annotations

import pandas as pd
from loguru import logger

from config import config
from .base import BaseStrategy, Signal, SignalType
from .moving_average import MovingAverageCrossStrategy
from .rsi import RSIStrategy, compute_rsi


class CombinedStrategy(BaseStrategy):
    """
    Combines MA Crossover for trend direction with RSI for confirmation.
    """

    def __init__(self):
        super().__init__("Combined")
        self.ma = MovingAverageCrossStrategy()
        self.rsi_strat = RSIStrategy()

    def generate_signal(self, df: pd.DataFrame, instrument_key: str) -> Signal:
        if df.empty or len(df) < config.strategy.ma_long + 1:
            return Signal(
                type=SignalType.HOLD,
                instrument_key=instrument_key,
                price=0.0,
                reason="Insufficient data",
            )

        ma_signal = self.ma.generate_signal(df, instrument_key)
        rsi_signal = self.rsi_strat.generate_signal(df, instrument_key)

        # Compute current RSI value for filtering
        df = df.copy()
        df["rsi"] = compute_rsi(df["close"], config.strategy.rsi_period)
        curr_rsi = float(df["rsi"].dropna().iloc[-1]) if not df["rsi"].dropna().empty else 50.0
        ltp = float(df["close"].iloc[-1])

        # ── Entry: MA golden cross confirmed by RSI not overbought ─────────
        if (
            ma_signal.type == SignalType.BUY
            and curr_rsi < config.strategy.rsi_overbought
        ):
            sl = ltp * (1 - config.trading.stop_loss_pct / 100)
            tgt = ltp * (1 + config.trading.target_pct / 100)
            logger.info(
                f"[Combined] BUY {instrument_key} @ {ltp:.2f} | RSI={curr_rsi:.1f}"
            )
            return Signal(
                type=SignalType.BUY,
                instrument_key=instrument_key,
                price=ltp,
                stop_loss=round(sl, 2),
                target=round(tgt, 2),
                reason=f"MA golden cross + RSI={curr_rsi:.1f} (not overbought)",
            )

        # ── Exit: MA death cross OR RSI overbought ─────────────────────────
        if ma_signal.type == SignalType.EXIT_LONG or rsi_signal.type == SignalType.EXIT_LONG:
            reason_parts = []
            if ma_signal.type == SignalType.EXIT_LONG:
                reason_parts.append("MA death cross")
            if rsi_signal.type == SignalType.EXIT_LONG:
                reason_parts.append(f"RSI overbought ({curr_rsi:.1f})")
            logger.info(
                f"[Combined] EXIT {instrument_key} @ {ltp:.2f} | {' & '.join(reason_parts)}"
            )
            return Signal(
                type=SignalType.EXIT_LONG,
                instrument_key=instrument_key,
                price=ltp,
                reason=" & ".join(reason_parts),
            )

        return Signal(
            type=SignalType.HOLD,
            instrument_key=instrument_key,
            price=ltp,
            reason=f"No confluence | MA={ma_signal.type.value}, RSI={curr_rsi:.1f}",
        )
