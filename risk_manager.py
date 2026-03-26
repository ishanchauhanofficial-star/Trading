"""
Risk Management Module.

Enforces:
  - Max capital deployment
  - Max open positions
  - Per-position stop loss & target
  - Trailing stop loss
  - Daily loss limit (circuit breaker)
  - Intraday auto square-off
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Callable

from loguru import logger

from config import config
from order_manager import OrderManager, TransactionType, OrderType
from portfolio import Portfolio
from market_data import get_ltp


@dataclass
class OpenTrade:
    """Represents a managed open trade with risk parameters."""
    instrument_key: str
    entry_price: float
    quantity: int
    stop_loss: float
    target: float
    trailing_stop_pct: float = field(
        default_factory=lambda: config.trading.trailing_stop_pct
    )
    highest_price: float = 0.0     # Tracks the highest price for trailing SL
    order_id: str = ""
    entry_time: datetime = field(default_factory=datetime.now)

    def __post_init__(self):
        if self.highest_price == 0.0:
            self.highest_price = self.entry_price

    def update_trailing_stop(self, current_price: float) -> None:
        """Adjust trailing stop loss upward as price rises."""
        if current_price > self.highest_price:
            self.highest_price = current_price
            new_sl = current_price * (1 - self.trailing_stop_pct / 100)
            if new_sl > self.stop_loss:
                old_sl = self.stop_loss
                self.stop_loss = round(new_sl, 2)
                logger.debug(
                    f"Trailing SL updated for {self.instrument_key}: "
                    f"{old_sl:.2f} → {self.stop_loss:.2f}"
                )

    @property
    def unrealised_pnl(self) -> float:
        return (self.highest_price - self.entry_price) * self.quantity


class RiskManager:
    """
    Monitors open trades and enforces risk rules.
    Call monitor() periodically (e.g., every minute).
    """

    def __init__(
        self,
        order_manager: OrderManager,
        portfolio: Portfolio,
        on_exit: Callable[[str, str], None] | None = None,
    ):
        self._om = order_manager
        self._portfolio = portfolio
        self._on_exit = on_exit  # callback(instrument_key, reason)
        self._trades: dict[str, OpenTrade] = {}
        self._daily_loss: float = 0.0
        self._daily_loss_limit: float = config.trading.max_capital * 0.02  # 2% max daily loss
        self._circuit_tripped: bool = False

    # ── Trade Registration ─────────────────────────────────────────────────

    def register_trade(
        self,
        instrument_key: str,
        entry_price: float,
        quantity: int,
        stop_loss: float,
        target: float,
        order_id: str = "",
    ) -> OpenTrade:
        """Register a new trade for risk monitoring."""
        trade = OpenTrade(
            instrument_key=instrument_key,
            entry_price=entry_price,
            quantity=quantity,
            stop_loss=stop_loss,
            target=target,
            order_id=order_id,
        )
        self._trades[instrument_key] = trade
        logger.info(
            f"[RiskManager] Registered trade: {instrument_key} "
            f"entry={entry_price:.2f} qty={quantity} "
            f"SL={stop_loss:.2f} TGT={target:.2f}"
        )
        return trade

    def remove_trade(self, instrument_key: str) -> None:
        self._trades.pop(instrument_key, None)

    # ── Pre-Trade Checks ───────────────────────────────────────────────────

    def can_enter_trade(self, instrument_key: str, position_value: float) -> tuple[bool, str]:
        """
        Check whether a new trade is allowed.
        Returns (allowed: bool, reason: str).
        """
        if self._circuit_tripped:
            return False, "Daily loss circuit breaker tripped"

        if len(self._trades) >= config.trading.max_open_positions:
            return False, f"Max open positions reached ({config.trading.max_open_positions})"

        if instrument_key in self._trades:
            return False, f"Already have an open trade for {instrument_key}"

        if position_value > config.trading.max_position_size:
            return (
                False,
                f"Position value ₹{position_value:.0f} exceeds max ₹{config.trading.max_position_size:.0f}",
            )

        total_deployed = sum(
            t.entry_price * t.quantity for t in self._trades.values()
        )
        if total_deployed + position_value > config.trading.max_capital:
            return (
                False,
                f"Total capital ₹{total_deployed + position_value:.0f} exceeds max ₹{config.trading.max_capital:.0f}",
            )

        return True, "OK"

    def calculate_quantity(self, instrument_key: str, price: float) -> int:
        """Calculate safe position size based on risk parameters."""
        if price <= 0:
            return 0
        max_qty_by_value = int(config.trading.max_position_size / price)
        risk_per_share = price * (config.trading.stop_loss_pct / 100)
        risk_amount = config.trading.max_capital * 0.01  # Risk 1% of capital per trade
        max_qty_by_risk = int(risk_amount / risk_per_share) if risk_per_share > 0 else 0
        qty = min(max_qty_by_value, max_qty_by_risk)
        return max(qty, 1)

    # ── Monitoring ─────────────────────────────────────────────────────────

    def monitor(self) -> None:
        """
        Check all open trades against SL / target / trailing stop.
        Should be called periodically (every 1–5 minutes during market hours).
        """
        if self._circuit_tripped:
            logger.warning("[RiskManager] Circuit breaker active – monitoring paused.")
            return

        if not self._trades:
            return

        for instrument_key, trade in list(self._trades.items()):
            ltp = get_ltp(instrument_key)
            if ltp is None:
                logger.warning(f"[RiskManager] Could not fetch LTP for {instrument_key}")
                continue

            # Update trailing stop
            trade.update_trailing_stop(ltp)

            # Check stop loss hit
            if ltp <= trade.stop_loss:
                logger.warning(
                    f"[RiskManager] STOP LOSS HIT: {instrument_key} "
                    f"LTP={ltp:.2f} ≤ SL={trade.stop_loss:.2f}"
                )
                self._exit_trade(trade, ltp, reason="Stop loss hit")
                continue

            # Check target hit
            if trade.target > 0 and ltp >= trade.target:
                logger.info(
                    f"[RiskManager] TARGET HIT: {instrument_key} "
                    f"LTP={ltp:.2f} ≥ TGT={trade.target:.2f}"
                )
                self._exit_trade(trade, ltp, reason="Target hit")
                continue

    def check_square_off_time(self) -> bool:
        """
        For intraday positions, check if it's time to square off.
        Returns True if square-off was triggered.
        """
        if config.trading.product_type not in ("I", "CO"):
            return False

        now = datetime.now().time()
        sq_h, sq_m = map(int, config.trading.square_off_time.split(":"))
        square_off = time(sq_h, sq_m)

        if now >= square_off and self._trades:
            logger.info("[RiskManager] Auto square-off time reached – closing all positions.")
            for instrument_key, trade in list(self._trades.items()):
                ltp = get_ltp(instrument_key) or trade.entry_price
                self._exit_trade(trade, ltp, reason="Auto square-off")
            return True
        return False

    # ── Daily P&L Circuit Breaker ──────────────────────────────────────────

    def record_pnl(self, pnl: float) -> None:
        """Record realised P&L and check daily loss limit."""
        self._daily_loss += min(pnl, 0)  # only track losses
        if abs(self._daily_loss) >= self._daily_loss_limit:
            self._circuit_tripped = True
            logger.error(
                f"[RiskManager] CIRCUIT BREAKER: Daily loss ₹{self._daily_loss:.2f} "
                f"exceeded limit ₹{self._daily_loss_limit:.2f}. "
                "No more trades will be placed today."
            )

    def reset_daily(self) -> None:
        """Reset daily counters (call at market open each day)."""
        self._daily_loss = 0.0
        self._circuit_tripped = False
        logger.info("[RiskManager] Daily counters reset.")

    # ── Internal ───────────────────────────────────────────────────────────

    def _exit_trade(self, trade: OpenTrade, ltp: float, reason: str) -> None:
        pnl = (ltp - trade.entry_price) * trade.quantity
        logger.info(
            f"[RiskManager] Exiting {trade.instrument_key} @ {ltp:.2f} | "
            f"P&L=₹{pnl:+.2f} | Reason: {reason}"
        )
        self.record_pnl(pnl)

        if not config.is_paper_trading():
            self._om.sell_market(
                trade.instrument_key, trade.quantity, ltp=ltp, tag=f"exit:{reason[:20]}"
            )
        else:
            self._om.sell_market(
                trade.instrument_key, trade.quantity, ltp=ltp, tag=f"paper_exit:{reason[:20]}"
            )

        self.remove_trade(trade.instrument_key)
        if self._on_exit:
            self._on_exit(trade.instrument_key, reason)

    @property
    def open_trades(self) -> dict[str, OpenTrade]:
        return self._trades

    @property
    def is_circuit_tripped(self) -> bool:
        return self._circuit_tripped
