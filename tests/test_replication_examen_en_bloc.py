"""Réplication paper : examen des prix ENTRE deux rééquilibrages, calculé en bloc (10/12/2026) -- résultats IDENTIQUES.

Mesuré le 10/12/2026 : une fois la précision de taille certifiée branchée, les comptes paper détiennent enfin des
positions, et ``examiner_prix_entre_reequilibrages`` relisait CHAQUE instant du panneau (475 414) pour CHAQUE marché
détenu par un appel ``at_one`` : 17 leaders sur 178 en ~80 min (~30 h l'étude entière). La voie en bloc lit les
mêmes prix (prix de la ligne s'il est valide, sinon dernier prix valide encore frais) et refait les mêmes sommes dans
le même ordre. Ces tests comparent les deux voies sur des mondes tirés au hasard OÙ DES POSITIONS SONT TENUES (les
mondes de ``test_replication_indices_grille`` n'en tiennent aucune : l'examen n'y était jamais exercé) : trous de prix,
prix nuls, colonne clairsemée, marché qui cesse de coter pendant qu'on le détient, plafond d'exposition franchi."""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.backtesting import copy_vault_replication_paper as R  # noqa: E402
from hl_observer.backtesting.copy_vault_copiability_entrees import PricePanel  # noqa: E402

DEBUT = 1_794_000_000_000
H = 3_600_000
COINS = ("BTC", "ETH", "SOL", "DOGE", "RARE")


def _monde(graine: int):
    rng = np.random.default_rng(graine)
    n = int(rng.integers(1500, 4000))
    ts = DEBUT + np.cumsum(rng.integers(20_000, 200_000, n)).astype(np.int64)
    px = 100.0 * np.exp(np.cumsum(rng.normal(0, 0.004, (n, len(COINS))), axis=0))
    px[rng.random((n, len(COINS))) < 0.08] = np.nan
    px[rng.random((n, len(COINS))) < 0.01] = 0.0                       # prix nul : jamais un prix
    px[rng.random(n) < 0.6, 4] = np.nan                                 # RARE : colonne clairsemée
    if graine % 2:                                                      # DOGE cesse de coter en cours de route
        px[int(n * rng.uniform(0.3, 0.7)):, 3] = np.nan
    panel = PricePanel(ts=ts, px=px, coins=COINS, provenance="TEST", stale_ms=int(rng.integers(60_000, 900_000)))
    portefeuille = []
    t = int(ts[0]) - int(rng.integers(0, 2 * H))
    while t < int(ts[-1]):
        choix = rng.choice(COINS + ("INCONNU",), size=int(rng.integers(1, 5)), replace=False)
        tailles = {str(c): float(rng.normal(0, 4)) for c in choix}
        nav = float(rng.uniform(150, 1_500)) if rng.random() > 0.03 else None
        portefeuille.append((t, nav, tailles))
        t += int(rng.integers(60_000, 3 * H))
    spreads = {c: float(rng.uniform(0.5, 6)) for c in COINS}
    funding = {c: np.where(rng.random(n) < 0.1, np.nan, rng.normal(0, 1e-5, n)) for c in COINS if rng.random() < 0.8}
    precision = {c: int(rng.integers(0, 5)) for c in COINS}
    return panel, portefeuille, spreads, funding, precision


def _deux_voies(monkeypatch, fonction, *args, **kwargs):
    monkeypatch.setattr(R, "EXAMEN_EN_BLOC", True)
    neuf = fonction(*args, **kwargs)
    monkeypatch.setattr(R, "EXAMEN_EN_BLOC", False)
    ancien = fonction(*args, **kwargs)
    return neuf, ancien


@pytest.mark.parametrize("graine", range(24))
def test_run_replication_rend_exactement_l_examen_instant_par_instant(graine, monkeypatch):
    panel, portefeuille, spreads, funding, precision = _monde(graine)
    for config in (R.ReplicationConfig(), R.ReplicationConfig(leverage_cap=0.3)):
        neuf, ancien = _deux_voies(monkeypatch, R.run_replication, portefeuille, panel, spreads, config,
                                   funding_rates=funding, sz_decimals_by_coin=precision)
        assert neuf == ancien                                    # égalité stricte de tout le bilan
        assert ancien["orders"] > 0                              # des positions ont bien été tenues


@pytest.mark.parametrize("graine", range(6))
def test_decomposer_les_pertes_rend_exactement_l_examen_instant_par_instant(graine, monkeypatch):
    panel, portefeuille, spreads, funding, precision = _monde(100 + graine)
    neuf, ancien = _deux_voies(monkeypatch, R.decomposer_les_pertes, portefeuille, panel, spreads,
                               R.ReplicationConfig(), funding_rates=funding, sz_decimals_by_coin=precision)
    assert neuf == ancien


def test_l_examen_en_bloc_ne_lit_plus_les_prix_un_par_un(monkeypatch):
    panel, portefeuille, spreads, funding, precision = _monde(5)
    appels: list[int] = []
    avant = 0
    vrai = panel.at_one
    object.__setattr__(panel, "at_one", lambda t, c: (appels.append(1), vrai(t, c))[1])
    for en_bloc in (False, True):
        appels.clear()
        monkeypatch.setattr(R, "EXAMEN_EN_BLOC", en_bloc)
        R.run_replication(portefeuille, panel, spreads, R.ReplicationConfig(), funding_rates=funding,
                          sz_decimals_by_coin=precision)
        if en_bloc:
            assert len(appels) < avant / 20                      # restent : prix de pas sans ligne propre
        else:
            avant = len(appels)
            assert avant > 1_000


def _pics_entre_reequilibrages(panel: PricePanel, graine: int) -> PricePanel:
    """BTC multiplié par 12 pendant quelques lignes loin des heures pleines : un compte vendeur passe sous zéro ENTRE
    deux réalignements seulement (seul l'examen des prix intermédiaires peut le voir)."""
    rng = np.random.default_rng(1_000 + graine)
    px = panel.px.copy()
    dans_l_heure = (panel.ts % H)
    candidates = np.flatnonzero((dans_l_heure > 15 * 60_000) & (dans_l_heure < 45 * 60_000))
    for ligne in rng.choice(candidates, size=min(12, len(candidates)), replace=False):
        px[ligne, 0] = abs(px[ligne, 0]) * 12.0 if np.isfinite(px[ligne, 0]) and px[ligne, 0] > 0 else 1_000.0
    return PricePanel(ts=panel.ts, px=px, coins=panel.coins, provenance="TEST", stale_ms=panel.stale_ms)


def test_un_compte_sous_zero_entre_deux_reequilibrages_est_vu_par_les_deux_voies(monkeypatch):
    vus_sous_zero = 0
    for graine in range(12):
        panel, portefeuille, spreads, funding, precision = _monde(200 + graine)
        portefeuille = [(t, nav, {**tailles, "BTC": -abs(tailles.get("BTC", 3.0))}) for t, nav, tailles in portefeuille]
        panel = _pics_entre_reequilibrages(panel, graine)
        neuf, ancien = _deux_voies(monkeypatch, R.run_replication, portefeuille, panel, spreads, R.ReplicationConfig(),
                                   funding_rates=funding, sz_decimals_by_coin=precision)
        assert neuf == ancien
        vus_sous_zero += "EQUITY_NON_POSITIVE" in ancien["reason_codes"]
    assert vus_sous_zero > 0


# 10/12/2026, vérification sur VRAIES données : un leader différait d'un ulp (écart d'exposition max 102.46914 contre
# 102.46914000000001). ``sum()`` de Python (3.12+) additionne les flottants avec une compensation de Neumaier ; la
# voie en bloc doit refaire CETTE somme, pas une addition pas à pas. Mondes à beaucoup de marchés et prix d'ordres de
# grandeur très différents : là où l'arrondi d'une addition pas à pas se voit.
BEAUCOUP = tuple(f"C{i}" for i in range(14))


def _monde_large(graine: int):
    rng = np.random.default_rng(graine)
    n = int(rng.integers(1500, 3000))
    ts = DEBUT + np.cumsum(rng.integers(20_000, 200_000, n)).astype(np.int64)
    niveaux = 10.0 ** rng.uniform(-4, 5, len(BEAUCOUP))
    px = niveaux * np.exp(np.cumsum(rng.normal(0, 0.004, (n, len(BEAUCOUP))), axis=0))
    px[rng.random((n, len(BEAUCOUP))) < 0.03] = np.nan
    minute = ts % H                                               # hausses brèves ENTRE deux réalignements : le
    pics = (minute > 20 * 60_000) & (minute < 40 * 60_000) & (rng.random(n) < 0.05)   # maximum vient de l'examen
    px[pics] *= rng.uniform(1.2, 1.6, (int(pics.sum()), 1))
    panel = PricePanel(ts=ts, px=px, coins=BEAUCOUP, provenance="TEST", stale_ms=600_000)
    portefeuille = []
    t = int(ts[0])
    while t < int(ts[-1]):
        choix = rng.choice(BEAUCOUP, size=int(rng.integers(6, len(BEAUCOUP))), replace=False)
        tailles = {str(c): float(rng.normal(0, 1) * 30.0 / niveaux[BEAUCOUP.index(str(c))]) for c in choix}
        portefeuille.append((t, float(rng.uniform(300, 1_000)), tailles))
        t += int(rng.integers(60_000, 3 * H))
    spreads = {c: float(rng.uniform(0.5, 6)) for c in BEAUCOUP}
    funding = {c: rng.normal(0, 1e-5, n) for c in BEAUCOUP}
    precision = {c: 6 for c in BEAUCOUP}
    return panel, portefeuille, spreads, funding, precision


@pytest.mark.parametrize("graine", range(12))
def test_beaucoup_de_marches_meme_somme_au_bit_pres(graine, monkeypatch):
    panel, portefeuille, spreads, funding, precision = _monde_large(500 + graine)
    neuf, ancien = _deux_voies(monkeypatch, R.run_replication, portefeuille, panel, spreads, R.ReplicationConfig(),
                               funding_rates=funding, sz_decimals_by_coin=precision)
    assert neuf == ancien
    assert ancien["orders"] > 0


def test_la_somme_en_bloc_est_celle_de_python():
    import math
    rng = np.random.default_rng(7)
    for _ in range(400):
        termes = [rng.normal(0, 1, 40) * 10.0 ** float(rng.integers(-8, 12)) for _ in range(int(rng.integers(1, 30)))]
        for terme in termes:
            if rng.random() < 0.1:
                terme[rng.random(40) < 0.3] = -0.0
        bloc = R._somme_comme_python(termes)
        for i in range(40):
            attendu = sum(float(terme[i]) for terme in termes)
            assert bloc[i] == attendu and math.copysign(1, bloc[i]) == math.copysign(1, attendu)


GARDE_X1 = R.ReplicationConfig(marge_plafond=0.10, seuil_garde=0.95)


@pytest.mark.parametrize("graine", range(16))
def test_avec_la_garde_x1_les_deux_voies_restent_identiques(graine, monkeypatch):
    """La garde MODIFIE le compte entre deux réalignements : la voie en bloc doit s'arrêter à l'instant de la
    réduction, l'appliquer comme la voie instant par instant, puis reprendre (10/12/2026)."""
    for monde in (_monde, _monde_large):
        panel, portefeuille, spreads, funding, precision = monde(700 + graine)
        for config in (GARDE_X1, replace(GARDE_X1, rebalance_ms=4 * H, band_fraction=0.10)):
            neuf, ancien = _deux_voies(monkeypatch, R.run_replication, portefeuille, panel, spreads, config,
                                       funding_rates=funding, sz_decimals_by_coin=precision)
            assert neuf == ancien


def test_la_garde_est_bien_exercee_par_ces_mondes(monkeypatch):
    monkeypatch.setattr(R, "EXAMEN_EN_BLOC", True)
    total = 0
    for graine in range(16):
        for monde in (_monde, _monde_large):
            panel, portefeuille, spreads, funding, precision = monde(700 + graine)
            total += R.run_replication(portefeuille, panel, spreads, GARDE_X1, funding_rates=funding,
                                       sz_decimals_by_coin=precision)["orders_guard"]
    assert total >= 20
