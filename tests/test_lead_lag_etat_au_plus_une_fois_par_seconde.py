"""12/12/2026 22:30 — le collecteur BBO jetait ~1/3 de ses lignes (13 000 jetées pour 26 000 écrites en 2 min).

Diagnostic sur le processus vivant (piles relevées 10 fois par seconde pendant 150 s, lecture seule) : le fil
principal passait 62 % de son temps dans ``LeadLagEventPaperRuntime._persist_state``, appelé à CHAQUE transaction
Binance pour ne retenir que le dernier prix. Pendant ce temps la boucle ne lit plus les flux.

Règle : le simple prix de la dernière transaction est sauvegardé au plus une fois par seconde ; toute décision
(acceptée ou refusée) reste sauvegardée immédiatement, avec le dernier prix connu.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hl_observer.runtime import lead_lag_event_runtime as module
from hl_observer.runtime.lead_lag_event_runtime import LeadLagEventPaperRuntime


def _trade(event_id: str, price: float, ts: int) -> dict:
    return {"event_id": event_id, "coin": "ETH", "px": price, "recv_wall_ts_ms": ts, "ts_wall_ms": ts}


class _Horloge:
    def __init__(self) -> None:
        self.ns = 1_000_000_000_000

    def __call__(self) -> int:
        return self.ns


def _compter_les_sauvegardes(monkeypatch: pytest.MonkeyPatch, runtime: LeadLagEventPaperRuntime) -> list[str]:
    ecrits: list[str] = []
    vrai = Path.write_text

    def espion(self: Path, data: str, *args: object, **kwargs: object) -> int:
        if self.name == runtime.state_path.name + ".tmp":
            ecrits.append(data)
        return vrai(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", espion)
    return ecrits


def test_le_prix_seul_est_sauvegarde_au_plus_une_fois_par_seconde(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    horloge = _Horloge()
    monkeypatch.setattr(module.time, "perf_counter_ns", horloge)
    runtime = LeadLagEventPaperRuntime(tmp_path)
    ecrits = _compter_les_sauvegardes(monkeypatch, runtime)

    for k in range(50):                              # 50 transactions dans la même seconde
        horloge.ns += 10_000_000
        runtime.on_trade(_trade(f"t{k}", 100.0 + k, 1_000 + k), None, now_ms=1_000 + k)
    assert len(ecrits) == 1                          # la première seulement

    horloge.ns += 1_000_000_000                      # une seconde plus tard : de nouveau sauvegardé
    runtime.on_trade(_trade("tard", 200.0, 3_000), None, now_ms=3_000)
    assert len(ecrits) == 2
    assert json.loads(ecrits[-1])["last_trade_price"] == {"ETH": 200.0}


def test_une_decision_est_sauvegardee_tout_de_suite_avec_le_dernier_prix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    horloge = _Horloge()
    monkeypatch.setattr(module.time, "perf_counter_ns", horloge)
    runtime = LeadLagEventPaperRuntime(tmp_path)
    ecrits = _compter_les_sauvegardes(monkeypatch, runtime)

    runtime.on_trade(_trade("a", 100.0, 1_000), None, now_ms=1_000)
    runtime.on_trade(_trade("b", 101.0, 1_001), None, now_ms=1_001)       # retenu : même seconde
    assert len(ecrits) == 1
    runtime._reject("c", "ETH", "TEST_DECISION", latency_ms=1.0, latency_kind="TEST", shock_bps=9.0)
    assert len(ecrits) == 2                          # la décision n'attend pas
    assert json.loads(ecrits[-1])["last_trade_price"] == {"ETH": 101.0}
