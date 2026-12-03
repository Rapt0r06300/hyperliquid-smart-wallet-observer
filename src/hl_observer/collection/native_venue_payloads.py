"""Pure parsers for native public-venue websocket payloads."""

from __future__ import annotations

from collections.abc import Mapping


def _bybit_symbol(payload: Mapping[str, object]) -> str:
    data = payload.get("data")
    if isinstance(data, dict):
        symbol = str(data.get("s") or data.get("symbol") or "").upper()
        if symbol:
            return symbol
    if isinstance(data, list) and data and isinstance(data[0], dict):
        symbol = str(data[0].get("symbol") or data[0].get("s") or "").upper()
        if symbol:
            return symbol
    topic = str(payload.get("topic") or "")
    return topic.rsplit(".", 1)[-1].upper() if "." in topic else ""


def _looks_like_bybit_orderbook(payload: Mapping[str, object]) -> bool:
    data = payload.get("data")
    if not isinstance(data, Mapping):
        return False
    kind = str(payload.get("type") or "")
    return (
        kind in {"snapshot", "delta"}
        and isinstance(data.get("b"), list)
        and isinstance(data.get("a"), list)
        and bool(str(data.get("s") or "").strip())
    )


def _looks_like_bybit_ticker(payload: Mapping[str, object]) -> bool:
    data = payload.get("data")
    item: Mapping[str, object] | None = None
    if isinstance(data, dict):
        item = data
    elif isinstance(data, list) and data and isinstance(data[0], dict):
        item = data[0]
    return bool(item and any(key in item for key in ("lastPrice", "markPrice", "fundingRate")))


def _okx_inst_id(payload: Mapping[str, object]) -> str:
    arg = payload.get("arg")
    if isinstance(arg, dict):
        value = str(arg.get("instId") or "").upper()
        if value:
            return value
    data = payload.get("data")
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return str(data[0].get("instId") or "").upper()
    return ""
