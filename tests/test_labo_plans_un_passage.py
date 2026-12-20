"""Le choix de la taille du corpus en UN passage au lieu d'un passage par seuil (19/12/2026).

MESURE DU 19/12/2026 (corpus partiel du 23/11 au 07/12, 180 tranches, ~78 Go) : la phase 2 avait lu 503 Gio en six heures,
43 minutes de calcul seulement, sans commencer un essai. Chaque seuil essaye par ``choisir_la_taille`` relisait tout le
corpus deux fois (metaordres, puis carnets), et chaque relecture reverifiait l'empreinte SHA-256 de chaque tranche.

Ce qui est verifie ici : pour CHAQUE seuil de l'echelle, avec ou sans plafond de leaders, le plan fait en un passage est
IDENTIQUE a celui que rend ``entrees_de_phase_2(plan_seulement=True)`` seuil par seuil (l'ancien chemin, garde tel quel) ;
il ne lit le corpus que deux fois quel que soit le nombre de seuils ; ``choisir_la_taille`` rend le meme choix.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from hl_observer.backtesting import copy_vault_labo_budget as budget  # noqa: E402
from hl_observer.backtesting import copy_vault_labo_plans as plans_mod  # noqa: E402
from hl_observer.backtesting.copy_vault_fenetres_causales import _fenetre_apres_signal  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import (  # noqa: E402
    entrees_de_phase_2,
    preparer_tranche,
)

ECHELLE = budget.ECHELLE_DU_NOTIONNEL_MIN
NOTIONNELS = (None, "abc", 0, 150.0, 300.0, 299.99, 999.0, 1_000.0, 2_999.0, 3_000.0, 12_000.0, 30_000.0, 80_000.0)


def _corpus(racine: Path, graine: int, *, tranches: int = 3) -> None:
    """Des tranches ou chaque seuil garde des leaders, des coins et des carnets DIFFERENTS : signaux espaces de plus
    que la fenetre causale, plusieurs connexions par coin (dont des egalites d'etendue), ordres non causaux, notionnels
    illisibles, et un meme metaordre present dans deux tranches voisines."""
    alea = random.Random(graine)
    apres = _fenetre_apres_signal()
    pas = apres + 120_000                      # deux signaux voisins ne partagent jamais leurs carnets
    coins = ("BTC", "ETH", "SOL", "XRP", "DOGE", "HYPE")
    leaders = ("0xa", "0xb", "0xc", "0xd", "0xe")
    precedent = None
    for t in range(tranches):
        debut = 1_000_000 + t * 40 * pas
        ordres = []
        for n in range(alea.randint(18, 30)):
            ordre = {"coin": alea.choice(coins), "signal_ts_ms": debut + alea.randrange(0, 38) * pas,
                     "side": alea.choice(("long", "short")), "notional_usd": "40", "vault": alea.choice(leaders),
                     "causal_forward_eligible": alea.random() > 0.12,
                     "leader_notional_usd": alea.choice(NOTIONNELS), "metaorder_id": f"g{graine}-t{t}-{n}"}
            ordres.append(ordre)
        if precedent is not None:
            ordres.append(dict(precedent))     # le meme metaordre dans deux tranches : compte deux fois au comptage
        precedent = alea.choice(ordres)
        carnets: dict[str, list[dict]] = {}
        for coin in coins:
            liste = []
            for ordre in ordres:
                if ordre["coin"] != coin:
                    continue
                for connexion in alea.sample(("c1", "c2", "c3"), alea.randint(1, 3)):
                    depart = ordre["signal_ts_ms"] - alea.choice((25_000, 10_000, 0))
                    instants = [depart + k * alea.choice((1_000, 7_000, 600_000)) for k in range(alea.randint(1, 6))]
                    if alea.random() < 0.5:            # AU BORD de la fenetre causale : dedans de moins d'une seconde
                        instants.append(ordre["signal_ts_ms"] + apres - alea.randrange(0, 1_000))
                    for ts in instants:
                        liste.append({"ts_ms": ts, "bid": 100.0, "ask": 100.1, "source_line": f"l:{ts}:{connexion}",
                                      "connection_id": f"{coin}-{connexion}", "bids5": [[100.0, 1.0]],
                                      "asks5": [[100.1, 1.0]]})
            if liste:
                carnets[coin] = sorted(liste, key=lambda c: c["ts_ms"])
        preparer_tranche(metaordres=ordres, carnets=carnets, sortie=racine / f"t{t:02d}", identite=f"t{t:02d}",
                         tranche=(debut, debut + 40 * pas - 1))


def _ancien_plan(corpus: Path, seuil, max_leaders) -> dict:
    return entrees_de_phase_2(corpus, plan_seulement=True, min_notionnel_leader=seuil, max_leaders=max_leaders)[2]["plan"]


@pytest.mark.parametrize("graine", [1, 2, 3, 4, 5, 6])
@pytest.mark.parametrize("max_leaders", [None, 1, 2, 4])
def test_chaque_seuil_a_exactement_le_plan_de_l_ancien_chemin(tmp_path: Path, graine: int, max_leaders) -> None:
    _corpus(tmp_path, graine)
    nouveaux = plans_mod.plans_de_tous_les_seuils(tmp_path, ECHELLE, max_leaders=max_leaders)
    anciens = {seuil: _ancien_plan(tmp_path, seuil, max_leaders) for seuil in ECHELLE}
    assert nouveaux == anciens
    assert len({p["carnets"] for p in anciens.values()}) > 1, "corpus trop pauvre : les seuils ne se distinguent pas"


def test_le_corpus_n_est_lu_que_deux_fois_quel_que_soit_le_nombre_de_seuils(tmp_path: Path, monkeypatch) -> None:
    _corpus(tmp_path, 7)
    vrai = plans_mod.charger_tranches_preparees
    appels: list[dict] = []

    def compter(*args, **kwargs):
        appels.append(kwargs)
        return vrai(*args, **kwargs)

    monkeypatch.setattr(plans_mod, "charger_tranches_preparees", compter)
    plans_mod.plans_de_tous_les_seuils(tmp_path, ECHELLE)
    assert len(appels) == 2
    assert appels[0].get("sans_carnets") is True and appels[1].get("sans_metaordres") is True


def test_planifier_sur_sert_toute_l_echelle_d_un_seul_passage(tmp_path: Path, monkeypatch) -> None:
    _corpus(tmp_path, 8)
    vrai = plans_mod.charger_tranches_preparees
    appels: list[int] = []
    monkeypatch.setattr(plans_mod, "charger_tranches_preparees",
                        lambda *a, **k: (appels.append(1), vrai(*a, **k))[1])
    planifier = budget.planifier_sur(tmp_path)
    for seuil in ECHELLE:
        assert planifier(seuil) == _ancien_plan(tmp_path, seuil, None)
    assert len(appels) == 2
    hors_echelle = planifier(500.0)                         # un seuil hors echelle : un passage de plus, meme resultat
    assert hors_echelle == _ancien_plan(tmp_path, 500.0, None)
    assert len(appels) == 4


@pytest.mark.parametrize("budget_go", [0.000001, 0.0005, 0.0015, 0.003, 50.0])
def test_choisir_la_taille_rend_le_meme_choix(tmp_path: Path, budget_go: float, monkeypatch) -> None:
    _corpus(tmp_path, 9)
    monkeypatch.setattr(budget, "OCTETS_PAR_CARNET", 5_700)
    ancien = budget.choisir_la_taille(lambda seuil: _ancien_plan(tmp_path, seuil, None), budget_go)
    nouveau = budget.choisir_la_taille(budget.planifier_sur(tmp_path), budget_go)
    assert nouveau == ancien


def test_avec_le_raccord_l2_le_plan_en_un_passage_refuse_aussi(tmp_path: Path, monkeypatch) -> None:
    _corpus(tmp_path, 10)
    monkeypatch.setenv("HL_LABO_RACCORDER_L2", "1")
    with pytest.raises(RuntimeError, match="PLAN"):
        plans_mod.plans_de_tous_les_seuils(tmp_path, ECHELLE)
