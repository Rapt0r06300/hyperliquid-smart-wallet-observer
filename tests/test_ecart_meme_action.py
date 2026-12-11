"""10/12/2026 — Écart de prix d'une MÊME action entre deux bourses HIP-3 (tools/ecart_meme_action.py).

Ce que ces tests verrouillent : la décision se prend sur la minute t, l'entrée se fait à t+1 (jamais au prix qui a
donné le signal), les deux jambes doivent échanger à t+1, la sortie est décidée sur une minute et exécutée à la
suivante, une seule position à la fois par paire, les coûts (frais + demi-écart, quatre exécutions) et le funding sont
comptés dans le bon sens, un fractionnement ou un funding inconnu EXCLUT le trade (rien n'est inventé), et la mesure
refuse de tourner sans pré-enregistrement ou si le protocole a changé depuis."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import ecart_meme_action as E  # noqa: E402

BASE = 29_000_040  # une heure pile (multiple de 60)


def _serie(n: int, *, ecarts_pb: dict[int, float], trous: tuple[int, ...] = ()) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """B vaut 100 ; A vaut 100 × e^(écart) aux indices donnés, 100 ailleurs. ``trous`` : indices où la grille saute
    une minute (les deux jambes n'ont pas échangé à la minute suivante)."""
    m, t = [], BASE
    for i in range(n):
        m.append(t)
        t += 2 if i in trous else 1
    pa = np.array([100.0 * math.exp(ecarts_pb.get(i, 0.0) / 1e4) for i in range(n)])
    return np.array(m, dtype=np.int64), pa, np.full(n, 100.0)


def _mesurer(m, pa, pb, **k):
    reglages = dict(seuil_pb=50.0, sortie_pb=10.0, tenue_min=360, fenetre_ref=5, frais_a=0.0, frais_b=0.0,
                    demi_a=0.0, demi_b=0.0, funding_a=lambda e, x: 0.0, funding_b=lambda e, x: 0.0)
    reglages.update(k)
    return E.trades_d_une_paire(m, pa, pb, **reglages)


def test_un_ecart_qui_disparait_a_la_minute_suivante_ne_rapporte_rien():
    """Le signal vu à t n'est PAS capturable : l'entrée se fait aux prix de t+1, où l'écart a déjà disparu."""
    m, pa, pb = _serie(40, ecarts_pb={10: 100.0})
    trades, _ = _mesurer(m, pa, pb)
    assert len(trades) == 1
    t = trades[0]
    assert t["decision_min"] == m[10] and t["entree_min"] == m[11]
    assert t["net_pb"] == pytest.approx(0.0, abs=1e-9)


def test_un_ecart_qui_se_referme_apres_l_entree_rapporte_l_ecart_moins_les_couts():
    ecarts = {i: 100.0 for i in range(10, 15)}           # A cher de 100 pb de 10 à 14, revient à 15
    m, pa, pb = _serie(40, ecarts_pb=ecarts)
    trades, _ = _mesurer(m, pa, pb, frais_a=1.0, frais_b=0.5, demi_a=2.0, demi_b=3.0)
    assert len(trades) == 1
    t = trades[0]
    assert t["sens_a"] == -1 and t["entree_min"] == m[11]
    assert t["sortie_min"] == m[16] and t["motif"] == "retour"  # décidé à 15, exécuté à 16
    vente_a = pa[11] * (1 - 2.0 / 1e4)
    rachat_a = pa[16] * (1 + 2.0 / 1e4)
    achat_b = 100.0 * (1 + 3.0 / 1e4)
    revente_b = 100.0 * (1 - 3.0 / 1e4)
    attendu = 1e4 * ((vente_a - rachat_a) / vente_a + (revente_b - achat_b) / achat_b) - 2 * (1.0 + 0.5)
    assert t["net_pb"] == pytest.approx(attendu, rel=1e-12)
    assert 80.0 < t["net_pb"] < 90.0       # 99,5 pb d'écart − 3 de frais − 10 de demi-écarts (quatre exécutions)


def test_sans_echange_des_deux_jambes_a_la_minute_suivante_pas_d_entree():
    m, pa, pb = _serie(60, ecarts_pb={i: 100.0 for i in range(30, 35)}, trous=(30, 31, 32, 33, 34))
    trades, compte = _mesurer(m, pa, pb, fenetre_ref=20)
    assert trades == []
    assert compte["entree_impossible"] == 5


def test_la_duree_limite_solde_la_position_a_la_premiere_minute_disponible():
    m, pa, pb = _serie(80, ecarts_pb={i: 100.0 for i in range(10, 80)})
    trades, _ = _mesurer(m, pa, pb, tenue_min=20, fenetre_ref=5)
    t = trades[0]
    assert t["motif"] == "duree" and t["sortie_min"] == m[11] + 20


def test_une_seule_position_a_la_fois():
    m, pa, pb = _serie(120, ecarts_pb={i: 100.0 for i in range(10, 60)})
    trades, _ = _mesurer(m, pa, pb, tenue_min=1000, fenetre_ref=5)
    # l'écart dure : la référence (médiane glissante) le rattrape, la position se solde, puis plus rien ne se recoupe
    entrees = [t["entree_min"] for t in trades]
    sorties = [t["sortie_min"] for t in trades]
    assert all(e > s for e, s in zip(entrees[1:], sorties[:-1], strict=True))


def test_un_fractionnement_dans_la_fenetre_exclut_le_trade():
    m, pa, pb = _serie(40, ecarts_pb={i: 100.0 for i in range(10, 15)})
    trades, compte = _mesurer(m, pa, pb, sauts_a=np.array([m[5]]))
    assert trades == [] and compte["fractionnement"] == 1


def test_un_ecart_aberrant_est_ecarte_et_compte():
    m, pa, pb = _serie(40, ecarts_pb={i: 3000.0 for i in range(10, 15)})
    trades, compte = _mesurer(m, pa, pb, aberrant_pb=2000.0)
    assert trades == [] and compte["aberrant"] >= 1


def test_funding_inconnu_exclut_et_funding_connu_compte_dans_le_bon_sens():
    m, pa, pb = _serie(40, ecarts_pb={i: 100.0 for i in range(10, 15)})
    sans, compte = _mesurer(m, pa, pb, funding_a=lambda e, x: None)
    assert sans == [] and compte["funding_inconnu"] == 1
    base, _ = _mesurer(m, pa, pb)
    avec, _ = _mesurer(m, pa, pb, funding_a=lambda e, x: 3.0, funding_b=lambda e, x: 1.0)
    # A vendu reçoit les 3 pb que paie un acheteur ; B acheté paie 1 pb
    assert avec[0]["net_pb"] == pytest.approx(base[0]["net_pb"] + 3.0 - 1.0)


def test_funding_paye_par_un_acheteur_heure_par_heure():
    """Le coffre range le funding RÉELLEMENT payé à chaque heure pile (``magasin_externe.funding_horaire``) : une heure
    franchie paie SON taux ; une heure absente rend le trade non mesurable (None), rien n'est comblé."""
    heures = np.array([BASE, BASE + 60, BASE + 120], dtype=np.int64)
    taux = np.array([1e-4, 2e-4, 3e-4])
    assert E.funding_paye_long(heures, taux, BASE, BASE + 120) == pytest.approx(2.0 + 3.0)
    assert E.funding_paye_long(heures, taux, BASE - 1, BASE) == pytest.approx(1.0)
    assert E.funding_paye_long(heures, taux, BASE + 1, BASE + 59) == pytest.approx(0.0)
    assert E.funding_paye_long(heures, taux, BASE + 100, BASE + 200) is None   # BASE+180 manque


def test_la_mesure_refuse_sans_pre_enregistrement_ou_si_le_protocole_a_change(tmp_path: Path):
    with pytest.raises(E.ProtocoleNonEnregistre):
        E.verifier_pre_enregistrement(tmp_path)
    E.pre_enregistrer(tmp_path, maintenant="2026-12-10T07:50:00+01:00")
    assert E.verifier_pre_enregistrement(tmp_path)["empreinte"] == E.empreinte(E.PROTOCOLE)
    with pytest.raises(FileExistsError):
        E.pre_enregistrer(tmp_path, maintenant="2026-12-10T08:00:00+01:00")
    chemin = tmp_path / E.PRE
    pre = json.loads(chemin.read_text(encoding="utf-8"))
    pre["empreinte"] = "0" * 64
    chemin.write_text(json.dumps(pre), encoding="utf-8")
    with pytest.raises(E.ProtocoleNonEnregistre):
        E.verifier_pre_enregistrement(tmp_path)


def test_l_univers_est_fixe_d_avance_et_ne_garde_que_des_actions_et_des_etf():
    assert "NVDA" in E.PROTOCOLE["tickers"] and "SNDK" in E.PROTOCOLE["tickers"]
    for exclu in ("GOLD", "SILVER", "ANTH", "UNITREE", "US500", "EUR", "XMR"):
        assert exclu not in E.PROTOCOLE["tickers"]
    assert E.PROTOCOLE["case_principale"] in [c["nom"] for c in E.PROTOCOLE["cases"]]
