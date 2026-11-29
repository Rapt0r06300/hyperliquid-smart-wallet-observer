"""Funding extrême : on prend le côté qui encaisse, les épisodes ne se comptent qu'une fois, la comptabilité est exacte."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import pistes_funding as PF  # noqa: E402


def test_un_episode_de_funding_extreme_donne_un_seul_evenement_du_cote_qui_encaisse():
    n = 200
    funding = np.full((n, 2), 0.00001)
    funding[50:60, 0] = 0.001                                           # dix heures d'affilée très positives : UN épisode
    funding[120, 1] = -0.002                                            # une heure très négative sur l'autre coin
    close = np.full((n, 2), 100.0)
    close[:, 0] = np.linspace(100.0, 90.0, n)                           # le coin 0 baisse : le vendeur gagne
    ev = PF.evenements_funding(funding, close, 0.0005)
    assert [(e["coin"], e["heure"], e["sens"]) for e in ev] == [(0, 50, -1.0), (1, 120, 1.0)]
    e = ev[0]
    np.testing.assert_allclose(e["prix"], -(close[74, 0] / close[50, 0] - 1.0))
    np.testing.assert_allclose(e["funding"], funding[52:76, 0].sum())   # le vendeur encaisse le funding positif des 24 h tenues
    np.testing.assert_allclose(e["net"], e["prix"] + e["funding"] - PF.FRAIS_ALLER_RETOUR)
    np.testing.assert_allclose(ev[1]["funding"], -funding[122:146, 1].sum())   # acheteur : il PAIE le funding positif qui suit
    placebo = PF.evenements_funding(funding, close, 0.0005, decalage_h=-40)
    assert [(p["coin"], p["heure"], p["sens"]) for p in placebo] == [(0, 10, -1.0), (1, 80, 1.0)]   # mêmes épisodes, autre moment


def test_un_funding_manquant_pendant_la_tenue_ecarte_l_evenement():
    funding = np.full((100, 1), 0.00001)
    funding[20, 0] = 0.001
    funding[30, 0] = np.nan
    assert PF.evenements_funding(funding, np.full((100, 1), 50.0), 0.0005) == []


def test_la_vente_sur_funding_negatif_paie_le_funding_et_attend_une_cloture_connue():
    n = 120
    funding = np.full((n, 1), 0.00001)
    funding[41:46, 0] = -0.001                                          # épisode de cinq heures : UN événement
    close = np.full((n, 1), np.nan)
    close[3::4, 0] = np.linspace(100.0, 80.0, n)[3::4]                  # clôtures connues une heure sur quatre (grille 4 h)
    cout = np.array([0.001])
    assert PF.ventes_funding_negatif(funding, close, 0.0005, cout)["net"].size == 0      # aucune clôture à l'heure 41
    v = PF.ventes_funding_negatif(funding, close, 0.0005, cout, attente_max_h=3)
    assert v["heure"].tolist() == [43]                                  # première clôture connue après l'heure 41
    np.testing.assert_allclose(v["prix"][0], -(close[67, 0] / close[43, 0] - 1.0))
    np.testing.assert_allclose(v["funding"][0], funding[45:69, 0].sum())                 # négatif : le vendeur PAIE
    assert v["funding"][0] < 0
    np.testing.assert_allclose(v["net"][0], v["prix"][0] + v["funding"][0] - 0.002)
    np.testing.assert_allclose(v["passe"][0], close[43, 0] / close[19, 0] - 1.0)


def test_les_temoins_ont_un_funding_normal_et_l_exces_se_calcule_a_chute_egale():
    n = 24 * 12
    funding = np.full((n, 2), 0.00001)
    funding[100:130, 1] = -0.001                                        # le coin 1 a un épisode extrême : pas témoin autour
    close = np.column_stack([np.linspace(100.0, 50.0, n), np.linspace(100.0, 50.0, n)])
    t = PF.ventes_temoins(funding, close, 0.0005, np.zeros(2), heure0=0)
    assert set((t["heure"] % 24).tolist()) == {23}                      # une fois par jour, dernière heure du jour
    h1 = t["heure"][t["coin"] == 1]
    assert not ((h1 >= 100) & (h1 <= 130 + 23)).any() and (t["coin"] == 0).sum() > (t["coin"] == 1).sum()
    ev = {"net": np.array([0.05, 0.05]), "passe": np.array([t["passe"][0], 0.5])}
    exces, tableau = PF.exces_a_chute_egale(ev, t, minimum=3)
    b = np.digitize(t["passe"], PF.BORNES_PASSE)
    np.testing.assert_allclose(exces[0], 0.05 - t["net"][b == b[0]].mean())
    assert np.isnan(exces[1]) and "net_temoins_bps" not in tableau["> +10 %"]     # tranche sans témoin : pas d'excès inventé


def test_la_rotation_paie_chaque_jambe_ouverte_ou_fermee_et_la_marge_evite_les_allers_retours():
    #          semaine 0      1            2
    suite = np.array([[0.010, 0.002], [0.010, 0.002], [0.002, 0.010]])
    score = np.array([[0.05, 0.01], [0.050, 0.051], [0.01, 0.05]])     # semaine 1 : B dépasse A d'un cheveu
    sans = PF.simuler_rotation(suite, score, 1, cout=0.001)
    np.testing.assert_allclose(sans["brut"], 0.010 + 0.002 + 0.010)    # A, puis B (changement inutile), puis B
    assert sans["changements"] == 1 + 2 and abs(sans["couts"] - 0.003) < 1e-12        # ouvrir A ; fermer A + ouvrir B
    avec = PF.simuler_rotation(suite, score, 1, cout=0.001, marge=0.01)
    np.testing.assert_allclose(avec["brut"], 0.010 + 0.010 + 0.010)    # la marge garde A en semaine 1, passe à B en semaine 2
    assert avec["changements"] == 3 and avec["net"] > sans["net"]
    tous = PF.simuler_rotation(suite, score, 2, cout=0.001, tous=True)
    np.testing.assert_allclose(tous["brut"], (0.012 + 0.012 + 0.012) / 2)
    assert tous["changements"] == 2                                     # on ouvre les deux une fois, puis plus rien
    rien = PF.simuler_rotation(suite, -score, 1, cout=0.001)
    assert rien == {"brut": 0.0, "couts": 0.0, "net": 0.0, "changements": 0.0}        # aucun funding passé positif : aucune position
