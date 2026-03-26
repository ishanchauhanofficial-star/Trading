"""
Market Data Module for Upstox.

Provides:
  - get_quote()           : Live LTP / full quote for one or more instruments
  - get_historical_data() : OHLCV candle data (intraday / historical)
  - MarketDataFeed        : WebSocket feed for real-time tick data
"""

from __future__ import annotations

import json
import ssl
import struct
import threading
import time
from datetime import datetime, date
from typing import Callable

import pandas as pd
import requests
import websocket
from loguru import logger

from config import config

# ─── Instrument key helpers ───────────────────────────────────────────────────

def make_instrument_key(symbol: str, exchange: str | None = None) -> str:
    """
    Return an Upstox instrument key.
    If the key already contains '|' it is returned unchanged.
    Otherwise it is formatted as  EXCHANGE|EQ|SYMBOL  (e.g. NSE_EQ|INE009A01021).
    For convenience, common symbol names like "RELIANCE" are also accepted and
    the caller should pass the ISIN or already-formatted key for production use.
    """
    if "|" in symbol:
        return symbol
    exch = (exchange or config.trading.exchange).upper()
    return f"{exch}_EQ|{symbol}"


# ─── REST helpers ─────────────────────────────────────────────────────────────

def _auth_headers() -> dict:
    return {
        "Authorization": f"Bearer {config.upstox.access_token}",
        "Accept": "application/json",
    }


def get_quote(instrument_keys: list[str]) -> dict:
    """
    Fetch live market quotes for the given instrument keys.

    Returns a dict keyed by instrument_key with full quote data.
    """
    url = f"{config.upstox.base_url}/market-quote/quotes"
    params = {"instrument_key": ",".join(instrument_keys)}
    resp = requests.get(url, headers=_auth_headers(), params=params, timeout=10)
    resp.raise_for_status()
    return resp.json().get("data", {})


def get_ltp(instrument_key: str) -> float | None:
    """Return the Last Traded Price for a single instrument."""
    try:
        data = get_quote([instrument_key])
        key = instrument_key.replace("|", ":")
        # Upstox returns nested structure; try both key formats
        quote = data.get(instrument_key) or data.get(key) or {}
        ltp = quote.get("last_price") or (
            quote.get("ohlc", {}).get("close")
        )
        return float(ltp) if ltp is not None else None
    except Exception as exc:
        logger.error(f"get_ltp failed for {instrument_key}: {exc}")
        return None


def get_historical_data(
    instrument_key: str,
    interval: str = "day",
    from_date: str | None = None,
    to_date: str | None = None,
) -> pd.DataFrame:
    """
    Fetch historical OHLCV candles.

    Args:
        instrument_key : e.g. "NSE_EQ|INE009A01021"
        interval       : 1minute | 30minute | day | week | month
        from_date      : YYYY-MM-DD  (default: 100 trading days ago)
        to_date        : YYYY-MM-DD  (default: today)

    Returns a DataFrame with columns: datetime, open, high, low, close, volume
    """
    today = date.today().strftime("%Y-%m-%d")
    to_date = to_date or today
    from_date = from_date or _days_ago(100)

    # Encode the instrument key for the URL path
    encoded_key = instrument_key.replace("|", "%7C")
    url = (
        f"{config.upstox.base_url}/historical-candle"
        f"/{encoded_key}/{interval}/{to_date}/{from_date}"
    )
    resp = requests.get(url, headers=_auth_headers(), timeout=15)
    resp.raise_for_status()
    candles = resp.json().get("data", {}).get("candles", [])

    if not candles:
        return pd.DataFrame()

    df = pd.DataFrame(
        candles, columns=["datetime", "open", "high", "low", "close", "volume", "oi"]
    )
    df["datetime"] = pd.to_datetime(df["datetime"])
    df = df.sort_values("datetime").reset_index(drop=True)
    df = df.drop(columns=["oi"], errors="ignore")
    return df


def get_intraday_candles(instrument_key: str, interval: str = "1minute") -> pd.DataFrame:
    """Fetch intraday candles for today."""
    encoded_key = instrument_key.replace("|", "%7C")
    url = f"{config.upstox.base_url}/historical-candle/intraday/{encoded_key}/{interval}"
    resp = requests.get(url, headers=_auth_headers(), timeout=15)
    resp.raise_for_status()
    candles = resp.json().get("data", {}).get("candles", [])

    if not candles:
        return pd.DataFrame()

    df = pd.DataFrame(
        candles, columns=["datetime", "open", "high", "low", "close", "volume", "oi"]
    )
    df["datetime"] = pd.to_datetime(df["datetime"])
    df = df.sort_values("datetime").reset_index(drop=True)
    df = df.drop(columns=["oi"], errors="ignore")
    return df


def search_instruments(query: str, exchange: str | None = None) -> list[dict]:
    """Search for instruments by name/symbol."""
    url = f"{config.upstox.base_url}/instruments/search"
    params = {"query": query}
    if exchange:
        params["exchange"] = exchange
    resp = requests.get(url, headers=_auth_headers(), params=params, timeout=10)
    resp.raise_for_status()
    return resp.json().get("data", [])


# ─── WebSocket Real-Time Feed ─────────────────────────────────────────────────

class MarketDataFeed:
    """
    Subscribe to Upstox Market Data Feed (WebSocket) for real-time ticks.

    Usage:
        feed = MarketDataFeed(on_tick=my_callback)
        feed.subscribe(["NSE_EQ|INE009A01021", "NSE_EQ|INE002A01018"])
        feed.connect()
        # ... later ...
        feed.disconnect()

    The on_tick callback receives a dict with tick data.
    """

    MODE_LTP = "ltpc"
    MODE_QUOTE = "full_d20"

    def __init__(
        self,
        on_tick: Callable[[dict], None] | None = None,
        on_connect: Callable[[], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        mode: str = MODE_LTP,
    ):
        self.on_tick = on_tick
        self.on_connect = on_connect
        self.on_error = on_error
        self.mode = mode
        self._subscribed: set[str] = set()
        self._ws: websocket.WebSocketApp | None = None
        self._thread: threading.Thread | None = None
        self._connected = threading.Event()

    # ── Public API ─────────────────────────────────────────────────────────

    def subscribe(self, instrument_keys: list[str]) -> None:
        self._subscribed.update(instrument_keys)
        if self._ws and self._connected.is_set():
            self._send_subscription(instrument_keys)

    def unsubscribe(self, instrument_keys: list[str]) -> None:
        for key in instrument_keys:
            self._subscribed.discard(key)
        if self._ws and self._connected.is_set():
            msg = {
                "guid": "unsubscribe",
                "method": "sub",
                "data": {
                    "mode": self.mode,
                    "instrumentKeys": instrument_keys,
                },
            }
            self._ws.send(json.dumps({"action": "unsubscribe", **msg}))

    def connect(self, block: bool = False) -> None:
        """Start the WebSocket connection in a background thread."""
        ws_url = self._get_ws_url()
        self._ws = websocket.WebSocketApp(
            ws_url,
            header={"Authorization": f"Bearer {config.upstox.access_token}"},
            on_open=self._on_open,
            on_message=self._on_message,
            on_error=self._on_error,
            on_close=self._on_close,
        )
        self._thread = threading.Thread(
            target=self._ws.run_forever,
            kwargs={"sslopt": {"cert_reqs": ssl.CERT_NONE}},
            daemon=True,
        )
        self._thread.start()
        if block:
            self._thread.join()

    def disconnect(self) -> None:
        if self._ws:
            self._ws.close()
        self._connected.clear()

    # ── Internal ───────────────────────────────────────────────────────────

    def _get_ws_url(self) -> str:
        """Fetch a short-lived WebSocket URL from Upstox."""
        url = f"{config.upstox.base_url}/feed/market-data-feed/authorize"
        resp = requests.get(url, headers=_auth_headers(), timeout=10)
        resp.raise_for_status()
        return resp.json()["data"]["authorizedRedirectUri"]

    def _on_open(self, ws) -> None:
        logger.info("MarketDataFeed: WebSocket connected.")
        self._connected.set()
        if self.on_connect:
            self.on_connect()
        if self._subscribed:
            self._send_subscription(list(self._subscribed))

    def _on_message(self, ws, message) -> None:
        try:
            # Upstox sends protobuf-encoded binary frames; fall back to JSON
            if isinstance(message, bytes):
                tick = self._decode_binary(message)
            else:
                tick = json.loads(message)
            if self.on_tick and tick:
                self.on_tick(tick)
        except Exception as exc:
            logger.debug(f"MarketDataFeed message decode error: {exc}")

    def _on_error(self, ws, error) -> None:
        logger.error(f"MarketDataFeed error: {error}")
        if self.on_error:
            self.on_error(error)

    def _on_close(self, ws, close_status_code, close_msg) -> None:
        logger.info(f"MarketDataFeed: WebSocket closed ({close_status_code}): {close_msg}")
        self._connected.clear()

    def _send_subscription(self, instrument_keys: list[str]) -> None:
        msg = {
            "guid": "subscription",
            "method": "sub",
            "data": {
                "mode": self.mode,
                "instrumentKeys": instrument_keys,
            },
        }
        self._ws.send(json.dumps(msg))
        logger.info(f"Subscribed to {len(instrument_keys)} instrument(s).")

    @staticmethod
    def _decode_binary(data: bytes) -> dict | None:
        """
        Minimal protobuf decoder for Upstox LTPC feed.
        Field 1 (feeds map) – we return raw bytes as hex for debugging if
        full protobuf parsing is not available; the upstox-python-sdk handles
        this properly when installed.
        """
        try:
            from upstox_client.feeder.proto import MarketDataFeed_pb2
            feed_response = MarketDataFeed_pb2.FeedResponse()
            feed_response.ParseFromString(data)
            result = {}
            for key, feed in feed_response.feeds.items():
                if feed.HasField("LTPC"):
                    result[key] = {
                        "ltp": feed.LTPC.LTP,
                        "close": feed.LTPC.CP,
                        "change_pct": (
                            ((feed.LTPC.LTP - feed.LTPC.CP) / feed.LTPC.CP * 100)
                            if feed.LTPC.CP
                            else 0
                        ),
                    }
            return result
        except ImportError:
            return {"raw": data.hex()}


# ─── Utility ──────────────────────────────────────────────────────────────────

def _days_ago(n: int) -> str:
    from datetime import timedelta
    return (date.today() - timedelta(days=n)).strftime("%Y-%m-%d")
