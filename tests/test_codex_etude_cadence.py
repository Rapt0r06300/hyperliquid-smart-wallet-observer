import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import codex_etude_cadence as etude  # noqa: E402
from codex_etude_cadence import classe_cadence  # noqa: E402
from codex_etude_cadence_exchange import classe_cadence_exchange  # noqa: E402


def signal(receptions):
    return {"signal_ts_ms": 100_000, "causal_forward_eligible": True, "signal_time_basis": "LOCAL_RECEIPT",
            "signal_source": "LIVE_POLL", "first_event_id": "0", "member_events": [
                {"event_id": str(i), "source": "LIVE_POLL", "causal_forward_eligible": True,
                 "ts_ms": t - 1, "local_receipt_at_ms": t} for i, t in enumerate(receptions)]}


def test_cadence_uses_only_distinct_receipts_available_at_signal():
    assert classe_cadence(signal([95_000, 100_000, 110_000]), 60_000, 10_000) == "RAPIDE"
    assert classe_cadence(signal([80_000, 100_000]), 60_000, 10_000) == "LENTE"
    assert classe_cadence(signal([95_000, 100_000, 99_000]), 60_000, 10_000) == "HORS_GROUPE_OU_INCONNU"
    assert classe_cadence(signal([95_000]), 60_000, 10_000) == "HORS_GROUPE_OU_INCONNU"


def test_cadence_refuses_invalid_receipt_and_threshold():
    s = signal([95_000, 100_000])
    s["member_events"][1]["local_receipt_at_ms"] = None
    assert classe_cadence(s, 60_000, 10_000) == "HORS_GROUPE_OU_INCONNU"
    with pytest.raises(ValueError):
        classe_cadence(s, 60_000, 60_000)


def test_exchange_cadence_uses_known_exchange_times_not_receipt_batch():
    s = signal([100_000, 100_000, 110_000])
    s["member_events"][0]["ts_ms"] = 80_000
    s["member_events"][1]["ts_ms"] = 99_000
    assert classe_cadence(s, 60_000, 10_000) == "RAPIDE"
    assert classe_cadence_exchange(s, 60_000, 10_000) == "LENTE"
    s["member_events"][1]["ts_ms"] = 100_001
    assert classe_cadence_exchange(s, 60_000, 10_000) == "HORS_GROUPE_OU_INCONNU"


def test_study_keeps_identical_control_universe_and_checks_manifest(tmp_path, monkeypatch):
    rapide = signal([95_000, 100_000])
    lente = signal([80_000, 100_000])
    (tmp_path / "metaordres.jsonl").write_text(
        "\n".join(json.dumps(s) for s in (rapide, lente, signal([100_000]))) + "\n", encoding="utf-8")
    (tmp_path / "carnets.jsonl").write_text(json.dumps({"coin": "BTC", "carnets": []}) + "\n", encoding="utf-8")
    manifest = {"sha256_metaordres": "a", "sha256_carnets": "b"}
    monkeypatch.setattr(etude, "verifier_tranche_preparee", lambda _: manifest)
    monkeypatch.setattr(etude, "oublier_les_index", lambda: None)
    seen = []

    def replay(orders, books, **kwargs):
        seen.append((orders, kwargs))
        return {"comptage": {"metaorders_considered": len(orders), "completed_positions": len(orders)}}

    monkeypatch.setattr(etude, "portefeuille", replay)
    result = etude.etudier(tmp_path, {"fenetre_ms": 60_000, "seuil_ms": 10_000,
                                     "delai_ms": 60_000, "horizon_ms": 120_000})
    assert [len(orders) for orders, _ in seen] == [2, 1, 1]
    assert all(kw == {"delai": 60_000, "horizon": 120_000} for _, kw in seen)
    assert result["comptes"]["HORS_GROUPE_OU_INCONNU"] == 1
    checks = iter((manifest, {**manifest, "sha256_carnets": "changed"}))
    monkeypatch.setattr(etude, "verifier_tranche_preparee", lambda _: next(checks))
    with pytest.raises(ValueError, match="modifiée"):
        etude.etudier(tmp_path, {"fenetre_ms": 60_000, "seuil_ms": 10_000,
                                "delai_ms": 60_000, "horizon_ms": 120_000})
