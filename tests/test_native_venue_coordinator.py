from __future__ import annotations

import asyncio
import inspect

import pytest

from hl_observer.collection.coin_universe import clear, coins
from hl_observer.collection.native_venue_coordinator import NativeVenueCoordinator


class _BybitDiscovery:
    def discover_usdt_perpetuals(self):
        return [("BTC", "BTCUSDT"), ("ETH", "ETHUSDT"), ("SOL", "SOLUSDT")]


class _OkxDiscovery:
    def discover_usdt_perpetuals(self):
        return [("BTC", "BTC-USDT-SWAP"), ("ETH", "ETH-USDT-SWAP"), ("XRP", "XRP-USDT-SWAP")]


class _EmptyDiscovery:
    def discover_usdt_perpetuals(self):
        return []


class _OneShotStream:
    def __init__(self, payload):
        self.payload = payload

    async def messages(self, _symbols):
        yield dict(self.payload)


def test_discovery_builds_registry_and_feeds_coin_universe() -> None:
    clear()
    coordinator = NativeVenueCoordinator(
        bybit_client=_BybitDiscovery(),
        okx_client=_OkxDiscovery(),
        gate_client=_EmptyDiscovery(),
        bitget_client=_EmptyDiscovery(),
        stale_after_ms=2_000,
    )
    registry = coordinator.discover(now_s=100.0)

    assert registry["BTC"] == {"bybit": "BTCUSDT", "okx": "BTC-USDT-SWAP"}
    assert registry["ETH"] == {"bybit": "ETHUSDT", "okx": "ETH-USDT-SWAP"}
    assert registry["SOL"] == {"bybit": "SOLUSDT"}
    assert registry["XRP"] == {"okx": "XRP-USDT-SWAP"}
    assert set(coins(limit=10, now_s=100.0)) == {"BTC", "ETH", "SOL", "XRP"}


def test_routes_bybit_okx_and_existing_bbo_into_one_store() -> None:
    coordinator = NativeVenueCoordinator(stale_after_ms=2_000)

    coordinator.ingest_external_bbo(
        venue="hyperliquid",
        coin="BTC",
        exchange_symbol="BTC",
        bid=100.0,
        ask=100.1,
        exchange_ts_ms=1_000,
        receive_ts_ms=1_010,
        now_ms=1_020,
    )
    coordinator.ingest_external_bbo(
        venue="binance",
        coin="BTC",
        exchange_symbol="BTCUSDT",
        bid=100.2,
        ask=100.3,
        exchange_ts_ms=1_000,
        receive_ts_ms=1_010,
        now_ms=1_020,
    )

    coordinator.ingest_bybit(
        {
            "type": "snapshot",
            "ts": 1_000,
            "data": {
                "s": "BTCUSDT",
                "b": [["100.4", "2"]],
                "a": [["100.5", "2"]],
                "u": 1,
                "seq": 1,
            },
        },
        receive_ts_ms=1_010,
        now_ms=1_020,
    )
    coordinator.ingest_okx(
        {
            "arg": {"channel": "books5", "instId": "BTC-USDT-SWAP"},
            "data": [
                {
                    "ts": "1000",
                    "seqId": 1,
                    "prevSeqId": -1,
                    "bids": [["100.6", "2", "0", "1"]],
                    "asks": [["100.7", "2", "0", "1"]],
                }
            ],
        },
        receive_ts_ms=1_010,
        now_ms=1_020,
    )

    assert coordinator.candidate_coins(now_ms=1_100, min_venues=2) == ["BTC"]
    assert set(coordinator.store.venue_pairs("BTC", now_ms=1_100)) == {
        ("binance", "bybit"),
        ("binance", "hyperliquid"),
        ("binance", "okx"),
        ("bybit", "hyperliquid"),
        ("bybit", "okx"),
        ("hyperliquid", "okx"),
    }
    assert len(coordinator.lead_lag_rows("BTC", now_ms=1_100)) == 4
    discrepancies = coordinator.cross_venue_rows("BTC", now_ms=1_100)
    assert len(discrepancies) == 1
    assert discrepancies[0].coin == "BTC"
    assert discrepancies[0].source_achat == "hyperliquid"
    assert discrepancies[0].source_vente == "okx"


def test_stale_venue_is_excluded_fail_closed() -> None:
    coordinator = NativeVenueCoordinator(stale_after_ms=100)
    coordinator.ingest_external_bbo(
        venue="bybit",
        coin="ETH",
        exchange_symbol="ETHUSDT",
        bid=10.0,
        ask=10.1,
        exchange_ts_ms=1_000,
        receive_ts_ms=1_000,
        now_ms=1_000,
    )
    coordinator.ingest_external_bbo(
        venue="okx",
        coin="ETH",
        exchange_symbol="ETH-USDT-SWAP",
        bid=10.2,
        ask=10.3,
        exchange_ts_ms=1_000,
        receive_ts_ms=1_000,
        now_ms=1_000,
    )

    assert coordinator.candidate_coins(now_ms=1_500, min_venues=2) == []
    assert coordinator.cross_venue_rows("ETH", now_ms=1_500) == []


def test_cross_venue_rejects_unsynchronized_executable_legs() -> None:
    coordinator = NativeVenueCoordinator(stale_after_ms=2_000)
    coordinator.ingest_external_bbo(
        venue="hyperliquid",
        coin="BTC",
        exchange_symbol="BTC",
        bid=99.9,
        ask=100.0,
        exchange_ts_ms=1_000,
        receive_ts_ms=1_000,
        now_ms=1_400,
    )
    coordinator.ingest_external_bbo(
        venue="binance",
        coin="BTC",
        exchange_symbol="BTCUSDT",
        bid=101.0,
        ask=101.1,
        exchange_ts_ms=1_390,
        receive_ts_ms=1_400,
        now_ms=1_400,
    )

    assert coordinator.cross_venue_rows(
        "BTC",
        now_ms=1_400,
        max_receive_skew_ms=250,
    ) == []


def test_cross_venue_can_require_real_l2() -> None:
    coordinator = NativeVenueCoordinator(stale_after_ms=2_000)
    coordinator.ingest_external_bbo(
        venue="hyperliquid",
        coin="ETH",
        exchange_symbol="ETH",
        bid=99.9,
        ask=100.0,
        exchange_ts_ms=1_000,
        receive_ts_ms=1_010,
        now_ms=1_020,
    )
    coordinator.ingest_external_bbo(
        venue="binance",
        coin="ETH",
        exchange_symbol="ETHUSDT",
        bid=101.0,
        ask=101.1,
        exchange_ts_ms=1_000,
        receive_ts_ms=1_010,
        now_ms=1_020,
    )

    assert coordinator.cross_venue_rows(
        "ETH",
        now_ms=1_020,
        require_l2=True,
    ) == []


def test_symbol_shards_are_disjoint_and_preserve_ranked_coverage() -> None:
    left = NativeVenueCoordinator(
        bybit_client=_BybitDiscovery(),
        okx_client=_EmptyDiscovery(),
        gate_client=_EmptyDiscovery(),
        bitget_client=_EmptyDiscovery(),
        max_symbols_per_venue=3,
        symbol_shard_count=2,
        symbol_shard_index=0,
        ccxt_snapshot_path=None,
    )
    right = NativeVenueCoordinator(
        bybit_client=_BybitDiscovery(),
        okx_client=_EmptyDiscovery(),
        gate_client=_EmptyDiscovery(),
        bitget_client=_EmptyDiscovery(),
        max_symbols_per_venue=3,
        symbol_shard_count=2,
        symbol_shard_index=1,
        ccxt_snapshot_path=None,
    )
    left.discover(now_s=100.0)
    right.discover(now_s=100.0)

    left_symbols = left.symbols_for("bybit")
    right_symbols = right.symbols_for("bybit")
    assert set(left_symbols).isdisjoint(right_symbols)
    assert set(left_symbols) | set(right_symbols) == {"BTCUSDT", "ETHUSDT", "SOLUSDT"}
    assert len(left_symbols) == 2
    assert len(right_symbols) == 1


def test_invalid_symbol_shard_index_is_rejected() -> None:
    import pytest

    with pytest.raises(ValueError):
        NativeVenueCoordinator(
            symbol_shard_count=2,
            symbol_shard_index=2,
            ccxt_snapshot_path=None,
        )


class _MutableBybitDiscovery:
    def __init__(self) -> None:
        self.rows = [("BTC", "BTCUSDT")]
        self.message_calls: list[tuple[str, ...]] = []

    def discover_usdt_perpetuals(self):
        return list(self.rows)

    async def messages(self, symbols):
        self.message_calls.append(tuple(symbols))
        while True:
            await asyncio.sleep(3600)
            yield {}


def test_discovery_refresh_detects_new_listing_without_restart() -> None:
    async def scenario() -> None:
        client = _MutableBybitDiscovery()
        coordinator = NativeVenueCoordinator(
            bybit_client=client,
            okx_client=_EmptyDiscovery(),
            gate_client=_EmptyDiscovery(),
            bitget_client=_EmptyDiscovery(),
        )
        coordinator.discover(now_s=100.0)
        assert "ETH" not in coordinator.registry

        client.rows.append(("ETH", "ETHUSDT"))
        coordinator.discovery_refresh_interval_s = 0.01
        task = asyncio.create_task(coordinator.run_discovery_refresh())
        try:
            # Wait for the published health counters too: discovery can
            # update the registry just before counting a completed refresh.
            async with asyncio.timeout(2.0):
                while (
                    "ETH" not in coordinator.registry
                    or coordinator.health(now_ms=100_000)["universe_changes"] < 1
                ):
                    await asyncio.sleep(0.01)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        assert coordinator.registry["ETH"]["bybit"] == "ETHUSDT"
        health = coordinator.health(now_ms=100_000)
        assert health["discovery_refreshes"] >= 1
        assert health["universe_changes"] >= 1

    asyncio.run(scenario())


def test_venue_session_recycles_and_re_reads_symbol_universe() -> None:
    async def scenario() -> None:
        client = _MutableBybitDiscovery()
        coordinator = NativeVenueCoordinator(
            bybit_client=client,
            okx_client=_EmptyDiscovery(),
            gate_client=_EmptyDiscovery(),
            bitget_client=_EmptyDiscovery(),
        )
        coordinator.discover(now_s=100.0)
        coordinator.venue_session_s = 0.01

        await coordinator.run_bybit()
        assert client.message_calls[-1] == ("BTCUSDT",)

        client.rows.append(("ETH", "ETHUSDT"))
        coordinator.discover(now_s=101.0)
        await coordinator.run_bybit()
        assert set(client.message_calls[-1]) == {"BTCUSDT", "ETHUSDT"}

    asyncio.run(scenario())


class _MetadataBybitDiscovery:
    last_instrument_metadata = [
        {
            "symbol": "BTCUSDT",
            "status": "Trading",
            "priceFilter": {"tickSize": "0.1"},
            "lotSizeFilter": {"qtyStep": "0.001", "minOrderQty": "0.001"},
        }
    ]

    def discover_usdt_perpetuals(self):
        return [("BTC", "BTCUSDT")]

    def server_time_ms(self):
        return 1_700_000_000_000


class _CaptureWriter:
    def __init__(self) -> None:
        self.rows = []

    def append(self, envelope):
        self.rows.append(envelope)
        return 1


def test_discovery_persists_bybit_instrument_rules() -> None:
    writer = _CaptureWriter()
    coordinator = NativeVenueCoordinator(
        bybit_client=_MetadataBybitDiscovery(),
        okx_client=_EmptyDiscovery(),
        gate_client=_EmptyDiscovery(),
        bitget_client=_EmptyDiscovery(),
        tick_writer=writer,
    )
    coordinator.discover(now_s=100.0)
    assert len(writer.rows) == 1
    row = writer.rows[0].as_record(written_ts_ms=1_700_000_000_100)
    assert row["source_id"] == "bybit_public_rest"
    assert row["channel"] == "instrument_metadata"
    assert row["instrument"] == "BTCUSDT"
    assert row["parsed_summary"]["tick_size"] == "0.1"


def test_cross_venue_economic_rows_charge_actual_venue_fees() -> None:
    from hl_observer.collection.native_venue_market import MarketLevel

    coordinator = NativeVenueCoordinator(stale_after_ms=2_000)
    for venue, bid, ask in (
        ("hyperliquid", 99.9, 100.0),
        ("okx", 101.5, 101.6),
    ):
        coordinator.ingest_external_bbo(
            venue=venue,
            coin="BTC",
            exchange_symbol="BTC",
            bid=bid,
            ask=ask,
            exchange_ts_ms=1_000,
            receive_ts_ms=1_010,
            now_ms=1_020,
            bids=(MarketLevel(bid, 10.0),),
            asks=(MarketLevel(ask, 10.0),),
        )
    rows = coordinator.cross_venue_economic_rows(
        "BTC",
        now_ms=1_020,
        notional_usd=100.0,
    )
    assert len(rows) == 1
    assert rows[0]["buy_venue"] == "hyperliquid"
    assert rows[0]["sell_venue"] == "okx"
    assert rows[0]["taker_taker_round_trip_fee_floor_bps"] == 19.0


class _MetadataGateDiscovery:
    last_instrument_metadata = [
        {
            "name": "BTC_USDT",
            "order_price_round": "0.1",
            "quanto_multiplier": "0.001",
            "order_size_min": "1",
        }
    ]

    def discover_usdt_perpetuals(self):
        return [("BTC", "BTC_USDT")]


class _MetadataBitgetDiscovery:
    last_instrument_metadata = [
        {
            "symbol": "ETHUSDT",
            "priceEndStep": "1",
            "sizeMultiplier": "0.001",
            "minTradeNum": "0.001",
            "minTradeUSDT": "5",
        }
    ]

    def discover_usdt_perpetuals(self):
        return [("ETH", "ETHUSDT")]


def test_discovery_persists_gate_and_bitget_instrument_rules() -> None:
    writer = _CaptureWriter()
    coordinator = NativeVenueCoordinator(
        bybit_client=_EmptyDiscovery(),
        okx_client=_EmptyDiscovery(),
        gate_client=_MetadataGateDiscovery(),
        bitget_client=_MetadataBitgetDiscovery(),
        tick_writer=writer,
    )
    coordinator.discover(now_s=100.0)
    rows = [row.as_record(written_ts_ms=1_700_000_000_100) for row in writer.rows]
    assert {(row["source_id"], row["instrument"]) for row in rows} == {
        ("gate_public_rest", "BTC_USDT"),
        ("bitget_public_rest", "ETHUSDT"),
    }


class _BrokenBybitDiscovery:
    last_ws_error = "InvalidStatus: HTTP 403"

    def discover_usdt_perpetuals(self):
        raise RuntimeError("HTTP 403 region/rate restriction")


def test_discovery_failure_is_visible_in_health_instead_of_silent() -> None:
    coordinator = NativeVenueCoordinator(
        bybit_client=_BrokenBybitDiscovery(),
        okx_client=_EmptyDiscovery(),
        gate_client=_EmptyDiscovery(),
        bitget_client=_EmptyDiscovery(),
        ccxt_snapshot_path=None,
    )

    assert coordinator.discover(now_s=100.0) == {}
    health = coordinator.health(now_ms=100_000)
    assert "HTTP 403" in health["discovery_errors"]["bybit"]
    assert "HTTP 403" in health["transport_errors"]["bybit"]

def test_bybit_rest_failure_uses_ws_only_candidates_without_claiming_registry() -> None:
    coordinator = NativeVenueCoordinator(
        bybit_client=_BrokenBybitDiscovery(),
        okx_client=_OkxDiscovery(),
        gate_client=_EmptyDiscovery(),
        bitget_client=_EmptyDiscovery(),
        max_symbols_per_venue=2,
        ccxt_snapshot_path=None,
    )

    registry = coordinator.discover(now_s=100.0)
    assert "bybit" not in registry["BTC"]
    assert "bybit" not in registry["ETH"]
    assert coordinator.symbols_for("bybit") == ["BTCUSDT", "ETHUSDT"]
    health = coordinator.health(now_ms=100_000)
    assert health["ws_fallback_symbols"]["bybit"] == ["BTCUSDT", "ETHUSDT"]

class _ClockSample:
    def as_dict(self):
        return {
            "venue": "bybit",
            "server_ts_ms": 1005,
            "send_wall_ts_ms": 1000,
            "receive_wall_ts_ms": 1010,
            "rtt_ms": 10.0,
            "offset_ms": 0.0,
            "uncertainty_ms": 5.0,
        }


class _BybitWsClock:
    last_clock_source = "websocket_public_ping:stream.bybit.com:option"

    def measure_clock_sync(self):
        return _ClockSample()


def test_clock_sync_preserves_client_measurement_source() -> None:
    coordinator = NativeVenueCoordinator(
        bybit_client=_BybitWsClock(),
        okx_client=_EmptyDiscovery(),
        gate_client=_EmptyDiscovery(),
        bitget_client=_EmptyDiscovery(),
        ccxt_snapshot_path=None,
    )
    rows = coordinator.refresh_clock_sync()
    assert rows["bybit"]["status"] == "OK"
    assert rows["bybit"]["source"] == "websocket_public_ping:stream.bybit.com:option"
    assert rows["bybit"]["rtt_ms"] == 10.0
    enriched = coordinator._with_clock_sync({"topic": "x"}, "bybit")
    assert enriched["_alina_transport"]["clock_probe_server_ts_ms"] == 1005
    assert enriched["_alina_transport"]["clock_uncertainty_ms"] == 5.0




def test_gate_trade_event_cannot_mutate_replay_depth() -> None:
    coordinator = NativeVenueCoordinator(
        bybit_client=_EmptyDiscovery(),
        okx_client=_EmptyDiscovery(),
        gate_client=_EmptyDiscovery(),
        bitget_client=_EmptyDiscovery(),
        ccxt_snapshot_path=None,
    )
    trade = {
        "channel": "futures.trades", "event": "update",
        "result": {"contract": "BTC_USDT", "id": 1,
                   "price": "100", "size": "2"},
    }
    assert coordinator.ingest_gate(trade, receive_ts_ms=1000, now_ms=1000) is None
    assert coordinator._gate_states["BTC_USDT"].sequence is None
    assert not coordinator._gate_states["BTC_USDT"].bids
    assert not coordinator._gate_states["BTC_USDT"].asks




def test_gate_rest_anchor_replays_sequenced_ws_delta() -> None:
    from hl_observer.collection.tick_dataset import TickEnvelope
    from hl_observer.realtime.feed_quality import FeedEventKind

    class Writer:
        def __init__(self):
            self.rows = []
        def append(self, row):
            self.rows.append(row)

    class Gate:
        def bootstrap_envelopes(self, contracts, *, timeout_s):
            assert tuple(contracts) == ("BTC_USDT",)
            return [TickEnvelope(
                source_id="gate_public_rest",
                channel="l2Book",
                instrument="BTC_USDT",
                event_kind=FeedEventKind.SNAPSHOT,
                raw_payload={
                    "id": 41, "current": 1700000000000,
                    "bids": [["100", "2"]], "asks": [["101", "3"]],
                },
                received_ts_ms=1700000000010,
                exchange_ts_ms=1700000000000,
                sequence=41,
                provenance={"transport": "https", "access": "read_only"},
            )]

        async def messages(self, contracts):
            assert tuple(contracts) == ("BTC_USDT",)
            for _ in range(500):
                state = coordinator._gate_states.get("BTC_USDT")
                if state is not None and state.sequence == 41:
                    # The REST snapshot is not a verified WS sequence bridge.
                    assert state.quality == "UNMEASURABLE"
                    assert state.reason == "REST_BASE_AWAITING_WS_SEQUENCE_BRIDGE"
                    assert state.rest_anchor_pending
                    break
                await asyncio.sleep(0.001)
            else:
                raise AssertionError("REST bootstrap was never wired to Gate WS")
            yield {
                "channel": "futures.order_book_update",
                "event": "update",
                "result": {
                    "contract": "BTC_USDT", "t": 1700000000020,
                    "U": 42, "u": 42,
                    "b": [["100.5", "1"]], "a": [],
                },
            }

    writer = Writer()
    coordinator = NativeVenueCoordinator(
        gate_client=Gate(), tick_writer=writer, ccxt_snapshot_path=None,
    )
    coordinator.registry = {"BTC": {"gate": "BTC_USDT"}}
    asyncio.run(asyncio.wait_for(coordinator.run_gate(), timeout=5))
    assert writer.rows[0].source_id == "gate_public_rest"
    state = coordinator._gate_states["BTC_USDT"]
    assert state.sequence == 42
    assert state.bids[100.5] == 1.0 and state.asks[101.0] == 3.0
    assert state.gap_count == 0
    assert state.quality == "EXPLOITABLE"
    assert not state.rest_anchor_pending


def test_gate_replays_ws_deltas_buffered_before_rest_response() -> None:
    from threading import Event

    from hl_observer.collection.tick_dataset import TickEnvelope
    from hl_observer.realtime.feed_quality import FeedEventKind

    ws_arrived = Event()

    class Gate:
        def bootstrap_envelopes(self, contracts, *, timeout_s):
            assert tuple(contracts) == ("BTC_USDT",)
            assert ws_arrived.wait(2), "REST returned before the WS delta arrived"
            return [TickEnvelope(
                source_id="gate_public_rest", channel="l2Book",
                instrument="BTC_USDT", event_kind=FeedEventKind.SNAPSHOT,
                raw_payload={"id": 41, "bids": [["100", "2"]],
                             "asks": [["101", "2"]]},
                received_ts_ms=1700000000010,
                exchange_ts_ms=1700000000000,
                sequence=41,
                provenance={"transport": "https", "access": "read_only"},
            )]

        async def messages(self, contracts):
            assert tuple(contracts) == ("BTC_USDT",)
            # This arrives while the official REST request is still pending.
            yield {"channel": "futures.order_book_update", "event": "update",
                   "result": {"s": "BTC_USDT", "t": 1700000000020,
                              "U": 42, "u": 42,
                              "b": [["100.5", "1"]], "a": []}}
            ws_arrived.set()
            for _ in range(500):
                state = coordinator._gate_states.get("BTC_USDT")
                if state and state.sequence == 42 and state.quality == "EXPLOITABLE":
                    break
                await asyncio.sleep(0.002)
            else:
                raise AssertionError("Buffered WS delta was never bridged to REST")

    coordinator = NativeVenueCoordinator(gate_client=Gate(), ccxt_snapshot_path=None)
    coordinator.registry = {"BTC": {"gate": "BTC_USDT"}}
    asyncio.run(asyncio.wait_for(coordinator.run_gate(), timeout=5))
    state = coordinator._gate_states["BTC_USDT"]
    assert state.sequence == 42 and state.quality == "EXPLOITABLE"
    assert state.bids[100.5] == 1.0 and not state.rest_anchor_pending


def test_gate_gap_recovers_from_new_rest_base_without_pausing_ws() -> None:
    from hl_observer.collection.tick_dataset import TickEnvelope
    from hl_observer.realtime.feed_quality import FeedEventKind

    class Gate:
        def __init__(self):
            self.calls = 0

        def bootstrap_envelopes(self, contracts, *, timeout_s):
            self.calls += 1
            base_id = 41 if self.calls == 1 else 43
            return [TickEnvelope(
                source_id="gate_public_rest", channel="l2Book",
                instrument="BTC_USDT", event_kind=FeedEventKind.SNAPSHOT,
                raw_payload={"id": base_id, "bids": [["100", "2"]],
                             "asks": [["101", "2"]]},
                received_ts_ms=1700000000010 + self.calls,
                exchange_ts_ms=1700000000000 + self.calls,
                sequence=base_id,
                provenance={"transport": "https", "access": "read_only"},
            )]

        async def messages(self, _contracts):
            async def await_book(expected):
                for _ in range(500):
                    state = coordinator._gate_states.get("BTC_USDT")
                    if state is not None and state.sequence == expected:
                        return state
                    await asyncio.sleep(0.002)
                raise AssertionError(f"Gate REST base {expected} not collected")

            first = await await_book(41)
            assert first.rest_anchor_pending
            yield {"channel": "futures.order_book_update", "event": "update",
                   "result": {"s": "BTC_USDT", "t": 1700000000020,
                              "U": 42, "u": 42, "b": [], "a": []}}
            yield {"channel": "futures.order_book_update", "event": "update",
                   "result": {"s": "BTC_USDT", "t": 1700000000030,
                              "U": 44, "u": 44, "b": [], "a": []}}
            # The missing id 43 must first DESYNC. A new official REST
            # base id 43 can then bridge the buffered WS frame 44 without
            # waiting for another websocket message.
            second = await await_book(44)
            assert gate.calls == 2
            assert second.quality == "EXPLOITABLE"
            assert not second.rest_anchor_pending
            assert second.gap_count == 1
            yield {"channel": "futures.order_book_update", "event": "update",
                   "result": {"s": "BTC_USDT", "t": 1700000000040,
                              "U": 45, "u": 45,
                              "b": [["100.5", "1"]], "a": []}}

    gate = Gate()
    coordinator = NativeVenueCoordinator(gate_client=gate, ccxt_snapshot_path=None)
    coordinator.gate_rest_retry_s = 0.0  # Deterministic immediate retry in test only.
    coordinator.registry = {"BTC": {"gate": "BTC_USDT"}}
    asyncio.run(asyncio.wait_for(coordinator.run_gate(), timeout=5))
    state = coordinator._gate_states["BTC_USDT"]
    assert gate.calls == 2
    assert state.sequence == 45 and state.quality == "EXPLOITABLE"
    assert state.bids[100.5] == 1.0
    assert not state.rest_anchor_pending
    assert state.gap_count == 1  # Gap evidence is never erased by re-anchor.


def test_gate_and_bitget_streams_apply_clock_sync_before_ingest() -> None:
    gate_client = _OneShotStream({"channel": "futures.trades", "result": []})
    bitget_client = _OneShotStream(
        {"arg": {"channel": "trade", "instId": "BTCUSDT"}, "data": []}
    )
    coordinator = NativeVenueCoordinator(
        bybit_client=_EmptyDiscovery(),
        okx_client=_EmptyDiscovery(),
        gate_client=gate_client,
        bitget_client=bitget_client,
        ccxt_snapshot_path=None,
    )
    coordinator.registry = {
        "BTC": {"gate": "BTC_USDT", "bitget": "BTCUSDT"},
    }
    coordinator._clock_sync = {
        "gate": {"status": "OK", "offset_ms": 7.0, "rtt_ms": 2.0},
        "bitget": {"status": "OK", "offset_ms": -3.0, "rtt_ms": 4.0},
    }
    seen = {}

    def capture_gate(payload, **_kwargs):
        seen["gate"] = dict(payload)
        return None

    def capture_bitget(payload, **_kwargs):
        seen["bitget"] = dict(payload)
        return None

    coordinator.ingest_gate = capture_gate
    coordinator.ingest_bitget = capture_bitget

    async def scenario() -> None:
        await coordinator.run_gate()
        await coordinator.run_bitget()

    asyncio.run(scenario())

    assert seen["gate"]["_alina_transport"]["clock_offset_ms"] == 7.0
    assert seen["gate"]["_alina_transport"]["clock_probe_rtt_ms"] == 2.0
    assert seen["bitget"]["_alina_transport"]["clock_offset_ms"] == -3.0
    assert seen["bitget"]["_alina_transport"]["clock_probe_rtt_ms"] == 4.0


def test_hot_venue_streams_yield_to_health_tasks_without_dropping_frames() -> None:
    class BurstStream:
        def __init__(self, payload, total: int = 512) -> None:
            self.payload = payload
            self.total = total
            self.yielded = 0

        async def messages(self, _symbols):
            for _ in range(self.total):
                self.yielded += 1
                yield self.payload

    async def scenario() -> None:
        streams = {
            "bybit": BurstStream({"topic": "orderbook.50.BTCUSDT"}),
            "okx": BurstStream({"arg": {"channel": "books5", "instId": "BTC-USDT-SWAP"}}),
            "gate": BurstStream({
                "channel": "futures.trades",
                "event": "update",
                "result": {"contract": "BTC_USDT"},
            }),
            "bitget": BurstStream({"arg": {"channel": "trade", "instId": "BTCUSDT"}}),
        }
        coordinator = NativeVenueCoordinator(
            bybit_client=streams["bybit"],
            okx_client=streams["okx"],
            gate_client=streams["gate"],
            bitget_client=streams["bitget"],
            ccxt_snapshot_path=None,
        )
        coordinator.registry = {
            "BTC": {
                "bybit": "BTCUSDT",
                "okx": "BTC-USDT-SWAP",
                "gate": "BTC_USDT",
                "bitget": "BTCUSDT",
            },
        }
        coordinator._with_clock_sync = lambda payload, _venue: payload
        ingested = {venue: 0 for venue in streams}
        for venue in streams:
            def record(_payload, *, _venue=venue, **_kwargs):
                ingested[_venue] += 1

            setattr(coordinator, f"ingest_{venue}", record)

        async def check_stream(venue: str, stream: BurstStream) -> None:
            finished = asyncio.Event()
            observed_midstream = [False]

            async def collect() -> None:
                await getattr(coordinator, f"run_{venue}")()
                finished.set()

            async def health_probe() -> None:
                while not finished.is_set():
                    if 0 < stream.yielded < stream.total:
                        observed_midstream[0] = True
                    await asyncio.sleep(0)

            collector_task = asyncio.create_task(collect())
            probe_task = asyncio.create_task(health_probe())
            await collector_task
            await probe_task

            assert observed_midstream[0], f"{venue} hot stream starved health task"
            assert ingested[venue] == stream.total

        for venue, stream in streams.items():
            await check_stream(venue, stream)

    asyncio.run(scenario())


def test_venue_sessions_end_on_staggered_clock_phases() -> None:
    """11/12/2026 22:46 — mesuré en direct : les quatre places renouvelaient leur connexion à la même seconde ;
    ~1 000 partitions fermaient alors leur morceau ensemble et l'écrivain restait occupé 50 à 80 s (30 à 57 % des
    ticks de cette minute jetés). Chaque place finit désormais sa session à son propre quart de la période."""
    coordinator = NativeVenueCoordinator(
        bybit_client=_EmptyDiscovery(),
        okx_client=_EmptyDiscovery(),
        gate_client=_EmptyDiscovery(),
        bitget_client=_EmptyDiscovery(),
    )
    periode = coordinator.venue_session_s
    phases_par_place: dict[str, set[float]] = {}
    for maintenant in (1_797_000_000.0, 1_797_000_074.99, 1_797_000_123.4, 1_797_000_299.9):
        fins = []
        for place in ("bybit", "okx", "gate", "bitget"):
            duree = coordinator._duree_de_session_s(place, now_s=maintenant)
            assert periode * 0.1 <= duree < periode * 1.1
            fin = (maintenant + duree) % periode
            fins.append(fin)
            phases_par_place.setdefault(place, set()).add(round(fin, 6))
        phases = sorted(fins)
        ecarts = [b - a for a, b in zip(phases, phases[1:], strict=False)] + [phases[0] + periode - phases[-1]]
        assert ecarts == pytest.approx([periode / 4] * 4)
    assert all(len(phases) == 1 for phases in phases_par_place.values())   # une place garde toujours sa phase


def test_every_venue_session_uses_the_staggered_duration() -> None:
    async def scenario() -> None:
        client = _MutableBybitDiscovery()
        coordinator = NativeVenueCoordinator(
            bybit_client=client,
            okx_client=_EmptyDiscovery(),
            gate_client=_EmptyDiscovery(),
            bitget_client=_EmptyDiscovery(),
        )
        coordinator.discover(now_s=100.0)
        coordinator._duree_de_session_s = lambda place, now_s=None: 0.01
        await asyncio.wait_for(coordinator.run_bybit(), timeout=5)    # venue_session_s seul : 5 minutes

    asyncio.run(scenario())
    source = inspect.getsource(NativeVenueCoordinator)
    assert "asyncio.timeout(self.venue_session_s)" not in source
    for place in ("bybit", "okx", "gate", "bitget"):
        assert source.count(f'asyncio.timeout(self._duree_de_session_s("{place}"))') == 1
