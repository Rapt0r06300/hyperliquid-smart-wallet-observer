"""Portage fixe entre places : toujours vendeur sur Hyperliquid, frais seulement aux entrées et sorties de coins."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import portage_entre_places_fixe as F  # noqa: E402


def test_le_funding_s_encaisse_semaine_apres_semaine_et_les_frais_ne_se_paient_qu_a_l_entree():
    n = 21 * 4
    diff = np.full((n, 2), 1e-4)                                          # Hyperliquid paie 1 bps de plus par fenêtre
    base = np.zeros((n, 2))
    cout = np.array([10.0, 10.0])
    s = F.rejouer_fixe(diff, base, cout, [0, 1])
    assert [x["positions"] for x in s] == [2, 2, 2]
    assert s[0]["frais_bps"] == pytest.approx(10.0) and s[1]["frais_bps"] == 0.0     # 2 coins x 10 / 2 parts, puis plus rien
    assert s[1]["funding_bps"] == pytest.approx(21.0) and s[1]["net_bps"] == pytest.approx(21.0)


def test_un_ecart_de_prix_trop_grand_ou_inconnu_exclut_le_coin_et_la_hausse_d_hyperliquid_coute():
    n = 21 * 3
    diff = np.zeros((n, 2))
    base = np.zeros((n, 2))
    base[20, 1] = 0.5                                                     # coin 1 : deux jetons différents sous un même nom
    base[21:, 0] = np.linspace(0, 0.001, n - 21)                          # Hyperliquid monte de 10 bps contre Binance
    s = F.rejouer_fixe(diff, base, np.zeros(2), [0, 1])
    assert s[0]["positions"] == 1 and s[0]["prix_bps"] < 0                # vendeur sur Hyperliquid : la hausse coûte


def test_le_gel_s_ecrit_une_fois_et_le_suivi_compte_les_frais_d_entree_et_de_sortie(tmp_path):
    import json

    import facteurs_marche as T

    (tmp_path / T.RAPPORTS).mkdir(parents=True)
    (tmp_path / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").write_text(json.dumps({"demi_ecarts_bps": {"BTC": 0.5}}), encoding="utf-8")
    g1 = F.geler(tmp_path, now=1000.0)
    g2 = F.geler(tmp_path, now=2000.0)
    assert g1 == g2 and g1["gele_a"] == 1000.0 and g1["frais_entree_bps"]["BTC"] == 10.5
    r = F.net_depuis_le_gel({"BTC": [(1, 1.0, 2.0), (2, 1.0, 5.0)], "ETH": []}, {"BTC": 10.5})
    assert r["par_coin_bps"] == {"BTC": round(2.0 - 3.0 - 21.0, 3)} and r["net_bps_du_notionnel"] == -22.0
