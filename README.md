# Upstox Trading Bot

Automated trading system for Upstox (Indian stock market) built with Python.

## Features

| Module | Description |
|--------|-------------|
| `auth.py` | OAuth2 login flow with token persistence |
| `market_data.py` | REST + WebSocket real-time feed |
| `order_manager.py` | Order placement, modification, cancellation (live & paper) |
| `portfolio.py` | Holdings, positions, funds summary |
| `risk_manager.py` | Stop loss, target, trailing stop, daily loss circuit breaker |
| `strategies/` | Moving Average cross, RSI, Combined strategy |
| `trading_bot.py` | Main orchestrator loop |
| `main.py` | CLI entry point |

## Quick Start

### 1. Prerequisites

```bash
pip install -r requirements.txt
```

### 2. Configure credentials

```bash
cp .env.example .env
# Edit .env and fill in your Upstox API key & secret
```

Get your API credentials from [Upstox Developer Portal](https://developer.upstox.com/).

### 3. Authenticate (first run)

```bash
python main.py --auth
```

A browser window will open for Upstox login. After successful login the access
token is saved to `.env` and `.upstox_token.json` automatically.

### 4. Run in paper-trading mode (safe)

```bash
python main.py --paper
```

No real orders are placed. Positions are tracked in memory.

### 5. Run backtest

```bash
python main.py --backtest --symbol "NSE_EQ|INE009A01021" --strategy combined
```

### 6. View portfolio summary

```bash
python main.py --summary
```

### 7. Run live

```bash
python main.py
```

> **Warning:** Live trading uses real money. Ensure your configuration and
> strategy are thoroughly tested in paper mode first.

## Configuration (`.env`)

| Variable | Default | Description |
|----------|---------|-------------|
| `UPSTOX_API_KEY` | – | From Upstox Developer Portal |
| `UPSTOX_API_SECRET` | – | From Upstox Developer Portal |
| `UPSTOX_REDIRECT_URI` | `http://localhost:5000/callback` | Must match your app settings |
| `TRADING_MODE` | `paper` | `paper` or `live` |
| `MAX_CAPITAL` | `50000` | Total capital budget (INR) |
| `MAX_POSITION_SIZE` | `10000` | Max per-trade value (INR) |
| `MAX_OPEN_POSITIONS` | `5` | Max concurrent positions |
| `STOP_LOSS_PCT` | `2.0` | Stop loss % from entry |
| `TARGET_PCT` | `4.0` | Target profit % from entry |
| `TRAILING_STOP_PCT` | `1.5` | Trailing stop % from peak |
| `STRATEGY` | `moving_average` | `moving_average` / `rsi` / `combined` |
| `PRODUCT_TYPE` | `D` | `D` (delivery) / `I` (intraday) |

## Watchlist

Edit the `WATCHLIST` list in `trading_bot.py` to add/remove instruments.
Use Upstox instrument keys in the format `EXCHANGE_SEGMENT|ISIN`.

Download the full instrument list:
```
https://assets.upstox.com/market-quote/instruments/exchange/NSE.csv.gz
```

## Strategies

### Moving Average Crossover (`moving_average`)
- **BUY**: Short EMA crosses above Long EMA (golden cross)
- **EXIT**: Short EMA crosses below Long EMA (death cross)
- Default: EMA(9) / EMA(21)

### RSI Mean Reversion (`rsi`)
- **BUY**: RSI crosses above oversold level (default 30)
- **EXIT**: RSI crosses into overbought zone (default 70)

### Combined (`combined`)
- **BUY**: MA golden cross **AND** RSI not overbought
- **EXIT**: MA death cross **OR** RSI overbought
- Highest signal quality, fewer trades

## Risk Management

- **Stop Loss**: Auto-exits position if price drops below entry × (1 - SL%)
- **Target**: Auto-exits when price rises above entry × (1 + TARGET%)
- **Trailing Stop**: Moves stop loss up as price rises
- **Max Capital**: Limits total deployed capital
- **Max Positions**: Caps concurrent open trades
- **Daily Loss Limit**: Circuit breaker at 2% of max capital per day
- **Intraday Square-off**: Auto-closes all positions at configured time

## Project Structure

```
Trading/
├── main.py              # CLI entry point
├── trading_bot.py       # Main orchestrator
├── auth.py              # OAuth2 authentication
├── market_data.py       # REST + WebSocket market data
├── order_manager.py     # Order management (live + paper)
├── portfolio.py         # Holdings & positions tracker
├── risk_manager.py      # Risk controls
├── config.py            # Configuration management
├── strategies/
│   ├── __init__.py
│   ├── base.py          # Abstract base strategy
│   ├── moving_average.py
│   ├── rsi.py
│   └── combined.py
├── requirements.txt
├── .env.example
└── logs/                # Auto-created log files
```

## Disclaimer

This software is for **educational purposes only**. Trading in financial
markets involves significant risk. Always test thoroughly in paper-trading
mode before deploying real capital. The authors are not responsible for
financial losses.
