"""Étude d'événement des déblocages de tokens : seuil, espacement, fenêtres et comptabilité des deux jambes."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import facteurs_marche_deblocages as D  # noqa: E402

from hl_observer.backtesting import facteurs_marche as F  # noqa: E402


def test_un_gros_deblocage_additionne_equipe_et_investisseurs_et_s_espace_de_quatorze_jours():
    cal = [{"coin": "AAA", "jour": 100, "part_du_maximum": 0.003, "categorie": "insiders"},
           {"coin": "AAA", "jour": 100, "part_du_maximum": 0.003, "categorie": "privateSale"},      # 0,6 % à deux : retenu
           {"coin": "AAA", "jour": 105, "part_du_maximum": 0.02, "categorie": "insiders"},           # 5 jours après : écarté
           {"coin": "AAA", "jour": 130, "part_du_maximum": 0.02, "categorie": "insiders"},           # 30 jours après : retenu
           {"coin": "BBB", "jour": 100, "part_du_maximum": 0.05, "categorie": "airdrop"},            # pas des vendeurs initiés
           {"coin": "BBB", "jour": 101, "part_du_maximum": 0.004, "categorie": "insiders"}]          # sous le seuil
    g = D.gros_deblocages(cal)
    assert [(e["coin"], e["jour"]) for e in g] == [("AAA", 100), ("AAA", 130)]
    np.testing.assert_allclose(g[0]["part_du_maximum"], 0.006)


def _panel():
    n = 120
    jours = np.arange(20_000, 20_000 + n)
    close = np.full((n, 3), 100.0)
    close[:, 1] = np.linspace(50.0, 30.0, n)                    # AAA baisse régulièrement
    close[:100, 2] = np.nan                                     # NEUF : coté depuis 20 jours seulement
    volume = np.where(np.isfinite(close), 5e6, np.nan)
    funding = np.where(np.isfinite(close), 0.0, np.nan)
    funding[:, 1] = -0.0005                                     # le vendeur PAIE 0,05 % par jour
    return F.Panel(jours, ("BTC", "AAA", "NEUF"), close, volume, funding, {})


def test_les_fenetres_avant_et_apres_se_touchent_sans_se_chevaucher():
    panel = _panel()
    couts = np.array([0.0005, 0.0010, 0.0010])
    debloc = [{"coin": "AAA", "jour": 20_060, "part_du_maximum": 0.01}, {"coin": "NEUF", "jour": 20_110, "part_du_maximum": 0.01},
              {"coin": "ZZZ", "jour": 20_060, "part_du_maximum": 0.01}, {"coin": "AAA", "jour": 20_118, "part_du_maximum": 0.01}]
    avant, compte = D.evenements(panel, couts, {"debut": 20_010}, debloc, D.FENETRES["avant"])
    apres, _ = D.evenements(panel, couts, {"debut": 20_010}, debloc, D.FENETRES["apres"])
    assert [e["jour_deblocage"] for e in avant] == [20_060, 20_118] and avant[0]["jour_entree"] == 20_052
    assert apres[0]["jour_entree"] == 20_059                    # « après » commence où « avant » finit : la veille
    assert compte == {"deblocages": 4, "coin_absent": 1, "hors_periode": 0, "trop_recent": 1, "volume_insuffisant": 0,
                      "prix_manquant": 0, "funding_manquant": 0}
    e = avant[0]
    np.testing.assert_allclose(e["brut"], -(panel.close[59, 1] / panel.close[52, 1] - 1.0))
    np.testing.assert_allclose(e["portage"], 7 * -0.0005)
    np.testing.assert_allclose(e["net"], e["brut"] - 0.0035 - 2 * 0.0015)
    hors, c2 = D.evenements(panel, couts, {"debut": 20_010}, [debloc[3]], D.FENETRES["apres"])
    assert hors == [] and c2["hors_periode"] == 1               # la sortie tomberait après le dernier jour lu (le verrou)


def test_le_placebo_de_dates_ne_voit_pas_d_effet_la_ou_il_n_y_a_qu_une_derive():
    """Un coin qui baisse tout le temps : vendre « avant un déblocage » gagne, mais pas plus qu'à une date au hasard."""
    n = 700
    jours = np.arange(20_000, 20_000 + n)
    rng = np.random.default_rng(3)
    close = np.full((n, 2), 100.0)
    close[:, 1] = 50.0 * np.exp(np.cumsum(rng.normal(-0.003, 0.01, n)))          # dérive de -0,3 % par jour, partout
    panel = F.Panel(jours, ("BTC", "AAA"), close, np.full((n, 2), 5e6), np.zeros((n, 2)), {})
    debloc = [{"coin": "AAA", "jour": 20_000 + 60 + 30 * k, "part_du_maximum": 0.01} for k in range(18)]
    couts = np.array([0.0005, 0.0010])
    ev, _ = D.evenements(panel, couts, {"debut": 20_010}, debloc, D.FENETRES["avant"])
    observe = float(np.mean([e["net"] for e in ev]))
    assert observe > 0.01                                                     # « ça gagne »...
    pl = D.placebo_dates(panel, couts, {"debut": 20_010}, debloc * 4, D.FENETRES["avant"], observe, tirages=200, graine=1)
    assert pl["tirages"] >= 100 and pl["derive_de_fond_pct"] > 1.0             # ...mais c'est la dérive de fond
    assert pl["p_unilateral"] > 0.05 and abs(pl["exces_sur_la_derive_pct"]) < 1.0
