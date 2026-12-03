"""Choisir les connexions L2 AVANT de lire les carnets : ne plus charger ce que la regle jettera.

MESURE DU 2/12/2026 (corpus 19 -> 29/11) : 871 170 carnets charges, puis 205 588 ecartes par la regle « une seule
connexion par coin » -- un quart de la memoire des carnets (0,5 Go) alloue pour etre jete, sur une machine ou le
labo attend la memoire. La regle ne lit pourtant que trois choses par connexion : son premier instant, son dernier,
et l'ordre d'apparition. Un passage prealable, qui ne retient aucun carnet, suffit a la faire tourner.

L'exigence : EXACTEMENT le meme corpus et le meme audit qu'avec le choix apres lecture. Chaque test compare les deux
chemins sur les memes tranches ; aucun n'ecrit a la main ce que la regle « devrait » rendre.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from hl_observer.backtesting import copy_vault_labo_deux_phases as deux_phases
from hl_observer.backtesting import copy_vault_raccords_l2 as raccords
from hl_observer.backtesting.copy_vault_labo_deux_phases import entrees_de_phase_2, preparer_tranche

SIGNAL = 1_000_000


def _carnet(ts: int, connexion: str | None) -> dict:
    carnet = {"ts_ms": ts, "bid": 100.0, "ask": 100.1, "source_line": f"l:{ts}:{connexion}",
              "bids5": [[100.0, 1.0]], "asks5": [[100.1, 1.0]]}
    if connexion is not None:
        carnet["connection_id"] = connexion
    return carnet


def _ordre(coin: str, ts: int = SIGNAL, *, causal: bool = True) -> dict:
    return {"coin": coin, "signal_ts_ms": ts, "side": "long", "notional_usd": "40", "vault": f"0x{coin}",
            "causal_forward_eligible": causal, "leader_notional_usd": 5_000.0}


def _suite(debut: int, fin: int, connexion: str | None, pas: int = 1_000) -> list[dict]:
    return [_carnet(SIGNAL + t, connexion) for t in range(debut, fin + 1, pas)]


def _corpus(racine: Path) -> None:
    """Deux tranches, cinq coins, tous les cas que la regle distingue."""
    btc_1 = _suite(0, 100_000, "longue") + _suite(500, 60_500, "relais-a")          # relais recouvert : ecarte
    btc_2 = _suite(101_000, 200_000, "longue") + _suite(150_500, 199_500, "relais-b")
    eth = _suite(0, 50_000, "seule")                                                # une seule connexion
    sol = (_suite(0, 10_000, "matin") + _suite(20_000, 30_000, "midi") + _suite(40_000, 50_000, "soir")
           + _suite(22_500, 27_500, "doublon"))                                     # trois se suivent, une recouvre
    # Deux connexions de MEME etendue : c'est l'ordre d'apparition qui tranche (ici « seconde » est ecrite d'abord).
    xrp = [_carnet(SIGNAL + t, c) for t in range(0, 20_001, 1_000) for c in ("seconde", "premiere")]
    ada = _suite(0, 5_000, None) + _suite(500, 30_500, "nommee")                    # des carnets sans identite
    preparer_tranche(
        metaordres=[_ordre("BTC"), _ordre("ETH"), _ordre("SOL"), _ordre("XRP"), _ordre("ADA"),
                    _ordre("DOGE", causal=False)],
        carnets={"BTC": btc_1, "ETH": eth, "SOL": sol, "XRP": xrp, "ADA": ada, "DOGE": _suite(0, 5_000, "d")},
        sortie=racine / "t01", identite="t01", tranche=(0, SIGNAL + 100_999),
    )
    preparer_tranche(
        metaordres=[_ordre("BTC", SIGNAL + 120_000)],
        carnets={"BTC": btc_2},
        sortie=racine / "t02", identite="t02", tranche=(SIGNAL + 101_000, SIGNAL + 300_000),
    )


@pytest.mark.parametrize("options", [
    {"causaux_seulement": False},                    # tout le corpus, sans fenetre par signal
    {"causaux_seulement": True},                     # comptage des leaders, coins utiles, fenetre causale
    {"causaux_seulement": True, "max_leaders": 3},   # un sous-ensemble de leaders
])
def test_choisir_avant_de_lire_rend_le_meme_corpus_et_le_meme_audit(tmp_path: Path, options: dict) -> None:
    _corpus(tmp_path)
    apres = entrees_de_phase_2(tmp_path, connexions_avant_lecture=False, **options)
    avant = entrees_de_phase_2(tmp_path, connexions_avant_lecture=True, **options)

    assert avant[0] == apres[0], "memes metaordres"
    assert list(avant[1]) == list(apres[1]), "memes coins, dans le meme ordre"
    assert avant[1] == apres[1], "memes carnets, dans le meme ordre"
    assert avant[2] == apres[2], "meme audit, au compte pres"
    ecartes = apres[2]["connexion_unique"]["ecartes_connexion_minoritaire"]
    assert ecartes > 0, "le corpus de test doit vraiment faire travailler la regle"


def test_les_carnets_des_connexions_ecartees_ne_sont_plus_charges(tmp_path: Path, monkeypatch) -> None:
    _corpus(tmp_path)
    reel = deux_phases._alleger_carnet
    charges: list[int] = []

    def compteur(carnet):
        charges.append(1)
        return reel(carnet)

    monkeypatch.setattr(deux_phases, "_alleger_carnet", compteur)
    _, carnets, audit = entrees_de_phase_2(tmp_path, causaux_seulement=False, connexions_avant_lecture=False)
    tout = len(charges)
    gardes = sum(len(v) for v in carnets.values())
    assert tout == gardes + audit["connexion_unique"]["ecartes_connexion_minoritaire"], "apres lecture : tout est charge"

    charges.clear()
    entrees_de_phase_2(tmp_path, causaux_seulement=False)             # le choix avant lecture est le defaut
    assert len(charges) == gardes < tout, "avant lecture : seuls les carnets gardes entrent en memoire"


def test_avec_le_raccord_l2_demande_le_choix_reste_apres_la_lecture(tmp_path: Path, monkeypatch) -> None:
    """Le raccord renomme des connexions APRES la lecture : choisir avant lui jetterait des carnets qu'il aurait
    sauves. Quand il est demande, on garde donc l'ancien chemin."""
    _corpus(tmp_path)
    monkeypatch.delenv(raccords.VARIABLE, raising=False)
    sans_raccord = entrees_de_phase_2(tmp_path, causaux_seulement=False, connexions_avant_lecture=False)

    monkeypatch.setenv(raccords.VARIABLE, "1")
    reference = entrees_de_phase_2(tmp_path, causaux_seulement=False, connexions_avant_lecture=False)
    demande = entrees_de_phase_2(tmp_path, causaux_seulement=False, connexions_avant_lecture=True)

    assert demande[1] == reference[1] and demande[2] == reference[2]
    assert reference[2] != sans_raccord[2], "le raccord est bien actif dans ce test"
