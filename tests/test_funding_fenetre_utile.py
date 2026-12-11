"""Funding : seules les lignes de la FENÊTRE UTILE du panneau de prix peuvent compter (9/12/2026).

Constat du 9/12/2026 : deux lots externes CryptoHFTData ``asset_ctx`` (3,99 et 2,21 Go compressés, une ligne par seconde
et par coin, historiques depuis avril) demandaient ~75 Go en tuples Python. La réplication papier a été coupée deux
fois ; toutes les études qui lisent le funding étaient bloquées.

``build_funding_rates`` retient, pour chaque instant du panneau, le dernier taux observé s'il date de moins de
``stale_ms``. Une observation après la fin du panneau n'est jamais « la dernière avant » un instant du panneau ; une
observation d'avant ``début - stale_ms`` n'est choisie que si elle est périmée (donc NaN), et rien ne la remplace si on
l'enlève. Seule l'EXISTENCE d'un coin compte encore (un coin vu hors fenêtre reçoit une série de NaN) : on garde donc la
première observation valide de chaque coin hors fenêtre. Verrouille :
- résultat identique AU BIT PRÈS, mêmes clés, avec et sans les lignes inutiles (bords, égalités, -0.0, invalides) ;
- chaque étude qui construit les taux de funding passe la fenêtre au chargeur.
"""
from __future__ import annotations

import ast
import inspect
import math
import sys
from pathlib import Path

import numpy as np
import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from hl_observer.backtesting import copy_vault_copiability as cop  # noqa: E402

STALE = 7_200_000


def _panneau(rng: np.random.Generator) -> cop.PricePanel:
    debut = 1_790_000_000_000
    pas = rng.integers(1_000, 900_000, size=400)
    ts = debut + np.cumsum(pas)
    coins = ("BTC", "ETH", "SOL", "HYPE")
    return cop.PricePanel(ts=ts.astype(np.int64), px=np.ones((len(ts), len(coins))), coins=coins,
                          provenance="test", stale_ms=120_000)


def _observations(rng: np.random.Generator, panel: cop.PricePanel) -> list[tuple]:
    a, b = int(panel.ts[0]), int(panel.ts[-1])
    bords = [a - STALE - 1, a - STALE, a - STALE + 1, a - 1, a, b - 1, b, b + 1, a - 40 * STALE, b + 40 * STALE]
    lignes: list[tuple] = []
    for _ in range(3_000):
        coin = str(rng.choice(["BTC", "ETH", "SOL", "HYPE", "DOGE", "", "XRP"]))
        tirage = rng.random()
        if tirage < 0.15:
            ts = int(rng.choice(bords))
        elif tirage < 0.25:
            ts = int(rng.integers(a - 60 * STALE, a - STALE))           # longtemps avant (historique externe)
        elif tirage < 0.35:
            ts = int(rng.integers(b + 1, b + 60 * STALE))               # après la fin du panneau
        else:
            ts = int(rng.integers(a - STALE, b + 1))
        taux = float(rng.choice([0.0, -0.0, 1e-5, -2e-5, 3e-6, float(rng.normal(0, 1e-5))]))
        lignes.append((coin, ts, taux))
        if rng.random() < 0.05:                                          # même instant, autre taux : égalité de tri
            lignes.append((coin, ts, -taux))
    lignes += [("BTC", None, 1e-5), ("ETH", 1.79e12, 1e-5), ("SOL", True, 1e-5), ("HYPE", -5, 1e-5),
               ("DOGE", a + 10, float("nan")), ("XRP", b + 5, "0.0001"), ("XRP", a - 50 * STALE, "abc"),
               ("ADA", a - 50 * STALE, 1e-5), ("ADA", b + 9, float("inf"))]   # ADA : vu SEULEMENT hors fenêtre
    rng.shuffle(lignes)
    return lignes


def _identiques(x: dict[str, np.ndarray], y: dict[str, np.ndarray]) -> bool:
    return x.keys() == y.keys() and all(x[c].dtype == y[c].dtype and x[c].tobytes() == y[c].tobytes() for c in x)


def test_la_fenetre_utile_suit_le_panneau_et_le_delai_de_peremption() -> None:
    panel = _panneau(np.random.default_rng(0))
    assert cop.fenetre_utile_du_funding(panel) == (int(panel.ts[0]) - STALE, int(panel.ts[-1]))
    assert cop.fenetre_utile_du_funding(panel, stale_ms=60_000) == (int(panel.ts[0]) - 60_000, int(panel.ts[-1]))
    vide = cop.PricePanel(ts=np.zeros(0, dtype=np.int64), px=np.zeros((0, 1)), coins=("BTC",), provenance="t", stale_ms=1)
    assert cop.fenetre_utile_du_funding(vide) is None


@pytest.mark.parametrize("graine", range(12))
def test_les_taux_sont_identiques_au_bit_pres_sans_les_lignes_inutiles(graine: int) -> None:
    rng = np.random.default_rng(graine)
    panel = _panneau(rng)
    lignes = _observations(rng, panel)
    fenetre = cop.fenetre_utile_du_funding(panel)
    utiles = list(cop.funding_utile(lignes, fenetre))
    assert len(utiles) < len(lignes)
    assert _identiques(cop.build_funding_rates(utiles, panel), cop.build_funding_rates(lignes, panel))
    assert "ADA" not in cop.build_funding_rates(lignes, panel)            # hors panneau : jamais de clé
    reste = iter(lignes)                                                  # sous-suite, même ordre, mêmes objets
    assert all(any(u is ligne for ligne in reste) for u in utiles)


def test_sans_fenetre_tout_passe_et_un_coin_vu_seulement_hors_fenetre_garde_sa_cle() -> None:
    panel = _panneau(np.random.default_rng(1))
    a, b = int(panel.ts[0]), int(panel.ts[-1])
    lignes = [("SOL", a - 10 * STALE, 1e-5), ("SOL", b + 10, 2e-5), ("BTC", a + 1, 1e-5)]
    assert list(cop.funding_utile(lignes, None)) == lignes
    utiles = list(cop.funding_utile(lignes, cop.fenetre_utile_du_funding(panel)))
    assert utiles == [("SOL", a - 10 * STALE, 1e-5), ("BTC", a + 1, 1e-5)]
    taux = cop.build_funding_rates(utiles, panel)
    assert set(taux) == {"SOL", "BTC"} and np.isnan(taux["SOL"]).all()
    assert _identiques(taux, cop.build_funding_rates(lignes, panel))
    assert math.isnan(cop._to_float("abc"))


def _oublis_de_fenetre(source: str) -> list[int]:
    oublis = []
    for appel in (n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)):
        if getattr(appel.func, "attr", getattr(appel.func, "id", None)) != "build_funding_rates":
            continue
        for interne in (n for n in ast.walk(appel) if isinstance(n, ast.Call)):
            nom = getattr(interne.func, "id", getattr(interne.func, "attr", None))
            if nom == "load_funding" and "fenetre" not in {k.arg for k in interne.keywords}:
                oublis.append(appel.lineno)
    return oublis


def test_chaque_etude_qui_construit_le_funding_passe_la_fenetre_au_chargeur() -> None:
    import etude_copiabilite as E
    assert not _oublis_de_fenetre(inspect.getsource(E))


def test_aucun_outil_ne_construit_le_funding_sans_fenetre() -> None:
    """Un outil qui lit TOUT le funding pour un panneau bute sur les lots externes géants (~75 Go en tuples)."""
    oublis = {}
    for fichier in sorted((RACINE / "tools").glob("*.py")):
        source = fichier.read_text(encoding="utf-8")
        if "build_funding_rates" in source and "load_funding" in source and (lignes := _oublis_de_fenetre(source)):
            oublis[fichier.name] = lignes
    assert not oublis, oublis


# ------------------------------------------- 9/12/2026 (soir) : les taux sans un tuple Python par observation
# La réplication papier a été coupée une TROISIÈME fois (22:36) : dans la fenêtre du panneau (26/10 -> 8/12), le lot
# externe d'août-novembre apporte à lui seul des dizaines de millions d'observations, et ``build_funding_rates`` en
# gardait chacune dans un tuple Python (~120 octets). Le nouveau calcul garde 16 octets par observation et rend les
# MÊMES taux au bit près (comparé ici à l'ancien calcul, recopié tel quel).
def _ancien_build_funding_rates(observations, panel, *, stale_ms: int = STALE) -> dict[str, np.ndarray]:
    per_coin: dict[str, list[tuple[int, float]]] = {}
    for coin, ts, rate in observations:
        value = cop._to_float(rate)
        if coin and type(ts) is int and ts > 0 and math.isfinite(value):
            per_coin.setdefault(str(coin), []).append((ts, value))
    rates: dict[str, np.ndarray] = {}
    for coin, rows in per_coin.items():
        if panel.column(coin) is None:
            continue
        rows.sort()
        times = np.array([r[0] for r in rows], dtype=np.int64)
        values = np.array([r[1] for r in rows], dtype=np.float64)
        idx = np.searchsorted(times, panel.ts, side="right") - 1
        known = idx >= 0
        idx = np.clip(idx, 0, len(times) - 1)
        aligned = values[idx].copy()
        aligned[~known | ((panel.ts - times[idx]) > stale_ms)] = np.nan
        rates[coin] = aligned
    return rates


@pytest.mark.parametrize("graine", range(12))
def test_les_taux_sont_ceux_de_l_ancien_calcul_au_bit_pres(graine: int) -> None:
    rng = np.random.default_rng(100 + graine)
    panel = _panneau(rng)
    lignes = _observations(rng, panel)
    assert _identiques(cop.build_funding_rates(lignes, panel), _ancien_build_funding_rates(lignes, panel))
    assert _identiques(cop.build_funding_rates(lignes, panel, stale_ms=60_000),
                       _ancien_build_funding_rates(lignes, panel, stale_ms=60_000))
    assert _identiques(cop.build_funding_rates(iter(lignes), panel), _ancien_build_funding_rates(lignes, panel))


def test_les_taux_ne_gardent_pas_un_tuple_python_par_observation() -> None:
    import tracemalloc

    panel = _panneau(np.random.default_rng(3))
    a, b = int(panel.ts[0]), int(panel.ts[-1])
    n = 300_000

    def flux():
        for i in range(n):
            yield ("BTC" if i % 3 else "ETH"), a + (i * 7919) % (b - a), 1e-6 * (i % 97)

    tracemalloc.start()
    try:
        taux = cop.build_funding_rates(flux(), panel)
        _, pic = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert pic < 64 * n, f"pic {pic / n:.0f} octets par observation"   # tuples Python : ~120 ; compact : ~40
    assert _identiques(taux, _ancien_build_funding_rates(flux(), panel))
