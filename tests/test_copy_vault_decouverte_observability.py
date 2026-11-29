from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from hl_observer.backtesting import copy_vault_decouverte as D  # noqa: E402
from hl_observer.backtesting.copy_vault_copiability_entrees import build_candle_panel  # noqa: E402


def _decision_frame(*, obs: int, available: int) -> pd.DataFrame:
    return pd.DataFrame({
        "t0": [1_000_000],
        "t_last": [1_060_000],
        "obs": [obs],
        "t_available": [available],
        "observe_en_direct": [True],
    })


def test_disponibilite_ne_peut_pas_preceder_la_reception_reelle() -> None:
    frame = _decision_frame(obs=1_600_000, available=1_120_000)

    available = D.temps_disponibilite_ms(frame, D.DecouverteConfig(retard_observation_ms=60_000))

    assert available.tolist() == [1_600_000]
    assert not D.masque_observation_directe(frame).item()


def test_disponibilite_coherente_apres_reception_est_preservee() -> None:
    frame = _decision_frame(obs=1_600_000, available=1_620_000)

    available = D.temps_disponibilite_ms(frame)

    assert available.tolist() == [1_620_000]
    assert not D.masque_observation_directe(frame).item()


def test_disponibilite_invalide_non_entier_est_refusee() -> None:
    frame = _decision_frame(obs=1_600_000, available=1_060_000.5)

    available = D.temps_disponibilite_ms(frame, D.DecouverteConfig(retard_observation_ms=60_000))

    assert available.tolist() == [1_600_000]
    assert not D.masque_observation_directe(frame).item()


def test_absence_de_disponibilite_utilise_au_moins_l_observation_reelle() -> None:
    frame = _decision_frame(obs=1_600_000, available=1_120_000).drop(columns="t_available")

    available = D.temps_disponibilite_ms(frame, D.DecouverteConfig(retard_observation_ms=60_000))

    assert available.tolist() == [1_600_000]


def test_disponibilite_exploratoire_attend_la_fenetre_sans_recu_de_cloture() -> None:
    frame = _decision_frame(obs=1_100_000, available=1_100_000)
    config = D.DecouverteConfig(gap_ms=300_000, retard_observation_ms=60_000)

    available = D.temps_disponibilite_ms(frame, config)

    assert available.tolist() == [1_420_000]


def test_recu_des_fills_ne_prouve_pas_la_cloture_de_l_agregat() -> None:
    frame = _decision_frame(obs=1_600_000, available=1_600_000)

    assert not D.masque_observation_directe(frame).item()


def test_validation_directe_exige_un_horodatage_de_cloture_observe() -> None:
    frame = _decision_frame(obs=1_600_000, available=1_700_000)
    frame["aggregation_closed_at_ms"] = [1_700_000]

    assert D.masque_observation_directe(frame).item()


def test_cloture_d_agregat_antérieure_au_reçu_est_refusée() -> None:
    frame = _decision_frame(obs=1_600_000, available=1_500_000)
    frame["aggregation_closed_at_ms"] = [1_500_000]

    assert not D.masque_observation_directe(frame).item()


def test_entree_du_replay_ne_precede_jamais_la_reception_du_groupe() -> None:
    hour_ms = D.HEURE_MS
    base = 20_000 * D.JOUR_MS
    observed_at = base + 2 * hour_ms + 10 * 60_000
    frame = pd.DataFrame({
        "unit": ["leader"], "coin": ["BTC"], "signe": [1], "action": ["OPEN"],
        "t0": [base + hour_ms], "t_last": [base + hour_ms + 30_000],
        "obs": [observed_at], "t_available": [base + hour_ms + 60_000],
        "observe_en_direct": [True], "notional": [1_500.0], "n_fills": [2],
        "entree_suivi": [-1],
    })
    candles = [
        ("BTC", base - 24 * hour_ms + i * hour_ms, 100.0)
        for i in range(40)
    ]
    panel = build_candle_panel(candles, interval_ms=hour_ms)

    table, _ = D.enrichir(
        frame, panel, bar_ms=hour_ms, funding={}, demi_ecarts={},
        config=D.DecouverteConfig(horizons_h=(4,), reaction_ms=60_000),
    )

    assert table.iloc[0]["t_available"] == observed_at
    assert table.iloc[0]["entree"] >= observed_at + 60_000
