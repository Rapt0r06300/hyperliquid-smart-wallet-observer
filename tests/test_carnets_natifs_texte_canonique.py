"""12/12/2026 : contrat collecteur natif -> writer partitionné, sur le VRAI trajet.

Le collecteur met le contenu brut en texte JSON canonique avant sa file (``_prepare_queue_envelope``) ; le writer
exigeait un dictionnaire pour reconnaître un instantané. Les tests du writer construisaient leurs enveloppes à la main
(dictionnaire) : le défaut n'était visible qu'en direct, où 99 % des carnets natifs sortaient DESYNC depuis le 11/12.
"""
from __future__ import annotations

from hl_observer.collection.native_market_tape import native_tick_envelope
from hl_observer.collection.partitioned_tick_dataset import PartitionedTickDatasetWriter
from tools import collecter_native_venues as natif


def _trame_bitget(seq: int, ts: int) -> dict:
    return {
        "action": "snapshot",
        "arg": {"channel": "books15", "instId": "BTCUSDT", "instType": "USDT-FUTURES"},
        "data": [{
            "asks": [["100.2", "1"], ["100.3", "2"]],
            "bids": [["100.0", "3"], ["99.9", "4"]],
            "checksum": 0,
            "seq": seq,
            "ts": str(ts),
        }],
        "ts": ts + 1,
        "_alina_transport": {"receive_wall_ts_ms": ts + 50, "connection_id": "bitget-test"},
    }


def test_instantanes_bitget_passes_par_la_file_restent_des_ancres_valides(tmp_path):
    enveloppes = [native_tick_envelope("bitget", _trame_bitget(seq, 1_797_000_000_000 + seq)) for seq in (123, 124)]
    assert all(e is not None and e.channel == "l2Book" and e.event_kind == "SNAPSHOT" for e in enveloppes)
    en_file = [natif._prepare_queue_envelope(e) for e in enveloppes]
    assert all(isinstance(e.raw_payload, str) for e in en_file)          # le texte canonique, comme en direct
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    lignes = writer.append_batch_records(en_file)
    assert [ligne["parsed_summary"].get("quality") for ligne in lignes] == [None, None]
    assert len(writer.rotate_all()) == 1                                  # aucune rotation par instantané


def _trame_okx(action: str, seq: int, prev: int, ts: int) -> dict:
    return {
        "action": action,
        "arg": {"channel": "books", "instId": "BTC-USDT-SWAP"},
        "data": [{
            "asks": [["100.2", "1", "0", "1"], ["100.3", "2", "0", "1"]],
            "bids": [["100.0", "3", "0", "1"]],
            "checksum": 0,
            "prevSeqId": prev,
            "seqId": seq,
            "ts": str(ts),
        }],
        "_alina_transport": {"receive_wall_ts_ms": ts + 40, "connection_id": "okx-test"},
    }


def test_instantane_okx_compte_ses_niveaux_comme_les_autres_places():
    """12/12/2026 : la description OKX ne comptait pas les niveaux du carnet : AUCUN instantané OKX ne pouvait réancrer."""
    e = native_tick_envelope("okx", _trame_okx("snapshot", 10, -1, 1_797_000_000_000))
    assert e is not None and e.event_kind == "SNAPSHOT"
    assert e.parsed_summary["bid_levels"] == 1 and e.parsed_summary["ask_levels"] == 2
    assert e.parsed_summary["depth_curve_replay_ready"] is True


def test_instantane_okx_reancre_le_flux_ws_sur_le_vrai_trajet(tmp_path):
    trames = [_trame_okx("snapshot", 10, -1, 1_797_000_000_000), _trame_okx("update", 11, 10, 1_797_000_000_001),
              _trame_okx("update", 12, 11, 1_797_000_000_002)]
    en_file = [natif._prepare_queue_envelope(native_tick_envelope("okx", t)) for t in trames]
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    lignes = writer.append_batch_records(en_file)
    assert [ligne["parsed_summary"].get("quality") for ligne in lignes] == [None, None, None]
