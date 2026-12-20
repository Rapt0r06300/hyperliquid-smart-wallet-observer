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

import pytest

from hl_observer.backtesting import copy_vault_labo_deux_phases as deux_phases
from hl_observer.backtesting.copy_vault_labo_deux_phases import (
    manifeste_de_provenance_locale,
    preparer_tranche,
)

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("outil_labo_deux_phases", RACINE / "tools" / "labo_deux_phases.py")
outil = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(outil)


def test_affichage_telechargements_distingue_delta_de_tranche_et_cumul() -> None:
    texte = outil._texte_audit_telechargements(
        {"fichiers": {"telecharges": 1}, "fills": {"ecartes": 2}},
        {"fichiers": {"telecharges": 9}, "fills": {"ecartes": 17}},
    )

    assert "tranche" in texte and '"telecharges": 1' in texte and '"ecartes": 2' in texte
    assert "cumul depuis le démarrage" in texte and '"telecharges": 9' in texte and '"ecartes": 17' in texte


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

    def faux_moteur(workspace, corpus_, *, max_trials, continu=False, journal_des_essais=None):
        vus["workspace"], vus["corpus"], vus["journal"] = Path(workspace), Path(corpus_), journal_des_essais
        vus["manifeste"] = json.loads((Path(workspace) / "SAFE_INPUT_MANIFEST.json").read_text(encoding="utf-8"))
        return {"status": "MORE_DATA", "reason": "ESSAI", "candidates_tested": 0}

    monkeypatch.setattr(outil, "phase_2", faux_moteur)
    code = outil.main([str(tmp_path), "--phase", "2", "--sortie", str(corpus), "--espace", str(espace)])
    capsys.readouterr()
    assert code == 0
    assert vus["workspace"] == espace.resolve() and vus["corpus"] == corpus.resolve()
    # 2/12/2026 : l'outil dit au moteur ou la campagne de CE corpus range ses essais (affichage « meilleure strategie »).
    assert vus["journal"] == (tmp_path.resolve() / "runtime" / "codex_research" / "copy_vault_continuous_lab"
                              / vus["manifeste"]["selection_digest"] / "TRIALS.jsonl")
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
    # 2/12/2026 : la phase 1 s'arrete d'elle-meme sous 2,5 Go libres. Ce test, qui parle des NOMS, lisait la memoire de la
    # machine : il a rougi une fois dans la suite pendant un creux de memoire, puis passe seul. La memoire est donnee ici.
    monkeypatch.setattr(outil, "_memoire_libre_go", lambda: 32.0)
    sortie = tmp_path / "phase1"
    bilan = outil.phase_1(tmp_path, [(200, 299), (300, 399)], sortie, premier_rang=3)
    capsys.readouterr()
    assert bilan["tranches_preparees"] == 2
    assert sorted(p.name for p in sortie.iterdir()) == ["t003_200_299", "t004_300_399"]


def test_sous_son_seuil_de_memoire_la_phase_1_s_arrete_avant_de_charger_et_le_dit(tmp_path: Path, capsys, monkeypatch) -> None:
    """Le pendant du test precedent : quand la memoire manque VRAIMENT, aucune tranche n'est chargee et l'arret est dit."""
    charges: list = []
    monkeypatch.setattr(outil, "fills_du_coffre", lambda *a, **k: charges.append(a) or ([], {}))
    monkeypatch.setattr(outil, "_memoire_libre_go", lambda: 1.9)
    bilan = outil.phase_1(tmp_path, [(200, 299), (300, 399)], tmp_path / "phase1", premier_rang=3)
    capsys.readouterr()
    assert bilan["tranches_preparees"] == 0 and not charges
    assert str(bilan["arret"]).startswith("RAM_INSUFFISANTE (1.9 Go libres")


def _phase_1_sans_donnees(monkeypatch, apres_les_fills=lambda: None) -> None:
    monkeypatch.setattr(outil, "positions_du_coffre", lambda *a, **k: ({}, {"status": "ESSAI"}))
    monkeypatch.setattr(outil, "positions_depuis_les_fills", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(outil, "fills_du_coffre", lambda *a, **k: apres_les_fills() or ([], {
        "status": "ESSAI", "lignes_lues": 0, "entrees_rendues": 0, "ecartes_libelle_inconnu": 0, "ecartes_champ_manquant": 0}))
    monkeypatch.setattr(outil, "carnets_du_coffre", lambda *a, **k: ({}, {
        "status": "ESSAI", "lignes_lues": 0, "carnets_gardes": 0, "coins_avec_carnets": 0}))
    monkeypatch.setattr(outil, "_memoire_libre_go", lambda: 20.0)


def test_un_calcul_devenu_trop_lourd_s_arrete_entre_deux_tranches_pour_repartir_leger(tmp_path: Path, capsys,
                                                                                      monkeypatch) -> None:
    """16/12/2026 : le calcul de la phase 1 grossissait d'une tranche à l'autre (14 Go à 04:48, 19,8 Go à 06:38, 24,6 Go
    privés). Il ne regardait que la mémoire libre du PC, pas son propre poids : le garde l'a suspendu à 06:38 et
    attendait 23 Go libres pour le reprendre, ce qui n'arrive jamais (Windows garde la mémoire du suspendu). Labo figé
    six heures. Au-delà d'une part de la mémoire du PC, il s'arrête ENTRE deux tranches, comme faute de mémoire (code 33
    pour le pilote, qui le relance léger dans le même dossier) : rien n'est perdu."""
    poids = [2.0]
    _phase_1_sans_donnees(monkeypatch, apres_les_fills=lambda: poids.__setitem__(0, 12.0))
    monkeypatch.setattr(outil, "_poids_du_calcul_go", lambda: (poids[0], 31.9))
    bilan = outil.phase_1(tmp_path, [(200, 299), (300, 399), (400, 499)], tmp_path / "phase1", premier_rang=1)
    sortie = capsys.readouterr().out
    assert bilan["tranches_preparees"] == 1
    assert bilan["motif_arret"] == "RAM_INSUFFISANTE", "même code que le manque de mémoire : reprise sans échec compté"
    assert str(bilan["arret"]).startswith("CALCUL_TROP_LOURD (12.0 Go")
    assert "rien n'est perdu" in sortie


def test_un_calcul_lourd_des_le_depart_prepare_quand_meme_une_tranche(tmp_path: Path, capsys, monkeypatch) -> None:
    """Sinon il se relancerait sans fin sans jamais avancer."""
    _phase_1_sans_donnees(monkeypatch)
    monkeypatch.setattr(outil, "_poids_du_calcul_go", lambda: (15.0, 31.9))
    bilan = outil.phase_1(tmp_path, [(200, 299), (300, 399)], tmp_path / "phase1", premier_rang=1)
    capsys.readouterr()
    assert bilan["tranches_preparees"] == 1 and bilan["motif_arret"] == "RAM_INSUFFISANTE"


def test_un_calcul_leger_prepare_toutes_ses_tranches(tmp_path: Path, capsys, monkeypatch) -> None:
    _phase_1_sans_donnees(monkeypatch)
    monkeypatch.setattr(outil, "_poids_du_calcul_go", lambda: (outil.PART_DU_PC_MAX * 31.9 - 0.1, 31.9))
    bilan = outil.phase_1(tmp_path, [(200, 299), (300, 399), (400, 499)], tmp_path / "phase1", premier_rang=1)
    capsys.readouterr()
    assert bilan["tranches_preparees"] == 3 and bilan["arret"] is None


# ------------------------------------------------------------------ reprise automatique : codes et dossier du rejeu
def test_une_phase_1_arretee_par_la_memoire_rend_3_et_jamais_un_succes(tmp_path: Path, capsys, monkeypatch) -> None:
    """Le lanceur reprend sur ce code. Avant, « --phase 1 » rendait 0 meme incomplete : un succes fabrique."""
    arrete = {**_bilan_vide(), "arret": "RAM_INSUFFISANTE (1.9 Go libres < 2.5)"}
    monkeypatch.setattr(outil, "phase_1", lambda *a, **k: arrete)
    code = outil.main([str(tmp_path), "--phase", "1", "--plan", str(_plan_de_quatre(tmp_path)), "--sortie", str(tmp_path / "phase1")])
    assert code == 3 and "[INCOMPLET]" in capsys.readouterr().out


def _rejeu(racine: Path, nom: str, *, plan: bool = True, resultat: bool = False, depuis: str | None = None, age: int = 0) -> Path:
    d = racine / "runtime" / nom
    d.mkdir(parents=True)
    if depuis is not None:
        (d / "DEMANDE.json").write_text(json.dumps({"depuis_utc": depuis}), encoding="utf-8")
    if plan:
        (d / "plan_tranches.json").write_text("{}", encoding="utf-8")
    if resultat:
        (d / "RESULTATS_PHASE2.jsonl").write_text("{}\n", encoding="utf-8")
    import os
    os.utime(d, (1_000_000 + age, 1_000_000 + age))
    return d


def test_le_rejeu_non_termine_le_plus_recent_est_repris(tmp_path: Path) -> None:
    _rejeu(tmp_path, "labo_deux_phases_a", depuis="", age=10)
    recent = _rejeu(tmp_path, "labo_deux_phases_b", depuis="", age=20)
    _rejeu(tmp_path, "labo_deux_phases_c", depuis="", resultat=True, age=30)       # termine : jamais rouvert
    assert outil.dossier_du_rejeu(tmp_path) == recent


def test_un_rejeu_termine_n_est_jamais_rouvert_un_dossier_neuf_est_cree(tmp_path: Path) -> None:
    fini = _rejeu(tmp_path, "labo_deux_phases_a", depuis="", resultat=True)
    neuf = outil.dossier_du_rejeu(tmp_path, maintenant=1_796_160_000.0)
    assert neuf != fini and neuf.is_dir() and neuf.parent == tmp_path / "runtime" and neuf.name.startswith("labo_deux_phases_")
    assert json.loads((neuf / "DEMANDE.json").read_text(encoding="utf-8"))["depuis_utc"] == ""
    assert (fini / "RESULTATS_PHASE2.jsonl").exists()


def test_un_corpus_de_replication_ne_reprend_jamais_un_rejeu_d_une_autre_fenetre(tmp_path: Path) -> None:
    complet = _rejeu(tmp_path, "labo_deux_phases_complet", depuis="", age=50)
    ancien = _rejeu(tmp_path, "labo_deux_phases_20261201", plan=True, age=60)         # d'avant DEMANDE.json : fenetre complete
    replication = outil.dossier_du_rejeu(tmp_path, depuis_utc="2026-11-19", maintenant=1_796_160_000.0)
    assert replication not in (complet, ancien)
    assert json.loads((replication / "DEMANDE.json").read_text(encoding="utf-8"))["depuis_utc"] == "2026-11-19"
    assert outil.dossier_du_rejeu(tmp_path, depuis_utc="2026-11-19") == replication, "le meme dossier est repris, meme sans plan encore"
    assert outil.dossier_du_rejeu(tmp_path) == ancien, "sans demande : le rejeu de fenetre complete le plus recent"


def test_la_commande_ecrit_le_dossier_du_rejeu_dans_le_fichier_que_le_lanceur_lit(tmp_path: Path, capsys) -> None:
    fichier = tmp_path / "dossier.txt"
    code = outil.main([str(tmp_path), "--dossier-du-rejeu", str(fichier), "--depuis-utc", "2026-11-19"])
    capsys.readouterr()
    assert code == 0
    dossier = Path(fichier.read_text(encoding="utf-8").strip())
    assert dossier.is_dir() and dossier.parent == tmp_path.resolve() / "runtime"


# ------------------------------------------------------------------ le lot choisi par l'apprenant (2/12/2026)
def test_le_moteur_n_essaie_que_les_points_choisis_puis_reprend_sa_suite(monkeypatch, tmp_path: Path) -> None:
    """« Il faut que les backtests & replays s'ameliorent a chaque passage » : l'apprenant choisit QUELS points de la
    suite du moteur essayer. Le moteur n'est pas modifie : sa fonction de tirage rend « rien » pour les points non
    choisis, comme elle le fait deja pour une combinaison impossible, et il passe au suivant. Un essai garde donc son
    numero de suite et ses reglages d'origine. Apres le dernier point choisi, la suite reprend normalement ; apres le
    lot (ou une panne), le tirage d'origine est remis en place."""
    from hl_observer.backtesting import copy_vault_local_lab as moteur

    origine = moteur._candidate_parameters
    essayes: list[int] = []

    def faux_lot(_espace, *, max_trials, **_options):
        indice = 100                                   # la campagne en est au point n° 100
        while len(essayes) < max_trials and indice < 5_000:      # borne : un tirage casse doit echouer, pas tourner sans fin
            if moteur._candidate_parameters(indice) is not None:
                essayes.append(indice)
            indice += 1
        return {"status": "MORE_DATA", "candidates_tested": len(essayes)}

    monkeypatch.setattr(moteur, "run_local_campaign", faux_lot)
    valides = [i for i in range(100, 400) if origine(i) is not None]
    choisis = [valides[3], valides[40], valides[41], valides[90]]
    outil.phase_2(tmp_path, tmp_path, max_trials=6, indices_choisis=choisis)
    assert essayes[:4] == choisis, "seuls les points choisis, dans l'ordre de la suite"
    assert essayes[4:] == [i for i in valides if i > choisis[-1]][:2], "puis la suite reprend apres le dernier choisi"
    assert moteur._candidate_parameters is origine, "le tirage d'origine est remis en place"

    def lot_en_panne(_espace, **_options):
        raise RuntimeError("panne")

    monkeypatch.setattr(moteur, "run_local_campaign", lot_en_panne)
    with pytest.raises(RuntimeError):
        outil.phase_2(tmp_path, tmp_path, max_trials=6, indices_choisis=choisis)
    assert moteur._candidate_parameters is origine, "meme apres une panne"


def test_sans_points_choisis_le_tirage_du_moteur_n_est_pas_touche(monkeypatch, tmp_path: Path) -> None:
    from hl_observer.backtesting import copy_vault_local_lab as moteur

    origine = moteur._candidate_parameters
    vus: list[object] = []
    monkeypatch.setattr(moteur, "run_local_campaign",
                        lambda _espace, **_options: vus.append(moteur._candidate_parameters) or {"status": "MORE_DATA"})
    outil.phase_2(tmp_path, tmp_path, max_trials=3)
    assert vus == [origine]


def test_la_liste_des_points_choisis_se_lit_dans_le_fichier_du_cerveau(tmp_path: Path) -> None:
    fichier = tmp_path / "PROPOSITIONS.json"
    fichier.write_text(json.dumps({"choix": [{"indice": 412, "source": "ia"}, {"indice": 305, "source": "statistique"}]}), encoding="utf-8")
    assert outil.lire_les_indices_choisis(fichier) == [305, 412]
    with pytest.raises(ValueError, match="FICHIER_CHOIX_ILLISIBLE"):
        outil.lire_les_indices_choisis(tmp_path / "absent.json")
    fichier.write_text("{illisible", encoding="utf-8")
    with pytest.raises(ValueError):
        outil.lire_les_indices_choisis(fichier)


# ------------------------------------------------------------------ le cerveau du labo (2/12/2026)
def _faux_cerveau(monkeypatch, *, preparer, conclure) -> None:
    import types

    monkeypatch.setitem(sys.modules, "labo_cerveau", types.SimpleNamespace(preparer=preparer, conclure=conclure))


def test_avec_le_cerveau_le_lot_est_compose_avant_et_conclu_apres(monkeypatch, tmp_path: Path, capsys) -> None:
    """« Il faut que les backtests & replays s'ameliorent a chaque passage » : avec --cerveau, l'outil demande au
    cerveau du labo de composer le lot (c'est la que l'IA locale s'allume, puis s'eteint), le moteur n'essaie que ces
    points, puis le cerveau ecrit ce qu'il a appris. Sans --cerveau, rien de tout cela n'est appele."""
    corpus = _corpus(tmp_path)
    espace = tmp_path / "runtime" / "rejeu"
    ordre: list[str] = []
    vus: dict = {}

    def preparer(racine, espace_, *, taille):
        ordre.append("preparer")
        vus["preparer"] = (Path(racine), Path(espace_), taille)
        return {"choix": [{"indice": 7, "source": "ia"}, {"indice": 5, "source": "hasard"}]}

    def conclure(racine, espace_):
        ordre.append("conclure")
        return {"lot": 1}

    def faux_moteur(workspace, corpus_, *, max_trials, continu=False, journal_des_essais=None, indices_choisis=None,
                    borne_du_plan=None):   # 12/12/2026 : le lot du cerveau borne désormais le plan
        ordre.append("moteur")
        vus["indices"] = indices_choisis
        vus["borne"] = borne_du_plan
        return {"status": "MORE_DATA", "reason": "ESSAI", "candidates_tested": 2}

    _faux_cerveau(monkeypatch, preparer=preparer, conclure=conclure)
    monkeypatch.setattr(outil, "phase_2", faux_moteur)
    assert outil.main([str(tmp_path), "--phase", "2", "--sortie", str(corpus), "--espace", str(espace), "--max-trials", "64",
                       "--cerveau"]) == 0
    assert ordre == ["preparer", "moteur", "conclure"]
    assert vus["indices"] == [5, 7] and vus["preparer"] == (tmp_path.resolve(), espace.resolve(), 64)
    assert vus["borne"] == 7, "le plan du cerveau s'arrête à son plus grand indice choisi"
    ordre.clear()
    assert outil.main([str(tmp_path), "--phase", "2", "--sortie", str(corpus), "--espace", str(espace)]) == 0
    capsys.readouterr()
    assert ordre == ["moteur"] and vus["indices"] is None, "sans --cerveau : le lot d'avant, par la suite du moteur"


def test_un_etat_du_cerveau_invalide_refuse_le_lot_non_attribue(monkeypatch, tmp_path: Path, capsys) -> None:
    """Un état scientifique corrompu ne doit pas démarrer une campagne non attribuée."""
    def casse(*_a, **_k):
        raise RuntimeError("registre illisible")

    _faux_cerveau(monkeypatch, preparer=casse, conclure=casse)
    with pytest.raises(outil.LotCerveauIncomplet):
        outil.lot_du_cerveau(tmp_path, tmp_path, 64)
    with pytest.raises(outil.LotCerveauIncomplet):
        outil.conclusion_du_cerveau(tmp_path, tmp_path)
    sortie = capsys.readouterr().out
    assert sortie.count("[REFUS]") == 2 and "registre illisible" in sortie
    _faux_cerveau(monkeypatch, preparer=lambda *a, **k: None, conclure=lambda *a, **k: None)
    with pytest.raises(outil.LotCerveauIncomplet, match="plan attribuable"):
        outil.lot_du_cerveau(tmp_path, tmp_path, 64)


def test_un_echec_de_conclusion_persiste_le_resultat_et_refuse_le_succes(monkeypatch, tmp_path: Path) -> None:
    corpus = _corpus(tmp_path)
    espace = tmp_path / "runtime" / "rejeu"
    resultats = tmp_path / "runtime" / "resultats.jsonl"
    _faux_cerveau(monkeypatch, preparer=lambda *a, **k: {"choix": [{"indice": 4, "source": "statistique"}]},
                  conclure=lambda *a, **k: (_ for _ in ()).throw(OSError("registre indisponible")))
    monkeypatch.setattr(outil, "phase_2", lambda *a, **k: {"status": "MORE_DATA", "candidates_tested": 1})
    code = outil.main([str(tmp_path), "--phase", "2", "--sortie", str(corpus), "--espace", str(espace),
                       "--max-trials", "64", "--cerveau", "--resultats", str(resultats)])
    assert code == 2
    lignes = resultats.read_text(encoding="utf-8").splitlines()
    assert len(lignes) == 1 and json.loads(lignes[0])["resultat"]["candidates_tested"] == 1


# ------------------------------------------------------------------ signaux seuls (4/12/2026, n° 308)
def _faux_coffre(monkeypatch, carnets_lus: list) -> None:
    monkeypatch.setattr(outil, "positions_du_coffre", lambda *a, **k: ({}, {"status": "ESSAI"}))
    monkeypatch.setattr(outil, "positions_depuis_les_fills", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(outil, "fills_du_coffre", lambda *a, **k: ([], {
        "status": "ESSAI", "lignes_lues": 0, "entrees_rendues": 0, "ecartes_libelle_inconnu": 0, "ecartes_champ_manquant": 0}))
    monkeypatch.setattr(outil, "carnets_du_coffre", lambda *a, **k: carnets_lus.append(1) or ({}, {
        "status": "ESSAI", "lignes_lues": 0, "carnets_gardes": 0, "coins_avec_carnets": 0}))
    monkeypatch.setattr(outil, "_memoire_libre_go", lambda: 32.0)


def test_la_phase_1_sans_carnets_ne_lit_aucun_carnet_et_marque_chaque_tranche(tmp_path: Path, capsys, monkeypatch) -> None:
    """Les juges « gros ordres 8 h » ne lisent que les signaux (les prix viennent des bougies du coffre) : leur
    preparation saute les carnets L2, la partie lourde. Chaque tranche le dit, pour que le moteur ne la prenne jamais."""
    lus: list = []
    _faux_coffre(monkeypatch, lus)
    sortie = tmp_path / "phase1"
    bilan = outil.phase_1(tmp_path, [(200, 299), (300, 399)], sortie, sans_carnets=True)
    capsys.readouterr()
    assert bilan["tranches_preparees"] == 2 and not lus, "aucun carnet lu au coffre"
    for dossier in sortie.iterdir():
        assert (dossier / outil.MARQUE_SANS_CARNETS).is_file()
    metaordres, carnets, _audit = deux_phases.charger_tranches_preparees(sortie, sans_carnets=True)
    assert metaordres == [] and not carnets, "le corpus se relit par la porte des juges"


def test_sans_l_option_la_phase_1_lit_toujours_les_carnets_et_ne_marque_rien(tmp_path: Path, capsys, monkeypatch) -> None:
    lus: list = []
    _faux_coffre(monkeypatch, lus)
    sortie = tmp_path / "phase1"
    outil.phase_1(tmp_path, [(200, 299)], sortie)
    capsys.readouterr()
    assert lus == [1]
    assert not any((d / outil.MARQUE_SANS_CARNETS).exists() for d in sortie.iterdir())


def test_l_option_sans_carnets_passe_de_la_ligne_de_commande_a_la_phase_1(tmp_path: Path, capsys, monkeypatch) -> None:
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"tranches": [[200, 299]]}), encoding="utf-8")
    vus: dict = {}

    def phase_1(*a, **k):
        vus.update(k)
        return {"tranches_preparees": 1, "tranches_deja_faites": 0, "metaordres": 0, "lignes_lues_au_coffre": 0,
                "carnets_gardes": 0, "allegement": None, "arret": None}

    monkeypatch.setattr(outil, "phase_1", phase_1)
    code = outil.main([str(tmp_path), "--phase", "1", "--plan", str(plan), "--sortie", str(tmp_path / "phase1"),
                       "--sans-carnets"])
    capsys.readouterr()
    assert code == 0 and vus.get("sans_carnets") is True


def test_le_moteur_refuse_un_corpus_prepare_sans_carnets(tmp_path: Path, capsys, monkeypatch) -> None:
    """Sans carnets, aucun signal n'est executable : explorer ce corpus rendrait « rien ne marche » pour une raison
    de preparation, pas de marche. La phase 2 refuse et le dit."""
    lus: list = []
    _faux_coffre(monkeypatch, lus)
    sortie = tmp_path / "phase1"
    outil.phase_1(tmp_path, [(200, 299)], sortie, sans_carnets=True)
    capsys.readouterr()
    code = outil.main([str(tmp_path), "--phase", "2", "--sortie", str(sortie), "--espace", str(tmp_path / "espace")])
    assert code == 2 and "sans carnets" in capsys.readouterr().out


def test_la_phase_1_ne_fait_pas_regrouper_les_clotures(tmp_path, monkeypatch):
    from hl_observer.backtesting import copy_vault_executable as cv

    base = {"coin": "BTC", "vault": "v", "direction": 1, "dir": "Open Long", "taille_usd": 40}
    fills = [{**base, "action": "ADD", "ts_ms": 1000}, {**base, "action": "ADD", "ts_ms": 1100},
             {**base, "action": "OPEN", "ts_ms": 1200}, {**base, "action": "CLOSE", "ts_ms": 1050}]
    real_cluster = cv.cluster_metaorders
    expected, _ = real_cluster(fills)
    assert len(expected) == 2

    def observe(rows):
        rows = list(rows)
        assert [row["action"] for row in rows] == ["ADD", "ADD", "OPEN"]
        result, audit = real_cluster(rows)
        assert result == expected
        return result, audit

    monkeypatch.setattr(cv, "cluster_metaorders", observe)
    monkeypatch.setattr(outil, "_memoire_libre_go", lambda: 32.0)
    monkeypatch.setattr(outil, "positions_du_coffre", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(outil, "positions_depuis_les_fills", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(outil, "fills_du_coffre", lambda *a, **k: (fills, {
        "status": "ESSAI", "lignes_lues": 4, "entrees_rendues": 4,
        "ecartes_libelle_inconnu": 0, "ecartes_champ_manquant": 0}))
    bilan = outil.phase_1(tmp_path, [(0, 1999)], tmp_path / "phase1", sans_carnets=True)
    assert bilan["tranches_preparees"] == 1


@pytest.mark.parametrize("source", ["positions", "derivees", "transactions", "carnets"])
def test_un_refus_de_source_ne_devient_jamais_une_tranche_prete(tmp_path, monkeypatch, source):
    def reponse(nom, lignes, audit):
        if source == nom:
            return lignes, dict(audit, status="SHARDS_REFUSES", shards_refuses=[{"shard": "test", "motif": "SHA_DIVERGENT"}])
        return lignes, audit

    monkeypatch.setattr(outil, "_memoire_libre_go", lambda: 32.0)
    monkeypatch.setattr(outil, "positions_du_coffre", lambda *a, **k: reponse("positions", {}, {}))
    monkeypatch.setattr(outil, "positions_depuis_les_fills", lambda *a, **k: reponse("derivees", {}, {}))
    monkeypatch.setattr(outil, "fills_du_coffre", lambda *a, **k: reponse("transactions", [], {
        "lignes_lues": 0, "entrees_rendues": 0, "ecartes_libelle_inconnu": 0, "ecartes_champ_manquant": 0}))
    monkeypatch.setattr(outil, "carnets_du_coffre", lambda *a, **k: reponse("carnets", {}, {} if source == "carnets" else {
        "lignes_lues": 0, "carnets_gardes": 0, "coins_avec_carnets": 0}))
    sortie = tmp_path / "phase1"
    bilan = outil.phase_1(tmp_path, [(0, 2499)], sortie)
    assert bilan["motif_arret"] == "SOURCE_COFFRE_INCOMPLETE"
    assert "SHA_DIVERGENT" in bilan["arret"]
    assert not list(sortie.glob("*/MANIFESTE.json"))


def test_reprise_reconstruit_le_manifeste_sans_rubans(tmp_path, monkeypatch):
    sortie = tmp_path / "phase1"
    dossier = sortie / "t001_0_2499"
    dossier.mkdir(parents=True)
    (dossier / "MANIFESTE.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(outil, "_memoire_libre_go", lambda: 32.0)
    monkeypatch.setattr(outil, "positions_du_coffre", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(outil, "positions_depuis_les_fills", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(outil, "fills_du_coffre", lambda *a, **k: ([], {
        "lignes_lues": 0, "entrees_rendues": 0, "ecartes_libelle_inconnu": 0, "ecartes_champ_manquant": 0}))
    monkeypatch.setattr(outil, "carnets_du_coffre", lambda *a, **k: ({}, {
        "lignes_lues": 0, "carnets_gardes": 0, "coins_avec_carnets": 0}))
    b = outil.phase_1(tmp_path, [(0, 2499)], sortie)
    assert b["tranches_preparees"] == 1 and b["tranches_deja_faites"] == 0
    assert (dossier / "metaordres.jsonl").is_file()
    assert outil.phase_1(tmp_path, [(0, 2499)], sortie)["tranches_deja_faites"] == 1


def test_phase_2_refuse_un_plan_dont_une_tranche_manque(tmp_path, monkeypatch):
    corpus = _corpus(tmp_path)
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"tranches": [[0, 2499], [2500, 4999]]}), encoding="utf-8")
    appels = []
    monkeypatch.setattr(outil, "phase_2", lambda *a, **k: appels.append(a) or {"candidates_tested": 1})
    code = outil.main([str(tmp_path), "--phase", "2", "--plan", str(plan), "--sortie", str(corpus),
                       "--espace", str(tmp_path / "resultats")])
    assert code != 0
    assert not appels


@pytest.mark.parametrize("conflit", [True, False])
def test_fusion_distinguant_doublon_identique_et_conflit(tmp_path, conflit):
    for rang, debut, fin in [(1, 0, 2499), (2, 2500, 4999)]:
        nom = outil._nom_de_tranche(rang, debut, fin)
        preparer_tranche(metaordres=[{"metaorder_id": "id", "coin": "BTC", "signal_ts_ms": 1800,
                                    "side": "short" if rang == 2 and conflit else "long",
                                    "notional_usd": 100.}], carnets={}, sortie=tmp_path / nom,
                        identite=nom, tranche=(debut, fin))
    if conflit:
        with pytest.raises(deux_phases.TranchePreparéeInvalide, match="METAORDRE_CONTRADICTOIRE"):
            deux_phases.charger_tranches_preparees(tmp_path)
    else:
        ordres, _, audit = deux_phases.charger_tranches_preparees(tmp_path)
        assert len(ordres) == audit["metaordres_doublons_ecartes"] == 1


def test_phase_2_remet_au_moteur_la_borne_exacte_du_plan_ia(tmp_path, monkeypatch):
    from hl_observer.backtesting import copy_vault_local_lab as moteur
    recu = {}
    def simule(_espace, **options):
        recu.update(options)
        return {"status": "MORE_DATA"}
    monkeypatch.setattr(moteur, "run_local_campaign", simule)
    outil.phase_2(tmp_path, tmp_path, max_trials=2, indices_choisis=[15, 23], borne_du_plan=23)
    assert recu["last_sequence_index"] == 23
    assert recu["max_trials"] == 2


def test_chaque_tranche_preparee_est_compressee_sans_perte_juste_apres_son_manifeste(tmp_path, capsys, monkeypatch):
    """19/12/2026 (« C'est trop lent ») : le labo relit son corpus jusqu'à sept fois avant son premier essai. Chaque
    tranche naît compressée (compression transparente, revérifiée contre son manifeste : `compression_transparente`),
    une fois son manifeste publié, pour qu'un corpus neuf se lise dix fois plus vite."""
    _faux_coffre(monkeypatch, [])
    appels: list = []

    def compresser(dossier, manifeste):
        appels.append((dossier.name, (dossier / "MANIFESTE.json").is_file(), manifeste["identite"]))
        return {"taille": 100, "sur_disque": 10, "compresses": 2}

    monkeypatch.setattr(outil, "compresser_tranche", compresser)
    sortie = tmp_path / "phase1"
    bilan = outil.phase_1(tmp_path, [(200, 299), (300, 399)], sortie, premier_rang=1)
    capsys.readouterr()

    assert bilan["tranches_preparees"] == 2
    assert [nom for nom, _, _ in appels] == sorted(p.name for p in sortie.iterdir())
    assert all(manifeste_publie for _, manifeste_publie, _ in appels), "compressée APRÈS la publication du manifeste"
    assert [identite for _, _, identite in appels] == [nom for nom, _, _ in appels]


def test_le_choix_de_la_taille_dit_ou_il_en_est_a_chaque_relecture_du_corpus(tmp_path: Path, capsys,
                                                                                monkeypatch) -> None:
    """19/12/2026 (« C'est trop lent ») : le choix de la taille relit tout le corpus jusqu'à quatre fois en deux passages
    (≈ 73 Go chacun) sans rien écrire : de 15:09 à 18:25, la fenêtre du labo n'a montré que la ligne de lancement. Chaque
    essai de taille se dit maintenant avant sa relecture, puis son compte, et le chargeur parle aussi."""
    from hl_observer.backtesting import copy_vault_labo_budget as budget

    corpus = _corpus(tmp_path)
    espace = tmp_path / "runtime" / "rejeu"
    vus: list = []

    def faux_planifier_sur(corpus_, *, max_leaders=None, dire=None):
        def planifier(minimum):
            vus.append(capsys.readouterr().out)          # ce qui est affiché AVANT la relecture
            dire("Phase 2 : relecture des tranches preparees (aucune reconstruction)")
            return {"carnets": 900_000 if minimum is None else 1_000, "metaordres": 12, "leaders": 3}
        return planifier

    monkeypatch.setattr(budget, "planifier_sur", faux_planifier_sur)
    monkeypatch.setattr(budget, "mediane_de_la_memoire_libre", lambda: 9.9)
    monkeypatch.setattr(outil, "phase_2", lambda *a, **k: {"status": "MORE_DATA", "candidates_tested": 0})

    assert outil.main([str(tmp_path), "--phase", "2", "--sortie", str(corpus), "--espace", str(espace),
                       "--budget-memoire", "2.2"]) == 0

    apres = capsys.readouterr().out
    assert "[TAILLE] essai 1 : tous les ordres des leaders" in vus[0]
    assert "[TAILLE] essai 2 : ordres de leaders d'au moins" in vus[1]
    tout = "".join(vus) + apres
    assert "Phase 2 : relecture des tranches preparees" in tout
    assert "[TAILLE] essai 1 : 12 metaordres, 900000 carnets" in tout
