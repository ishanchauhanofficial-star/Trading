"""
Portfolio Module for Upstox.

Tracks:
  - Holdings (long-term delivery positions)
  - Positions (intraday / overnight)
  - Funds / margins
  - P&L calculation
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import requests
from loguru import logger

from config import config
from order_manager import OrderManager


# ─── Data classes ─────────────────────────────────────────────────────────────

@dataclass
class Holding:
    instrument_token: str
    trading_symbol: str
    exchange: str
    quantity: int
    average_price: float
    last_price: float
    pnl: float
    day_change: float
    day_change_pct: float

    @property
    def current_value(self) -> float:
        return self.last_price * self.quantity

    @property
    def invested_value(self) -> float:
        return self.average_price * self.quantity


@dataclass
class Position:
    instrument_token: str
    trading_symbol: str
    exchange: str
    product: str
    quantity: int          # net quantity (negative = short)
    average_price: float
    last_price: float
    pnl: float
    unrealised_pnl: float
    realised_pnl: float
    buy_quantity: int
    sell_quantity: int
    buy_value: float
    sell_value: float


# ─── Portfolio ─────────────────────────────────────────────────────────────────

class Portfolio:
    """Manages and summarizes the current portfolio."""

    def __init__(self, order_manager: OrderManager | None = None):
        self._order_manager = order_manager

    @staticmethod
    def _headers() -> dict:
        return {
            "Authorization": f"Bearer {config.upstox.access_token}",
            "Accept": "application/json",
        }

    # ── Holdings ───────────────────────────────────────────────────────────

    def get_holdings(self) -> list[Holding]:
        """Fetch long-term delivery holdings."""
        url = f"{config.upstox.base_url}/portfolio/long-term-holdings"
        resp = requests.get(url, headers=self._headers(), timeout=10)
        resp.raise_for_status()
        raw = resp.json().get("data", [])
        return [
            Holding(
                instrument_token=h.get("instrument_token", ""),
                trading_symbol=h.get("trading_symbol", ""),
                exchange=h.get("exchange", ""),
                quantity=h.get("quantity", 0),
                average_price=h.get("average_price", 0.0),
                last_price=h.get("last_price", 0.0),
                pnl=h.get("pnl", 0.0),
                day_change=h.get("day_change", 0.0),
                day_change_pct=h.get("day_change_percentage", 0.0),
            )
            for h in raw
        ]

    # ── Positions ──────────────────────────────────────────────────────────

    def get_positions(self) -> list[Position]:
        """Fetch today's open positions (intraday + overnight)."""
        if config.is_paper_trading() and self._order_manager:
            return self._paper_positions()

        url = f"{config.upstox.base_url}/portfolio/short-term-positions"
        resp = requests.get(url, headers=self._headers(), timeout=10)
        resp.raise_for_status()
        raw = resp.json().get("data", [])
        return [
            Position(
                instrument_token=p.get("instrument_token", ""),
                trading_symbol=p.get("trading_symbol", ""),
                exchange=p.get("exchange", ""),
                product=p.get("product", ""),
                quantity=p.get("quantity", 0),
                average_price=p.get("average_price", 0.0),
                last_price=p.get("last_price", 0.0),
                pnl=p.get("pnl", 0.0),
                unrealised_pnl=p.get("unrealised_profit", 0.0),
                realised_pnl=p.get("realised_profit", 0.0),
                buy_quantity=p.get("buy_quantity", 0),
                sell_quantity=p.get("sell_quantity", 0),
                buy_value=p.get("buy_value", 0.0),
                sell_value=p.get("sell_value", 0.0),
            )
            for p in raw
        ]

    def _paper_positions(self) -> list[Position]:
        """Convert paper positions from OrderManager to Position objects."""
        positions = []
        for key, pos in self._order_manager.get_paper_positions().items():
            positions.append(
                Position(
                    instrument_token=key,
                    trading_symbol=key.split("|")[-1] if "|" in key else key,
                    exchange=key.split("_")[0] if "_" in key else "NSE",
                    product=config.trading.product_type,
                    quantity=pos.quantity,
                    average_price=pos.average_price,
                    last_price=pos.average_price,  # Will be updated with live LTP
                    pnl=pos.pnl,
                    unrealised_pnl=pos.pnl,
                    realised_pnl=0.0,
                    buy_quantity=pos.quantity,
                    sell_quantity=0,
                    buy_value=pos.average_price * pos.quantity,
                    sell_value=0.0,
                )
            )
        return positions

    # ── Funds ──────────────────────────────────────────────────────────────

    def get_funds(self) -> dict:
        """Fetch available margin / fund details."""
        url = f"{config.upstox.base_url}/user/get-funds-and-margin"
        params = {"segment": "SEC"}
        resp = requests.get(url, headers=self._headers(), params=params, timeout=10)
        resp.raise_for_status()
        return resp.json().get("data", {})

    def get_available_margin(self) -> float:
        """Return the usable cash margin in INR."""
        try:
            funds = self.get_funds()
            equity = funds.get("equity", {})
            return float(equity.get("available_margin", 0.0))
        except Exception as exc:
            logger.error(f"Could not fetch margin: {exc}")
            return 0.0

    # ── Summary ────────────────────────────────────────────────────────────

    def get_summary(self) -> dict:
        """Return a high-level portfolio summary dict."""
        try:
            positions = self.get_positions()
            total_pnl = sum(p.pnl for p in positions)
            unrealised = sum(p.unrealised_pnl for p in positions)
            realised = sum(p.realised_pnl for p in positions)
            open_count = sum(1 for p in positions if p.quantity != 0)

            return {
                "open_positions": open_count,
                "total_pnl": round(total_pnl, 2),
                "unrealised_pnl": round(unrealised, 2),
                "realised_pnl": round(realised, 2),
                "positions": [
                    {
                        "symbol": p.trading_symbol,
                        "quantity": p.quantity,
                        "avg_price": p.average_price,
                        "ltp": p.last_price,
                        "pnl": p.pnl,
                    }
                    for p in positions
                    if p.quantity != 0
                ],
            }
        except Exception as exc:
            logger.error(f"Portfolio summary error: {exc}")
            return {}

    def print_summary(self) -> None:
        """Pretty-print the portfolio summary."""
        summary = self.get_summary()
        if not summary:
            logger.warning("Could not fetch portfolio summary.")
            return

        print("\n" + "=" * 60)
        print(f"  PORTFOLIO SUMMARY  [{config.trading.mode.upper()} MODE]")
        print("=" * 60)
        print(f"  Open Positions : {summary['open_positions']}")
        print(f"  Total P&L      : ₹{summary['total_pnl']:+,.2f}")
        print(f"    Unrealised   : ₹{summary['unrealised_pnl']:+,.2f}")
        print(f"    Realised     : ₹{summary['realised_pnl']:+,.2f}")
        if summary["positions"]:
            print("\n  ── Open Positions ──────────────────────────────")
            for p in summary["positions"]:
                pnl_str = f"₹{p['pnl']:+,.2f}"
                print(
                    f"  {p['symbol']:<20} qty={p['quantity']:>6} "
                    f"avg={p['avg_price']:>10.2f}  ltp={p['ltp']:>10.2f}  pnl={pnl_str}"
                )
        print("=" * 60 + "\n")
