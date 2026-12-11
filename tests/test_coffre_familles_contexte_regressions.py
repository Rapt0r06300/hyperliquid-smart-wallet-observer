"""Régressions causales et d'intégrité des familles de contexte SAFE."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hl_observer.datasets import coffre_familles_contexte as contexte  # noqa: E402

NOW_MS = 1_800_000_000_000


def test_allmids_ne_devient_disponible_qu_a_reception_et_reste_un_mid_de_reference():
    out, decision, reason = contexte.certifier_allmids(
        {"ts_ms": 100, "received_at_ms": 200, "mids": {"BTC": "10"}},
        source="fixture",
        now_ms=NOW_MS,
    )

    assert decision == contexte.PASS, reason
    assert out["observed_at_ms"] == 100
    assert out["received_at_ms"] == 200
    assert out["ts_ms"] == out["available_at_ms"] == 200
    assert out["causal_forward_eligible"] is True
    assert out["evidence_role"] == "REFERENCE_MID_ONLY"
    assert out["l2_execution_evidence"] is False
    assert out["ts_ms"] > 150  # indisponible pour toute jointure à t=150


def test_allmids_sans_reception_non_authentifiee_est_quarantaine():
    out, decision, reason = contexte.certifier_allmids(
        {"ts_ms": 100, "mids": {"BTC": 10}}, source="fixture", now_ms=NOW_MS
    )
    assert out is None
    assert decision == contexte.QUARANTAINE
    assert reason == "reception_absente"


def test_allmids_utilise_ts_ms_comme_reception_seulement_pour_le_collecteur_connu():
    out, decision, reason = contexte.certifier_allmids(
        {"ts_ms": 100, "mids": {"BTC": 10}},
        source="HYPERLIQUID_ALLMIDS",
        now_ms=NOW_MS,
    )
    assert decision == contexte.PASS, reason
    assert out["received_at_ms"] == out["available_at_ms"] == 100
    assert out["observed_at_ms"] is None
    assert out["availability_basis"] == "collector_capture_timestamp"


def test_allmids_reception_anterieure_a_observation_est_quarantaine():
    out, decision, reason = contexte.certifier_allmids(
        {"ts_ms": 200, "received_at_ms": 150, "mids": {"BTC": 10}},
        source="fixture",
        now_ms=NOW_MS,
    )
    assert out is None
    assert decision == contexte.QUARANTAINE
    assert reason == "reception_avant_observation"


def test_allmids_ne_replie_pas_une_reception_invalide_sur_un_autre_timestamp():
    out, decision, reason = contexte.certifier_allmids(
        {"ts_ms": 100, "received_at_ms": 0, "fetched_at_ms": 200, "mids": {"BTC": 10}},
        source="fixture",
        now_ms=NOW_MS,
    )
    assert out is None
    assert decision == contexte.QUARANTAINE
    assert reason == "reception_invalide"


def test_allmids_ne_replie_pas_une_observation_invalide_sur_ts_ms():
    out, decision, reason = contexte.certifier_allmids(
        {"ts_ms": 100, "observed_at_ms": 0, "received_at_ms": 200, "mids": {"BTC": 10}},
        source="fixture",
        now_ms=NOW_MS,
    )
    assert out is None
    assert decision == contexte.QUARANTAINE
    assert reason == "timestamp_observation_invalide"


def test_allmids_refuse_marche_vide_et_collision_apres_normalisation():
    vide = contexte.certifier_allmids(
        {"ts_ms": 100, "received_at_ms": 100, "mids": {"": 10}},
        source="fixture",
        now_ms=NOW_MS,
    )
    assert vide[0] is None
    assert vide[1:] == (contexte.QUARANTAINE, "aucun_mid_valide")

    collision = contexte.certifier_allmids(
        {"ts_ms": 100, "received_at_ms": 100, "mids": {" BTC ": 10, "BTC": 11}},
        source="fixture",
        now_ms=NOW_MS,
    )
    assert collision[0] is None
    assert collision[1:] == (contexte.QUARANTAINE, "marche_normalise_en_collision")


def test_allmids_expose_les_prix_exclus_et_ne_compte_que_les_marches_valides():
    out, decision, reason = contexte.certifier_allmids(
        {"ts_ms": 100, "received_at_ms": 100, "mids": {" BTC ": 10, "": 20, "ETH": 0}},
        source="fixture",
        now_ms=NOW_MS,
    )
    assert decision == contexte.REPARE
    assert reason == "entrees_allmids_exclues"
    assert out["mids"] == {"BTC": 10.0}
    assert out["n"] == 1
    assert out["excluded_entries"] == [
        {"key": "", "reason": "market_key_invalid"},
        {"key": "ETH", "reason": "mid_invalid"},
    ]


def test_asset_ctx_isole_oracle_et_funding_invalides_sans_perdre_le_mark():
    out, decision, reason = contexte.certifier_asset_ctx(
        {"coin": "BTC", "ts_ms": 100, "mark": 10, "oracle": -2, "funding": float("inf")},
        source="fixture",
        now_ms=NOW_MS,
    )
    assert decision == contexte.REPARE
    assert reason == "champs_economiques_invalides"
    assert out["mark"] == 10.0
    assert out["oracle"] is None
    assert out["funding"] is None
    assert out["field_quality"] == {"mark": "VALID", "oracle": "INVALID", "funding": "INVALID"}
    assert out["coverage"] == {
        "price": "AVAILABLE", "mark": "VALID", "oracle": "INVALID", "funding": "INVALID"
    }


def test_asset_ctx_conserve_funding_negatif_fini():
    out, decision, reason = contexte.certifier_asset_ctx(
        {"coin": "BTC", "ts_ms": 100, "mark": 10, "funding": -0.001},
        source="fixture",
        now_ms=NOW_MS,
    )
    assert decision == contexte.PASS, reason
    assert out["mark"] == 10.0
    assert out["funding"] == -0.001
    assert out["coverage"]["funding"] == "AVAILABLE"


def test_asset_ctx_distingue_couverture_mark_oracle_et_funding_absent():
    mark_only, decision, reason = contexte.certifier_asset_ctx(
        {"coin": "BTC", "ts_ms": 100, "mark": 10}, source="fixture", now_ms=NOW_MS
    )
    assert decision == contexte.PASS, reason
    assert mark_only["coverage"] == {
        "price": "AVAILABLE", "mark": "VALID", "oracle": "MISSING", "funding": "MISSING"
    }

    oracle_only, decision, reason = contexte.certifier_asset_ctx(
        {"coin": "BTC", "ts_ms": 100, "oracle": 9}, source="fixture", now_ms=NOW_MS
    )
    assert decision == contexte.PASS, reason
    assert oracle_only["coverage"]["price"] == "AVAILABLE"
    assert oracle_only["coverage"]["mark"] == "MISSING"
    assert oracle_only["coverage"]["oracle"] == "VALID"


def test_timestamps_secondes_hors_domaine_sont_quarantaines_sans_interrompre_flux():
    invalide = {"coin": "BTC", "ts0": 1e308, "overshoot_bps": 2}
    valide = {"coin": "BTC", "ts0": NOW_MS / 1000, "overshoot_bps": 2}

    first = contexte.certifier_overshoot(invalide, source="fixture", now_ms=NOW_MS)
    following = contexte.certifier_overshoot(valide, source="fixture", now_ms=NOW_MS)
    assert first[0] is None
    assert first[1:] == (contexte.QUARANTAINE, "timestamp_futur")
    assert following[1] == contexte.PASS
    assert following[0]["ts_ms"] == NOW_MS


def test_dispersion_timestamp_secondes_hors_domaine_est_isole():
    out, decision, reason = contexte.certifier_dispersion(
        {"coin": "BTC", "ts": 1e308, "dispersion_bps_h": 1},
        source="fixture",
        now_ms=NOW_MS,
    )
    assert out is None
    assert decision == contexte.QUARANTAINE
    assert reason == "timestamp_futur"
