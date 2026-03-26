"""
Entry point for the Upstox Trading Bot.

Quick start:
    1. Copy .env.example to .env and fill in your credentials.
    2. python main.py --auth          # Run OAuth login only
    3. python main.py                 # Start the trading bot
    4. python main.py --paper         # Force paper-trading mode
    5. python main.py --summary       # Print portfolio summary and exit
    6. python main.py --backtest      # Run a quick strategy backtest
"""

import argparse
import sys

from loguru import logger


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Upstox Trading Bot",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--auth", action="store_true", help="Run OAuth login only")
    parser.add_argument("--paper", action="store_true", help="Force paper-trading mode")
    parser.add_argument("--summary", action="store_true", help="Print portfolio summary and exit")
    parser.add_argument(
        "--backtest",
        action="store_true",
        help="Run strategy backtest on historical data",
    )
    parser.add_argument(
        "--symbol",
        type=str,
        default=None,
        help="Instrument key for --backtest (e.g. NSE_EQ|INE009A01021)",
    )
    parser.add_argument(
        "--strategy",
        type=str,
        choices=["moving_average", "rsi", "combined"],
        default=None,
        help="Override the STRATEGY env variable",
    )
    return parser.parse_args()


def run_auth() -> None:
    from auth import authenticate
    token = authenticate()
    print(f"\nSuccessfully authenticated.\nToken prefix: {token[:20]}...")


def run_summary() -> None:
    from config import config
    from auth import authenticate
    from order_manager import OrderManager
    from portfolio import Portfolio

    authenticate()
    om = OrderManager()
    portfolio = Portfolio(om)
    portfolio.print_summary()


def run_backtest(symbol: str | None, strategy_name: str | None) -> None:
    """Simple walk-forward signal backtest on historical daily data."""
    from config import config
    from auth import authenticate
    from market_data import get_historical_data
    from strategies import MovingAverageCrossStrategy, RSIStrategy, CombinedStrategy, SignalType

    authenticate()

    instrument = symbol or "NSE_EQ|INE009A01021"
    strategy_map = {
        "moving_average": MovingAverageCrossStrategy,
        "rsi": RSIStrategy,
        "combined": CombinedStrategy,
    }
    strat_name = strategy_name or config.strategy.name
    strategy = strategy_map.get(strat_name, CombinedStrategy)()

    logger.info(f"Backtesting {strategy.name} on {instrument} …")
    df = get_historical_data(instrument, interval="day")
    if df.empty:
        print("No historical data available.")
        return

    trades = []
    position = None
    min_bars = max(config.strategy.ma_long, config.strategy.rsi_period) + 5

    for i in range(min_bars, len(df)):
        window = df.iloc[:i].copy()
        signal = strategy.generate_signal(window, instrument)

        if signal.type == SignalType.BUY and position is None:
            position = {
                "entry_date": str(window.iloc[-1]["datetime"].date()),
                "entry_price": signal.price,
            }
        elif signal.type in (SignalType.EXIT_LONG, SignalType.SELL) and position is not None:
            exit_price = signal.price
            pnl_pct = (exit_price - position["entry_price"]) / position["entry_price"] * 100
            trades.append({
                "entry": position["entry_date"],
                "exit": str(window.iloc[-1]["datetime"].date()),
                "entry_price": position["entry_price"],
                "exit_price": exit_price,
                "pnl_pct": pnl_pct,
            })
            position = None

    print(f"\n{'─'*60}")
    print(f"  Backtest: {strategy.name} on {instrument}")
    print(f"  Period  : {df.iloc[0]['datetime'].date()} → {df.iloc[-1]['datetime'].date()}")
    print(f"  Total Trades: {len(trades)}")
    print(f"{'─'*60}")

    if trades:
        winners = [t for t in trades if t["pnl_pct"] > 0]
        losers = [t for t in trades if t["pnl_pct"] <= 0]
        total_pnl = sum(t["pnl_pct"] for t in trades)
        win_rate = len(winners) / len(trades) * 100

        print(f"  Win Rate    : {win_rate:.1f}%  ({len(winners)}W / {len(losers)}L)")
        print(f"  Avg P&L     : {total_pnl / len(trades):.2f}%")
        print(f"  Total P&L   : {total_pnl:.2f}%")
        print(f"\n  {'Entry':<12}  {'Exit':<12}  {'Entry ₹':>10}  {'Exit ₹':>10}  {'P&L%':>8}")
        print(f"  {'─'*12}  {'─'*12}  {'─'*10}  {'─'*10}  {'─'*8}")
        for t in trades:
            sign = "+" if t["pnl_pct"] > 0 else ""
            print(
                f"  {t['entry']:<12}  {t['exit']:<12}  "
                f"{t['entry_price']:>10.2f}  {t['exit_price']:>10.2f}  "
                f"{sign}{t['pnl_pct']:>7.2f}%"
            )
    print(f"{'─'*60}\n")


def main() -> None:
    args = parse_args()

    # Apply overrides before importing config-dependent modules
    if args.paper:
        import os
        os.environ["TRADING_MODE"] = "paper"
    if args.strategy:
        import os
        os.environ["STRATEGY"] = args.strategy

    from trading_bot import setup_logger
    setup_logger()

    from config import config
    if not config.validate():
        sys.exit(1)

    if args.auth:
        run_auth()
    elif args.summary:
        run_summary()
    elif args.backtest:
        run_backtest(args.symbol, args.strategy)
    else:
        from trading_bot import main as bot_main
        bot_main()


if __name__ == "__main__":
    main()
