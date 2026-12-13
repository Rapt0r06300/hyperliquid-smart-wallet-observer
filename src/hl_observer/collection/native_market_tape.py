"""Normalize native public venue frames into the existing replayable tick dataset.

Raw exchange payloads are preserved without the internal transport metadata injected
by Alina. Quality promotion is deliberately separate: these envelopes are evidence,
not an automatic claim that the surrounding window is SAFE.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from hl_observer.collection.tick_dataset import TickEnvelope


def native_instrument_metadata_envelope(
    venue: str,
    row: Mapping[str, Any],
    *,
    received_ts_ms: int,
    receive_mono_ns: int,
    observed_server_ts_ms: int | None = None,
) -> TickEnvelope | None:
    """Persist one public instrument-rule snapshot for causal replay.

    The server timestamp is an observation time, never an invented effective
    change time. The raw exchange row is preserved verbatim.
    """
    venue_key = str(venue or "").strip().lower()
    if venue_key == "bybit":
        instrument = str(row.get("symbol") or "").upper()
    elif venue_key == "okx":
        instrument = str(row.get("instId") or "").upper()
    elif venue_key == "gate":
        instrument = str(row.get("name") or row.get("contract") or "").upper()
    elif venue_key == "bitget":
        instrument = str(row.get("symbol") or row.get("instId") or "").upper()
    else:
        return None
    if not instrument:
        return None
    price_filter = row.get("priceFilter")
    lot_filter = row.get("lotSizeFilter")
    return TickEnvelope(
        source_id=f"{venue_key}_public_rest",
        channel="instrument_metadata",
        instrument=instrument,
        event_kind="SNAPSHOT",
        raw_payload=dict(row),
        received_ts_ms=int(received_ts_ms),
        exchange_ts_ms=(
            int(observed_server_ts_ms)
            if observed_server_ts_ms is not None
            else None
        ),
        local_monotonic_ns=int(receive_mono_ns),
        connection_id=None,
        sequence=None,
        provenance={
            "access": "read_only",
            "network": "mainnet",
            "venue": venue_key,
            "transport": "https",
            "authenticated": False,
            "timestamp_semantics": (
                "server_observation_time"
                if observed_server_ts_ms is not None
                else "receive_observation_time_only"
            ),
            "real_execution": False,
        },
        parsed_summary={
            "status": row.get("status", row.get("state")),
            "tick_size": (
                price_filter.get("tickSize")
                if venue_key == "bybit" and isinstance(price_filter, Mapping)
                else row.get("tickSz") if venue_key == "okx"
                else row.get("order_price_round") if venue_key == "gate"
                else row.get("priceEndStep", row.get("pricePlace"))
            ),
            "lot_size": (
                lot_filter.get("qtyStep")
                if venue_key == "bybit" and isinstance(lot_filter, Mapping)
                else row.get("lotSz") if venue_key == "okx"
                else row.get("quanto_multiplier") if venue_key == "gate"
                else row.get("sizeMultiplier")
            ),
            "min_size": (
                lot_filter.get("minOrderQty")
                if venue_key == "bybit" and isinstance(lot_filter, Mapping)
                else row.get("minSz") if venue_key == "okx"
                else row.get("order_size_min") if venue_key == "gate"
                else row.get("minTradeNum")
            ),
            "min_notional": (
                lot_filter.get("minNotionalValue")
                if venue_key == "bybit" and isinstance(lot_filter, Mapping)
                else row.get("minTradeUSDT") if venue_key == "bitget"
                else None
            ),
            "contract_multiplier": (
                row.get("ctVal") if venue_key == "okx"
                else row.get("quanto_multiplier") if venue_key == "gate"
                else None
            ),
            "quantity_step": (
                row.get("sizeMultiplier") if venue_key == "bitget"
                else None
            ),
            "data_gate_ready": False,
        },
        venue=venue_key,
        server_ts_ms=observed_server_ts_ms,
    )


def native_tick_envelope(
    venue: str,
    payload: Mapping[str, Any],
) -> TickEnvelope | None:
    venue_key = str(venue or "").strip().lower()
    message = dict(payload)
    transport_raw = message.pop("_alina_transport", None)
    transport = dict(transport_raw) if isinstance(transport_raw, Mapping) else {}

    receive_ts_ms = _int(transport.get("receive_wall_ts_ms"))
    if receive_ts_ms is None or receive_ts_ms <= 0:
        return None
    receive_mono_ns = _int(transport.get("receive_mono_ns"))
    connection_id = str(transport.get("connection_id") or "") or None

    if venue_key == "bybit":
        parsed = _bybit_identity(message)
    elif venue_key == "okx":
        parsed = _okx_identity(message)
    elif venue_key == "gate":
        parsed = _gate_identity(message)
    elif venue_key == "bitget":
        parsed = _bitget_identity(message)
    else:
        return None
    if parsed is None:
        return None

    channel, instrument, exchange_ts_ms, sequence, summary = parsed
    # Full exchange order-book snapshots are causal re-anchors, not incremental
    # sequence updates. Mark them explicitly so replay/checkpoints can restart
    # at a genuine source snapshot without inventing missing deltas.
    book_snapshot = (
        channel == "l2Book"
        and (
            (venue_key in {"okx", "bitget"} and str(message.get("action") or "").lower() == "snapshot")
            or (venue_key == "bybit" and str(message.get("type") or "").lower() == "snapshot")
            or (
                venue_key == "gate"
                and isinstance(message.get("result"), Mapping)
                and message["result"].get("full") is True
            )
        )
    )
    summary = {
        **summary,
        "transport_rtt_ms": _float(transport.get("transport_rtt_ms")),
        "clock_offset_ms": _float(transport.get("clock_offset_ms")),
        "clock_probe_rtt_ms": _float(transport.get("clock_probe_rtt_ms")),
        "clock_uncertainty_ms": _float(transport.get("clock_uncertainty_ms")),
        "clock_probe_server_ts_ms": _int(transport.get("clock_probe_server_ts_ms")),
        # Raw frames are not promoted here. Window QC + reconciliation owns SAFE.
        "data_gate_ready": False,
    }
    return TickEnvelope(
        source_id=f"{venue_key}_public_ws",
        channel=channel,
        instrument=instrument,
        event_kind="SNAPSHOT" if book_snapshot else "UPDATE",
        raw_payload=message,
        received_ts_ms=receive_ts_ms,
        exchange_ts_ms=exchange_ts_ms,
        local_monotonic_ns=receive_mono_ns,
        connection_id=connection_id,
        sequence=sequence,
        provenance={
            "access": "read_only",
            "network": "mainnet",
            "venue": venue_key,
            "transport": "websocket",
            "authenticated": False,
            "real_execution": False,
        },
        parsed_summary=summary,
        venue=venue_key,
        matching_engine_ts_ms=(exchange_ts_ms if venue_key == "bybit" else None),
        server_ts_ms=_int(transport.get("clock_probe_server_ts_ms")),
        clock_probe_rtt_ms=_float(transport.get("clock_probe_rtt_ms")),
        observed_clock_offset_ms=_float(transport.get("clock_offset_ms")),
        clock_offset_uncertainty_ms=_float(transport.get("clock_uncertainty_ms")),
    )


def native_tick_envelopes(
    venue: str,
    payload: Mapping[str, Any],
) -> list[TickEnvelope]:
    """Split native websocket trade batches into exactly replayable events."""
    message = dict(payload)
    venue_key = str(venue or "").strip().lower()
    rows_key: str | None = None
    if venue_key == "bybit" and str(message.get("topic") or "").startswith("publicTrade."):
        rows_key = "data"
    elif venue_key in {"okx", "bitget"}:
        arg = message.get("arg")
        channel = str(arg.get("channel") or "") if isinstance(arg, Mapping) else ""
        if channel in {"trades", "trades-all", "trade"}:
            rows_key = "data"
    elif venue_key == "gate" and message.get("channel") == "futures.trades":
        rows_key = "result"
    rows = message.get(rows_key) if rows_key else None

    def unsplit() -> list[TickEnvelope]:
        envelope = native_tick_envelope(venue_key, message)
        return [envelope] if envelope is not None else []

    if not isinstance(rows, list) or len(rows) <= 1:
        return unsplit()
    # Never mark a truncated subset of a native trade batch as complete.
    # Keep the entire source frame when any row cannot be represented.
    if any(not isinstance(row, Mapping) for row in rows):
        return unsplit()
    raw_batch = dict(message)
    raw_batch.pop("_alina_transport", None)
    batch_digest = hashlib.sha256(json.dumps(
        raw_batch, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), default=str,
    ).encode("utf-8")).hexdigest()
    envelopes = []
    for index, row in enumerate(rows):
        individual = dict(message)
        individual[rows_key] = [dict(row)]
        envelope = native_tick_envelope(venue_key, individual)
        if envelope is None:
            return unsplit()
        envelope.parsed_summary.update({
            "source_batch_size": len(rows),
            "source_batch_index": index,
            "source_batch_sha256": batch_digest,
        })
        envelopes.append(envelope)
    if venue_key == "bitget" and rows_key == "data":
        times = [_int(row.get("ts")) for row in rows]
        native_ids = [row.get("tradeId") for row in rows]
        if all(ts is not None and ts > 0 for ts in times) and all(native_ids):
            envelopes.sort(key=lambda e: (
                int(e.exchange_ts_ms),
                int(e.parsed_summary["source_batch_index"]),
            ))
            for index, envelope in enumerate(envelopes):
                envelope.parsed_summary["source_batch_chronological_index"] = index
                envelope.parsed_summary["source_batch_chronology"] = "EXCHANGE_TIME_WITHIN_FRAME"
        else:
            for envelope in envelopes:
                envelope.parsed_summary["source_batch_chronology"] = "UNKNOWN"
                envelope.parsed_summary["data_gate_ready"] = False
    return envelopes


def _bybit_identity(
    payload: Mapping[str, Any],
) -> tuple[str, str, int | None, int | None, dict[str, Any]] | None:
    topic = str(payload.get("topic") or "")
    data = payload.get("data")
    rows = data if isinstance(data, list) else [data] if isinstance(data, Mapping) else []
    first = rows[0] if rows and isinstance(rows[0], Mapping) else {}
    instrument = str(first.get("s") or first.get("symbol") or _topic_symbol(topic)).upper()
    if not instrument:
        return None

    if topic.startswith("orderbook."):
        depth_topic = topic.split(".")[1] if len(topic.split(".")) > 2 else None
        channel = "bbo" if depth_topic == "1" else "l2Book"
        exchange_ts = _int(payload.get("cts")) or _int(first.get("cts")) or _int(payload.get("ts"))
        sequence = _int(first.get("seq"))
        summary = {
            "update_id": _int(first.get("u")),
            "cross_sequence": sequence,
            "message_type": str(payload.get("type") or ""),
            "depth_topic": depth_topic,
            **_depth_summary(first.get("b"), first.get("a")),
        }
    elif topic.startswith("publicTrade."):
        channel = "trades"
        exchange_ts = _max_int(row.get("T") for row in rows if isinstance(row, Mapping))
        sequence = _max_int(row.get("seq") for row in rows if isinstance(row, Mapping))
        summary = {
            "event_count": len(rows),
            "system_ts_ms": _int(payload.get("ts")),
            "trade_ids_present": sum(
                1 for row in rows if isinstance(row, Mapping) and row.get("i")
            ),
        }
    elif topic.startswith("allLiquidation."):
        channel = "liquidations"
        exchange_ts = _max_int(row.get("T") for row in rows if isinstance(row, Mapping))
        sequence = None
        summary = {
            "event_count": len(rows),
            "system_ts_ms": _int(payload.get("ts")),
        }
    elif topic.startswith("tickers."):
        channel = "ticker"
        exchange_ts = _int(payload.get("ts"))
        sequence = _int(payload.get("cs"))
        summary = {"message_type": str(payload.get("type") or "")}
    else:
        return None
    return channel, instrument, exchange_ts, sequence, summary


def _okx_identity(
    payload: Mapping[str, Any],
) -> tuple[str, str, int | None, int | None, dict[str, Any]] | None:
    arg = payload.get("arg")
    if not isinstance(arg, Mapping):
        return None
    channel_raw = str(arg.get("channel") or "")
    instrument = str(arg.get("instId") or "").upper()
    data = payload.get("data")
    rows = data if isinstance(data, list) else []
    first = rows[0] if rows and isinstance(rows[0], Mapping) else {}
    instrument = str(first.get("instId") or instrument).upper()
    if not channel_raw or not instrument or not rows:
        return None

    channel_map = {
        "books": "l2Book",
        "books5": "l2Book",
        "bbo-tbt": "bbo",
        "trades": "trades",
        "trades-all": "trades",
        "tickers": "ticker",
        "funding-rate": "funding",
        "open-interest": "open_interest",
        "mark-price": "mark_price",
        "index-tickers": "index_price",
        "instruments": "instrument_metadata",
    }
    channel = channel_map.get(channel_raw)
    if channel is None:
        return None
    exchange_ts = _max_int(
        row.get("ts") for row in rows if isinstance(row, Mapping)
    )
    sequence = _int(first.get("seqId"))
    summary = {
        "event_count": len(rows),
        "source_channel": channel_raw,
        "individual_trade_feed": channel_raw == "trades-all",
        "action": str(payload.get("action") or ""),
        "prev_sequence": _int(first.get("prevSeqId")),
    }
    if channel == "l2Book":
        # 12/12/2026 : comme Bybit, Gate et Bitget, compter les niveaux PRESENTS dans la trame. Sans eux, aucun
        # instantane OKX ne passait la regle du writer (carnets OKX marques DESYNC depuis le 11/12).
        summary.update(_depth_summary(first.get("bids"), first.get("asks")))
    if channel == "trades" and len(rows) == 1:
        summary.update(
            {
                "trade_id": str(first.get("tradeId") or ""),
                "price": str(first.get("px") or ""),
                "quantity": str(first.get("sz") or ""),
                "side": str(first.get("side") or "").lower(),
                "trade_ts_ms": _int(first.get("ts")),
            }
        )
    return channel, instrument, exchange_ts, sequence, summary


def _gate_identity(
    payload: Mapping[str, Any],
) -> tuple[str, str, int | None, int | None, dict[str, Any]] | None:
    channel_raw = str(payload.get("channel") or "")
    result = payload.get("result")
    rows = result if isinstance(result, list) else [result] if isinstance(result, Mapping) else []
    first = rows[0] if rows and isinstance(rows[0], Mapping) else {}
    if not channel_raw or not rows:
        return None

    if channel_raw == "futures.order_book_update":
        instrument = str(first.get("contract") or first.get("s") or "").upper()
        if not instrument:
            return None
        sequence = _int(first.get("u"))
        return (
            "l2Book",
            instrument,
            _int(first.get("t")) or _int(first.get("time_ms")) or _int(payload.get("time_ms")),
            sequence,
            {
                "source_channel": channel_raw,
                "event": str(payload.get("event") or ""),
                "first_update_id": _int(first.get("U")),
                "last_update_id": sequence,
                **_depth_summary(first.get("b"), first.get("a")),
            },
        )
    if channel_raw == "futures.book_ticker":
        instrument = str(first.get("s") or first.get("contract") or "").upper()
        return ("bbo", instrument, _int(first.get("t")) or _int(payload.get("time_ms")), _int(first.get("u")), {"source_channel": channel_raw, "event_count": len(rows)}) if instrument else None
    if channel_raw == "futures.trades":
        instrument = str(first.get("contract") or "").upper()
        return (
            "trades",
            instrument,
            _max_int(row.get("create_time_ms", row.get("time_ms", row.get("time"))) for row in rows if isinstance(row, Mapping)),
            _max_int(row.get("id") for row in rows if isinstance(row, Mapping)),
            {"source_channel": channel_raw, "event_count": len(rows)},
        ) if instrument else None
    if channel_raw == "futures.tickers":
        instrument = str(first.get("contract") or "").upper()
        return (
            "ticker",
            instrument,
            _int(first.get("t")) or _int(payload.get("time_ms")),
            None,
            {
                "source_channel": channel_raw,
                "event_count": len(rows),
                "last": _float(first.get("last")),
                "mark_price": _float(first.get("mark_price")),
                "index_price": _float(first.get("index_price")),
                "funding_rate": _float(first.get("funding_rate")),
                "open_interest": _float(first.get("total_size")),
                "volume_24h_base": _float(first.get("volume_24h_base")),
                "volume_24h_quote": _float(first.get("volume_24h_quote")),
            },
        ) if instrument else None
    if channel_raw == "futures.contract_stats":
        instrument = str(first.get("contract") or "").upper()
        return (
            "open_interest",
            instrument,
            _int(first.get("time_ms")) or _int(first.get("time")) or _int(payload.get("time_ms")),
            None,
            {
                "source_channel": channel_raw,
                "event_count": len(rows),
                "open_interest": _float(first.get("open_interest")),
                "open_interest_usd": _float(first.get("open_interest_usd")),
                "long_liq_size": _float(first.get("long_liq_size")),
                "short_liq_size": _float(first.get("short_liq_size")),
                "mark_price": _float(first.get("mark_price")),
            },
        ) if instrument else None
    if channel_raw == "futures.contract_info":
        instrument = str(first.get("contract") or "").upper()
        return (
            "instrument_metadata",
            instrument,
            _int(payload.get("time_ms")),
            None,
            {
                "source_channel": channel_raw,
                "event": str(payload.get("event") or ""),
                "tick_size": first.get("order_price_round"),
                "contract_multiplier": first.get("quanto_multiplier"),
                "min_order_size": first.get("order_size_min"),
            },
        ) if instrument else None
    if channel_raw == "futures.public_liquidates":
        instrument = str(first.get("contract") or "").upper()
        return (
            "liquidations",
            instrument,
            _max_int(row.get("time_ms", row.get("time")) for row in rows if isinstance(row, Mapping)),
            None,
            {"source_channel": channel_raw, "event_count": len(rows)},
        ) if instrument else None
    return None


def _bitget_identity(
    payload: Mapping[str, Any],
) -> tuple[str, str, int | None, int | None, dict[str, Any]] | None:
    arg = payload.get("arg")
    if not isinstance(arg, Mapping):
        return None
    channel_raw = str(arg.get("channel") or "")
    instrument = str(arg.get("instId") or "").upper()
    data = payload.get("data")
    rows = data if isinstance(data, list) else []
    first = rows[0] if rows and isinstance(rows[0], Mapping) else {}
    if not channel_raw or not instrument or not rows:
        return None
    channel = {
        "books": "l2Book",
        "books5": "l2Book",
        "books15": "l2Book",
        "books1": "bbo",
        "ticker": "ticker",
        "trade": "trades",
        "liquidation": "liquidations",
    }.get(channel_raw)
    if channel is None:
        return None
    summary = {
        "event_count": len(rows),
        "source_channel": channel_raw,
        "action": str(payload.get("action") or ""),
    }
    if channel_raw in {"books", "books1", "books5", "books15"}:
        summary.update(_depth_summary(first.get("bids"), first.get("asks")))
        summary["prev_sequence"] = _int(first.get("pseq") or first.get("prevSeqId"))
    elif channel_raw == "ticker":
        summary.update(
            {
                "last": _float(first.get("lastPr")),
                "bid": _float(first.get("bidPr")),
                "ask": _float(first.get("askPr")),
                "mark_price": _float(first.get("markPrice")),
                "index_price": _float(first.get("indexPrice")),
                "funding_rate": _float(first.get("fundingRate")),
                "open_interest": _float(first.get("holdingAmount")),
                "base_volume_24h": _float(first.get("baseVolume")),
                "quote_volume_24h": _float(first.get("quoteVolume")),
                "next_funding_time_ms": _int(first.get("nextFundingTime")),
            }
        )
    elif channel_raw == "trade":
        summary["trade_ids_present"] = sum(
            1
            for row in rows
            if isinstance(row, Mapping) and row.get("tradeId") not in {None, ""}
        )
    return (
        channel,
        instrument,
        _max_int(row.get("ts") for row in rows if isinstance(row, Mapping)) or _int(payload.get("ts")),
        _int(first.get("seq")) or _int(first.get("seqId")),
        summary,
    )


def _depth_summary(bids: Any, asks: Any) -> dict[str, Any]:
    bid_rows = bids if isinstance(bids, list) else []
    ask_rows = asks if isinstance(asks, list) else []
    return {
        "bid_levels": len(bid_rows),
        "ask_levels": len(ask_rows),
        "depth_curve_replay_ready": bool(bid_rows and ask_rows),
        "vwap_target_quote_notionals_usd": [10, 25, 50, 100, 250, 500, 1000],
    }


def _topic_symbol(topic: str) -> str:
    return topic.rsplit(".", 1)[-1] if "." in topic else ""


def _int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def _max_int(values: Any) -> int | None:
    parsed = [item for item in (_int(value) for value in values) if item is not None]
    return max(parsed) if parsed else None


__all__ = ["native_instrument_metadata_envelope", "native_tick_envelope", "native_tick_envelopes"]
