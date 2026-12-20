"""Le pilote et le corpus PARTIEL (19/12/2026).

Florent : « C'est extrêmement lent, on ne peut pas se permettre d'attendre plusieurs journées avant que le labo
démarre ». Un corpus partiel (les jours déjà préparés, ``labo_corpus_partiel``) est exploré AVANT la reprise de sa
préparation ; il survit à un redémarrage du pilote tant qu'il passe le contrôle physique ; fermé, la préparation
reprend là où elle s'était arrêtée.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))

import labo_autonome as pilote  # noqa: E402
import labo_corpus_partiel as partiel  # noqa: E402

from hl_observer.backtesting.copy_vault_labo_deux_phases import preparer_tranche  # noqa: E402

PREPARATION = "C:/runtime/labo_deux_phases_20261215_200026"


def _contexte(**change) -> dict:
    base = {"aujourd_hui": "2026-12-19", "poussee_en_cours": False, "autre_moteur": False, "coffre_en_remplissage": False,
            "jours_neufs": 11.0, "memoire_libre_go": 9.0, "memoire_requise_go": 4.0}
    return {**base, **change}


def _etat(*, ouverte: bool = True, de: str | None = PREPARATION) -> dict:
    expl = {"corpus": "x/phase1", "espace": "x", "ouverte": ouverte, "lots": 0, "essais": 0}
    if de is not None:
        expl["corpus_partiel_de"] = de
    return {"jugements_en_avant_le": "2026-12-19", "exploration": expl, "historique": [],
            "preparation": {"dossier": PREPARATION, "depuis_utc": "2026-11-23", "echecs": 0}}


# ---------------------------------------------------------------------------------------------- la décision
def test_un_corpus_partiel_ouvert_de_la_preparation_est_explore_avant_de_la_reprendre() -> None:
    action = pilote.prochaine_action(_etat(), _contexte())
    assert action["action"] == "EXPLORER" and "partiel" in action["pourquoi"]


def test_ferme_le_corpus_partiel_rend_la_main_a_la_preparation() -> None:
    action = pilote.prochaine_action(_etat(ouverte=False), _contexte())
    assert action["action"] == "PREPARER_CORPUS" and action["dossier"] == PREPARATION


def test_une_exploration_ordinaire_ou_le_partiel_d_une_autre_preparation_ne_passe_pas_avant() -> None:
    assert pilote.prochaine_action(_etat(de=None), _contexte())["action"] == "PREPARER_CORPUS"
    assert pilote.prochaine_action(_etat(de="C:/runtime/labo_deux_phases_autre"), _contexte())["action"] == "PREPARER_CORPUS"


def test_le_corpus_partiel_attend_la_memoire_comme_tout_lot_du_moteur() -> None:
    action = pilote.prochaine_action(_etat(), _contexte(memoire_libre_go=2.0, memoire_requise_go=4.0))
    assert action["action"] == "ATTENDRE" and "mémoire" in action["pourquoi"]


def test_la_memoire_demandee_est_celle_d_un_lot_pour_un_corpus_partiel() -> None:
    lot = lambda: 7.5  # noqa: E731
    assert pilote.memoire_requise(_etat(), pause_go=2.5, pour_explorer=lot) == 7.5
    assert pilote.memoire_requise(_etat(ouverte=False), pause_go=2.5, pour_explorer=lot) == 3.5, "préparation"
    assert pilote.memoire_requise(_etat(de=None), pause_go=2.5, pour_explorer=lot) == 3.5, "préparation"
    sans = {"exploration": None, "preparation": None}
    assert pilote.memoire_requise(sans, pause_go=1.0, pour_explorer=lot) == 3.0
    ordinaire = {"exploration": {"ouverte": True}, "preparation": None}
    assert pilote.memoire_requise(ordinaire, pause_go=2.5, pour_explorer=lot) == 7.5


# ---------------------------------------------------------------------------------------------- l'ouverture
def test_ouvrir_le_corpus_partiel_garde_la_preparation_et_range_l_ancienne_exploration() -> None:
    etat = {**_etat(de=None), "historique": [{"du": "19/11"}]}
    etat["exploration"].update(du="22/11", au="13/12", lots=1, essais=64, raison="3 échecs")
    etat["preparation"]["regles_du_pont"] = {"version": "pont.2026-12-15"}
    plan = {"corpus_partiel": {"de": PREPARATION}, "couverture": {"premier_ms": 1_795_392_000_000, "dernier_ms": 1_796_687_999_999}}
    neuf = pilote.ouvrir_le_corpus_partiel(etat, Path("C:/runtime/labo_deux_phases_20261219_150000"), plan=plan,
                                           source=pilote.TELECHARGEMENTS, revision="abc")
    expl = neuf["exploration"]
    assert expl["corpus_partiel_de"] == PREPARATION and expl["corpus_revision"] == "abc" and expl["ouverte"] is True
    assert Path(expl["corpus"]) == Path("C:/runtime/labo_deux_phases_20261219_150000/phase1")
    assert expl["source"] == pilote.TELECHARGEMENTS and expl["regles_du_pont"] == {"version": "pont.2026-12-15"}
    assert expl["du"] == "23/11" and expl["au"] == "07/12" and expl["lots"] == 0
    assert neuf["preparation"] == etat["preparation"], "la préparation reprendra là où elle s'est arrêtée"
    assert neuf["historique"][-1]["du"] == "22/11" and neuf["historique"][-1]["essais"] == 64
    assert etat["exploration"]["du"] == "22/11", "l'état reçu n'est pas modifié"
    assert pilote.partiel_a_explorer(neuf)


def test_un_corpus_partiel_d_une_autre_preparation_ou_sans_preparation_est_refuse() -> None:
    autre = {"corpus_partiel": {"de": "C:/runtime/labo_deux_phases_autre"}, "couverture": {}}
    with pytest.raises(ValueError, match="ne vient pas"):
        pilote.ouvrir_le_corpus_partiel(_etat(), Path("C:/d"), plan=autre, source=pilote.TELECHARGEMENTS, revision="r")
    with pytest.raises(ValueError, match="ne vient pas"):
        pilote.ouvrir_le_corpus_partiel(_etat(), Path("C:/d"), plan={"couverture": {}}, source=pilote.TELECHARGEMENTS,
                                        revision="r")
    with pytest.raises(ValueError, match="aucune préparation"):
        pilote.ouvrir_le_corpus_partiel({"exploration": None, "preparation": None}, Path("C:/d"),
                                        plan={"corpus_partiel": {"de": PREPARATION}}, source=pilote.TELECHARGEMENTS,
                                        revision="r")


# ---------------------------------------------------------------------------------------------- le redémarrage
BORNES = [(0, 999), (1_000, 1_999), (2_000, 2_999)]


def _tranche(corpus: Path, rang: int, debut: int, fin: int) -> None:
    nom = f"t{rang:03d}_{debut}_{fin}"
    preparer_tranche(metaordres=[{"coin": "BTC", "signal_ts_ms": debut + 1, "metaorder_id": f"m{rang}-{debut}"}],
                     carnets={}, sortie=corpus / nom, identite=nom, tranche=(debut, fin))


def _plan(dossier: Path, bornes: list[tuple[int, int]]) -> None:
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / "plan_tranches.json").write_text(json.dumps({
        "tranches": [list(b) for b in bornes], "heures_par_tranche": 2,
        "couverture": {"continue": True, "trous": [], "recouvrements": [], "tranches_illisibles": [],
                       "premier_ms": bornes[0][0], "dernier_ms": bornes[-1][1]}}), encoding="utf-8")
    (dossier / "DEMANDE.json").write_text(json.dumps({"depuis_utc": "1970-01-01"}), encoding="utf-8")


def _machine(racine: Path) -> tuple[Path, Path, Path]:
    """Un ancien corpus COMPLET plus récent (comme celui du coffre, jusqu'au 13/12), une préparation en cours, et son
    corpus partiel ; l'état du pilote pointe le partiel."""
    ancien = racine / "runtime" / "labo_deux_phases_20261213_103553"
    _plan(ancien, [(5_000, 5_999)])
    _tranche(ancien / "phase1", 1, 5_000, 5_999)
    preparation = racine / "runtime" / "labo_deux_phases_20261215_200026"
    _plan(preparation, BORNES + [(3_000, 3_999)])
    for rang, (debut, fin) in enumerate(BORNES, start=1):
        _tranche(preparation / "phase1", rang, debut, fin)
    dossier = partiel.creer_corpus_partiel(racine, preparation, 3, horloge=lambda: 1_797_700_000.0)
    etat = {"jugements_en_avant_le": "2026-12-19", "historique": [],
            "exploration": pilote.nouvelle_exploration(ancien / "phase1", ancien, plan=None, depuis_utc="1970-01-01"),
            "preparation": {"dossier": str(preparation), "depuis_utc": "1970-01-01", "echecs": 0}}
    plan = json.loads((dossier / "plan_tranches.json").read_text(encoding="utf-8"))
    etat = pilote.ouvrir_le_corpus_partiel(etat, dossier, plan=plan, source=pilote.TELECHARGEMENTS,
                                           revision=pilote.revision_des_manifestes(dossier / "phase1"))
    premier = pilote.Pilote(racine, lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None)
    premier.ecrire_l_etat(etat)
    return ancien, preparation, dossier


def test_au_redemarrage_le_pilote_garde_le_corpus_partiel_verifie(tmp_path: Path) -> None:
    _ancien, preparation, dossier = _machine(tmp_path)
    relance = pilote.Pilote(tmp_path, lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None)
    etat = relance.lire_l_etat()
    assert Path(etat["exploration"]["corpus"]) == dossier / "phase1", "pas remplacé par le corpus complet plus récent"
    assert etat["exploration"]["corpus_partiel_de"] == str(preparation) and pilote.partiel_a_explorer(etat)
    assert not any(h.get("raison_reprise") for h in etat["historique"])


def test_au_redemarrage_un_corpus_partiel_altere_est_remplace_et_dit(tmp_path: Path) -> None:
    ancien, _preparation, dossier = _machine(tmp_path)
    # Un lien dur : altérer le partiel, c'est altérer la préparation. Le contrôle physique le voit des deux côtés.
    with (dossier / "phase1" / "t002_1000_1999" / "metaordres.jsonl").open("a", encoding="utf-8") as flux:
        flux.write('{"altere": true}\n')
    relance = pilote.Pilote(tmp_path, lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None)
    etat = relance.lire_l_etat()
    assert Path(etat["exploration"]["corpus"]) == ancien / "phase1"
    assert etat["historique"][-1]["raison_reprise"] == "GENERATION_DU_CORPUS_MODIFIEE_OU_INVALIDE"


class _Outils:
    def __init__(self) -> None:
        self.appels: list[list[str]] = []

    def lancer(self, commande: list, *, lourd: bool = False, sortie: Path | None = None) -> dict:
        self.appels.append([str(c) for c in commande])
        if sortie is not None:
            sortie.parent.mkdir(parents=True, exist_ok=True)
            sortie.write_text("ok\n", encoding="utf-8")
        return {"code": 0, "duree_s": 1.0, "pic_go": 1.0 if lourd else 0.1}


def test_un_tour_lance_le_moteur_sur_le_corpus_partiel_et_non_la_preparation(tmp_path: Path) -> None:
    _ancien, _preparation, dossier = _machine(tmp_path)
    outils = _Outils()
    stats = {"essais": 64, "comptes": 60, "positifs": 0, "jours_actifs_max": 1, "meilleur": None}
    conducteur = pilote.Pilote(tmp_path, lancer=outils.lancer, observer=lambda _e: _contexte(),
                               lire_les_essais=lambda _e: stats, lire_le_jugement=lambda _e: None, dire=lambda _t: None,
                               heure=lambda: "15:00", candidats=lambda _r: [])
    assert conducteur.un_tour()["action"] == "EXPLORER"
    moteur = outils.appels[0]
    assert "--phase" in moteur and moteur[moteur.index("--phase") + 1] == "2"
    assert Path(moteur[moteur.index("--sortie") + 1]) == dossier / "phase1"
    assert Path(moteur[moteur.index("--plan") + 1]) == dossier / "plan_tranches.json"
    etat = conducteur.lire_l_etat()
    assert etat["exploration"]["lots"] == 1 and etat["exploration"]["corpus_partiel_de"], "le lien au partiel est gardé"
    assert etat["preparation"]["dossier"].endswith("labo_deux_phases_20261215_200026")


# ---------------------------------------------------------------------------------------------- le démarrage
def test_le_premier_lot_du_corpus_partiel_passe_avant_les_juges_du_jour_qui_suivent_aussitot() -> None:
    """Le 18/12, les juges du jour ont pris 74 min avant tout calcul : un corpus partiel est fait pour démarrer vite.
    Son PREMIER lot passe avant eux ; ils passent juste après, le même jour (rien n'est sauté)."""
    pas_juge = {**_etat(), "jugements_en_avant_le": "2026-12-18"}
    action = pilote.prochaine_action(pas_juge, _contexte())
    assert action["action"] == "EXPLORER"
    apres_un_lot = {**pas_juge, "exploration": {**pas_juge["exploration"], "lots": 1}}
    assert pilote.prochaine_action(apres_un_lot, _contexte())["action"] == "JUGER_EN_AVANT"
    ordinaire = {**pas_juge, "exploration": {**pas_juge["exploration"], "corpus_partiel_de": None}}
    assert pilote.prochaine_action(ordinaire, _contexte())["action"] == "JUGER_EN_AVANT"
    sans_memoire = pilote.prochaine_action(pas_juge, _contexte(memoire_libre_go=2.0, memoire_requise_go=4.0))
    assert sans_memoire["action"] == "JUGER_EN_AVANT", "sans la mémoire d'un lot, les juges ne sont pas retardés"
    pousse = pilote.prochaine_action(pas_juge, _contexte(poussee_en_cours=True))
    assert pousse["action"] == "ATTENDRE"
