"""11/12/2026 — épisodes alignés sur la latence (chantier n° 387). Depuis le durcissement du moteur d'exécution, une
latence absente donne LATENCY_UNKNOWN et une latence > 0 LATENCY_ALIGNED_OBSERVATIONS_MISSING : les vrais ticks BBO de la
recherche n'étaient donc jamais mesurables. Avec une latence DÉCLARÉE (jamais inventée), le corpus construit l'épisode
sur le carnet réellement OBSERVÉ à t_signal + latence (premier tick à cet instant ou après), la sortie part de cette
entrée, le régime est lu au signal (aucune fuite) ; sans latence déclarée, rien ne change."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import corpus_recherche as COR  # noqa: E402
import moteur_execution_prod as MEP  # noqa: E402

T0 = 1_000_000


def _ticks(n: int, *, pas_ms: int = 1000, spreads: dict[int, float] | None = None) -> dict[str, list]:
    """``n`` ticks BTC espacés de ``pas_ms`` : (ts, bid, ask, provenance, bid_sz, ask_sz)."""
    spreads = spreads or {}
    return {"BTC": [(T0 + i * pas_ms, 64_000.0 + i, 64_000.0 + i + spreads.get(i, 1.0), {"ligne": i}, 2.0, 1.5)
                    for i in range(n)]}


def test_sans_latence_declaree_rien_ne_change_et_le_moteur_le_dit() -> None:
    eps = COR._episodes_depuis_bbo(_ticks(10))
    assert eps and all("latence_ms" not in e and "ts_signal_ms" not in e for e in eps)
    assert eps[0]["ts_ms"] == T0 and eps[0]["latence_bps"] == 0.3
    sortie = MEP.evaluer_episode(eps[0], sens=1, horizon_ms=1000, modele_exec="taker", notional_usd=100.0)
    assert (sortie["status"], sortie["reason"]) == ("UNMEASURABLE", "LATENCY_UNKNOWN"), "une latence absente n'est pas zéro"


def test_le_carnet_d_entree_est_celui_observe_a_t_plus_latence() -> None:
    eps = COR._episodes_depuis_bbo(_ticks(10), latence_ms=2500)
    e = eps[0]
    assert e["ts_signal_ms"] == T0 and e["ts_ms"] == T0 + 3000, "premier tick à t + 2,5 s ou après : le 4e (t + 3 s)"
    assert (e["bid"], e["ask"]) == (64_003.0, 64_004.0) and e["provenance"] == {"ligne": 3}
    assert e["provenance_signal"] == {"ligne": 0}
    assert e["latence_declaree_ms"] == 2500.0 and e["retard_observe_ms"] == 3000
    assert e["carnet_aligne_sur_latence"] is True and e["latence_ms"] == 0.0, "le carnet est déjà celui de l'arrivée"
    assert e["fwd_mid"][1000] == (64_004.0 + 64_005.0) / 2.0, "la sortie part de l'ENTRÉE : t + 3 s + 1 s"
    assert e["latence_bps"] == 0.0, "la latence est payée par le vrai mouvement du carnet : pas une seconde fois"


def test_aucune_entree_avant_t_plus_latence_ni_apres_les_donnees() -> None:
    eps = COR._episodes_depuis_bbo(_ticks(30, pas_ms=700), latence_ms=1234)
    temps = {T0 + i * 700 for i in range(30)}
    assert eps
    for e in eps:
        assert e["ts_ms"] - e["ts_signal_ms"] >= 1234 and e["ts_ms"] in temps, "entrée = un tick OBSERVÉ, jamais avant"
    assert max(e["ts_ms"] for e in eps) <= T0 + 29 * 700, "pas d'entrée inventée après le dernier tick"


def test_le_regime_est_lu_au_signal_pas_a_l_entree() -> None:
    eps = COR._episodes_depuis_bbo(_ticks(10, spreads={0: 100.0}), latence_ms=2000)
    assert eps[0]["ts_signal_ms"] == T0 and eps[0]["regime"] == "vol", "écart large AU SIGNAL (connu à t)"
    assert eps[1]["regime"] == "calme"


def test_un_meme_carnet_d_entree_ne_compte_qu_une_fois() -> None:
    """Deux signaux qui tombent sur le même premier carnet après latence font le MÊME trade : le compter deux fois
    gonflerait le nombre de mesures (pseudo-réplication)."""
    ticks = {"BTC": [(T0, 64_000.0, 64_001.0, {}, 1.0, 1.0), (T0 + 100, 64_000.0, 64_001.0, {}, 1.0, 1.0),
                     (T0 + 5000, 64_010.0, 64_011.0, {}, 1.0, 1.0), (T0 + 9000, 64_020.0, 64_021.0, {}, 1.0, 1.0)]}
    eps = COR._episodes_depuis_bbo(ticks, latence_ms=1000)
    entrees = [e["ts_ms"] for e in eps]
    assert len(entrees) == len(set(entrees))
    assert eps[0]["ts_signal_ms"] == T0, "le premier signal garde l'entrée"


def test_le_moteur_mesure_un_episode_aligne() -> None:
    e = COR._episodes_depuis_bbo(_ticks(10), latence_ms=2500)[0]
    sortie = MEP.evaluer_episode(e, sens=1, horizon_ms=1000, modele_exec="taker", notional_usd=100.0)
    assert not str(sortie.get("reason") or "").startswith("LATENCY"), sortie
    assert sortie["entry_ts"] == T0 + 3000 and sortie["exit_ts"] == T0 + 4000


@pytest.mark.parametrize("latence", [-1, math.nan, math.inf, True, "250"])
def test_une_latence_invalide_est_refusee(latence) -> None:
    with pytest.raises(ValueError):
        COR._episodes_depuis_bbo(_ticks(5), latence_ms=latence)


def test_construire_transmet_la_latence_declaree(tmp_path: Path) -> None:
    import json

    import catalogue_archives_recherche as CAT

    d = tmp_path / "runtime" / "data"
    d.mkdir(parents=True)
    (d / "bbo_tape.jsonl").write_text("".join(json.dumps(
        {"venue": "HL", "coin": "BTC", "ts_wall_ms": T0 + i * 1000, "bid": 64_000.0 + i, "ask": 64_001.0 + i,
         "bid_sz": 2.0, "ask_sz": 1.5}) + "\n" for i in range(40)), encoding="utf-8")
    cat = CAT.cataloguer_complet(tmp_path, tmp_path / "rd", dossiers=("runtime/data",))
    eps = COR.construire(cat["sources"], root=tmp_path, latence_ms=2500)["episodes"]
    assert eps and all(e["carnet_aligne_sur_latence"] for e in eps)
    assert all("latence_ms" not in e for e in COR.construire(cat["sources"], root=tmp_path)["episodes"])
