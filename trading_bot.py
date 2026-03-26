"""
Trading Bot – Main Orchestrator.

Ties together:
  - Authentication
  - Market data (historical + real-time WebSocket)
  - Strategy signal generation
  - Risk management
  - Order execution
  - Portfolio monitoring

Usage:
    python trading_bot.py
"""

from __future__ import annotations

import sys
import time
import signal
from datetime import datetime, time as dtime

from loguru import logger

from config import config
from auth import authenticate
from market_data import get_historical_data, get_intraday_candles, MarketDataFeed
from order_manager import OrderManager
from portfolio import Portfolio
from risk_manager import RiskManager
from strategies import (
    BaseStrategy,
    MovingAverageCrossStrategy,
    RSIStrategy,
    CombinedStrategy,
    SignalType,
)


# ─── Watchlist ─────────────────────────────────────────────────────────────────
# Format: Upstox instrument keys  (exchange_segment|ISIN  OR  exchange_segment|symbol)
# See: https://assets.upstox.com/market-quote/instruments/exchange/NSE.csv.gz
WATCHLIST: list[str] = [
    "NSE_EQ|INE009A01021",   # Reliance Industries
    "NSE_EQ|INE040A01034",   # HDFC Bank
    "NSE_EQ|INE002A01018",   # Infosys
    "NSE_EQ|INE467B01029",   # TCS
    "NSE_EQ|INE154A01025",   # ITC
]


# ─── Logger setup ─────────────────────────────────────────────────────────────

def setup_logger() -> None:
    import os
    os.makedirs("logs", exist_ok=True)
    logger.remove()
    logger.add(sys.stderr, level=config.log.level, colorize=True, format=(
        "<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{message}</cyan>"
    ))
    logger.add(
        config.log.file,
        level="DEBUG",
        rotation="1 day",
        retention="30 days",
        encoding="utf-8",
    )


# ─── Strategy Factory ─────────────────────────────────────────────────────────

def get_strategy() -> BaseStrategy:
    strategies = {
        "moving_average": MovingAverageCrossStrategy,
        "rsi": RSIStrategy,
        "combined": CombinedStrategy,
    }
    cls = strategies.get(config.strategy.name, CombinedStrategy)
    strategy = cls()
    logger.info(f"Using strategy: {strategy.name}")
    return strategy


# ─── Market Hours ──────────────────────────────────────────────────────────────

def is_market_open() -> bool:
    now = datetime.now()
    # Skip weekends
    if now.weekday() >= 5:
        return False
    h_open, m_open = map(int, config.trading.market_open.split(":"))
    h_close, m_close = map(int, config.trading.market_close.split(":"))
    market_open = dtime(h_open, m_open)
    market_close = dtime(h_close, m_close)
    return market_open <= now.time() <= market_close


# ─── TradingBot ────────────────────────────────────────────────────────────────

class TradingBot:
    def __init__(self):
        self.strategy = get_strategy()
        self.order_manager = OrderManager()
        self.portfolio = Portfolio(self.order_manager)
        self.risk_manager = RiskManager(
            self.order_manager,
            self.portfolio,
            on_exit=self._on_trade_exit,
        )
        self._running = False
        self._tick_cache: dict[str, float] = {}  # instrument_key → ltp

    # ── Lifecycle ──────────────────────────────────────────────────────────

    def start(self) -> None:
        logger.info("=" * 60)
        logger.info(f"  Upstox Trading Bot  [{config.trading.mode.upper()} MODE]")
        logger.info(f"  Strategy : {self.strategy.name}")
        logger.info(f"  Watchlist: {len(WATCHLIST)} instruments")
        logger.info("=" * 60)

        # Authenticate
        token = authenticate()
        if not token:
            logger.error("Authentication failed. Exiting.")
            sys.exit(1)
        logger.info("Authenticated successfully.")

        self._running = True

        # Register signal handlers for graceful shutdown
        signal.signal(signal.SIGINT, self._shutdown)
        signal.signal(signal.SIGTERM, self._shutdown)

        # Reset daily risk counters
        self.risk_manager.reset_daily()

        # Start WebSocket feed for real-time ticks
        self._start_feed()

        # Main loop
        self._run_loop()

    def _shutdown(self, *_) -> None:
        logger.info("Shutdown signal received. Stopping bot...")
        self._running = False

    # ── WebSocket Feed ─────────────────────────────────────────────────────

    def _start_feed(self) -> None:
        self._feed = MarketDataFeed(
            on_tick=self._on_tick,
            on_connect=lambda: logger.info("Real-time feed connected."),
        )
        self._feed.subscribe(WATCHLIST)
        self._feed.connect(block=False)

    def _on_tick(self, tick: dict) -> None:
        """Store the latest LTP from the WebSocket feed."""
        for key, data in tick.items():
            if isinstance(data, dict):
                ltp = data.get("ltp") or data.get("last_price")
                if ltp:
                    self._tick_cache[key] = float(ltp)

    # ── Main Loop ──────────────────────────────────────────────────────────

    def _run_loop(self) -> None:
        scan_interval = 60  # seconds between strategy scans
        last_scan = 0.0

        while self._running:
            now = time.time()

            if not is_market_open():
                logger.info("Market is closed. Waiting...")
                time.sleep(60)
                continue

            # Auto square-off check
            if self.risk_manager.check_square_off_time():
                logger.info("Square-off completed. Waiting for next session.")
                time.sleep(300)
                continue

            # Risk monitoring (checks SL/target every loop tick)
            self.risk_manager.monitor()

            # Strategy scan every `scan_interval` seconds
            if now - last_scan >= scan_interval:
                self._run_strategy_scan()
                last_scan = now

            time.sleep(5)

        # Cleanup
        if hasattr(self, "_feed"):
            self._feed.disconnect()
        logger.info("Trading bot stopped.")
        self.portfolio.print_summary()

    # ── Strategy Scan ──────────────────────────────────────────────────────

    def _run_strategy_scan(self) -> None:
        logger.info(f"Running strategy scan for {len(WATCHLIST)} instruments...")
        for instrument_key in WATCHLIST:
            try:
                self._process_instrument(instrument_key)
            except Exception as exc:
                logger.error(f"Error processing {instrument_key}: {exc}")

    def _process_instrument(self, instrument_key: str) -> None:
        # Fetch candles; prefer intraday for intraday strategies
        if config.trading.product_type == "I":
            df = get_intraday_candles(instrument_key, interval="5minute")
        else:
            df = get_historical_data(instrument_key, interval="day")

        if df.empty:
            logger.debug(f"No data for {instrument_key}")
            return

        signal = self.strategy.generate_signal(df, instrument_key)
        logger.debug(f"  {signal}")

        # ── Entry ──────────────────────────────────────────────────────
        if signal.type == SignalType.BUY:
            ltp = self._tick_cache.get(instrument_key) or signal.price
            if ltp <= 0:
                return

            qty = self.risk_manager.calculate_quantity(instrument_key, ltp)
            position_value = ltp * qty
            allowed, reason = self.risk_manager.can_enter_trade(instrument_key, position_value)

            if not allowed:
                logger.info(f"Trade blocked for {instrument_key}: {reason}")
                return

            sl = signal.stop_loss or ltp * (1 - config.trading.stop_loss_pct / 100)
            tgt = signal.target or ltp * (1 + config.trading.target_pct / 100)

            logger.info(
                f">> BUY {qty} × {instrument_key} @ ₹{ltp:.2f} "
                f"| SL=₹{sl:.2f} TGT=₹{tgt:.2f}"
            )
            order = self.order_manager.buy_market(instrument_key, qty, ltp=ltp, tag="bot")
            self.risk_manager.register_trade(
                instrument_key, ltp, qty, sl, tgt, order_id=order.order_id
            )

        # ── Exit ───────────────────────────────────────────────────────
        elif signal.type in (SignalType.EXIT_LONG, SignalType.SELL):
            if instrument_key in self.risk_manager.open_trades:
                trade = self.risk_manager.open_trades[instrument_key]
                ltp = self._tick_cache.get(instrument_key) or signal.price
                logger.info(
                    f">> EXIT {trade.quantity} × {instrument_key} @ ₹{ltp:.2f} | {signal.reason}"
                )
                self.order_manager.sell_market(
                    instrument_key, trade.quantity, ltp=ltp, tag="bot_exit"
                )
                pnl = (ltp - trade.entry_price) * trade.quantity
                self.risk_manager.record_pnl(pnl)
                self.risk_manager.remove_trade(instrument_key)

    # ── Callbacks ──────────────────────────────────────────────────────────

    def _on_trade_exit(self, instrument_key: str, reason: str) -> None:
        logger.info(f"Trade exited: {instrument_key} | {reason}")


# ─── Entry Point ──────────────────────────────────────────────────────────────

def main() -> None:
    setup_logger()
    if not config.validate():
        sys.exit(1)
    bot = TradingBot()
    bot.start()


if __name__ == "__main__":
    main()
