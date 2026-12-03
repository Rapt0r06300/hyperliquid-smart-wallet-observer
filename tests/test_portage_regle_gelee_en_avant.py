"""Le test EN AVANT de la regle de portage gelee, ecrit le 2/12/2026 avant son premier jour.

DECISION DE FLORENT (2/12/2026, 11:44) : le portage et le depot dans HLP deviennent candidats officiels du compte PAPER
de 100 USD ; ils ne seront promus que si leur suivi en avant passe. La regle gelee a deja passe une fenetre jamais
regardee (19/10 - 29/11 : +0,40 % du capital) et les tests de sur-ajustement (PBO 5,5 a 10,7 %). Il lui manque ce que
la mission appelle le suivi en avant : des jours POSTERIEURS a tout ce qui a ete regarde.

Ce qui est verifie ici : c'est le MEME gel (regle, univers, couts, reference, critere) et le MEME juge
(``etude_portage_elargi.evaluer_gel``, non modifie) ; seule la fenetre change ; le protocole ne s'ecrit qu'avant son
premier jour ; le premier jugement ne s'ecrit qu'une fois, et pas avant 28 jours.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import etude_portage_elargi as E  # noqa: E402
import portage_regle_gelee_en_avant as outil  # noqa: E402

DEBUT = E.jour_utc("2026-12-03")
MINUIT = dt.datetime(2026, 12, 3, tzinfo=dt.timezone.utc).timestamp()
REGLE = {"L": 3, "seuil_pct_an": 8.0, "places": 1}


def _paire(premier_jour: int, jours: int, funding_par_heure: float) -> pd.DataFrame:
    heures = np.arange(24 * premier_jour, 24 * (premier_jour + jours))
    stable = pd.Series(100.0, index=heures)
    return E.journal_paire(stable, stable, pd.Series(funding_par_heure, index=heures))


def _gel(tmp_path: Path, cout: float = 0.002) -> dict:
    return E.geler(tmp_path, regle=REGLE, univers={"A|a": cout}, reference=("A|a",), premier_jour=20_030)


def test_la_fenetre_en_avant_reprend_le_gel_et_ne_change_que_ses_jours(tmp_path: Path) -> None:
    gel = _gel(tmp_path)
    avant = json.dumps(gel, sort_keys=True)
    en_avant = outil.gel_en_avant(gel)
    for cle in ("regle", "univers", "reference", "critere", "code_sha256", "empreinte"):
        assert en_avant[cle] == gel[cle], cle
    assert en_avant["fenetre_intouchee"] == {"premier_jour": DEBUT, "du": "2026-12-03", "jours_minimum": 28}
    assert json.dumps(gel, sort_keys=True) == avant, "le gel d'origine n'est pas touche"
    assert outil.PROTOCOLE["du"] == "2026-12-03" and outil.PROTOCOLE["jours_minimum"] == 28
    assert outil.PROTOCOLE["critere"] == E.CRITERE_GEL, "le critere du gel, mot pour mot"


def test_le_protocole_ne_s_ecrit_qu_avant_son_premier_jour_et_une_seule_fois(tmp_path: Path) -> None:
    gel = _gel(tmp_path)
    assert outil.pre_enregistrer(tmp_path, maintenant_s=MINUIT) is None, "le premier jour a commence : trop tard"
    assert not (tmp_path / outil.PRE).exists()
    premier = outil.pre_enregistrer(tmp_path, maintenant_s=MINUIT - 1.0)
    fichier = tmp_path / outil.PRE
    octets = fichier.read_bytes()
    assert premier["gel_empreinte"] == gel["empreinte"] and premier["protocole"] == outil.PROTOCOLE
    second = outil.pre_enregistrer(tmp_path, maintenant_s=MINUIT - 3600.0)
    assert fichier.read_bytes() == octets and second == premier, "une deuxieme demande ne change rien"


def test_le_jugement_attend_vingt_huit_jours_posterieurs_au_protocole(tmp_path: Path) -> None:
    f, cout = 2e-5, 0.002
    _gel(tmp_path, cout)
    outil.pre_enregistrer(tmp_path, maintenant_s=MINUIT - 1.0)
    court = outil.juger(tmp_path, {"A|a": _paire(DEBUT - 10, 10 + 27, f)})
    assert court["etat"] == "EN_ATTENTE" and court["jours"] == 27, "les 10 jours d'avant le 3/12 ne comptent pas"
    assert outil.consigner(tmp_path, court) is None and not (tmp_path / outil.VERDICT).exists()
    juge = outil.juger(tmp_path, {"A|a": _paire(DEBUT - 10, 10 + 28, f)})
    assert juge["etat"] == "JUGE" and juge["jours"] == 28 and juge["du"] == "2026-12-03"
    # 28 jours de funding, entree ET sortie payees, capital de 2 unites : le meme calcul que la premiere fenetre
    assert abs(juge["regle"]["couts_mesures"]["net_total_pct"] - 100 * (28 * 24 * f - 2 * cout) / 2) < 1e-3
    assert abs(juge["regle"]["couts_doubles"]["net_total_pct"] - 100 * (28 * 24 * f - 4 * cout) / 2) < 1e-3
    assert juge["verdict"] == "CONFIRME_SUR_FENETRE_JAMAIS_REGARDEE" and juge["code_identique_au_gel"] is True


def test_le_premier_jugement_en_avant_s_ecrit_une_seule_fois(tmp_path: Path) -> None:
    _gel(tmp_path)
    outil.pre_enregistrer(tmp_path, maintenant_s=MINUIT - 1.0)
    premier = outil.consigner(tmp_path, {"etat": "JUGE", "verdict": "NON_CONFIRME", "jours": 28})
    fichier = tmp_path / outil.VERDICT
    octets = fichier.read_bytes()
    second = outil.consigner(tmp_path, {"etat": "JUGE", "verdict": "CONFIRME_SUR_FENETRE_JAMAIS_REGARDEE", "jours": 60})
    assert fichier.read_bytes() == octets and premier["verdict"] == second["verdict"] == "NON_CONFIRME"
    assert "ecrit une seule fois" in premier["note"]


def test_sans_protocole_ou_avec_un_autre_gel_rien_n_est_juge(tmp_path: Path) -> None:
    gel = _gel(tmp_path)
    journaux = {"A|a": _paire(DEBUT - 10, 10 + 28, 2e-5)}
    assert outil.juger(tmp_path, journaux)["etat"] == "REFUS", "pas de protocole ecrit d'avance : on ne juge pas"
    outil.pre_enregistrer(tmp_path, maintenant_s=MINUIT - 1.0)
    chemin = tmp_path / E.GEL
    chemin.write_text(json.dumps({**gel, "empreinte": "un-autre-gel"}), encoding="utf-8")
    assert outil.juger(tmp_path, journaux)["etat"] == "REFUS", "le gel n'est plus celui du protocole"
