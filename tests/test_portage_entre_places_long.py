"""Funding entre places sur l'historique long : choix sur le passé, prix compté, frais à chaque entrée et sortie, jeton douteux écarté."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import portage_entre_places_long as L  # noqa: E402


def test_une_semaine_rejouee_compte_le_funding_le_prix_et_les_frais():
    diff = np.zeros((30, 3))
    diff[:, 0] = -0.001                                              # coin 0 : funding bien plus bas sur Hyperliquid, tout le temps
    diff[:, 1] = 0.00001                                             # coin 1 : écart trop faible
    diff[:, 2] = 0.002                                               # coin 2 : gros écart mais prix incohérents entre places
    base = np.zeros((30, 3))
    base[:, 0] = -0.02
    base[15:, 0] = -0.005                                            # l'écart de prix se referme pendant la semaine tenue
    base[:, 2] = 1.2                                                 # 120 % d'écart de prix : deux jetons différents
    s = L.rejouer(diff, base, np.array([10.0, 10.0, 10.0]), bloc=10, k=2, seuil=0.0005)
    assert [x["fenetre"] for x in s] == [10, 20] and s[0]["positions"] == 1          # seul le coin 0 passe les filtres
    a = s[0]
    np.testing.assert_allclose(a["funding_bps"], (0.001 * 10) * 1e4 / 2)             # il ACHÈTE sur Hyperliquid : encaisse 10 bps par fenêtre
    np.testing.assert_allclose(a["prix_bps"], (0.015) * 1e4 / 2)                     # −2 % → −0,5 % : la jambe achetée gagne 150 bps
    np.testing.assert_allclose(a["frais_bps"], 10.0 / 2)                             # une entrée
    np.testing.assert_allclose(a["net_bps"], a["funding_bps"] + a["prix_bps"] - a["frais_bps"])
    assert a["pire_ecart_de_prix_bps"] == 0.0                                        # le prix n'est jamais allé contre lui
    assert s[1]["frais_bps"] == 0.0 and s[1]["prix_bps"] == 0.0                      # gardé la semaine suivante : aucun frais


def test_le_choix_ne_voit_que_la_semaine_passee():
    rng = np.random.default_rng(2)
    diff = rng.normal(0.0, 0.0001, (40, 6))
    diff[:10, 4] += 0.003                                            # énorme écart la première semaine...
    diff[10:20, 4] -= 0.003                                          # ... qui s'inverse la semaine où il est tenu
    s = L.rejouer(diff, np.zeros((40, 6)), np.zeros(6), bloc=10, k=1, seuil=0.001)
    assert s[0]["positions"] == 1 and s[0]["funding_bps"] < 0        # choisi sur le passé, il perd : aucun regard vers le futur
    r = L.resumer([{"net_bps": 10.0, "positions": 1, "funding_bps": 12.0, "prix_bps": 0.0, "frais_bps": 2.0, "pire_ecart_de_prix_bps": -5.0}] * 9
                  + [{"net_bps": -30.0, "positions": 1, "funding_bps": -28.0, "prix_bps": 0.0, "frais_bps": 2.0, "pire_ecart_de_prix_bps": -40.0}])
    assert r["semaines"] == 10 and r["pire_semaine_bps"] == -30 and r["pire_ecart_de_prix_en_cours_de_semaine_bps"] == -40
    assert abs(r["net_bps_par_semaine"] - 6.0) < 0.05 and r["semaines_gagnantes"] == 0.9
