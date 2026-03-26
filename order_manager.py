"""
Order Management Module for Upstox.

Supports:
  - Place market / limit / SL / SL-M orders
  - Modify and cancel orders
  - Query order book and trade book
  - Paper-trading simulation (no real orders placed)
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

import requests
from loguru import logger

from config import config

# ─── Enums ────────────────────────────────────────────────────────────────────

class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    SL = "SL"       # Stop Loss with limit price
    SL_M = "SL-M"   # Stop Loss Market


class TransactionType(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderStatus(str, Enum):
    PENDING = "open"
    COMPLETE = "complete"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    PAPER = "paper"


class ProductType(str, Enum):
    DELIVERY = "D"
    INTRADAY = "I"
    COVER = "CO"
    OCO = "OCO"


# ─── Data classes ─────────────────────────────────────────────────────────────

@dataclass
class Order:
    instrument_key: str
    transaction_type: TransactionType
    quantity: int
    order_type: OrderType
    price: float = 0.0
    trigger_price: float = 0.0
    product: str = field(default_factory=lambda: config.trading.product_type)
    validity: str = "DAY"
    tag: str = ""
    order_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    status: OrderStatus = OrderStatus.PENDING
    placed_at: datetime = field(default_factory=datetime.now)
    average_price: float = 0.0
    filled_quantity: int = 0
    exchange_order_id: str = ""


@dataclass
class PaperPosition:
    """Tracks a simulated position in paper-trading mode."""
    instrument_key: str
    quantity: int
    average_price: float
    entry_time: datetime = field(default_factory=datetime.now)
    pnl: float = 0.0


# ─── Order Manager ────────────────────────────────────────────────────────────

class OrderManager:
    """
    Manages order placement, modification, and cancellation.

    In paper-trading mode (TRADING_MODE=paper) no real orders are sent
    to Upstox; instead a local ledger is maintained.
    """

    def __init__(self):
        self._paper_orders: dict[str, Order] = {}
        self._paper_positions: dict[str, PaperPosition] = {}

    # ── Auth header ────────────────────────────────────────────────────────

    @staticmethod
    def _headers() -> dict:
        return {
            "Authorization": f"Bearer {config.upstox.access_token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    # ── Place Order ────────────────────────────────────────────────────────

    def place_order(
        self,
        instrument_key: str,
        transaction_type: TransactionType | str,
        quantity: int,
        order_type: OrderType | str = OrderType.MARKET,
        price: float = 0.0,
        trigger_price: float = 0.0,
        product: str | None = None,
        tag: str = "",
    ) -> Order:
        """
        Place a buy or sell order.

        Returns an Order object (real or simulated).
        """
        order = Order(
            instrument_key=instrument_key,
            transaction_type=TransactionType(transaction_type),
            quantity=quantity,
            order_type=OrderType(order_type),
            price=price,
            trigger_price=trigger_price,
            product=product or config.trading.product_type,
            tag=tag,
        )

        if config.is_paper_trading():
            return self._place_paper_order(order)
        return self._place_live_order(order)

    def _place_live_order(self, order: Order) -> Order:
        url = f"{config.upstox.base_url}/order/place"
        payload = {
            "instrument_token": order.instrument_key,
            "transaction_type": order.transaction_type.value,
            "quantity": order.quantity,
            "product": order.product,
            "order_type": order.order_type.value,
            "price": order.price,
            "trigger_price": order.trigger_price,
            "validity": order.validity,
            "tag": order.tag,
            "disclosed_quantity": 0,
            "is_amo": False,
        }
        try:
            resp = requests.post(url, json=payload, headers=self._headers(), timeout=10)
            resp.raise_for_status()
            data = resp.json().get("data", {})
            order.exchange_order_id = data.get("order_id", "")
            order.status = OrderStatus.PENDING
            logger.info(
                f"[LIVE] {order.transaction_type.value} {order.quantity} "
                f"{order.instrument_key} @ {order.order_type.value} "
                f"| order_id={order.exchange_order_id}"
            )
        except requests.HTTPError as exc:
            logger.error(f"Order placement failed: {exc.response.text}")
            order.status = OrderStatus.REJECTED
        return order

    def _place_paper_order(self, order: Order) -> Order:
        """Simulate order execution instantly at the requested price."""
        order.status = OrderStatus.PAPER
        order.filled_quantity = order.quantity
        order.average_price = order.price  # caller should pass LTP for MARKET

        # Update simulated positions
        key = order.instrument_key
        if order.transaction_type == TransactionType.BUY:
            if key in self._paper_positions:
                pos = self._paper_positions[key]
                total_cost = pos.average_price * pos.quantity + order.average_price * order.quantity
                pos.quantity += order.quantity
                pos.average_price = total_cost / pos.quantity
            else:
                self._paper_positions[key] = PaperPosition(
                    instrument_key=key,
                    quantity=order.quantity,
                    average_price=order.average_price,
                )
        else:  # SELL
            if key in self._paper_positions:
                pos = self._paper_positions[key]
                pos.quantity -= order.quantity
                if pos.quantity <= 0:
                    del self._paper_positions[key]

        self._paper_orders[order.order_id] = order
        logger.info(
            f"[PAPER] {order.transaction_type.value} {order.quantity} "
            f"{order.instrument_key} @ {order.average_price:.2f}"
        )
        return order

    # ── Modify Order ───────────────────────────────────────────────────────

    def modify_order(
        self,
        order_id: str,
        quantity: int | None = None,
        price: float | None = None,
        trigger_price: float | None = None,
        order_type: OrderType | str | None = None,
    ) -> dict:
        if config.is_paper_trading():
            if order_id in self._paper_orders:
                order = self._paper_orders[order_id]
                if quantity: order.quantity = quantity
                if price: order.price = price
                logger.info(f"[PAPER] Modified order {order_id}")
                return {"status": "paper_modified"}
            return {"error": "Order not found"}

        url = f"{config.upstox.base_url}/order/modify"
        payload = {"order_id": order_id}
        if quantity: payload["quantity"] = quantity
        if price: payload["price"] = price
        if trigger_price: payload["trigger_price"] = trigger_price
        if order_type: payload["order_type"] = OrderType(order_type).value

        resp = requests.put(url, json=payload, headers=self._headers(), timeout=10)
        resp.raise_for_status()
        return resp.json().get("data", {})

    # ── Cancel Order ───────────────────────────────────────────────────────

    def cancel_order(self, order_id: str) -> dict:
        if config.is_paper_trading():
            if order_id in self._paper_orders:
                self._paper_orders[order_id].status = OrderStatus.CANCELLED
                logger.info(f"[PAPER] Cancelled order {order_id}")
                return {"status": "paper_cancelled"}
            return {"error": "Order not found"}

        url = f"{config.upstox.base_url}/order/cancel"
        params = {"order_id": order_id}
        resp = requests.delete(url, headers=self._headers(), params=params, timeout=10)
        resp.raise_for_status()
        return resp.json().get("data", {})

    # ── Query ──────────────────────────────────────────────────────────────

    def get_order_book(self) -> list[dict]:
        """Return today's orders."""
        if config.is_paper_trading():
            return [
                {
                    "order_id": o.order_id,
                    "instrument_key": o.instrument_key,
                    "transaction_type": o.transaction_type.value,
                    "quantity": o.quantity,
                    "price": o.price,
                    "status": o.status.value,
                    "placed_at": str(o.placed_at),
                }
                for o in self._paper_orders.values()
            ]

        url = f"{config.upstox.base_url}/order/retrieve-all"
        resp = requests.get(url, headers=self._headers(), timeout=10)
        resp.raise_for_status()
        return resp.json().get("data", [])

    def get_trade_book(self) -> list[dict]:
        """Return executed trades for the day."""
        if config.is_paper_trading():
            return [
                {
                    "order_id": o.order_id,
                    "instrument_key": o.instrument_key,
                    "transaction_type": o.transaction_type.value,
                    "quantity": o.filled_quantity,
                    "average_price": o.average_price,
                }
                for o in self._paper_orders.values()
                if o.filled_quantity > 0
            ]

        url = f"{config.upstox.base_url}/order/trades/get-trades-for-day"
        resp = requests.get(url, headers=self._headers(), timeout=10)
        resp.raise_for_status()
        return resp.json().get("data", [])

    def get_paper_positions(self) -> dict[str, PaperPosition]:
        return self._paper_positions

    # ── Convenience wrappers ───────────────────────────────────────────────

    def buy_market(self, instrument_key: str, quantity: int, ltp: float = 0.0, tag: str = "") -> Order:
        return self.place_order(
            instrument_key, TransactionType.BUY, quantity,
            OrderType.MARKET, price=ltp, tag=tag
        )

    def sell_market(self, instrument_key: str, quantity: int, ltp: float = 0.0, tag: str = "") -> Order:
        return self.place_order(
            instrument_key, TransactionType.SELL, quantity,
            OrderType.MARKET, price=ltp, tag=tag
        )

    def buy_limit(self, instrument_key: str, quantity: int, price: float, tag: str = "") -> Order:
        return self.place_order(
            instrument_key, TransactionType.BUY, quantity,
            OrderType.LIMIT, price=price, tag=tag
        )

    def sell_limit(self, instrument_key: str, quantity: int, price: float, tag: str = "") -> Order:
        return self.place_order(
            instrument_key, TransactionType.SELL, quantity,
            OrderType.LIMIT, price=price, tag=tag
        )

    def place_stop_loss(
        self,
        instrument_key: str,
        transaction_type: TransactionType | str,
        quantity: int,
        trigger_price: float,
        limit_price: float = 0.0,
    ) -> Order:
        order_type = OrderType.SL if limit_price else OrderType.SL_M
        return self.place_order(
            instrument_key, transaction_type, quantity,
            order_type, price=limit_price, trigger_price=trigger_price
        )
