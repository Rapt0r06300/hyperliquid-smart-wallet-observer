"""Suivi en avant du portage en marge de portefeuille (6/12/2026) : gel avant le premier jour, jours jamais vus seulement,
verdict écrit une fois après 28 jours, critère écrit d'avance."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import etude_portage_elargi as E  # noqa: E402
import portage_marge_portefeuille_en_avant as A  # noqa: E402

AVANT = 1796000000.0                                        # 2026-12-01 : avant le premier jour (7/12)
APRES = 1797000000.0                                        # 2026-12-12 : trop tard pour geler


def _journaux(jours_avant: int, jours_apres: int, funding: float):
    import pandas as pd

    premier = E.jour_utc(A.PROTOCOLE["du"])
    index = list(range(premier - jours_avant, premier + jours_apres))
    j = pd.DataFrame({"funding": [funding] * len(index), "couverture": [0.0] * len(index), "prix": [1.0] * len(index)},
                     index=index)
    return {"@107|HYPE": j.copy(), "@142|BTC": j.copy()}, {"@107|HYPE": 0.0012, "@142|BTC": 0.0012}


def test_le_gel_ne_s_ecrit_qu_une_fois_et_avant_le_premier_jour(tmp_path: Path) -> None:
    assert A.pre_enregistrer(tmp_path, maintenant_s=APRES) is None
    assert A.pre_enregistrer(tmp_path, maintenant_s=AVANT)["protocole"] == A.PROTOCOLE
    assert A.pre_enregistrer(tmp_path, maintenant_s=AVANT + 1)["ecrit_a"] == AVANT


def test_rien_n_est_juge_sans_gel_et_seuls_les_jours_jamais_vus_comptent(tmp_path: Path) -> None:
    journaux, couts = _journaux(200, 10, 0.0004)
    assert A.juger(tmp_path, journaux, couts)["etat"] == "REFUS"
    A.pre_enregistrer(tmp_path, maintenant_s=AVANT)
    attente = A.juger(tmp_path, journaux, couts)
    assert attente["etat"] == "ATTEND_SES_JOURS" and attente["jours"] == 10, "les 200 jours d'avant ne comptent pas"
    assert A.consigner(tmp_path, attente) is None


def test_le_verdict_suit_le_critere_ecrit_et_ne_s_ecrit_qu_une_fois(tmp_path: Path) -> None:
    A.pre_enregistrer(tmp_path, maintenant_s=AVANT)
    bon = A.juger(tmp_path, *_journaux(0, 30, 0.0004))
    assert bon["etat"] == "JUGE" and bon["verdict"] == "CONFIRME" and bon["marge_pct_an"] > bon["classique_pct_an"]
    assert A.consigner(tmp_path, bon)["verdict"] == "CONFIRME"
    mauvais = A.juger(tmp_path, *_journaux(0, 30, -0.0004))
    assert mauvais["verdict"] == "NON_CONFIRME"
    assert A.consigner(tmp_path, mauvais)["verdict"] == "CONFIRME", "le premier verdict ne se réécrit pas"
