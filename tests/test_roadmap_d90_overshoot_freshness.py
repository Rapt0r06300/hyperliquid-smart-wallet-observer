from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

from hl_observer.backtesting import copy_vault_overshoot_train as train
from hl_observer.backtesting.overshoot_signal import (
    build_overshoot_index,
    etat_overshoot_at,
)

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "collecter_asset_ctx_d90", ROOT / "tools" / "collecter_asset_ctx.py"
)
assert _SPEC is not None and _SPEC.loader is not None
collecteur = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(collecteur)


def _payload() -> list[Any]:
    return [
        {"universe": [{"name": "BTC"}]},
        [{"oraclePx": "100", "markPx": "101"}],
    ]


def test_collecteur_asset_ctx_enregistre_la_reception_apres_la_reponse(tmp_path: Path) -> None:
    n = collecteur.une_passe(
        tmp_path,
        poster=lambda _request: _payload(),
        now=10.0,
        clock_ms=lambda: 10_250,
    )

    assert n == 1
    ligne = json.loads((tmp_path / collecteur.TAPE).read_text(encoding="utf-8").splitlines()[0])
    assert ligne["ts_ms"] == 10_000  # horodatage historique conservé
    assert ligne["received_at_ms"] == 10_250
    assert ligne["received_at_ms"] >= ligne["ts_ms"]


def test_collecteur_refuse_un_horodatage_de_reception_anterieur_a_la_requete(tmp_path: Path) -> None:
    n = collecteur.une_passe(
        tmp_path,
        poster=lambda _request: _payload(),
        now=10.0,
        clock_ms=lambda: 9_999,
    )

    assert n == 0
    assert not (tmp_path / collecteur.TAPE).exists()


def test_etat_overshoot_distingue_frais_perime_absent_et_age_inconnu() -> None:
    incertain: dict[str, Any] = {}
    index = build_overshoot_index(
        [
            {"coin": "BTC", "ts_ms": 1_000, "received_at_ms": 1_000, "mark": 103, "oracle": 100},
            {"coin": "BTC", "ts_ms": 2_000, "received_at_ms": 2_000, "mark": 100, "oracle": 100},
            {"coin": "OLD", "ts_ms": 1_000, "received_at_ms": 1_000, "mark": 100, "oracle": 100},
            {"coin": "UNKNOWN", "ts_ms": 1_000, "mark": 100, "oracle": 100},
        ],
        timestamp_field="received_at_ms",
        diagnostics=incertain,
    )

    assert etat_overshoot_at(index, "BTC", 62_000, max_age_ms=60_000)["status"] == "FRESH"
    assert etat_overshoot_at(index, "OLD", 62_001, max_age_ms=60_000)["status"] == "EXPIRED"
    assert etat_overshoot_at(index, "FUTURE", 1_000, max_age_ms=60_000)["status"] == "NO_OBSERVATION"
    assert etat_overshoot_at(
        index, "UNKNOWN", 2_000, max_age_ms=60_000,
        age_unknown_coins=incertain["coins_age_inconnu"],
        age_unknown_request_times=incertain["instants_demande_sans_reception"],
    )["status"] == "AGE_UNKNOWN"


def test_ligne_historique_sans_reception_ne_pollue_pas_les_autres_periodes() -> None:
    diagnostic: dict[str, Any] = {}
    index = build_overshoot_index(
        [
            {"coin": "BTC", "ts_ms": 1_000, "received_at_ms": 1_100, "mark": 100, "oracle": 100},
            {"coin": "BTC", "ts_ms": 2_000, "mark": 103, "oracle": 100},
            {"coin": "BTC", "ts_ms": 3_000, "received_at_ms": 3_100, "mark": 100, "oracle": 100},
        ],
        timestamp_field="received_at_ms",
        diagnostics=diagnostic,
    )
    assert etat_overshoot_at(index, "BTC", 1_500, max_age_ms=60_000,
                             age_unknown_request_times=diagnostic["instants_demande_sans_reception"])["status"] == "FRESH"
    assert etat_overshoot_at(index, "BTC", 2_500, max_age_ms=60_000,
                             age_unknown_request_times=diagnostic["instants_demande_sans_reception"])["status"] == "AGE_UNKNOWN"
    assert etat_overshoot_at(index, "BTC", 3_100, max_age_ms=60_000,
                             age_unknown_request_times=diagnostic["instants_demande_sans_reception"])["status"] == "FRESH"


def test_mesure_plus_recente_annule_l_overshoot_precedent() -> None:
    index = build_overshoot_index(
        [
            {"coin": "BTC", "ts_ms": 1_000, "received_at_ms": 1_000, "mark": 103, "oracle": 100},
            {"coin": "BTC", "ts_ms": 2_000, "received_at_ms": 2_000, "mark": 100, "oracle": 100},
        ],
        timestamp_field="received_at_ms",
    )
    audit: dict[str, Any] = {}
    kept = train.filtrer_continuations(
        [{"coin": "BTC", "signal_ts_ms": 2_000}], index, 100.0,
        max_age_ms=60_000, audit=audit,
    )

    assert len(kept) == 1
    assert audit["FRESH_CLEAR"] == 1


def test_filtre_frais_refuse_absence_retard_et_age_inconnu_explicitement() -> None:
    index = build_overshoot_index(
        [{"coin": "OLD", "ts_ms": 1_000, "received_at_ms": 1_000, "mark": 100, "oracle": 100}],
        timestamp_field="received_at_ms",
    )
    continuations = [
        {"coin": "OLD", "signal_ts_ms": 62_001},
        {"coin": "FUTURE", "signal_ts_ms": 1_000},
        {"coin": "UNKNOWN", "signal_ts_ms": 2_000},
    ]
    audit: dict[str, Any] = {}

    kept = train.filtrer_continuations(
        continuations, index, 100.0, max_age_ms=60_000,
        age_unknown_coins={"UNKNOWN"}, audit=audit,
    )

    assert kept == []
    assert audit == {"EXPIRED": 1, "NO_OBSERVATION": 1, "AGE_UNKNOWN": 1}


def test_variantes_filtrees_conservent_la_meme_fenetre_train(monkeypatch) -> None:
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(train, "REQUIRED_OBSERVED_FILLS", (1,))
    monkeypatch.setattr(train, "HORIZONS_MS", (1_000,))
    monkeypatch.setattr(train, "select_observed_continuations", lambda *_a, **_k: (
        [{"coin": "BTC", "signal_ts_ms": 2_000, "metaorder_id": "m"}], {"selected": 1}
    ))
    monkeypatch.setattr(train, "temporal_bounds", lambda _rows, **_k: {
        "train_start_ms": 1_000, "train_end_ms": 3_000,
    })

    def replay(_rows, _books, **kwargs):
        calls.append((kwargs["start_ms"], kwargs["end_ms"]))
        return [], {"completed_positions": 0}

    monkeypatch.setattr(train, "replay_metaorders", replay)
    monkeypatch.setattr(train, "assess_train_variant", lambda *_a, **_k: {"eligible": False})
    result = train.explore_overshoot_filtered_train(
        [{"coin": "BTC", "signal_ts_ms": 2_000, "metaorder_id": "m"}],
        {},
        [{"coin": "BTC", "ts_ms": 2_000, "received_at_ms": 2_000, "mark": 100, "oracle": 100}],
        seuils_bps=(None, 100.0),
    )

    assert result["trial_count"] == 2
    assert result["variants"][1]["overshoot_context_max_age_ms"] == 60_000
    assert calls and set(calls) == {(1_000, 3_000)}

