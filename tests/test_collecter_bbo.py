"""COLLECTEUR BBO RAPIDE HL↔Binance (chantier ARB, 23/07). On prouve le CŒUR qui a manqué au détecteur
d'arb invalide : mapping EXACT des contrats (refus si non mappable), parsers, rejet des quotes PÉRIMÉES,
synchronisation, et mesure de lead-lag. Aucun réseau réel : la boucle WS n'est pas testée ici (I/O)."""
from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

RACINE = Path(__file__).resolve().parents[1]


def _mod():
    spec = importlib.util.spec_from_file_location("bbo", RACINE / "tools" / "collecter_bbo.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _queued_envelope(payload, *, channel="trades", instrument="BTC"):
    return SimpleNamespace(
        raw_payload=payload,
        provenance={"access": "read_only"},
        parsed_summary={},
        channel=channel,
        instrument=instrument,
    )


def test_bbo_diagnostic_interval_uses_monotonic_elapsed_time():
    m = _mod()
    assert m._interval_due(1_000_000_000, 0, 1.0)
    assert not m._interval_due(1_999_999_999, 1_000_000_000, 1.0)
    assert m._interval_due(2_000_000_000, 1_000_000_000, 1.0)


def test_bbo_raw_queue_bounds_retained_bytes_and_keeps_newest_events():
    m = _mod()
    queue = m.BoundedTickEnvelopeQueue(max_items=10, max_estimated_bytes=12_000)
    dropped = []
    events = [_queued_envelope(f'{{"trade":{index},"pad":"' + "x" * 4_000 + '"}')
              for index in range(3)]

    for event in events:
        queue.append(event, on_drop=dropped.append)

    assert dropped == events[:2]
    assert len(queue) == 1
    assert queue.estimated_bytes <= queue.max_estimated_bytes
    assert queue.pop_batch(max_items=10, max_estimated_bytes=12_000) == [events[-1]]
    assert queue.estimated_bytes == 0


def test_bbo_raw_queue_rejects_single_event_over_byte_budget():
    m = _mod()
    queue = m.BoundedTickEnvelopeQueue(max_items=10, max_estimated_bytes=5_000)
    dropped = []
    event = _queued_envelope("x" * 5_000)

    accepted = queue.append(event, on_drop=dropped.append)

    assert not accepted
    assert dropped == [event]
    assert len(queue) == 0
    assert queue.estimated_bytes == 0


def test_bbo_raw_queue_batch_limit_releases_only_the_drained_estimate():
    m = _mod()
    queue = m.BoundedTickEnvelopeQueue(max_items=10, max_estimated_bytes=30_000)
    dropped = []
    events = [_queued_envelope("x" * 1_000), _queued_envelope("y" * 1_000)]
    for event in events:
        queue.append(event, on_drop=dropped.append)
    initial_bytes = queue.estimated_bytes

    batch = queue.pop_batch(max_items=10, max_estimated_bytes=6_000)

    assert batch == [events[0]]
    assert len(queue) == 1
    assert 0 < queue.estimated_bytes < initial_bytes
    assert queue.pop_batch(max_items=10, max_estimated_bytes=6_000) == [events[1]]
    assert queue.estimated_bytes == 0


def test_mapping_exact_refuse_le_non_mappable():
    m = _mod()
    assert m.symbole_binance("ETH") == "ETHUSDT"
    assert m.symbole_binance("kPEPE") == "1000PEPEUSDT"       # k-token -> 1000x Binance
    assert m.symbole_binance("PEPE") == "1000PEPEUSDT"        # exception connue
    assert m.symbole_binance("HYPE") is None                  # pas sur Binance perp -> REFUS
    assert m.symbole_binance("") is None


def test_resolution_hyperliquid_preserve_case_and_reject_unknown():
    m = _mod()
    selected, rejected = m.resoudre_symboles_hyperliquid(
        ["BTC", "KPEPE", "kbonk", "BTC", "DELISTED"],
        ["BTC", "kPEPE", "kBONK"],
    )
    assert selected == ["BTC", "kPEPE", "kBONK"]
    assert rejected == ["DELISTED"]


def test_resolution_uses_exact_name_then_rejects_ambiguous_case_fallback():
    m = _mod()
    selected, rejected = m.resoudre_symboles_hyperliquid(
        ["KPEPE", "kPEPE", "Kpepe"], ["kPEPE", "KPEPE"]
    )

    assert selected == ["KPEPE", "kPEPE"]
    assert rejected == ["KPEPE"]


def test_hyperliquid_collection_plan_uses_native_symbols_for_subscriptions_and_backfill():
    m = _mod()
    coins, subscriptions = m._planifier_abonnements_hyperliquid(
        ["BTC", " kPEPE ", "BTC", "", "KPEPE"]
    )

    assert coins == ["BTC", "kPEPE", "KPEPE"]
    assert len(subscriptions) == 12
    assert subscriptions[:4] == [
        {"method": "subscribe", "subscription": {"type": channel, "coin": "BTC"}}
        for channel in ("bbo", "l2Book", "trades", "activeAssetCtx")
    ]
    assert [item["subscription"]["coin"] for item in subscriptions[4:8]] == [
        "kPEPE", "kPEPE", "kPEPE", "kPEPE"
    ]
    # The returned native coin list is also passed to the funding history loader.
    assert coins[1:] == ["kPEPE", "KPEPE"]


def test_hyperliquid_metadata_keeps_case_distinct_symbols():
    m = _mod()

    assert m.extraire_symboles_hyperliquid(
        {"universe": [{"name": "kPEPE"}, {"name": "KPEPE"}, {"name": "kPEPE"}]}
    ) == ["kPEPE", "KPEPE"]


def test_meta_hyperliquid_uses_read_only_post(monkeypatch):
    m = _mod()
    captured = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            payload = {"universe": [{"name": "BTC"}, {"name": "kPEPE"}]}
            return json.dumps(payload).encode("utf-8")

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    assert m.charger_symboles_hyperliquid(timeout=3.0) == ["BTC", "kPEPE"]
    assert captured == {
        "url": m.INFO_HL,
        "method": "POST",
        "payload": {"type": "meta"},
        "timeout": 3.0,
    }


def test_parser_bbo_hl():
    m = _mod()
    msg = {"channel": "bbo", "data": {"coin": "kPEPE", "time": 111,
           "bbo": [{"px": "3000.0", "sz": "5"}, {"px": "3000.5", "sz": "4"}]}}
    r = m.parser_bbo_hl(msg)
    assert r["coin"] == "kPEPE" and r["bid"] == 3000.0 and r["ask"] == 3000.5 and r["ts_ex"] == 111
    assert m.parser_bbo_hl({"channel": "trades"}) is None     # autre canal -> None


def test_parser_l2_hl_keeps_native_symbol_case():
    m = _mod()
    parsed = m.parser_l2_hl(
        {
            "channel": "l2Book",
            "data": {
                "coin": "kPEPE",
                "time": 111,
                "levels": [[{"px": "0.00001", "sz": "10"}], [{"px": "0.00002", "sz": "10"}]],
            },
        }
    )

    assert parsed is not None and parsed["coin"] == "kPEPE"


def test_binance_ws_candidates_include_documented_mainnet_failover():
    m = _mod()
    assert m.BINANCE_PUBLIC_WS_CANDIDATES == (
        "wss://fstream.binance.com/public/stream",
    )
    assert m.BINANCE_MARKET_WS_CANDIDATES == (
        "wss://fstream.binance.com/market/stream",
    )
    assert all("binancefuture.com" not in endpoint for endpoint in (
        *m.BINANCE_PUBLIC_WS_CANDIDATES,
        *m.BINANCE_MARKET_WS_CANDIDATES,
    ))
    assert m.BINANCE_PUBLIC_WS_CANDIDATES[0] == m.WS_BINANCE_PUBLIC
    assert m.BINANCE_MARKET_WS_CANDIDATES[0] == m.WS_BINANCE_MARKET


def test_parser_bookticker_binance():
    m = _mod()
    msg = {"data": {"s": "ETHUSDT", "b": "3000.1", "a": "3000.4", "B": "10", "A": "9", "T": 222}}
    r = m.parser_bookticker_binance(msg)
    assert r["symbol"] == "ETHUSDT" and r["bid"] == 3000.1 and r["ask"] == 3000.4 and r["ts_ex"] == 222
    assert m.parser_bookticker_binance({"x": 1}) is None


def test_collecter_bbo_uses_only_declared_feed_event_kinds():
    source = (RACINE / "tools" / "collecter_bbo.py").read_text(encoding="utf-8")
    enum_source = (RACINE / "src" / "hl_observer" / "realtime" / "feed_quality.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    enum_tree = ast.parse(enum_source)
    enum_class = next(
        node for node in enum_tree.body
        if isinstance(node, ast.ClassDef) and node.name == "FeedEventKind"
    )
    enum_members = {
        target.id
        for node in enum_class.body
        if isinstance(node, (ast.Assign, ast.AnnAssign))
        for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        if isinstance(target, ast.Name)
    }
    used = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "FeedEventKind"
    }
    assert used <= enum_members, f"undeclared FeedEventKind values: {sorted(used - enum_members)}"


def test_binance_bbo_tape_record_preserves_top_of_book_sizes():
    m = _mod()
    quote = {
        "symbol": "BTCUSDT",
        "bid": 100.0,
        "ask": 100.1,
        "bid_sz": 1.25,
        "ask_sz": 2.5,
        "ts_ex": 1234.0,
        "update_id": 42,
    }

    row = m.build_binance_bbo_tape_record(
        quote,
        coin="BTC",
        recu_ns=99,
        recv_wall_ms=1235,
        connection_id="bin-bbo-test",
        sequence=7,
    )

    assert row["venue"] == "BIN"
    assert row["bid_sz"] == 1.25
    assert row["ask_sz"] == 2.5
    assert row["event_id"] == "bin-bbo:BTCUSDT:42"


_NS = 1_000_000_000                                            # 1 s en nanosecondes (horloge monotone)


def test_parser_aggtrade_detecte_le_sens_agressif():
    m = _mod()
    # m=True -> l'acheteur est maker -> l'agressif est le VENDEUR
    assert m.parser_aggtrade_binance({"data": {"e": "aggTrade", "s": "ETHUSDT", "p": "3000.0",
                                                "q": "1.5", "m": True, "T": 42}})["side"] == "SELL"
    assert m.parser_aggtrade_binance({"data": {"e": "aggTrade", "s": "ETHUSDT", "p": "3000", "q": "1",
                                                "m": False, "T": 42}})["side"] == "BUY"
    # 🔴 23/07 : @aggTrade ne pousse RIEN sur fstream ici (prouvé au navigateur) -> on lit @trade
    # (e="trade", meme structure p/q/m/T/s). Le parser doit accepter les deux.
    t = m.parser_aggtrade_binance({"data": {"e": "trade", "s": "BTCUSDT", "p": "65138.4", "q": "0.5",
                                            "m": True, "T": 7}})
    assert t["side"] == "SELL" and t["symbol"] == "BTCUSDT" and t["px"] == 65138.4
    assert m.parser_aggtrade_binance({"data": {"e": "bookTicker"}}) is None    # pas un trade


def test_magasin_rejette_les_quotes_PERIMEES_et_non_synchrones():
    m = _mod()
    mag = m.MagasinBBO()
    hl = {"coin": "ETH", "bid": 3000.0, "ask": 3000.5, "bid_sz": 5, "ask_sz": 4, "ts_ex": 1}
    bn = {"symbol": "ETHUSDT", "bid": 3000.1, "ask": 3000.4, "bid_sz": 5, "ask_sz": 4, "ts_ex": 2, "update_id": 7}
    mag.maj_hl(hl, recu_mono_ns=_NS, recu_wall_ms=1000)
    mag.maj_binance(bn, "ETH", recu_mono_ns=_NS, recu_wall_ms=1000)
    assert mag.snapshot("ETH", now_mono_ns=_NS, ts_wall_ms=1000.0) is not None       # frais + synchrones
    assert mag.snapshot("ETH", now_mono_ns=_NS + _NS, ts_wall_ms=2000.0) is None     # âge 1000 ms > 750 -> périmé
    mag.maj_binance(
        bn,
        "ETH",
        recu_mono_ns=_NS + 400_000_000,
        recu_wall_ms=1400,
    )  # Binance 400 ms après HL
    assert mag.snapshot("ETH", now_mono_ns=_NS + 400_000_000, ts_wall_ms=1400.0) is None  # désync 400 > 250
    assert mag.snapshot("SOL", now_mono_ns=_NS, ts_wall_ms=1000.0) is None            # une jambe manque


def test_snapshot_porte_ecart_ages_timestamps_et_update_id():
    m = _mod()
    mag = m.MagasinBBO()
    mag.maj_hl({"coin": "ETH", "bid": 3001, "ask": 3002, "bid_sz": 5, "ask_sz": 4, "ts_ex": 10},
               recu_mono_ns=_NS, recu_wall_ms=1000, connection_id="hl-1", sequence=3)
    mag.maj_binance({"symbol": "ETHUSDT", "bid": 3000, "ask": 3001, "bid_sz": 5, "ask_sz": 4,
                     "ts_ex": 11, "update_id": 9}, "ETH", recu_mono_ns=_NS,
                    recu_wall_ms=1000, connection_id="bin-1", sequence=4)
    s = mag.snapshot("ETH", now_mono_ns=_NS, ts_wall_ms=1000.0)
    assert s["ecart_mid_bps"] > 0 and s["ts_ex_hl"] == 10 and s["update_id_bin"] == 9
    assert "age_hl_ms" in s and "desync_ms" in s and s["real_execution"] is False
    assert s["recv_wall_hl_ms"] == 1000
    assert s["recv_wall_bin_ms"] == 1000
    assert s["write_wall_ts_ms"] == 1000
    assert s["connection_id_hl"] == "hl-1"
    assert s["sequence_bin"] == 4
    assert s["event_id"].startswith("bbo_pair:ETH:")


def test_snapshot_certifie_les_quatre_cotes_et_la_capacite_minimale():
    m = _mod()
    mag = m.MagasinBBO()
    mag.maj_hl(
        {"coin": "ETH", "bid": 100.0, "ask": 101.0, "bid_sz": 20.0, "ask_sz": 0.5, "ts_ex": 10},
        recu_mono_ns=_NS,
        recu_wall_ms=1000,
    )
    mag.maj_binance(
        {"symbol": "ETHUSDT", "bid": 99.0, "ask": 100.0, "bid_sz": 30.0, "ask_sz": 40.0, "ts_ex": 11},
        "ETH",
        recu_mono_ns=_NS + 10_000_000,
        recu_wall_ms=1010,
    )

    snapshot = mag.snapshot("ETH", now_mono_ns=_NS + 20_000_000, ts_wall_ms=1020.0)

    assert snapshot["atomic_bbo_certified"] is True
    assert snapshot["source_mode"] == m.ATOMIC_BBO_SOURCE_MODE
    assert snapshot["instrument_mapping_exact"] is True
    assert snapshot["binance_symbol"] == "ETHUSDT"
    assert snapshot["hl_ask_sz"] == 0.5
    assert snapshot["minimum_four_side_top_capacity_usd"] == 50.5
    assert snapshot["taille_top_usd"] == 50.5


def test_event_id_change_si_le_monotone_change_dans_la_meme_milliseconde():
    m = _mod()
    mag = m.MagasinBBO()
    hl = {"coin": "ETH", "bid": 100.0, "ask": 101.0, "bid_sz": 2.0, "ask_sz": 2.0, "ts_ex": 10}
    bn = {"symbol": "ETHUSDT", "bid": 99.0, "ask": 100.0, "bid_sz": 2.0, "ask_sz": 2.0, "ts_ex": 11}
    mag.maj_hl(hl, recu_mono_ns=_NS, recu_wall_ms=1000)
    mag.maj_binance(bn, "ETH", recu_mono_ns=_NS, recu_wall_ms=1000)
    first = mag.snapshot("ETH", now_mono_ns=_NS, ts_wall_ms=1000.0)
    mag.maj_binance(bn, "ETH", recu_mono_ns=_NS + 1, recu_wall_ms=1000)
    second = mag.snapshot("ETH", now_mono_ns=_NS + 1, ts_wall_ms=1000.0)
    assert first["event_id"] != second["event_id"]


def test_sceller_shard_compresse_immuable_et_retention_bornee(tmp_path):
    m = _mod()
    tape = tmp_path / "runtime" / "data" / "bbo_tape.jsonl"
    tape.parent.mkdir(parents=True, exist_ok=True)
    tape.write_text("x" * 5000 + "\n", encoding="utf-8")          # > seuil de test
    nom = m.sceller_shard(tmp_path, seuil_octets=1000, max_shards=2)
    assert nom and nom.endswith(".jsonl.gz")
    shards = tmp_path / "runtime" / "data" / "bbo_shards"
    assert list(shards.glob("*.jsonl.gz")) and not list(shards.glob("*.tmp"))  # immuable, pas de temp
    assert tape.read_text(encoding="utf-8") == ""                 # la tape vivante repart a zero
    # trop petite -> pas de shard ; retention FIFO : au-dela de max_shards on purge le plus vieux
    tape.write_text("y" * 20, encoding="utf-8")
    assert m.sceller_shard(tmp_path, seuil_octets=1000) is None
    for _ in range(3):
        tape.write_text("z" * 5000, encoding="utf-8")
        m.sceller_shard(tmp_path, seuil_octets=1000, max_shards=2)
    assert len(list(shards.glob("*.jsonl.gz"))) <= 2              # borne respectee


def test_mesurer_lead_lag_detecte_que_binance_MENE():
    m = _mod()
    # HL suit Binance avec 2 pas (200 ms) de retard : hl_mid[i] = bin_mid[i-2]
    bin_mid = [100.0 + (i % 11) * 0.1 for i in range(60)]
    serie = []
    for i in range(2, 60):
        serie.append((i * 100.0, bin_mid[i - 2], bin_mid[i]))   # (ts, hl_mid=bin décalé, bin_mid)
    c_lead = m.mesurer_lead_lag(serie, lag_ms=200.0)            # au bon lag -> forte corrélation
    assert c_lead is not None and c_lead > 0.5
    assert m.mesurer_lead_lag(serie[:5], lag_ms=200.0) is None  # trop peu de points -> None honnête


def test_parser_active_asset_ctx_hl_preserves_market_context() -> None:
    m = _mod()
    row = m.parser_active_asset_ctx_hl(
        {
            "channel": "activeAssetCtx",
            "data": {
                "coin": "BTC",
                "ctx": {
                    "markPx": "65001.5",
                    "midPx": "65001.0",
                    "oraclePx": "64999.8",
                    "funding": "0.0000125",
                    "openInterest": "1234.5",
                    "premium": "0.00002",
                    "dayNtlVlm": "9876543.21",
                    "prevDayPx": "64000",
                },
            },
        }
    )
    assert row == {
        "coin": "BTC",
        "mark_px": 65001.5,
        "mid_px": 65001.0,
        "oracle_px": 64999.8,
        "funding_rate": 0.0000125,
        "open_interest": 1234.5,
        "premium": 0.00002,
        "day_notional_volume": 9876543.21,
        "prev_day_px": 64000.0,
    }
    assert m.parser_active_asset_ctx_hl({"channel": "bbo", "data": {}}) is None


def test_bbo_bundle_is_fail_closed_at_source_admission() -> None:
    source = (RACINE / "tools" / "collecter_bbo.py").read_text(encoding="utf-8")
    call = source[source.index("await asyncio.to_thread(\n            build_bundle,"):]
    call = call[:call.index("\n        )")]
    assert "replay_admission_only=True" in call


# ---------- trois refus manques sur le detecteur de choc (mesure du 21/11/2026)
def _trade(**ecarts):
    d = {"e": "trade", "s": "BTCUSDT", "p": "65000", "q": "0.5", "m": False, "T": 1_700_000_000_000}
    for clef, valeur in ecarts.items():
        if valeur is _ABSENT:
            d.pop(clef, None)
        else:
            d[clef] = valeur
    return {"data": d}


_ABSENT = object()


def test_un_drapeau_m_absent_n_invente_plus_un_ACHAT():
    """`"side": "SELL" if d.get("m") else "BUY"` affirmait ACHAT quand `m` manquait.

    Or `m` DECIDE qui est l'agresseur : un sens invente retourne le signe du choc, donc
    la mesure de lead-lag qui s'en nourrit. Une absence n'est pas une direction.
    """
    m = _mod()
    assert m.parser_aggtrade_binance(_trade(m=_ABSENT)) is None
    # Les deux sens REELS repondent toujours.
    assert m.parser_aggtrade_binance(_trade(m=True))["side"] == "SELL"
    assert m.parser_aggtrade_binance(_trade(m=False))["side"] == "BUY"


def test_un_horodatage_absent_ne_devient_plus_1970():
    """`float(d.get("T") or 0.0)` datait le trade de 1970 : il trierait AVANT toute
    l'histoire et rendrait n'importe quel calcul de latence absurde."""
    m = _mod()
    assert m.parser_aggtrade_binance(_trade(T=_ABSENT)) is None
    assert m.parser_aggtrade_binance(_trade(T=0)) is None
    assert m.parser_aggtrade_binance(_trade(T=-5)) is None
    assert m.parser_aggtrade_binance(_trade())["ts_ex"] == 1_700_000_000_000.0


def test_une_taille_illisible_ne_fabrique_plus_un_trade_fantome():
    """`_f(d.get("q")) or 0.0` produisait un trade de taille NULLE -- un choc sans volume."""
    m = _mod()
    assert m.parser_aggtrade_binance(_trade(q="n/a")) is None
    assert m.parser_aggtrade_binance(_trade(q="0")) is None
    assert m.parser_aggtrade_binance(_trade(q="0.5"))["sz"] == 0.5


def test_un_symbole_vide_est_refuse():
    m = _mod()
    assert m.parser_aggtrade_binance(_trade(s="")) is None


def test_index_des_partitions_espace_a_30_s_au_moins():
    """12/12/2026 22:45 : les fils d'écriture du BBO restaient bloqués à ouvrir l'index de partition, réécrit
    toutes les 5 s pour 123 partitions (42 Mo en tout, 1,4 Mo pour un carnet Binance). L'index est de toute façon
    réécrit à chaque fermeture de morceau et le fichier en cours garde le même chemin : 30 s ne retarde que des
    compteurs, jamais une donnée."""
    m = _mod()
    assert m.INTERVALLE_INDEX_PARTITION_S >= 30.0
    source = (RACINE / "tools" / "collecter_bbo.py").read_text(encoding="utf-8")
    assert "manifest_interval_s=INTERVALLE_INDEX_PARTITION_S" in source


def test_la_boucle_principale_ne_touche_plus_le_disque_en_direct():
    """13/12/2026 : piles du collecteur vivant (00:54-00:57) : le fil principal restait jusqu'à 20 s dans une
    ouverture de fichier (disque saturé) ; la boucle s'arrêtait et la file brute débordait (30 à 54 % de lignes
    jetées par minute). Les écritures de la boucle d'écriture passent par un fil (asyncio.to_thread), et le
    lead-lag fantôme écrit en fond (décisions calculées au même instant, seul le disque est différé).
    08:30 : nouveau relevé après la relance : 6 s d'affilée dans l'écriture du battement (`HB.battre`), pile
    pendant une rafale de pertes ; il passe lui aussi par un fil, comme la lecture du marqueur de session."""
    import re
    source = (RACINE / "tools" / "collecter_bbo.py").read_text(encoding="utf-8")
    corps = source.split("async def ecrire_et_superviser():", 1)[1].split("\n    async def ", 1)[0]
    directs = [ligne.strip() for ligne in corps.splitlines()
               if re.search(r"(?<!to_thread\()\bCF\.append_jsonl\(", ligne)
               or re.search(r"(?<![\w.])sceller_shard\(", ligne)
               or re.search(r"(?<![\w.])HB\.battre\(", ligne)
               or re.search(r"\bMARQUEUR\.(read_text|exists)\(", ligne)]
    assert directs == [], directs
    assert "asyncio.to_thread(sceller_shard, root)" in corps
    assert "asyncio.to_thread(\n                    HB.battre," in corps
    assert "LeadLagEventPaperRuntime(root, ecriture_en_fond=True)" in source
    # à l'arrêt, le fil d'écriture du lead-lag écrit ce qui reste avant la fin du processus (fil démon sinon tué)
    assert "asyncio.to_thread(lead_lag_runtime.fermer_ecritures)" in source.split("await ecrire_et_superviser()", 1)[1]


def test_la_file_brute_a_sa_propre_tache_de_vidange():
    """13/12/2026 08:30 : après la relance, le BBO jetait encore par rafales (file pleine en quelques secondes).
    La file brute (environ 18 s de réserve à 256 Mio) n'était vidée qu'UNE fois par tour de la boucle
    d'écriture, APRÈS les ajouts avec fsync de bbo_synchro, de la bande atomique, de la bande brute et du
    scellement : un disque lent retenait donc la vidange. La file a maintenant sa propre tâche : elle enchaîne
    les lots pleins sans attendre, et garde sinon le rythme d'un lot toutes les 0,25 s (pas plus de fsync
    qu'avant). Une erreur de cette tâche arrête le collecteur comme avant (jamais de vidange morte en silence),
    et à l'arrêt elle est attendue, jamais annulée en plein lot, avant la vidange finale."""
    source = (RACINE / "tools" / "collecter_bbo.py").read_text(encoding="utf-8")
    boucle = source.split("async def ecrire_et_superviser():", 1)[1].split("\n    taches = [", 1)[0]
    assert "dataset.append_batch_records" not in boucle
    assert "tache_vidange.result()" in boucle
    vidange = source.split("async def vider_la_file_brute():", 1)[1].split("\n    async def ", 1)[0]
    assert "dataset.append_batch_records" in vidange
    assert "arret_vidange.is_set()" in vidange
    assert "asyncio.sleep(0.25)" in vidange
    fin = source.split("await ecrire_et_superviser()", 1)[1]
    arret = fin.index("arret_vidange.set()")
    assert arret < fin.index("await asyncio.shield(tache_vidange)") < fin.index("while raw_queue:")
    assert "tache_vidange.cancel()" not in source


def test_un_lot_brut_prend_toute_la_file():
    """13/12/2026 08:36 : même défaut que le collecteur natif le 11/12 (corrigé là-bas, pas ici). Chaque lot paie un
    fsync par partition touchée, quelle que soit sa taille ; plafonné à 5 000 lignes et 32 Mio estimés (environ
    4 300 lignes), l'écrivain du BBO ne suivait plus dès que le disque ralentissait : minutes à 33, 59 et 80 % de
    lignes jetées, une minute à 13 391 lignes écrites seulement. Un lot prend désormais toute la file ; la mémoire
    reste bornée par les plafonds de la file. Sans retard, la vidange garde son rythme d'un lot toutes les 0,25 s."""
    m = _mod()
    assert m.TICK_QUEUE_BATCH_MAX_ITEMS >= m.TICK_QUEUE_MAX
    assert m.TICK_QUEUE_BATCH_MAX_BYTES >= m.TICK_QUEUE_MAX_BYTES
    source = (RACINE / "tools" / "collecter_bbo.py").read_text(encoding="utf-8")
    prise = source.split("def take_raw_batch()", 1)[1].split("\n    def ", 1)[0]
    assert "max_items=TICK_QUEUE_BATCH_MAX_ITEMS" in prise
    assert "max_estimated_bytes=TICK_QUEUE_BATCH_MAX_BYTES" in prise
    assert "max_items=5_000" not in source


def test_la_file_brute_tient_une_minute_de_calage_du_disque():
    """13/12/2026 15:35 (Florent : « Il ne faut rien perdre !! ») : 13 665 lignes jetées en 90 s (8,8 %) pendant que le
    Certificateur écrit ~8,5 Mo/s. Régime mesuré : ~1 720 lignes/s à ~7,7 Kio estimés chacune ; 256 Mio et 100 000
    lignes ne tenaient que ~20 s de calage de l'écrivain. Même parade que le collecteur natif le 11/12 (768 Mio,
    150 000 lignes ; 0 jeté depuis) : au moins 60 s de régime, la mémoire restant bornée par la file."""
    m = _mod()
    lignes_par_s, octets_estimes_par_ligne = 1_720, 7_700
    assert 60 * lignes_par_s <= m.TICK_QUEUE_MAX
    assert 60 * lignes_par_s * octets_estimes_par_ligne <= m.TICK_QUEUE_MAX_BYTES
    assert m.TICK_QUEUE_MAX_BYTES <= 768 * 1024 * 1024, "borne mémoire : pas plus que le natif (RAM du PC)"
