"""L'OUTIL du labo en deux phases (``tools/labo_deux_phases.py``) : ce qu'il doit garder et refuser (1/12/2026).

Le 1/12, en voulant rejouer Copy-Vault sur la fenetre fraiche du coffre, quatre manques sont apparus :
  * ce que la fenetre affichait (lignes lues, doublons, positions inconnues, motifs de rejet) n'etait ecrit nulle part ;
  * le manifeste de provenance de la racine (19/11, 8 708 metaordres) ne decrivait plus le corpus prepare (18 602),
    et rien ne le verifiait : la phase 2 explorait un corpus sous l'empreinte d'un autre ;
  * preparer un nouveau plan dans un dossier deja rempli melangeait deux decoupages ;
  * le resultat de la phase 2 n'etait qu'affiche.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from hl_observer.backtesting import copy_vault_labo_deux_phases as deux_phases
from hl_observer.backtesting.copy_vault_labo_deux_phases import manifeste_de_provenance_locale, preparer_tranche

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("outil_labo_deux_phases", RACINE / "tools" / "labo_deux_phases.py")
outil = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(outil)


def test_le_journal_garde_ce_que_la_fenetre_affiche(tmp_path: Path, capsys) -> None:
    journal = tmp_path / "rejeu" / "phase1.log"
    avant = sys.stdout
    code = outil.main([str(tmp_path), "--phase", "1", "--plan", str(tmp_path / "absent.json"), "--journal", str(journal)])
    assert code == 2
    assert sys.stdout is avant, "la sortie de l'ecran est rendue telle quelle apres le passage"
    affiche = capsys.readouterr().out
    ecrit = journal.read_text(encoding="utf-8")
    assert "[REFUS] plan absent" in affiche and "[REFUS] plan absent" in ecrit
    assert ecrit.splitlines()[0].startswith("=== ") and "--phase 1" in ecrit.splitlines()[0], "l'en-tete dit quand et avec quoi"


def test_le_journal_s_allonge_et_ne_remplace_jamais_un_passage_precedent(tmp_path: Path, capsys) -> None:
    journal = tmp_path / "phase1.log"
    arguments = [str(tmp_path), "--phase", "1", "--plan", str(tmp_path / "absent.json"), "--journal", str(journal)]
    outil.main(arguments)
    outil.main(arguments)
    capsys.readouterr()
    assert journal.read_text(encoding="utf-8").count("[REFUS] plan absent") == 2


# ------------------------------------------------------------------ le manifeste doit decrire LE corpus explore
def _corpus(racine: Path, *, notionnel: str = "40") -> Path:
    corpus = racine / "runtime" / "rejeu" / "phase1"
    preparer_tranche(
        metaordres=[{"coin": "BTC", "signal_ts_ms": 1_000, "side": "long", "notional_usd": notionnel}],
        carnets={"BTC": [{"ts_ms": 1_000, "bid": 100.0, "ask": 100.1, "bid_sz": 1.0, "ask_sz": 1.0}]},
        sortie=corpus / "t001_0_2499", identite="t001_0_2499", tranche=(0, 2_499))
    return corpus


def test_un_manifeste_ecrit_pour_ce_corpus_le_decrit(tmp_path: Path) -> None:
    corpus = _corpus(tmp_path)
    manifeste = manifeste_de_provenance_locale(tmp_path, corpus=corpus, sortie=tmp_path / "M.json")
    assert deux_phases.ecart_avec_le_manifeste(manifeste, tmp_path, corpus) is None


def test_la_note_de_provenance_cite_l_index_lu_et_aucune_date_figee(tmp_path: Path) -> None:
    """La note disait « coffre scelle 153/153, code 0, 18/11/2026 » quel que soit le jour : une date fausse des le 19."""
    corpus = _corpus(tmp_path)
    manifeste = manifeste_de_provenance_locale(tmp_path, corpus=corpus, sortie=tmp_path / "M.json")
    assert "18/11/2026" not in manifeste["provenance_note"] and "153/153" not in manifeste["provenance_note"]
    assert manifeste["source_index_sha256"][:12] in manifeste["provenance_note"]
    assert "EXPLORATOIRE" in manifeste["provenance_note"]


def test_un_corpus_re_prepare_n_est_plus_decrit_par_l_ancien_manifeste(tmp_path: Path) -> None:
    """Le cas reel du 19/11 : manifeste ecrit a 01:08 (8 708 metaordres), corpus re-prepare a 13:25 (18 602)."""
    corpus = _corpus(tmp_path)
    manifeste = manifeste_de_provenance_locale(tmp_path, corpus=corpus, sortie=tmp_path / "M.json")
    _corpus(tmp_path, notionnel="55")
    motif = deux_phases.ecart_avec_le_manifeste(manifeste, tmp_path, corpus)
    assert motif is not None and motif.startswith("MANIFESTE_ETRANGER_AU_CORPUS")


def test_un_manifeste_sans_inventaire_ne_decrit_aucun_corpus(tmp_path: Path) -> None:
    motif = deux_phases.ecart_avec_le_manifeste({}, tmp_path, _corpus(tmp_path))
    assert motif is not None and motif.startswith("MANIFESTE_ETRANGER_AU_CORPUS")


def test_la_phase_2_refuse_un_manifeste_qui_ne_decrit_pas_le_corpus(tmp_path: Path, capsys, monkeypatch) -> None:
    corpus = _corpus(tmp_path)
    manifeste_de_provenance_locale(tmp_path, corpus=corpus)             # le manifeste de la racine, juste a cet instant
    _corpus(tmp_path, notionnel="55")                                   # puis le corpus est re-prepare
    lances: list = []
    monkeypatch.setattr(outil, "phase_2", lambda *a, **k: lances.append(a) or {"status": "X"})
    code = outil.main([str(tmp_path), "--phase", "2", "--sortie", str(corpus)])
    affiche = capsys.readouterr().out
    assert code == 2 and not lances, "le moteur n'est pas lance sur un corpus que son manifeste ne decrit pas"
    assert "[REFUS]" in affiche and "MANIFESTE_ETRANGER_AU_CORPUS" in affiche and "--espace" in affiche


def test_la_phase_2_passe_quand_le_manifeste_de_la_racine_decrit_le_corpus(tmp_path: Path, capsys, monkeypatch) -> None:
    corpus = _corpus(tmp_path)
    manifeste_de_provenance_locale(tmp_path, corpus=corpus)
    lances: list = []
    monkeypatch.setattr(outil, "phase_2", lambda *a, **k: lances.append(a) or {"status": "MORE_DATA", "candidates_tested": 1})
    assert outil.main([str(tmp_path), "--phase", "2", "--sortie", str(corpus)]) == 0
    capsys.readouterr()
    assert len(lances) == 1 and Path(lances[0][0]) == tmp_path.resolve()


def test_avec_un_espace_le_manifeste_du_corpus_y_est_ecrit_et_le_moteur_y_travaille(tmp_path: Path, capsys, monkeypatch) -> None:
    corpus = _corpus(tmp_path)
    espace = tmp_path / "runtime" / "rejeu"
    vus: dict = {}

    def faux_moteur(workspace, corpus_, *, max_trials, continu=False):
        vus["workspace"], vus["corpus"] = Path(workspace), Path(corpus_)
        vus["manifeste"] = json.loads((Path(workspace) / "SAFE_INPUT_MANIFEST.json").read_text(encoding="utf-8"))
        return {"status": "MORE_DATA", "reason": "ESSAI", "candidates_tested": 0}

    monkeypatch.setattr(outil, "phase_2", faux_moteur)
    code = outil.main([str(tmp_path), "--phase", "2", "--sortie", str(corpus), "--espace", str(espace)])
    capsys.readouterr()
    assert code == 0
    assert vus["workspace"] == espace.resolve() and vus["corpus"] == corpus.resolve()
    assert deux_phases.ecart_avec_le_manifeste(vus["manifeste"], tmp_path, corpus) is None
    assert not (tmp_path / "SAFE_INPUT_MANIFEST.json").exists(), "le manifeste de la racine n'est ni cree ni touche"


def test_le_resultat_de_la_phase_2_est_garde_et_pas_seulement_affiche(tmp_path: Path, capsys, monkeypatch) -> None:
    corpus = _corpus(tmp_path)
    espace = tmp_path / "runtime" / "rejeu"
    rendus = iter([{"status": "MORE_DATA", "reason": "A", "candidates_tested": 3, "economically_proven": False},
                   {"status": "MORE_DATA", "reason": "B", "candidates_tested": 7, "economically_proven": False}])
    monkeypatch.setattr(outil, "phase_2", lambda *a, **k: next(rendus))
    journal = espace / "RESULTATS_PHASE2.jsonl"
    arguments = [str(tmp_path), "--phase", "2", "--sortie", str(corpus), "--espace", str(espace), "--resultats", str(journal)]
    assert outil.main(arguments) == 0 and outil.main(arguments) == 0
    capsys.readouterr()
    lignes = [json.loads(x) for x in journal.read_text(encoding="utf-8").splitlines()]
    assert [x["resultat"]["candidates_tested"] for x in lignes] == [3, 7], "un passage s'ajoute, il ne remplace pas le precedent"
    manifeste = json.loads((espace / "SAFE_INPUT_MANIFEST.json").read_text(encoding="utf-8"))
    assert lignes[0]["selection_digest"] == manifeste["selection_digest"] and lignes[0]["corpus"] == str(corpus.resolve())
    assert lignes[0]["max_trials"] == 128 and lignes[0]["continu"] is False and isinstance(lignes[0]["ecrit_a"], str)


# ------------------------------------------------------------------ un dossier, un seul plan
def _bilan_vide() -> dict:
    return {"tranches_preparees": 0, "tranches_deja_faites": 0, "metaordres": 0, "lignes_lues_au_coffre": 0,
            "carnets_gardes": 0, "allegement": None, "arret": None}


def test_la_phase_1_refuse_un_dossier_qui_porte_les_tranches_d_un_autre_plan(tmp_path: Path, capsys, monkeypatch) -> None:
    corpus = tmp_path / "phase1"
    (corpus / "t001_0_999").mkdir(parents=True)                         # prepare avec un autre decoupage
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"tranches": [[0, 499], [500, 999]]}), encoding="utf-8")
    lances: list = []
    monkeypatch.setattr(outil, "phase_1", lambda *a, **k: lances.append(a) or _bilan_vide())
    code = outil.main([str(tmp_path), "--phase", "1", "--plan", str(plan), "--sortie", str(corpus)])
    affiche = capsys.readouterr().out
    assert code == 2 and not lances
    assert "[REFUS]" in affiche and "t001_0_999" in affiche and "--sortie" in affiche


def test_la_phase_1_reprend_un_dossier_dont_toutes_les_tranches_sont_du_plan_meme_en_essai_court(
        tmp_path: Path, capsys, monkeypatch) -> None:
    corpus = tmp_path / "phase1"
    (corpus / "t001_0_499").mkdir(parents=True)
    (corpus / "t002_500_999").mkdir(parents=True)                       # deja preparee, au-dela de --max-tranches
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"tranches": [[0, 499], [500, 999]]}), encoding="utf-8")
    lances: list = []
    monkeypatch.setattr(outil, "phase_1", lambda *a, **k: lances.append(a) or _bilan_vide())
    code = outil.main([str(tmp_path), "--phase", "1", "--plan", str(plan), "--sortie", str(corpus), "--max-tranches", "1"])
    capsys.readouterr()
    assert code == 0 and len(lances) == 1 and lances[0][1] == [(0, 499)]


# ------------------------------------------------------------------ preparer une PARTIE du plan (deux fenetres)
def _plan_de_quatre(tmp_path: Path) -> Path:
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"tranches": [[0, 99], [100, 199], [200, 299], [300, 399]]}), encoding="utf-8")
    return plan


def test_les_rangs_ne_preparent_que_leur_part_du_plan_avec_les_noms_du_plan_entier(tmp_path: Path, capsys, monkeypatch) -> None:
    lances: list = []
    monkeypatch.setattr(outil, "phase_1", lambda *a, **k: lances.append((a, k)) or _bilan_vide())
    code = outil.main([str(tmp_path), "--phase", "1", "--plan", str(_plan_de_quatre(tmp_path)),
                       "--sortie", str(tmp_path / "phase1"), "--rangs", "3-4"])
    capsys.readouterr()
    assert code == 0
    (arguments, options), = lances
    assert arguments[1] == [(200, 299), (300, 399)] and options["premier_rang"] == 3


def test_des_rangs_hors_du_plan_sont_refuses(tmp_path: Path, capsys, monkeypatch) -> None:
    lances: list = []
    monkeypatch.setattr(outil, "phase_1", lambda *a, **k: lances.append(a) or _bilan_vide())
    for rangs in ("0-2", "3-9", "4-3", "deux"):
        code = outil.main([str(tmp_path), "--phase", "1", "--plan", str(_plan_de_quatre(tmp_path)),
                           "--sortie", str(tmp_path / "phase1"), "--rangs", rangs])
        assert code == 2 and "[REFUS]" in capsys.readouterr().out, rangs
    assert not lances


def test_une_part_du_plan_ne_lance_jamais_la_phase_2(tmp_path: Path, capsys, monkeypatch) -> None:
    lances: list = []
    monkeypatch.setattr(outil, "phase_1", lambda *a, **k: lances.append("1") or _bilan_vide())
    monkeypatch.setattr(outil, "phase_2", lambda *a, **k: lances.append("2") or {"status": "X"})
    code = outil.main([str(tmp_path), "--phase", "tout", "--plan", str(_plan_de_quatre(tmp_path)),
                       "--sortie", str(tmp_path / "phase1"), "--rangs", "1-2"])
    assert code == 2 and not lances and "[REFUS]" in capsys.readouterr().out


def test_la_phase_1_nomme_ses_dossiers_par_le_rang_dans_le_plan_entier(tmp_path: Path, capsys, monkeypatch) -> None:
    """Deux fenetres qui se partagent le plan doivent ecrire les memes noms qu'une seule : sinon la phase 2 les melange."""
    monkeypatch.setattr(outil, "positions_du_coffre", lambda *a, **k: ({}, {"status": "ESSAI"}))
    monkeypatch.setattr(outil, "positions_depuis_les_fills", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(outil, "fills_du_coffre", lambda *a, **k: ([], {
        "status": "ESSAI", "lignes_lues": 0, "entrees_rendues": 0, "ecartes_libelle_inconnu": 0, "ecartes_champ_manquant": 0}))
    monkeypatch.setattr(outil, "carnets_du_coffre", lambda *a, **k: ({}, {
        "status": "ESSAI", "lignes_lues": 0, "carnets_gardes": 0, "coins_avec_carnets": 0}))
    sortie = tmp_path / "phase1"
    bilan = outil.phase_1(tmp_path, [(200, 299), (300, 399)], sortie, premier_rang=3)
    capsys.readouterr()
    assert bilan["tranches_preparees"] == 2
    assert sorted(p.name for p in sortie.iterdir()) == ["t003_200_299", "t004_300_399"]
