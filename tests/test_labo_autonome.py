"""Le pilote du labo : il decide SEUL de la suite, apprend de ses essais et ne s'arrete jamais sur une question.

DEMANDE DE FLORENT (2/12/2026) : « Ameliore a bloc le labo il doit tout gerer seul il doit etre autonome et
s'ameliorer tout seul », puis « et il doit nous amener vers un pnl ultra positif ». Jusque-la c'est moi qui lancais
chaque lot du moteur, relancais apres huit lots, passais les juges, relisais les dates des tests en avant et preparais
un corpus neuf quand le coffre avait fini de se remplir.

CE QUE LE PILOTE FAIT, tour apres tour, avec les outils du labo (meme moteur, meme registre, memes juges) :
  1. il laisse passer une poussee GitHub et tout autre calcul du labo deja ouvert (il attend) ;
  2. une fois par jour il passe les juges des tests en avant (chacun repond « trop tot » tant que ses jours manquent) ;
  3. quand le coffre a fini de se remplir et contient au moins deux jours neufs, il prepare un corpus neuf ;
  4. il lance un lot du moteur sur le corpus courant, puis le juge pre-enregistre des durees longues ;
  5. il APPREND : un corpus qui ne donne aucun essai en gain apres quatre lots est ferme (il n'y brule plus d'essais),
     sauf tant que l'hypothese pre-enregistree peut encore y etre jugee ; il mesure le poids et la duree de ses lots ;
  6. il ecrit ou il en est, en clair et en dollars, sans jamais presenter une perte comme un gain.

Ce qui est verifie ici : la DECISION (pure), l'apprentissage, la conduite d'un tour avec de faux outils, et le bilan.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import labo_autonome as pilote  # noqa: E402
import labo_autonome_textes as textes  # noqa: E402

AUJOURD_HUI = "2026-12-02"


def _expl(lots: int = 1, *, positifs: int = 0, meilleur: float | None = -0.3, verdict: str | None = "TROP_PEU_D_ESSAIS",
          jours: int | None = 5, ouverte: bool = True, echecs: int = 0, prometteurs: int = 0) -> dict:
    fiche = None if meilleur is None else {"numero": 149336, "usd_par_jour": meilleur, "estimation_prudente": None,
                                           "trades": 30, "jours": 5, "duree_ms": 180_000, "mise_usd": 70.0}
    return {"corpus": "runtime/rejeu/phase1", "espace": "runtime/rejeu", "du": "19/11", "au": "29/11",
            "selection_min_usd": 3000.0, "lots": lots, "essais": 64 * lots, "comptes": 58 * lots, "positifs": positifs,
            "prometteurs": prometteurs,
            "meilleur": fiche, "jours_actifs_max": jours, "verdict_R": verdict, "essais_R": 2 * lots,
            "ouverte": ouverte, "raison": None, "echecs_de_suite": echecs, "duree_lot_s": 1260.0, "poids_go": 1.6}


def _etat(exploration: dict | None = None, *, juges_le: str | None = AUJOURD_HUI, preparation: dict | None = None) -> dict:
    return {"jugements_en_avant_le": juges_le, "exploration": exploration, "preparation": preparation, "historique": []}


def _contexte(**change) -> dict:
    base = {"aujourd_hui": AUJOURD_HUI, "poussee_en_cours": False, "autre_moteur": False, "coffre_en_remplissage": False,
            "jours_neufs": 0.0, "memoire_libre_go": 6.0, "memoire_requise_go": 3.2}
    return {**base, **change}


# ---------------------------------------------------------------------------------------------- les priorites
def test_une_poussee_github_passe_d_abord() -> None:
    action = pilote.prochaine_action(_etat(_expl()), _contexte(poussee_en_cours=True))
    assert action["action"] == "ATTENDRE" and "pouss" in action["pourquoi"].lower()


def test_un_autre_calcul_du_labo_deja_ouvert_n_est_jamais_double() -> None:
    action = pilote.prochaine_action(_etat(_expl()), _contexte(autre_moteur=True))
    assert action["action"] == "ATTENDRE" and "autre" in action["pourquoi"]


def test_les_juges_des_tests_en_avant_passent_une_fois_par_jour() -> None:
    assert pilote.prochaine_action(_etat(_expl(), juges_le="2026-12-01"), _contexte())["action"] == "JUGER_EN_AVANT"
    assert pilote.prochaine_action(_etat(_expl()), _contexte())["action"] == "EXPLORER"


def test_un_corpus_neuf_est_prepare_quand_le_coffre_a_fini_et_porte_deux_jours_de_plus() -> None:
    assert pilote.prochaine_action(_etat(_expl()), _contexte(jours_neufs=2.4))["action"] == "PREPARER_CORPUS"
    assert pilote.prochaine_action(_etat(_expl()), _contexte(jours_neufs=1.9))["action"] == "EXPLORER", "trop peu de jours neufs"
    pendant = pilote.prochaine_action(_etat(_expl()), _contexte(jours_neufs=2.4, coffre_en_remplissage=True))
    assert pendant["action"] == "EXPLORER", "le coffre se remplit encore : ses derniers jours ne sont pas complets"
    ferme = pilote.prochaine_action(_etat(_expl(ouverte=False)), _contexte(jours_neufs=2.4, coffre_en_remplissage=True))
    # 4/12/2026 : au lieu d'attendre, le pilote cherche ailleurs (banc des hypotheses) et dit pourquoi
    assert ferme["action"] == "BANC_DES_HYPOTHESES" and "coffre" in ferme["pourquoi"]


def test_le_pilote_n_attend_pas_le_certificateur_quand_ce_que_le_corpus_lit_est_deja_scelle() -> None:
    """MESURE du 2/12/2026 a 17:40. Le certificateur avancait d'un fichier toutes les cinq a six minutes (gros fichiers
    « bbo », 1 604 restants) : des jours de remplissage, pendant lesquels le pilote attendait. Or la preparation d'un
    corpus ne lit pas ces fichiers : sur une tranche reelle, les 2 496 carnets gardes viennent tous de ``book_l2`` ;
    ``bbo``, ``micro_bbo``, ``micro_l2`` et ``venue_book`` sont abandonnees apres 200 lignes (aucun champ de carnet).
    Quand les familles que le corpus lit n'ont plus ete scellees depuis trente minutes, le corpus se prepare."""
    ferme = _etat(_expl(4, ouverte=False))
    pret = _contexte(jours_neufs=2.4, coffre_en_remplissage=True, coffre_utile_stable=True)
    assert pilote.prochaine_action(ferme, pret)["action"] == "PREPARER_CORPUS"
    assert pilote.prochaine_action(_etat(_expl()), pret)["action"] == "PREPARER_CORPUS", "des jours neufs passent avant un lot de plus"
    pas_pret = _contexte(jours_neufs=2.4, coffre_en_remplissage=True, coffre_utile_stable=False)
    assert pilote.prochaine_action(ferme, pas_pret)["action"] == "BANC_DES_HYPOTHESES", "il cherche ailleurs en attendant"
    assert pilote.prochaine_action(_etat(None), _contexte(jours_neufs=None, coffre_en_remplissage=True, coffre_utile_stable=True))[
        "action"] == "PREPARER_CORPUS"


def test_le_dernier_scellement_utile_se_lit_sur_les_fichiers_des_trois_familles_que_le_corpus_lit(tmp_path: Path) -> None:
    import os

    assert pilote.dernier_scellement_utile(tmp_path) is None, "pas d'index : rien n'est suppose"
    coffre = tmp_path / "runtime" / "coffre_certifie"
    shards, instants = [], {"fills_forward": 1_000.0, "position": 2_000.0, "book_l2": 3_000.0, "bbo": 9_000.0}
    for famille, instant in instants.items():
        relatif = f"runtime/coffre_certifie/local/shards/{famille}/a.jsonl.gz"
        (tmp_path / relatif).parent.mkdir(parents=True)
        (tmp_path / relatif).write_bytes(b"x")
        os.utime(tmp_path / relatif, (instant, instant))
        shards.append({"famille": famille, "shard": relatif})
    shards.append({"famille": "book_l2", "shard": "runtime/coffre_certifie/local/shards/book_l2/absent.jsonl.gz"})
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": shards}), encoding="utf-8")
    assert pilote.dernier_scellement_utile(tmp_path) == 3_000.0, "le plus recent des trois familles ; « bbo » ne compte pas"
    (coffre / "LOCAL_INDEX.json").write_text("{en cours d'ecriture", encoding="utf-8")
    assert pilote.dernier_scellement_utile(tmp_path) is None, "index illisible un instant : on ne conclut rien"


def test_le_coffre_utile_est_stable_apres_trente_minutes_sans_scellement() -> None:
    assert pilote.coffre_utile_stable(1_000.0, 1_000.0 + 1_800.0) is True
    assert pilote.coffre_utile_stable(1_000.0, 1_000.0 + 1_799.0) is False, "le certificateur vient d'y ecrire : on attend"
    assert pilote.coffre_utile_stable(None, 5_000.0) is False, "instant inconnu : jamais stable par defaut"


def test_sans_aucun_corpus_le_pilote_en_prepare_un_des_que_le_coffre_est_au_repos() -> None:
    assert pilote.prochaine_action(_etat(None), _contexte(jours_neufs=None))["action"] == "PREPARER_CORPUS"
    attente = pilote.prochaine_action(_etat(None), _contexte(jours_neufs=None, coffre_en_remplissage=True))
    assert attente["action"] == "BANC_DES_HYPOTHESES" and "coffre" in attente["pourquoi"]


def test_une_preparation_commencee_est_reprise_avant_toute_exploration() -> None:
    etat = _etat(_expl(), preparation={"dossier": "runtime/labo_deux_phases_x", "depuis_utc": "2026-11-19", "echecs": 0})
    action = pilote.prochaine_action(etat, _contexte())
    assert action["action"] == "PREPARER_CORPUS" and action["dossier"] == "runtime/labo_deux_phases_x"


def test_le_pilote_attend_la_memoire_au_lieu_de_lancer_un_calcul_qui_generait_les_collecteurs() -> None:
    action = pilote.prochaine_action(_etat(_expl()), _contexte(memoire_libre_go=2.1, memoire_requise_go=3.2))
    assert action["action"] == "ATTENDRE" and "2,1 Go" in action["pourquoi"] and "3,2 Go" in action["pourquoi"]
    juges = pilote.prochaine_action(_etat(_expl(), juges_le=None), _contexte(memoire_libre_go=2.1))
    assert juges["action"] == "JUGER_EN_AVANT", "les juges sont legers : ils n'attendent pas la memoire"


def test_quand_tout_est_explore_le_pilote_cherche_ailleurs_au_lieu_d_attendre() -> None:
    """Florent, le 4/12/2026 : « quand je lance le labo il ne doit jamais s'arrêter ». Le moteur a fermé son corpus :
    le pilote lance le banc des hypothèses, sauf si la mémoire manque ou si le banc n'a plus rien de neuf (repos)."""
    ferme = _etat(_expl(4, ouverte=False))
    action = pilote.prochaine_action(ferme, _contexte())
    assert action["action"] == "BANC_DES_HYPOTHESES" and "jours neufs" in action["pourquoi"]
    court = pilote.prochaine_action(ferme, _contexte(memoire_libre_go=2.0, memoire_requise_banc_go=4.0))
    assert court["action"] == "ATTENDRE" and "4,0 Go" in court["pourquoi"] and "2,0 Go" in court["pourquoi"]
    repos = pilote.prochaine_action({**ferme, "banc_repos_jusqu_a": 5_000.0}, _contexte(maintenant=1_000.0))
    assert repos["action"] == "ATTENDRE" and "rien de neuf" in repos["pourquoi"]
    assert pilote.prochaine_action({**ferme, "banc_repos_jusqu_a": 500.0}, _contexte(maintenant=1_000.0))["action"] == \
        "BANC_DES_HYPOTHESES", "le repos fini, il recherche"


def test_un_passage_du_banc_est_lance_et_le_pilote_retient_son_poids_ou_se_repose(tmp_path: Path) -> None:
    outils = _Outils(tmp_path)
    conducteur = _pilote(tmp_path, outils, _contexte(maintenant=1_000.0))
    conducteur.horloge = lambda: 1_000.0
    conducteur.ecrire_l_etat(_etat(_expl(4, ouverte=False)))
    assert conducteur.un_tour()["action"] == "BANC_DES_HYPOTHESES"
    assert outils.appels[-1][0] == "banc_des_hypotheses.py" and "--passage" in outils.appels[-1][1] and outils.appels[-1][2]
    etat = conducteur.lire_l_etat()
    assert etat["banc"] == {"passages": 1, "poids_go": 1.7} and "banc_repos_jusqu_a" not in etat
    rien = _Outils(tmp_path, codes={"banc_des_hypotheses.py": 4})
    conducteur = _pilote(tmp_path, rien, _contexte(maintenant=1_000.0))
    conducteur.horloge = lambda: 1_000.0
    conducteur.un_tour()
    assert conducteur.lire_l_etat()["banc_repos_jusqu_a"] == 1_000.0 + pilote.REPOS_DU_BANC_S


def test_le_pilote_mesure_d_abord_la_zone_que_les_lois_laissent_ouverte(tmp_path: Path) -> None:
    """11/12/2026 : la loi du banc ne laisse ouvertes que les tenues d'un à trois jours sur les frais réduits, et 586 de
    ces 600 hypothèses n'étaient pas mesurées. 11/12/2026, Florent : « pour le réglage je te laisse décider » : la zone
    SEULE. Zone mesurée = code 4 = repos ; repasser sur la grammaire réfutée ne ferait que relever la barre de Bonferroni
    de toutes les pistes futures."""
    outils = _Outils(tmp_path)
    conducteur = _pilote(tmp_path, outils, _contexte(maintenant=1_000.0))
    conducteur.horloge = lambda: 1_000.0
    conducteur.ecrire_l_etat(_etat(_expl(4, ouverte=False)))
    assert conducteur.un_tour()["action"] == "BANC_DES_HYPOTHESES"
    assert "--zone-ouverte" in outils.appels[-1][1]
    assert "--zone-ouverte-d-abord" not in outils.appels[-1][1]


def test_le_pilote_ne_prepare_pas_de_corpus_quand_le_disque_est_presque_plein() -> None:
    """Un corpus pese environ 1 Go pour dix jours (mesure du 2/12/2026) et rien n'est jamais efface : sous 20 Go
    libres, le pilote continue ce qu'il peut faire sans ecrire de corpus, et le dit."""
    ouvert = pilote.prochaine_action(_etat(_expl()), _contexte(jours_neufs=2.4, disque_libre_go=12.0))
    assert ouvert["action"] == "EXPLORER"
    ferme = pilote.prochaine_action(_etat(_expl(4, ouverte=False)), _contexte(jours_neufs=2.4, disque_libre_go=12.0))
    assert ferme["action"] == "ATTENDRE" and "disque" in ferme["pourquoi"] and "12,0 Go" in ferme["pourquoi"]
    reprise = pilote.prochaine_action(_etat(_expl(), preparation={"dossier": "x", "depuis_utc": "", "echecs": 0}),
                                      _contexte(disque_libre_go=12.0))
    assert reprise["action"] == "ATTENDRE" and "disque" in reprise["pourquoi"]
    assert pilote.prochaine_action(_etat(_expl()), _contexte(jours_neufs=2.4, disque_libre_go=300.0))["action"] == "PREPARER_CORPUS"


# ---------------------------------------------------------------------------------------------- l'apprentissage
def test_un_corpus_sans_aucun_essai_en_gain_apres_quatre_lots_est_ferme() -> None:
    """Le corpus du 2/12 n'offre que 5 jours actifs : l'hypothese (6 jours exiges) ne peut pas y etre jugee."""
    assert pilote.juger_l_exploration(_expl(3)) == (True, None)
    ouverte, raison = pilote.juger_l_exploration(_expl(4))
    assert ouverte is False and "aucun essai en gain sur 256 essais" in raison
    assert "5 jours actifs" in raison and "6" in raison, "la raison dit pourquoi l'hypothese n'y est pas jugeable"


def test_tant_que_l_hypothese_peut_etre_jugee_le_corpus_reste_ouvert() -> None:
    """30 essais dans sa region, deux par lot environ : une quinzaine de lots sur un corpus d'au moins 6 jours actifs."""
    assert pilote.juger_l_exploration(_expl(6, jours=7)) == (True, None)
    ouverte, raison = pilote.juger_l_exploration(_expl(16, jours=7, verdict="NON_REPLIQUEE"))
    assert ouverte is False and "NON_REPLIQUEE" in raison
    ouverte, raison = pilote.juger_l_exploration(_expl(20, jours=7))
    assert ouverte is False and "20 lots" in raison, "une borne, meme sans verdict"


def test_un_essai_solide_garde_le_corpus_ouvert_jusqu_a_la_borne() -> None:
    """Solide = meme l'estimation prudente du moteur est en gain."""
    assert pilote.juger_l_exploration(_expl(12, positifs=2, prometteurs=1, meilleur=0.4)) == (True, None)
    ouverte, raison = pilote.juger_l_exploration(_expl(40, positifs=3, prometteurs=1, meilleur=0.4))
    assert ouverte is False and "40 lots" in raison


def test_un_gain_d_un_demi_centime_sans_estimation_prudente_positive_ne_garde_pas_le_corpus_ouvert() -> None:
    """Le cas reel du 2/12/2026 a 14:11 : essai n° 149493, +0,005 USD par jour en moyenne, estimation prudente -0,95.
    Le meilleur de 128 essais sans effet tombe pres de zero par hasard : ce n'est pas une raison de bruler 36 lots de
    plus, que la correction pour essais multiples ferait payer au corpus suivant."""
    assert pilote.juger_l_exploration(_expl(3, positifs=1, meilleur=0.0047)) == (True, None), "avant quatre lots, on continue"
    ouverte, raison = pilote.juger_l_exploration(_expl(4, positifs=1, meilleur=0.0047))
    assert ouverte is False and "1 essai en gain en moyenne sur 256" in raison and "estimation prudente" in raison


def test_trois_echecs_de_suite_ferment_l_exploration_au_lieu_de_tourner_a_vide() -> None:
    ouverte, raison = pilote.juger_l_exploration(_expl(1, echecs=3))
    assert ouverte is False and "chec" in raison


def test_apres_un_lot_le_pilote_retient_ce_qu_il_a_mesure() -> None:
    avant = _expl(1)
    stats = {"essais": 128, "comptes": 116, "positifs": 1, "prometteurs": 1, "jours_actifs_max": 5,
             "meilleur": {"numero": 149400, "usd_par_jour": -0.12, "estimation_prudente": None, "trades": 44, "jours": 5,
                          "duree_ms": 900_000, "mise_usd": 60.0}}
    apres = pilote.apprendre_du_lot(avant, code=0, stats=stats, jugement={"verdict": "TROP_PEU_D_ESSAIS", "essais_R": 4},
                                    duree_s=1300.0, pic_go=1.9)
    assert apres["lots"] == 2 and apres["essais"] == 128 and apres["meilleur"]["usd_par_jour"] == -0.12
    assert apres["positifs"] == 1 and apres["prometteurs"] == 1
    assert apres["echecs_de_suite"] == 0 and apres["essais_R"] == 4 and apres["ouverte"] is True
    assert apres["poids_go"] == 1.9, "le pic mesure remplace l'estimation"
    assert 1260.0 < apres["duree_lot_s"] < 1300.0, "moyenne glissante de la duree d'un lot"
    assert avant["lots"] == 1, "l'etat d'avant n'est pas modifie"


def test_un_lot_qui_echoue_ou_n_ajoute_rien_compte_comme_un_echec() -> None:
    rate = pilote.apprendre_du_lot(_expl(1), code=2, stats=None, jugement=None, duree_s=4.0, pic_go=0.1)
    assert rate["lots"] == 1 and rate["echecs_de_suite"] == 1 and rate["poids_go"] == 1.6
    stats = {"essais": 64, "comptes": 58, "positifs": 0, "jours_actifs_max": 5, "meilleur": _expl(1)["meilleur"]}
    vide = pilote.apprendre_du_lot(_expl(1, echecs=2), code=0, stats=stats, jugement=None, duree_s=30.0, pic_go=0.5)
    assert vide["echecs_de_suite"] == 3 and vide["ouverte"] is False and "chec" in vide["raison"]


# ---------------------------------------------------------------------------------------------- ce qu'il observe
def test_il_reconnait_une_poussee_le_certificateur_et_un_autre_moteur_sans_confondre_avec_un_terminal() -> None:
    """Le 2/12 mes propres terminaux contenaient « labo_deux_phases.py » dans leur ligne de commande (texte d'un script) :
    seul un vrai Python qui execute l'outil compte."""
    processus = [
        {"pid": 1, "nom": "bash.exe", "commande": "bash -c grep labo_deux_phases.py sceller_coffre_local.py POUSSER-GITHUB"},
        {"pid": 2, "nom": "python.exe", "commande": r"python.exe tools\sceller_coffre_local.py --root . --tout"},
        {"pid": 3, "nom": "python.exe", "commande": r"python.exe -X utf8 tools\labo_deux_phases.py . --phase 2"},
        {"pid": 4, "nom": "git.exe", "commande": "git fsmonitor--daemon run --detach"},
        {"pid": 5, "nom": "python.exe", "commande": r"python.exe tools\labo_deux_phases.py . --phase 2"},
    ]
    vu = pilote.classer_les_processus(processus, les_miens={5})
    assert vu == {"poussee_en_cours": False, "coffre_en_remplissage": True, "autre_moteur": True}
    seul = pilote.classer_les_processus([processus[0], processus[3], processus[4]], les_miens={5})
    assert seul == {"poussee_en_cours": False, "coffre_en_remplissage": False, "autre_moteur": False}
    pousse = pilote.classer_les_processus([
        {"pid": 9, "nom": "cmd.exe", "commande": r'cmd /c ""C:\x\POUSSER-GITHUB.cmd""'},
        {"pid": 10, "nom": "python.exe", "commande": r"python.exe tools\alina_git_code_sync.py --push"}], les_miens=set())
    assert pousse["poussee_en_cours"] is True


def test_un_python_qui_cite_seulement_le_nom_d_un_outil_dans_son_code_n_est_pas_cet_outil() -> None:
    """Le 2/12/2026 une commande de controle (« python -c ... 'labo_deux_phases.py' ... ») suffisait a faire attendre le
    pilote une minute. Ce qui compte, c'est le SCRIPT EXECUTE : un argument dont le nom de fichier est celui de l'outil."""
    controle = {"pid": 7, "nom": "python.exe", "commande": "python.exe -c print('labo_deux_phases.py sceller_coffre_local.py')",
                "arguments": ["python.exe", "-c", "print('labo_deux_phases.py sceller_coffre_local.py alina_git_code_sync.py')"]}
    assert pilote.classer_les_processus([controle], les_miens=set()) == {
        "poussee_en_cours": False, "coffre_en_remplissage": False, "autre_moteur": False}
    vrai = {"pid": 8, "nom": "python.exe", "commande": "x",
            "arguments": ["python.exe", "-X", "utf8", r"C:\Users\flo\Desktop\Projet invest\tools\labo_deux_phases.py", "."]}
    assert pilote.classer_les_processus([vrai], les_miens=set())["autre_moteur"] is True, "un chemin avec des espaces reste reconnu"


def test_la_fraicheur_des_donnees_se_lit_dans_le_coffre_sans_rien_supposer(tmp_path: Path) -> None:
    """Les tests en avant se jugent sur le coffre et, pour le portage, sur les prix externes. Le labo ne peut ni sceller ni
    telecharger a la place de Florent : il dit jusqu'ou vont les donnees, pour que la date d'un verdict ne surprenne pas."""
    assert pilote.fraicheur_des_donnees(tmp_path) == {"coffre_jusqu_au": None, "externe_jusqu_au": None}
    coffre = tmp_path / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True)
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [
        {"famille": "fills_forward", "ts_max_ms": 1_796_169_540_000}, {"famille": "book_l2", "ts_max_ms": 1_796_166_000_000},
        {"famille": "position", "ts_max_ms": 1_796_166_000_000}, {"famille": "bbo", "ts_max_ms": 1_799_999_999_000}]}), encoding="utf-8")
    for marche in ("hyperliquid_spot", "hyperliquid_futures"):
        dossier = coffre / "externe" / "cryptohftdata" / marche / "mark_price"
        dossier.mkdir(parents=True)
        for jour in ("2026-11-28", "2026-11-29"):
            (dossier / f"{jour}.parquet").write_bytes(b"x")
        (dossier / "2026-11-29.manifeste.json.gz").write_bytes(b"x")
    (coffre / "externe" / "cryptohftdata" / "hyperliquid_futures" / "mark_price" / "2026-11-30.parquet").write_bytes(b"x")
    vu = pilote.fraicheur_des_donnees(tmp_path)
    assert vu["coffre_jusqu_au"] == "2026-12-01", "la famille utile la MOINS avancee decide ; « bbo » ne compte pas"
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [
        {"famille": "fills_forward", "ts_max_ms": 1_796_169_540_000}, {"famille": "book_l2", "ts_max_ms": 1_796_166_000_000},
        {"famille": "position", "ts_max_ms": 1_796_000_000_000}]}), encoding="utf-8")
    assert pilote.fraicheur_des_donnees(tmp_path)["coffre_jusqu_au"] == "2026-11-30", "les positions s'arretent la veille : c'est elles qui decident"
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [{"famille": "fills_forward", "ts_max_ms": 1_796_169_540_000}]}), encoding="utf-8")
    assert pilote.fraicheur_des_donnees(tmp_path)["coffre_jusqu_au"] is None, "une famille utile absente : la fraicheur n'est pas affirmee"
    assert vu["externe_jusqu_au"] == "2026-11-29", "le marche le moins avance decide : il faut les deux jambes"


def test_le_bilan_ne_reclame_que_les_jours_certifies_copy_vault() -> None:
    etat = _etat(_expl(2))
    retard = pilote.bilan_en_clair(etat, {"action": "EXPLORER", "pourquoi": "x"}, heure="18:00", candidats=[],
                                   contexte=_contexte(aujourd_hui="2026-12-05", coffre_jusqu_au="2026-12-01", externe_jusqu_au="2026-11-29"))
    assert "CE QUI DÉPEND DE TOI" in retard
    assert "Le coffre s'arrête au 1/12" in retard and "4 jours" in retard and "certificateur" in retard
    assert "prix externes" not in retard and "portage" not in retard
    a_jour = pilote.bilan_en_clair(etat, {"action": "EXPLORER", "pourquoi": "x"}, heure="18:00", candidats=[],
                                   contexte=_contexte(aujourd_hui="2026-12-02", coffre_jusqu_au="2026-12-01", externe_jusqu_au="2026-12-01"))
    assert "CE QUI DÉPEND DE TOI" not in a_jour, "un jour de retard est normal : rien a signaler"
    inconnu = pilote.bilan_en_clair(etat, {"action": "EXPLORER", "pourquoi": "x"}, heure="18:00", candidats=[], contexte=_contexte())
    assert "CE QUI DÉPEND DE TOI" not in inconnu, "fraicheur inconnue : rien n'est affirme"


def test_l_avancement_du_certificateur_se_lit_dans_son_propre_fichier(tmp_path: Path) -> None:
    suivi = tmp_path / "runtime" / "coffre_certifie" / "SUIVI_COFFRE.json"
    assert pilote.avancement_du_coffre(tmp_path) is None, "pas de fichier : rien n'est suppose"
    suivi.parent.mkdir(parents=True)
    suivi.write_text(json.dumps({"active": True, "termine": False, "pct": 89.9}), encoding="utf-8")
    assert pilote.avancement_du_coffre(tmp_path) == 89.9
    suivi.write_text(json.dumps({"active": False, "termine": True, "pct": 100.0}), encoding="utf-8")
    assert pilote.avancement_du_coffre(tmp_path) is None, "un passage termine n'est pas un remplissage en cours"
    suivi.write_text("{illisible", encoding="utf-8")
    assert pilote.avancement_du_coffre(tmp_path) is None


def test_les_jours_neufs_se_lisent_sur_deux_plans_du_coffre() -> None:
    ancien = {"couverture": {"dernier_ms": 1_795_964_399_999}}
    neuf = {"couverture": {"dernier_ms": 1_795_964_399_999 + int(2.5 * 86_400_000)}}
    assert pilote.jours_neufs(ancien, neuf) == 2.5
    assert pilote.jours_neufs(ancien, {"couverture": {}}) is None and pilote.jours_neufs(None, neuf) is None


# ---------------------------------------------------------------------------------------------- un tour, conduit
class _Outils:
    """Les outils du labo, remplaces : on verifie CE QUE le pilote leur demande, dans quel ordre."""

    def __init__(self, racine: Path, codes: dict | None = None) -> None:
        self.racine, self.appels, self.codes = racine, [], codes or {}

    def lancer(self, commande: list[str], *, lourd: bool = False, sortie: Path | None = None) -> dict:
        nom = next((Path(c).name for c in commande if str(c).endswith(".py")), "?")
        self.appels.append((nom, [str(c) for c in commande], lourd))
        if sortie is not None:
            sortie.parent.mkdir(parents=True, exist_ok=True)
            sortie.write_text(f"sortie de {nom}\nderniere ligne de {nom}\n", encoding="utf-8")
        return {"code": self.codes.get(nom, 0), "duree_s": 12.0, "pic_go": 1.7 if lourd else 0.1}


def _pilote(tmp_path: Path, outils: _Outils, contexte: dict, stats: dict | None = None,
            jugement: dict | None = None) -> pilote.Pilote:
    return pilote.Pilote(tmp_path, lancer=outils.lancer, observer=lambda _etat: dict(contexte),
                         lire_les_essais=lambda _espace: stats, lire_le_jugement=lambda _espace: jugement,
                         dire=lambda _texte: None, heure=lambda: "13:30", candidats=lambda _racine: ["- candidat de test"])


def test_un_tour_d_exploration_lance_le_moteur_puis_le_juge_et_garde_ce_qu_il_a_appris(tmp_path: Path) -> None:
    outils = _Outils(tmp_path)
    stats = {"essais": 128, "comptes": 116, "positifs": 0, "jours_actifs_max": 5, "meilleur": _expl()["meilleur"]}
    conducteur = _pilote(tmp_path, outils, _contexte(), stats, {"verdict": "TROP_PEU_D_ESSAIS", "essais_R": 4})
    conducteur.ecrire_l_etat(_etat(_expl(1)))
    action = conducteur.un_tour()
    assert action["action"] == "EXPLORER"
    assert [a[0] for a in outils.appels] == ["labo_deux_phases.py", "replication_region_essais.py"]
    moteur = outils.appels[0][1]
    assert outils.appels[0][2] is True, "le lot du moteur est l'etape lourde : surveillee et mise en pause au besoin"
    for attendu in ("--phase", "2", "--budget-memoire", "auto", "--max-trials", "64"):
        assert attendu in moteur
    assert moteur[moteur.index("--espace") + 1].endswith("rejeu") and moteur[moteur.index("--sortie") + 1].endswith("phase1")
    etat = conducteur.lire_l_etat()
    assert etat["exploration"]["lots"] == 2 and etat["exploration"]["essais"] == 128 and etat["exploration"]["poids_go"] == 1.7
    journal = [json.loads(x) for x in (tmp_path / pilote.DOSSIER / pilote.JOURNAL).read_text(encoding="utf-8").splitlines()]
    assert [j["action"] for j in journal] == ["EXPLORER"] and journal[0]["resultat"]["code"] == 0
    bilan = (tmp_path / pilote.DOSSIER / pilote.BILAN).read_text(encoding="utf-8")
    assert "Meilleure stratégie : -0,30 $ par jour" in bilan and "candidat de test" in bilan


def test_les_juges_en_avant_lancent_copy_vault_portage_et_hlp(tmp_path: Path) -> None:
    """11/12/2026 : les juges EN AVANT PAPER du portage et de HLP repassent (decision deleguee par Florent : « peut-etre
    que copie volt ne suffit pas ») ; coupes le 6/12 (« Copy-Vault seul »). Le moteur reste Copy-Vault seul."""
    outils = _Outils(tmp_path)
    conducteur = _pilote(tmp_path, outils, _contexte())
    _plan_candidat(tmp_path, "2026-12-10")          # 4/12 (n 308) : les juges 8 h lisent leurs signaux, prepares d'abord
    conducteur.ecrire_l_etat(_etat(_expl(1), juges_le=None))
    assert conducteur.un_tour()["action"] == "JUGER_EN_AVANT"
    noms = [a[0] for a in outils.appels]
    assert noms[0] == "labo_deux_phases.py", "les signaux des juges 8 h sont prepares avant que les juges passent"
    noms = [n for n in noms if n != "labo_deux_phases.py"]
    assert {"talent_des_leaders.py", "derive_longue_apres_signal.py", "gros_ordres_tenus_8_heures.py"} <= set(noms)
    assert {"goal2_hlp.py", "portage_suivi_en_avant.py", "portage_regle_gelee_en_avant.py",
            "portage_marge_portefeuille_en_avant.py"} <= set(noms)
    commandes = {tuple(a[1][6:]) for a in outils.appels if a[0] in ("goal2_hlp.py", "portage_regle_gelee_en_avant.py",
                                                                     "portage_marge_portefeuille_en_avant.py")}
    racine = str(tmp_path.resolve())
    assert commandes == {("--lire", "--segment", "papier"), ("--segment", "prospectif", "--sans-registre"),
                         ("--juger", "--root", racine)}, "juges EN AVANT seulement : aucun segment d'etude, aucun gel"
    assert not any(a[2] for a in outils.appels if a[0] != "labo_deux_phases.py"), "aucun juge n'est une etape lourde"
    etat = conducteur.lire_l_etat()
    assert etat["jugements_en_avant_le"] == AUJOURD_HUI
    for nom in ("hlp_papier", "hlp_prospectif", "portage_lots", "portage_regle_gelee", "portage_marge_portefeuille"):
        assert etat["juges"][nom]["statut"] == "EXECUTED", nom


def test_la_preparation_d_un_corpus_neuf_enchaine_dossier_plan_et_tranches_puis_ouvre_son_exploration(tmp_path: Path) -> None:
    outils = _Outils(tmp_path)
    dossier = tmp_path / "runtime" / "labo_deux_phases_20261203_101500"

    def lancer(commande, *, lourd=False, sortie=None):
        resultat = outils.lancer(commande, lourd=lourd, sortie=sortie)
        if "--dossier-du-rejeu" in commande:
            Path(commande[commande.index("--dossier-du-rejeu") + 1]).write_text(str(dossier), encoding="utf-8")
            dossier.mkdir(parents=True)
        if "--depuis-le-coffre" in commande:
            Path(commande[commande.index("--sortie") + 1]).write_text(json.dumps(
                {"tranches": [[1_795_046_400_000, 1_795_057_199_999]],
                 "couverture": {"premier_ms": 1_795_046_400_000, "dernier_ms": 1_796_169_599_999}}), encoding="utf-8")
        return resultat

    outils_lancer, conducteur = lancer, None
    conducteur = pilote.Pilote(tmp_path, lancer=outils_lancer, observer=lambda _e: _contexte(jours_neufs=2.4),
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None,
                               dire=lambda _t: None, heure=lambda: "10:15", candidats=lambda _r: [])
    ancien = _expl(4, ouverte=False)
    ancien["depuis_utc"] = "2026-11-19"
    conducteur.ecrire_l_etat(_etat(ancien))
    assert conducteur.un_tour()["action"] == "PREPARER_CORPUS"
    etapes = [(a[0], a[2]) for a in outils.appels]
    assert etapes == [("labo_deux_phases.py", False), ("conduire_labo_par_tranches.py", False), ("labo_deux_phases.py", True)]
    choix, plan, tranches = (a[1] for a in outils.appels)
    assert "--neuf" in choix and choix[choix.index("--depuis-utc") + 1] == "2026-11-19"
    assert "--depuis-le-coffre" in plan and plan[plan.index("--depuis-utc") + 1] == "2026-11-19"
    assert tranches[tranches.index("--phase") + 1] == "1" and tranches[tranches.index("--sortie") + 1].endswith("phase1")
    etat = conducteur.lire_l_etat()
    assert etat["preparation"] is None
    neuve = etat["exploration"]
    assert Path(neuve["corpus"]) == dossier / "phase1" and Path(neuve["espace"]) == dossier
    assert neuve["lots"] == 0 and neuve["ouverte"] is True and neuve["du"] == "19/11" and neuve["au"] == "01/12"
    assert etat["historique"][-1]["raison"] is None and etat["historique"][-1]["essais"] == 256, "l'ancienne est gardee"


def test_une_preparation_interrompue_par_la_memoire_est_gardee_pour_le_tour_suivant(tmp_path: Path) -> None:
    outils = _Outils(tmp_path, codes={"labo_deux_phases.py": 3})
    conducteur = _pilote(tmp_path, outils, _contexte())
    dossier = tmp_path / "runtime" / "labo_deux_phases_x"
    dossier.mkdir(parents=True)
    (dossier / "plan_tranches.json").write_text(json.dumps({"tranches": [[0, 1]], "couverture": {"premier_ms": 0, "dernier_ms": 1}}),
                                               encoding="utf-8")
    conducteur.ecrire_l_etat(_etat(_expl(1), preparation={"dossier": str(dossier), "depuis_utc": "", "echecs": 0}))
    assert conducteur.un_tour()["action"] == "PREPARER_CORPUS"
    assert [a[0] for a in outils.appels] == ["labo_deux_phases.py"], "le dossier et le plan existent : seules les tranches reprennent"
    etat = conducteur.lire_l_etat()
    assert etat["preparation"]["dossier"] == str(dossier) and etat["preparation"]["echecs"] == 0, "3 = memoire : pas un echec"
    assert etat["exploration"]["lots"] == 1, "l'exploration en cours n'est pas remplacee tant que le corpus neuf n'est pas pret"


def test_le_pilote_lance_le_passage_quotidien_du_labo_quand_il_est_du(tmp_path: Path) -> None:
    """Le passage quotidien (``tools/suivi_quotidien_labo.py``) tient a jour le compte papier de 100 USD et les suivis
    geles. Jusqu'au 2/12/2026 seul l'ecran « ETA collecte », s'il restait ouvert, le lancait. Le pilote le demande a
    chaque tour ; l'outil garde sa propre regle (au plus une fois par 20 heures) et tourne en arriere-plan."""
    outils, demandes = _Outils(tmp_path), []

    def suivi(racine: Path) -> bool:
        demandes.append(Path(racine))
        return len(demandes) == 1                                        # du au premier tour, plus ensuite

    conducteur = pilote.Pilote(tmp_path, lancer=outils.lancer, observer=lambda _e: _contexte(poussee_en_cours=True),
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=lambda _t: None,
                               heure=lambda: "15:00", candidats=lambda _r: [], suivi_quotidien=suivi)
    conducteur.ecrire_l_etat(_etat(_expl(1)))
    conducteur.un_tour()
    conducteur.un_tour()
    assert demandes == [tmp_path.resolve(), tmp_path.resolve()], "demande a chaque tour : c'est l'outil qui sait s'il est du"
    journal = [json.loads(x) for x in (tmp_path / pilote.DOSSIER / pilote.JOURNAL).read_text(encoding="utf-8").splitlines()]
    assert [j["action"] for j in journal] == ["SUIVI_QUOTIDIEN_LANCE", "ATTENDRE"], "note une fois, quand il part vraiment"


def test_sans_suivi_quotidien_branche_le_pilote_ne_lance_rien_de_plus(tmp_path: Path) -> None:
    """Par defaut (tests, lecture seule) aucun processus n'est lance : seul ``main`` branche le vrai passage."""
    conducteur = _pilote(tmp_path, _Outils(tmp_path), _contexte(poussee_en_cours=True))
    assert conducteur.suivi_quotidien is None
    conducteur.ecrire_l_etat(_etat(_expl(1)))
    assert conducteur.un_tour()["action"] == "ATTENDRE"


def test_une_pause_memoire_se_lit_dans_le_journal_du_garde() -> None:
    journal = [
        json.dumps({"raison": "PAUSE_MEMOIRE_BASSE", "libre_go": 1.5, "en_pause": [50, 51], "reprise_a_go": 3.7, "a": 1_000.0}),
        json.dumps({"raison": "REPRISE_MEMOIRE_REVENUE", "libre_go": 4.2, "a": 1_100.0}),
        json.dumps({"raison": "MEMOIRE_BASSE_HORS_LABO", "libre_go": 1.6, "a": 1_150.0}),
        json.dumps({"raison": "PAUSE_MEMOIRE_BASSE", "libre_go": 1.7, "en_pause": [77], "reprise_a_go": 3.71, "a": 1_200.0}),
        "{ligne en cours d'ecriture",
    ]
    assert pilote.pause_en_cours(journal, {77, 78}) == {"depuis": 1_200.0, "libre_go": 1.7, "reprise_a_go": 3.71}
    assert pilote.pause_en_cours(journal, {99}) is None, "la pause d'une autre fenetre ne me concerne pas"
    assert pilote.pause_en_cours(journal[:2], {50}) is None, "repris depuis"
    assert pilote.pause_en_cours([], {77}) is None


def test_le_pilote_dit_la_pause_puis_la_reprise_et_son_bilan_le_montre(tmp_path: Path) -> None:
    """Pendant un calcul, le pilote reste eveille : il relit le journal du garde et dit, une seule fois, que le labo est
    en pause faute de memoire, puis qu'il a repris. Le bilan le montre tant que la pause dure."""
    dits: list[str] = []
    conducteur = pilote.Pilote(tmp_path, lancer=_Outils(tmp_path).lancer, observer=lambda _e: _contexte(),
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=dits.append,
                               heure=lambda: "18:00", candidats=lambda _r: [])
    etat = _etat(_expl(1))
    conducteur._en_cours = (etat, {"action": "EXPLORER", "pourquoi": "lot suivant"}, _contexte())
    garde = tmp_path / pilote.JOURNAL_DU_GARDE
    garde.parent.mkdir(parents=True)
    garde.write_text(json.dumps({"raison": "PAUSE_MEMOIRE_BASSE", "libre_go": 1.7, "en_pause": [77], "reprise_a_go": 3.71,
                                 "a": 1_796_230_000.0}) + chr(10), encoding="utf-8")
    conducteur.battement_memoire(77)
    conducteur.battement_memoire(77)
    assert len(dits) == 1 and "pause" in dits[0] and "1,7 Go" in dits[0] and "3,7 Go" in dits[0], "dit une seule fois"
    bilan = (tmp_path / pilote.DOSSIER / pilote.BILAN).read_text(encoding="utf-8")
    assert "EN PAUSE" in bilan and "rien n'est arrêté" in bilan and "3,7 Go" in bilan
    with garde.open("a", encoding="utf-8") as flux:
        flux.write(json.dumps({"raison": "REPRISE_MEMOIRE_REVENUE", "libre_go": 4.3, "a": 1_796_230_200.0}) + chr(10))
    conducteur.battement_memoire(77)
    assert len(dits) == 2 and "repris" in dits[1]
    assert "EN PAUSE" not in (tmp_path / pilote.DOSSIER / pilote.BILAN).read_text(encoding="utf-8")


def test_une_pause_posee_avant_la_naissance_du_calcul_ne_le_concerne_pas() -> None:
    """16/12/2026 04:13, vu à l'écran après la relance : « En pause : il ne restait que 1,4 Go » alors que 18,7 Go étaient
    libres. Le 15/12 à 21:38 le garde avait mis en pause un processus n° 8004 (pause jamais levée : fenêtre fermée) ;
    Windows a redonné le n° 8004 au calcul des juges lancé à 04:13. Une pause n'est la sienne que si elle est posée
    APRÈS la naissance du calcul."""
    journal = [json.dumps({"raison": "PAUSE_MEMOIRE_BASSE", "libre_go": 1.4, "en_pause": [30960, 8004],
                           "reprise_a_go": 9.22, "a": 1_797_367_108.9})]
    assert pilote.pause_en_cours(journal, {8004}, depuis=1_797_390_801.0) is None, "numéro réutilisé"
    assert pilote.pause_en_cours(journal, {8004}, depuis=1_797_367_000.0)["libre_go"] == 1.4, "né avant : la sienne"
    assert pilote.pause_en_cours(journal, {8004})["libre_go"] == 1.4, "naissance inconnue : comme avant"


def test_le_pilote_ne_dit_pas_la_pause_d_un_ancien_processus_au_meme_numero(tmp_path: Path, monkeypatch) -> None:
    dits: list[str] = []
    conducteur = pilote.Pilote(tmp_path, lancer=_Outils(tmp_path).lancer, observer=lambda _e: _contexte(),
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=dits.append,
                               heure=lambda: "04:13", candidats=lambda _r: [])
    conducteur._en_cours = (_etat(_expl(1)), {"action": "JUGER_EN_AVANT", "pourquoi": "une fois par jour"}, _contexte())
    garde = tmp_path / pilote.JOURNAL_DU_GARDE
    garde.parent.mkdir(parents=True)
    garde.write_text(json.dumps({"raison": "PAUSE_MEMOIRE_BASSE", "libre_go": 1.4, "en_pause": [77], "reprise_a_go": 9.22,
                                 "a": 1_797_367_108.9}) + chr(10), encoding="utf-8")
    monkeypatch.setattr(pilote, "naissance_du_processus", lambda pid: 1_797_390_801.0 if pid == 77 else None)
    conducteur.battement_memoire(77)
    assert not any("pause" in d.lower() for d in dits)
    assert not (tmp_path / pilote.DOSSIER / pilote.BILAN).exists() or "EN PAUSE" not in (
        tmp_path / pilote.DOSSIER / pilote.BILAN).read_text(encoding="utf-8")


class _ProcessusFactice:
    def __init__(self, pid: int, tues: list[int]) -> None:
        self.pid, self._tues = pid, tues

    def kill(self) -> None:
        self._tues.append(self.pid)


def _pilote_en_pause(tmp_path: Path, monkeypatch, action: str, t: list[float], dits: list[str], tues: list[int],
                     lancer=None) -> pilote.Pilote:
    monkeypatch.setattr(pilote, "_arbre", lambda pid: [_ProcessusFactice(pid, tues), _ProcessusFactice(pid + 1, tues)])
    monkeypatch.setattr(pilote, "naissance_du_processus", lambda pid: None)
    conducteur = pilote.Pilote(tmp_path, lancer=lancer or _Outils(tmp_path).lancer, observer=lambda _e: _contexte(),
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=dits.append,
                               heure=lambda: "06:38", candidats=lambda _r: [], horloge=lambda: t[0],
                               suivi_quotidien=lambda _r: False, telechargement=lambda _r: False,
                               envoi_github=lambda _r: False, tout_cryptohftdata=lambda _r: False)
    conducteur._en_cours = (_etat(_expl(1)), {"action": action, "pourquoi": "test"}, _contexte())
    garde = tmp_path / pilote.JOURNAL_DU_GARDE
    garde.parent.mkdir(parents=True, exist_ok=True)
    garde.write_text(json.dumps({"raison": "PAUSE_MEMOIRE_BASSE", "libre_go": 1.04, "en_pause": [77],
                                 "reprise_a_go": 22.98, "a": t[0]}) + chr(10), encoding="utf-8")
    return conducteur


def test_une_pause_memoire_sans_issue_pendant_la_preparation_arrete_le_calcul_pour_le_reprendre(tmp_path: Path,
                                                                                                monkeypatch) -> None:
    """16/12/2026, Florent : « Le laboratoire il est planté ». Le garde avait suspendu la préparation à 06:38 et attendait
    23 Go libres pour la reprendre, ce qui n'arrive jamais (Windows garde la mémoire du suspendu) : six heures figé.
    Une préparation se reprend tranche par tranche : après ``PAUSE_SANS_ISSUE_S`` de pause, le pilote l'arrête (enfants
    d'abord) pour la relancer légère au tour suivant, et le dit. Une seule fois."""
    t, dits, tues = [1_797_400_000.0], [], []
    conducteur = _pilote_en_pause(tmp_path, monkeypatch, "PREPARER_CORPUS", t, dits, tues)
    conducteur.battement_memoire(77)
    t[0] += pilote.PAUSE_SANS_ISSUE_S - 1
    conducteur.battement_memoire(77)
    assert tues == [], "une pause courte se lève seule (04:48 : reprise en une minute)"
    t[0] += 2
    conducteur.battement_memoire(77)
    assert tues == [78, 77]
    assert any("j'arrête ce calcul" in d and "rien de ce qui est fait n'est perdu" in d for d in dits), dits
    journal = [json.loads(x) for x in (tmp_path / pilote.DOSSIER / pilote.JOURNAL).read_text(encoding="utf-8").splitlines()]
    assert [j["action"] for j in journal] == ["PAUSE_SANS_ISSUE"] and journal[0]["reprise_a_go"] == 22.98
    t[0] += 600
    conducteur.battement_memoire(77)
    assert tues == [78, 77], "une seule fois"


def test_une_longue_pause_d_une_autre_etape_n_arrete_rien(tmp_path: Path, monkeypatch) -> None:
    """Un lot du moteur ou un juge ne se reprend pas en cours de route : seule la préparation est arrêtée."""
    t, dits, tues = [1_797_400_000.0], [], []
    conducteur = _pilote_en_pause(tmp_path, monkeypatch, "EXPLORER", t, dits, tues)
    t[0] += 4 * 3_600
    conducteur.battement_memoire(77)
    assert tues == []


def test_une_preparation_arretee_pour_une_pause_sans_issue_n_est_pas_un_echec(tmp_path: Path, monkeypatch) -> None:
    """Sinon, trois fois et le dossier serait abandonné : 91 tranches refaites."""
    t, dits, tues = [1_797_400_000.0], [], []
    outils = _Outils(tmp_path)
    tenu: list = []

    def lancer(commande, *, lourd=False, sortie=None):
        resultat = outils.lancer(commande, lourd=lourd, sortie=sortie)
        if "--phase" in commande and commande[commande.index("--phase") + 1] == "1":
            t[0] += pilote.PAUSE_SANS_ISSUE_S + 1
            tenu[0].battement_memoire(77)                     # comme lancer_un_outil, toutes les 5 s
            resultat["code"] = 15                             # arrêté de force
        return resultat

    conducteur = _pilote_en_pause(tmp_path, monkeypatch, "PREPARER_CORPUS", t, dits, tues, lancer=lancer)
    tenu.append(conducteur)
    dossier = tmp_path / "runtime" / "labo_deux_phases_x"
    dossier.mkdir(parents=True)
    (dossier / "plan_tranches.json").write_text(json.dumps({"tranches": [[0, 1]], "couverture": {"premier_ms": 0,
                                                                                                  "dernier_ms": 1}}),
                                               encoding="utf-8")
    conducteur.ecrire_l_etat(_etat(_expl(1), preparation={"dossier": str(dossier), "depuis_utc": "", "echecs": 0}))
    (tmp_path / pilote.JOURNAL_DU_GARDE).write_text(json.dumps({
        "raison": "PAUSE_MEMOIRE_BASSE", "libre_go": 1.04, "en_pause": [77], "reprise_a_go": 22.98, "a": t[0]}) + chr(10),
        encoding="utf-8")
    action = conducteur.un_tour()
    assert action["action"] == "PREPARER_CORPUS" and tues == [78, 77]
    etat = conducteur.lire_l_etat()
    assert etat["preparation"]["dossier"] == str(dossier) and etat["preparation"]["echecs"] == 0
    assert not etat.get("echecs_de_preparation")


def test_apres_trois_echecs_de_preparation_le_pilote_patiente_au_lieu_d_ouvrir_dossier_sur_dossier(tmp_path: Path) -> None:
    """Une preparation qui echoue pour une cause durable (outil casse, coffre illisible) ne doit pas faire creer un dossier
    neuf a chaque tour. Apres trois echecs, le pilote abandonne CE dossier (il reste sur le disque) et ne reessaie que
    six heures plus tard ; d'ici la il le dit."""
    outils = _Outils(tmp_path, codes={"conduire_labo_par_tranches.py": 1})
    dossier = tmp_path / "runtime" / "labo_deux_phases_x"

    def lancer(commande, *, lourd=False, sortie=None):
        if "--dossier-du-rejeu" in commande:
            Path(commande[commande.index("--dossier-du-rejeu") + 1]).write_text(str(dossier), encoding="utf-8")
            dossier.mkdir(parents=True, exist_ok=True)
        return outils.lancer(commande, lourd=lourd, sortie=sortie)

    horloge = {"t": 1_796_230_000.0}
    conducteur = pilote.Pilote(tmp_path, lancer=lancer, observer=lambda _e: _contexte(jours_neufs=2.4, maintenant=horloge["t"]),
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=lambda _t: None,
                               heure=lambda: "19:00", candidats=lambda _r: [], horloge=lambda: horloge["t"])
    conducteur.ecrire_l_etat(_etat(_expl(4, ouverte=False)))
    for _ in range(3):
        assert conducteur.un_tour()["action"] == "PREPARER_CORPUS"
    etat = conducteur.lire_l_etat()
    assert etat["preparation"] is None and etat["preparation_abandonnee_a"] == horloge["t"]
    choix = sum(1 for a in outils.appels if "--dossier-du-rejeu" in a[1])
    assert choix == 1, "un seul dossier a ete choisi pour ces trois essais"
    attente = conducteur.un_tour()
    assert attente["action"] == "ATTENDRE" and "trois fois" in attente["pourquoi"] and "réessaie" in attente["pourquoi"]
    assert sum(1 for a in outils.appels if "--dossier-du-rejeu" in a[1]) == 1, "aucun dossier de plus pendant l'attente"
    horloge["t"] += pilote.DELAI_APRES_ABANDON_S + 1
    assert conducteur.un_tour()["action"] == "PREPARER_CORPUS", "six heures plus tard, il reessaie"


def test_un_choix_de_dossier_qui_echoue_compte_aussi_comme_un_echec(tmp_path: Path) -> None:
    outils = _Outils(tmp_path, codes={"labo_deux_phases.py": 2})
    conducteur = pilote.Pilote(tmp_path, lancer=outils.lancer, observer=lambda _e: _contexte(jours_neufs=2.4, maintenant=1_000.0),
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=lambda _t: None,
                               heure=lambda: "19:00", candidats=lambda _r: [], horloge=lambda: 1_000.0)
    conducteur.ecrire_l_etat(_etat(_expl(4, ouverte=False)))
    for _ in range(3):
        assert conducteur.un_tour()["action"] == "PREPARER_CORPUS"
    assert conducteur.lire_l_etat()["preparation_abandonnee_a"] == 1_000.0
    assert conducteur.un_tour()["action"] == "ATTENDRE"


def test_apres_une_action_en_echec_le_pilote_souffle_avant_de_recommencer(tmp_path: Path) -> None:
    """Sans cela, trois echecs s'enchainent en quelques secondes et le journal se remplit."""
    outils = _Outils(tmp_path, codes={"labo_deux_phases.py": 2})
    conducteur = _pilote(tmp_path, outils, _contexte())
    conducteur.ecrire_l_etat(_etat(_expl(1)))
    attentes: list[float] = []
    conducteur.tourner(dormir=attentes.append, tours_max=1)
    assert attentes == [pilote.ATTENTE_S], "un lot en echec : une minute de souffle"


def test_un_seul_pilote_a_la_fois(tmp_path: Path) -> None:
    premier = pilote.Verrou(tmp_path)
    assert premier.prendre() is True
    assert pilote.Verrou(tmp_path).prendre(vivant=lambda pid, ne_a: True) is False, "un pilote vivant garde la place"
    assert pilote.Verrou(tmp_path).prendre(vivant=lambda pid, ne_a: False) is True, "un verrou orphelin est repris"


def test_le_fichier_d_arret_arrete_la_boucle_entre_deux_tours(tmp_path: Path) -> None:
    outils = _Outils(tmp_path)
    conducteur = _pilote(tmp_path, outils, _contexte(poussee_en_cours=True))
    conducteur.ecrire_l_etat(_etat(_expl(1)))
    (tmp_path / pilote.DOSSIER / pilote.ARRET).write_text("stop", encoding="utf-8")
    assert conducteur.tourner(dormir=lambda _s: None) == 0 and outils.appels == []


def test_une_erreur_imprevue_est_notee_et_n_arrete_pas_le_labo(tmp_path: Path) -> None:
    """Le pilote tourne des jours sans personne : une panne d'un instant (fichier verrouille, lecture impossible) ne
    doit pas fermer le labo. Elle est ecrite au journal, il attend, il reprend."""
    outils, vus = _Outils(tmp_path), []

    def observer(_etat_courant):
        vus.append(1)
        if len(vus) == 1:
            raise RuntimeError("lecture impossible un instant")
        return _contexte(poussee_en_cours=True)

    conducteur = pilote.Pilote(tmp_path, lancer=outils.lancer, observer=observer, lire_les_essais=lambda _e: None,
                               lire_le_jugement=lambda _e: None, dire=lambda _t: None, heure=lambda: "03:00",
                               candidats=lambda _r: [])
    conducteur.ecrire_l_etat(_etat(_expl(1)))
    attentes: list[float] = []
    assert conducteur.tourner(dormir=attentes.append, tours_max=2) == 0
    journal = [json.loads(x) for x in (tmp_path / pilote.DOSSIER / pilote.JOURNAL).read_text(encoding="utf-8").splitlines()]
    assert [j["action"] for j in journal] == ["ERREUR_DU_PILOTE", "ATTENDRE"]
    assert "RuntimeError" in journal[0]["erreur"] and "lecture impossible" in journal[0]["erreur"]
    assert attentes[0] == pilote.ATTENTE_APRES_ERREUR_S, "il attend avant de reprendre"


def test_des_erreurs_qui_se_repetent_finissent_par_arreter_le_pilote_avec_un_code(tmp_path: Path) -> None:
    def observer(_etat_courant):
        raise RuntimeError("toujours en panne")

    conducteur = pilote.Pilote(tmp_path, lancer=_Outils(tmp_path).lancer, observer=observer, lire_les_essais=lambda _e: None,
                               lire_le_jugement=lambda _e: None, dire=lambda _t: None, heure=lambda: "03:00",
                               candidats=lambda _r: [])
    conducteur.ecrire_l_etat(_etat(_expl(1)))
    assert conducteur.tourner(dormir=lambda _s: None) == 5, "une panne durable n'est pas masquee par une boucle sans fin"


# ---------------------------------------------------------------------------------------------- le bilan
def test_le_bilan_dit_la_meilleure_strategie_en_dollars_et_ne_survend_rien() -> None:
    etat = _etat(_expl(2))
    texte = pilote.bilan_en_clair(etat, {"action": "EXPLORER", "pourquoi": "lot suivant"}, heure="13:30",
                                  contexte=_contexte(jours_neufs=2.4, coffre_en_remplissage=True),
                                  candidats=pilote.candidats_du_compte_papier(Path("dossier-vide")))
    assert "13:30" in texte and "PAPER" in texte and "aucun ordre réel" in texte
    assert "Meilleure stratégie : -0,30 $ par jour actif TRAIN" in texte and "s'abstenir" in texte
    assert "du 19/11 au 29/11" in texte and "ordres de leaders d'au moins 3 000 $" in texte
    assert "lot n° 3" in texte and "21 min" in texte
    assert "COMPTE PAPER COPY-VAULT" in texte and "compte V2 HLP/portage est exclu" in texte
    assert "100,12 $" not in texte
    assert "2,4 jours neufs" in texte and "fini de se remplir" in texte
    avance = pilote.bilan_en_clair(etat, {"action": "EXPLORER", "pourquoi": "lot suivant"}, heure="13:30",
                                   contexte=_contexte(jours_neufs=2.4, coffre_en_remplissage=True, coffre_pct=89.9), candidats=[])
    assert "remplissage fait à 89,9 %" in avance, "le bilan dit ou en est le certificateur, tel qu'il l'ecrit lui-meme"
    sans_attendre = pilote.bilan_en_clair(etat, {"action": "PREPARER_CORPUS", "pourquoi": "x"}, heure="18:00", candidats=[],
                                          contexte=_contexte(jours_neufs=2.4, coffre_en_remplissage=True, coffre_pct=90.1,
                                                             coffre_utile_stable=True, coffre_utile_scelle_a=1_796_169_540.0))
    assert "sans attendre" in sans_attendre and "ne lit pas" in sans_attendre and "90,1 %" in sans_attendre
    assert time.strftime("%d/%m à %H:%M", time.localtime(1_796_169_540.0)) in sans_attendre, "il dit depuis quand rien n'a bouge"
    seul = pilote.bilan_en_clair(etat, {"action": "EXPLORER", "pourquoi": "lot suivant"}, heure="13:30",
                                 contexte=_contexte(coffre_en_remplissage=True, coffre_pct=12.0), candidats=[])
    assert "Il se remplit" in seul and "remplissage fait à 12,0 %" in seul
    gagne = _etat(_expl(5, positifs=2, meilleur=0.42))
    texte = pilote.bilan_en_clair(gagne, {"action": "EXPLORER", "pourquoi": "x"}, heure="13:30", contexte=_contexte(), candidats=[])
    assert "Meilleure stratégie : +0,42 $ par jour actif TRAIN" in texte and "pas encore une preuve" in texte


def test_le_bilan_dit_ce_que_le_labo_a_appris_et_ce_qu_il_attend() -> None:
    ferme = _expl(4, ouverte=False)
    ferme["raison"] = "aucun essai en gain sur 256 essais"
    etat = _etat(ferme)
    etat["historique"] = [{"du": "13/11", "au": "18/11", "essais": 12610, "positifs": 3, "raison": "remplacé par un corpus plus récent"}]
    texte = pilote.bilan_en_clair(etat, {"action": "ATTENDRE", "pourquoi": "j'attends des jours neufs"}, heure="18:00",
                                  contexte=_contexte(), candidats=[])
    assert "aucun essai en gain sur 256 essais" in texte and "j'attends des jours neufs" in texte
    assert "13/11" in texte and "12 610 essais" in texte


def test_les_rapports_multi_familles_restent_archives_et_sont_exclus_du_pnl_officiel(tmp_path: Path) -> None:
    base = tmp_path / "runtime" / "reports" / "copy_vault_quant_lab"
    (base / "goal2").mkdir(parents=True)
    (base / "goal2" / "HLP_PAPIER.ndjson").write_text(
        json.dumps({"capital_usd": 100.0, "ts_ms": 1_795_358_901_718}) + "\n"
        + json.dumps({"capital_usd": 100.12055, "ts_ms": 1_795_358_901_718 + int(9.8 * 86_400_000)}) + "\n", encoding="utf-8")
    portage = base / "facteurs_marche" / "portage_elargi"
    portage.mkdir(parents=True)
    (portage / "PORTAGE_ELARGI_VERDICT_FENETRE.json").write_text(json.dumps({
        "jours": 42, "verdict": "CONFIRME_SUR_FENETRE_JAMAIS_REGARDEE",
        "regle": {"couts_mesures": {"net_total_pct": 0.3996, "annualise_pct": 3.47}}}), encoding="utf-8")
    (portage / "PORTAGE_ELARGI_EN_AVANT_PREENREGISTREMENT.json").write_text(json.dumps(
        {"protocole": {"du": "2026-12-03", "jours_minimum": 28}}), encoding="utf-8")
    (base / "COMPTE_PAPER_UNIQUE_V2.json").write_text(json.dumps({
        "capital_usdc": 100.0, "pnl_usdc": -0.0443, "gele_le": "2026-11-30", "jours_depuis_le_gel": 1.23,
        "portage_coins": ["HYPE", "ZEC"], "pistes_non_mesurees": ["hlp"], "pnl_30_jours_usdc": None,
        "pistes": {"hlp": {"part": 0.5, "capital_usdc": 50.0, "rendement_pct": None, "gain_usdc": 0.0},
                   "portage_couvert": {"part": 0.4, "capital_usdc": 40.0, "rendement_pct": -0.1107, "gain_usdc": -0.0443},
                   "reserve": {"part": 0.1, "capital_usdc": 10.0, "rendement_pct": 0.0, "gain_usdc": 0.0}}}), encoding="utf-8")
    fichiers = [base / "goal2" / "HLP_PAPIER.ndjson", portage / "PORTAGE_ELARGI_VERDICT_FENETRE.json",
                portage / "PORTAGE_ELARGI_EN_AVANT_PREENREGISTREMENT.json", base / "COMPTE_PAPER_UNIQUE_V2.json"]
    avant = [f.read_bytes() for f in fichiers]
    lignes = pilote.candidats_du_compte_papier(tmp_path)
    assert len(lignes) == 1
    assert "PnL du portefeuille Copy-Vault" in lignes[0] and "USD au contrat" in lignes[0]
    assert "compte V2 HLP/portage est exclu du scope" in lignes[0]
    assert "0.61" not in lignes[0] and "0.3996" not in lignes[0] and "100.12055" not in lignes[0]
    assert [f.read_bytes() for f in fichiers] == avant, "les rapports historiques restent intacts"
    assert "Copy-Vault" in pilote.candidats_du_compte_papier(tmp_path / "vide")[0]


# ---------------------------------------------------------------------------------------------- les mesures hors moteur
def _resultat(dossier: Path, nom: str, conclusion: str, tests: int, **reste) -> None:
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / nom).write_text(json.dumps({"conclusion": conclusion, "tests": tests, "ecrit_a": "2026-12-02T19:27:17+0100", **reste}),
                               encoding="utf-8")


def test_le_bilan_ne_lit_que_la_recherche_de_copie_et_archive_les_pistes_generiques(
    tmp_path: Path, monkeypatch
) -> None:
    """Le bilan Copy-Vault montre la copie de leaders et n'ingère pas les études génériques de prix/liquidité."""
    assert pilote.mesures_hors_moteur(tmp_path) == [], "rien de mesure : rien a dire"
    dossier = tmp_path / "runtime" / "reports" / "copy_vault_quant_lab" / "marches_frais_reduits"
    dossier.mkdir(parents=True)
    table = {f"xyz:M{k}": {"multiplicateur": 0.2, "mesures": 4, "reduit": True} for k in range(121)}
    table["xyz:GOLD"] = {"multiplicateur": 2.0, "mesures": 4, "reduit": False}
    (dossier / "TABLE_DES_FRAIS.json").write_text(json.dumps({"table": table, "ecrit_a": "2026-12-02T19:24:18+0100"}), encoding="utf-8")
    _resultat(dossier, "MARCHES_FRAIS_REDUITS_RESULTAT.json", "AUCUNE_CASE", 24)
    _resultat(dossier, "RETOUR_APRES_MOUVEMENT_RESULTAT.json", "AUCUNE_CASE", 24)
    _resultat(dossier, "LIQUIDITE_FRAIS_REDUITS_RESULTAT.json", "BORNE_HAUTE_POSITIVE", 9,
              bornes_hautes_positives=[{"duree_min": 30, "classe": "APRES_UN_MOUVEMENT_DE_20_PB"}])
    _resultat(dossier, "FIN_DE_FILE_RESULTAT.json", "AUCUNE_CASE_NE_PASSE", 12)
    _resultat(dossier, "FUNDING_TRANSVERSAL_RESULTAT.json", "AUCUNE_CASE", 12)
    ignores = {dossier / nom for nom in ("RETOUR_APRES_MOUVEMENT_RESULTAT.json", "LIQUIDITE_FRAIS_REDUITS_RESULTAT.json",
                                         "FIN_DE_FILE_RESULTAT.json", "FUNDING_TRANSVERSAL_RESULTAT.json")}
    archive_avant = {p: p.read_bytes() for p in ignores}
    lectures: list[Path] = []
    lire_json = pilote._lire_json

    def suivre_lecture(chemin: Path):
        lectures.append(Path(chemin))
        return lire_json(chemin)

    monkeypatch.setattr(pilote, "_lire_json", suivre_lecture)
    lignes = pilote.mesures_hors_moteur(tmp_path)
    texte = "\n".join(lignes)
    assert "121 marchés" in lignes[0] and "0,9 pb" in lignes[0] and "02/12" in lignes[0]
    assert "Copier les leaders sur ces marchés : rien (0 case sur 24)" in texte
    assert all(p not in lectures for p in ignores)
    assert all(p.read_bytes() == archive_avant[p] for p in ignores)
    assert "mouvement rapide" not in texte and "borne haute positive" not in texte and "fin de file" not in texte
    assert len(lignes) == 2


def test_le_bilan_montre_les_mesures_hors_moteur_quand_il_y_en_a() -> None:
    etat = _etat(_expl(2))
    sans = pilote.bilan_en_clair(etat, {"action": "EXPLORER", "pourquoi": "x"}, heure="20:00", contexte=_contexte(), candidats=[])
    assert "HORS DU MOTEUR" not in sans
    avec = pilote.bilan_en_clair(etat, {"action": "EXPLORER", "pourquoi": "x"}, heure="20:00", contexte=_contexte(), candidats=[],
                                 mesures=["- Copier les leaders sur ces marchés : rien (0 case sur 24), le 02/12."])
    assert "CE QUE LA RECHERCHE A MESURÉ HORS DU MOTEUR" in avec and "rien (0 case sur 24)" in avec
    assert avec.index("HORS DU MOTEUR") > avec.index("COMPTE PAPER COPY-VAULT"), "apres le compte papier, avant les juges"


# ---------------------------------------------------------------------------------------------- le cerveau du labo (2/12/2026)
def test_chaque_lot_du_moteur_est_lance_avec_le_cerveau_et_son_bilan_est_retenu(tmp_path: Path) -> None:
    """Florent, le 2/12/2026 : « il faut que les backtests & replays s'ameliorent a chaque passage (...) en apprenant
    des essais passes ». Le pilote demande donc a l'outil du moteur de composer chaque lot avec le cerveau du labo
    (``--cerveau`` : c'est la que l'IA locale s'allume, puis s'eteint), et retient ce que le cerveau a conclu."""
    outils = _Outils(tmp_path)
    stats = {"essais": 128, "comptes": 116, "positifs": 0, "jours_actifs_max": 5, "meilleur": _expl()["meilleur"]}
    conducteur = _pilote(tmp_path, outils, _contexte(), stats, {"verdict": "TROP_PEU_D_ESSAIS", "essais_R": 4})
    conducteur.ecrire_l_etat(_etat(_expl(1)))
    espace = tmp_path / "runtime" / "rejeu"
    espace.mkdir(parents=True)
    (espace / "CERVEAU_BILAN.json").write_text(json.dumps({
        "lot": 2, "lots_sans_progres": 0, "progresse": True, "meilleur_pb": -6.2, "mediane_pb_du_lot": -13.1,
        "par_source": {"statistique": {"essais": 20}}, "lots_conclus": [1, 2]}), encoding="utf-8")
    conducteur.un_tour()
    assert "--cerveau" in outils.appels[0][1]
    assert conducteur.lire_l_etat()["exploration"]["cerveau"] == {
        "lot": 2, "lots_sans_progres": 0, "progresse": True, "meilleur_pb": -6.2, "mediane_pb_du_lot": -13.1}


def test_sans_bilan_du_cerveau_le_pilote_apprend_comme_avant(tmp_path: Path) -> None:
    outils = _Outils(tmp_path)
    stats = {"essais": 128, "comptes": 116, "positifs": 0, "jours_actifs_max": 5, "meilleur": _expl()["meilleur"]}
    conducteur = _pilote(tmp_path, outils, _contexte(), stats, {"verdict": "TROP_PEU_D_ESSAIS", "essais_R": 4})
    conducteur.ecrire_l_etat(_etat(_expl(1)))
    conducteur.un_tour()
    exploration = conducteur.lire_l_etat()["exploration"]
    assert exploration.get("cerveau") is None and exploration["lots"] == 2


def test_tant_que_le_cerveau_progresse_le_corpus_reste_ouvert() -> None:
    """Avant le cerveau, quatre lots sans gain fermaient un corpus : chaque lot etait tire sans rien savoir des autres,
    y revenir ne faisait que bruler des essais. Desormais chaque lot est choisi d'apres les precedents : tant que le
    meilleur resultat par trade s'ameliore, fermer serait arreter l'apprentissage en route. Les bornes restent."""
    assert pilote.juger_l_exploration({**_expl(4), "cerveau": {"progresse": True, "lots_sans_progres": 1}}) == (True, None)
    ouverte, raison = pilote.juger_l_exploration({**_expl(4), "cerveau": {"progresse": False, "lots_sans_progres": 3}})
    assert ouverte is False and "aucun essai en gain sur 256 essais" in raison, "sans progres : les regles d'avant"
    ouverte, raison = pilote.juger_l_exploration({**_expl(40), "cerveau": {"progresse": True}})
    assert ouverte is False and "40 lots" in raison
    assert pilote.juger_l_exploration({**_expl(1, echecs=3), "cerveau": {"progresse": True}})[0] is False


def test_le_bilan_montre_ce_que_le_labo_a_appris_de_ses_essais(tmp_path: Path) -> None:
    etat = _etat(_expl(2))
    sans = pilote.bilan_en_clair(etat, {"action": "EXPLORER", "pourquoi": "x"}, heure="20:00", contexte=_contexte(), candidats=[])
    assert "A APPRIS DE SES ESSAIS" not in sans
    avec = pilote.bilan_en_clair(etat, {"action": "EXPLORER", "pourquoi": "x"}, heure="20:00", contexte=_contexte(), candidats=[],
                                 appris=["Dernier lot appris (n° 4) : chaque trade rapporte −13,1 pb après frais.",
                                         "Le carnet complet : docs/labo/CARNET_DU_LABO.md"])
    assert "CE QUE LE LABO A APPRIS DE SES ESSAIS" in avec and "docs/labo/CARNET_DU_LABO.md" in avec and "pas une preuve" in avec
    assert avec.index("LE MOTEUR COPY-VAULT") < avec.index("A APPRIS DE SES ESSAIS") < avec.index("COMPTE PAPER COPY-VAULT")
    assert pilote.ce_que_le_cerveau_a_appris(tmp_path) == [], "pas encore de memoire : rien n'est invente"
    memoire = tmp_path / "docs" / "labo" / "MEMOIRE_DU_LABO.json"
    memoire.parent.mkdir(parents=True)
    memoire.write_text(json.dumps({"campagnes": {"abc": {"lots": [{
        "lot": 4, "conclu_le": "2026-12-03T00:50:00+0100", "mediane_pb_du_lot": -13.1, "meilleur_pb": -6.2,
        "par_source": {"statistique": {"essais": 20, "dans_le_meilleur_quart": 9}}}]}}, "lecons": {}}), encoding="utf-8")
    lignes = pilote.ce_que_le_cerveau_a_appris(tmp_path)
    assert "n° 4" in lignes[0] and "−13,1 pb" in lignes[0] and "statistique 9 sur 20" in lignes[1]
    assert lignes[-1] == "Le carnet complet : docs/labo/CARNET_DU_LABO.md"


def test_le_bilan_copy_vault_ne_relit_pas_le_resultat_historique_de_carry(tmp_path: Path, monkeypatch) -> None:
    """Le résultat de funding reste archivé, mais ne rentre plus dans le bilan économique Copy-Vault."""
    assert pilote.mesures_hors_moteur(tmp_path) == []
    dossier = tmp_path / "runtime" / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "funding_transversal"
    dossier.mkdir(parents=True)
    resultat = dossier / "FUNDING_TRANSVERSAL_RESULTAT.json"
    historique = {"mesure_le": "2026-12-03T00:43:17+0100", "cases_testees": 12,
                  "retenues": ["A3_F3_T1", "A7_F3_T7"]}
    resultat.write_text(json.dumps(historique), encoding="utf-8")
    avant = resultat.read_bytes()
    lectures: list[Path] = []
    lire_json = pilote._lire_json

    def suivre_lecture(chemin: Path):
        lectures.append(Path(chemin))
        return lire_json(chemin)

    monkeypatch.setattr(pilote, "_lire_json", suivre_lecture)
    assert pilote.mesures_hors_moteur(tmp_path) == []
    assert resultat not in lectures
    assert resultat.read_bytes() == avant


# ------------------------------------------------- n° 308 : fenetre glissante du moteur et signaux des juges (4/12/2026)
def _ms(jour: str) -> int:
    import calendar

    return calendar.timegm(time.strptime(jour, "%Y-%m-%d")) * 1000


def _plan_candidat(racine: Path, dernier_jour: str) -> None:
    fichier = racine / pilote.DOSSIER / "plan_candidat.json"
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_text(json.dumps({"couverture": {"dernier_ms": _ms(dernier_jour)}}), encoding="utf-8")


def test_la_fenetre_du_moteur_glisse_sur_les_21_derniers_jours_sans_reculer_avant_son_origine() -> None:
    assert pilote.depuis_glissant("2026-11-19", None, plancher=None) == "2026-11-19", "sans coffre lu : rien ne change"
    assert pilote.depuis_glissant("2026-11-19", _ms("2026-12-05"), plancher=None) == "2026-11-19", "le 14/11 serait avant"
    assert pilote.depuis_glissant("2026-11-19", _ms("2026-12-28"), plancher=None) == "2026-12-07"
    assert pilote.depuis_glissant("2026-11-19", _ms("2026-12-28"), plancher="2026-11-29") == "2026-11-29", (
        "tant que le juge des leaders n'a pas rendu son verdict, ses jours de test (des le 29/11) restent dans le corpus")
    assert pilote.depuis_glissant("2026-11-19", _ms("2026-12-10"), plancher="2026-11-29") == "2026-11-19"


def test_les_tranches_des_juges_sont_des_creneaux_fixes_de_3_heures_clos_depuis_48_heures() -> None:
    debut = _ms("2026-12-03")
    tranches = pilote.tranches_des_juges(debut, _ms("2026-12-06") + 3_600_000)
    assert tranches[0] == (debut, debut + 3 * 3_600_000 - 1)
    assert len(tranches) == 8 and tranches[-1][1] == _ms("2026-12-04") - 1, "rien qui ne soit clos depuis 48 h"
    assert all(b - a == 3 * 3_600_000 - 1 for a, b in tranches)
    plus_tard = pilote.tranches_des_juges(debut, _ms("2026-12-09"))
    assert plus_tard[:len(tranches)] == tranches, "le plan ne fait que s'allonger : une tranche preparee garde son nom"
    assert pilote.tranches_des_juges(debut, None) == [] and pilote.tranches_des_juges(debut, debut) == []


def _conducteur_qui_prepare(racine: Path, outils: _Outils) -> pilote.Pilote:
    dossier = racine / "runtime" / "labo_deux_phases_20261228_101500"

    def lancer(commande, *, lourd=False, sortie=None):
        resultat = outils.lancer(commande, lourd=lourd, sortie=sortie)
        if "--dossier-du-rejeu" in commande:
            Path(commande[commande.index("--dossier-du-rejeu") + 1]).write_text(str(dossier), encoding="utf-8")
            dossier.mkdir(parents=True, exist_ok=True)
        if "--depuis-le-coffre" in commande:
            Path(commande[commande.index("--sortie") + 1]).write_text(json.dumps(
                {"tranches": [[1, 2]], "couverture": {"premier_ms": 1, "dernier_ms": 2}}), encoding="utf-8")
        return resultat

    return pilote.Pilote(racine, lancer=lancer, observer=lambda _e: _contexte(jours_neufs=2.4),
                         lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None,
                         dire=lambda _t: None, heure=lambda: "10:15", candidats=lambda _r: [])


def _preparer_un_corpus_neuf(racine: Path) -> tuple[_Outils, pilote.Pilote]:
    outils = _Outils(racine)
    conducteur = _conducteur_qui_prepare(racine, outils)
    ancien = _expl(4, ouverte=False)
    ancien["depuis_utc"] = "2026-11-19"
    conducteur.ecrire_l_etat(_etat(ancien))
    assert conducteur.un_tour()["action"] == "PREPARER_CORPUS"
    return outils, conducteur


def test_un_corpus_neuf_ne_garde_que_les_21_derniers_jours_une_fois_le_verdict_des_leaders_rendu(tmp_path: Path) -> None:
    _plan_candidat(tmp_path, "2026-12-28")
    archive = tmp_path / pilote.DOSSIER / "juges" / "resultats"
    archive.mkdir(parents=True)
    (archive / pilote.RESULTAT_DU_JUGE_DES_LEADERS).write_text("{}", encoding="utf-8")
    outils, conducteur = _preparer_un_corpus_neuf(tmp_path)
    choix, plan = outils.appels[0][1], outils.appels[1][1]
    assert choix[choix.index("--depuis-utc") + 1] == "2026-12-07" and plan[plan.index("--depuis-utc") + 1] == "2026-12-07"
    assert conducteur.lire_l_etat()["exploration"]["depuis_utc"] == "2026-12-07"


def test_tant_que_le_juge_des_leaders_n_a_pas_rendu_son_verdict_le_corpus_commence_au_plus_tard_le_29_11(
        tmp_path: Path) -> None:
    _plan_candidat(tmp_path, "2026-12-28")
    outils, _conducteur = _preparer_un_corpus_neuf(tmp_path)
    choix = outils.appels[0][1]
    assert choix[choix.index("--depuis-utc") + 1] == "2026-11-29"


def test_les_juges_8h_lisent_leur_propre_dossier_de_signaux_prepare_sans_carnets(tmp_path: Path) -> None:
    outils = _Outils(tmp_path)
    conducteur = _pilote(tmp_path, outils, _contexte())
    _plan_candidat(tmp_path, "2026-12-10")
    origine = tmp_path / pilote.ORIGINE_DES_PREENREGISTREMENTS
    origine.mkdir(parents=True)
    for nom in pilote.PREENREGISTREMENTS:
        (origine / nom).write_text("{}", encoding="utf-8")
    (tmp_path / "runtime" / "rejeu").mkdir(parents=True)
    conducteur.ecrire_l_etat(_etat(_expl(1), juges_le=None))
    assert conducteur.un_tour()["action"] == "JUGER_EN_AVANT"
    espace = tmp_path / pilote.ESPACE_DES_JUGES_8H
    (preparation,) = [a for a in outils.appels if a[0] == "labo_deux_phases.py"]
    assert "--sans-carnets" in preparation[1] and preparation[2] is True, "etape lourde : surveillee par le garde"
    assert preparation[1][preparation[1].index("--sortie") + 1] == str(espace / "phase1")
    plan = json.loads((espace / "plan_tranches.json").read_text(encoding="utf-8"))
    assert plan["tranches"][0] == [_ms("2026-12-03"), _ms("2026-12-03") + 3 * 3_600_000 - 1]
    assert len(plan["tranches"]) == 5 * 8, "du 3/12 au 8/12 (le 10/12 moins 48 h)"
    for nom in ("derive_longue_apres_signal.py", "gros_ordres_tenus_8_heures.py"):
        (commande,) = [a[1] for a in outils.appels if a[0] == nom]
        assert commande[commande.index("--espace") + 1] == str(espace)
    (talent,) = [a[1] for a in outils.appels if a[0] == "talent_des_leaders.py"]
    assert talent[talent.index("--espace") + 1] != str(espace), "le juge des leaders lit les carnets du corpus du moteur"
    assert all((espace / nom).is_file() for nom in pilote.PREENREGISTREMENTS_DES_JUGES_8H)


def test_sans_creneau_clos_ni_preparation_reussie_les_juges_8h_ne_passent_pas(tmp_path: Path) -> None:
    outils = _Outils(tmp_path, codes={"labo_deux_phases.py": 3})
    conducteur = _pilote(tmp_path, outils, _contexte())
    _plan_candidat(tmp_path, "2026-12-10")
    conducteur.ecrire_l_etat(_etat(_expl(1), juges_le=None))
    conducteur.un_tour()
    noms = [a[0] for a in outils.appels]
    assert "labo_deux_phases.py" in noms and "derive_longue_apres_signal.py" not in noms, (
        "une preparation incomplete (arret memoire) ne doit jamais etre jugee comme complete")
    assert "gros_ordres_tenus_8_heures.py" not in noms


def test_le_verdict_du_juge_des_leaders_est_garde_et_recopie_dans_chaque_nouveau_corpus(tmp_path: Path) -> None:
    """Un seul regard : le juge ecrit son verdict UNE fois dans le dossier du corpus ; un corpus neuf ne doit pas lui
    offrir un second regard. Le verdict est garde a part et recopie avant que le juge repasse."""
    outils = _Outils(tmp_path)
    dossier = tmp_path / "runtime" / "rejeu"
    dossier.mkdir(parents=True)
    (dossier / pilote.RESULTAT_DU_JUGE_DES_LEADERS).write_text('{"verdict": "RIEN"}', encoding="utf-8")
    conducteur = _pilote(tmp_path, outils, _contexte())
    conducteur.ecrire_l_etat(_etat(_expl(1), juges_le=None))
    conducteur.un_tour()
    archive = tmp_path / pilote.DOSSIER / "juges" / "resultats" / pilote.RESULTAT_DU_JUGE_DES_LEADERS
    assert archive.read_text(encoding="utf-8") == '{"verdict": "RIEN"}', "garde hors du corpus"
    neuf = tmp_path / "runtime" / "rejeu2"
    neuf.mkdir(parents=True)
    expl = _expl(1)
    expl["corpus"], expl["espace"] = "runtime/rejeu2/phase1", "runtime/rejeu2"
    etat = conducteur.lire_l_etat()
    etat["exploration"], etat["jugements_en_avant_le"] = expl, None
    conducteur.ecrire_l_etat(etat)
    conducteur.un_tour()
    assert (neuf / pilote.RESULTAT_DU_JUGE_DES_LEADERS).read_text(encoding="utf-8") == '{"verdict": "RIEN"}'


# ------------------------------------------------- 4/12/2026 : le résultat Copy-Vault se lit sur la page du labo
def test_le_bilan_dit_la_combinaison_copy_vault_et_ignore_la_cotation_continue_hors_scope(tmp_path: Path) -> None:
    combinaison = tmp_path / "runtime" / "labo_deux_phases_20261201_230653" / "COMBINAISON_RESULTAT.json"
    combinaison.parent.mkdir(parents=True)
    combinaison.write_text(json.dumps({"mesure_le": "2026-12-04T15:51:25+0100", "bilans": {
        "300": {"retenue": False}, "900": {"retenue": False}, "1800": {"retenue": False}, "3600": {"retenue": False}}}),
        encoding="utf-8")
    continu = (tmp_path / "runtime" / "reports" / "copy_vault_quant_lab" / "marches_frais_reduits" / "cotation_continue"
               / "COTATION_CONTINUE_RESULTAT.json")
    continu.parent.mkdir(parents=True)
    continu.write_text(json.dumps({"mesure_le": "2026-12-04T17:28:50+0100", "resultats": {
        f"c{i}": {"retenu": i == 0} for i in range(6)}}), encoding="utf-8")
    (continu.parent / "COTATION_CONTINUE_RESULTAT_INVALIDE_LECTURE_INCOMPLETE_20261204T1711.json").write_text(
        '{"resultats": {}}', encoding="utf-8")
    lignes = pilote.mesures_hors_moteur(tmp_path)
    assert any(ligne.startswith("- Combinaison des circonstances d'un signal de leader") and "réfutée (0 case sur 4), le 04/12." in ligne
               for ligne in lignes), lignes
    assert all("ordre passif" not in ligne for ligne in lignes)
    assert len(lignes) == 1, "la cotation continue non-Copy-Vault reste archivée et n'est pas lue"


def test_la_page_du_labo_resume_le_banc_des_hypotheses_et_dit_ou_tout_est_note(tmp_path: Path) -> None:
    registre = tmp_path / "runtime" / "research_lab" / "banc_hypotheses" / "REGISTRE.jsonl"
    registre.parent.mkdir(parents=True)
    mesure = lambda n, net: {"type": "MESURE", "n": n, "ident": f"h{n}", "en_clair": f"stratégie {n}",  # noqa: E731
                             "bilan": {"decouverte": {"net_moyen_pb": -3.0}, "confirmation": {"net_moyen_pb": net, "trades": 40}}}
    lignes = [mesure(1, -8.5), mesure(2, 2.25), {"type": "GEL", "ident": "h2"},
              {"type": "EN_AVANT", "ident": "h2", "jugement": {"verdict": "TROP_TOT"}}]
    registre.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lignes) + "\n", encoding="utf-8")
    ligne = next(x for x in pilote.mesures_hors_moteur(tmp_path) if x.startswith("- Banc des hypothèses"))
    # 10/12/2026 : 3 000 essais DISTINCTS (600 des 3 600 de la grammaire étaient des jumelles : « prime » et « funding »
    # n'utilisent pas la fenêtre, leurs versions 5 et 30 min sont le même essai — `cle_effective`) ; 3 600 depuis le 11/12/2026
    # (+ 600 du déclencheur « relatif »)
    assert "2 mesurées sur 3 600" in ligne and "1 gelée" in ligne and "0 prometteuse" in ligne
    assert "« stratégie 2 »" in ligne and "+2,25 pb" in ligne and "pas une preuve" in ligne
    assert "docs/labo/REGISTRE_DES_STRATEGIES.md" in ligne


def test_le_pilote_reessaie_vite_quand_les_barres_du_banc_ne_sont_pas_encore_dans_le_coffre(tmp_path: Path) -> None:
    """4/12/2026 : le banc ne fait que lire le coffre ; tant que le Certificateur n'y a pas déposé ses barres (code 5),
    le pilote réessaie 30 minutes plus tard — ce n'est ni un échec ni « plus rien à faire »."""
    outils = _Outils(tmp_path, codes={"banc_des_hypotheses.py": 5})
    conducteur = _pilote(tmp_path, outils, _contexte(maintenant=1_000.0))
    conducteur.horloge = lambda: 1_000.0
    conducteur.ecrire_l_etat(_etat(_expl(4, ouverte=False)))
    conducteur.un_tour()
    etat = conducteur.lire_l_etat()
    assert etat["banc_repos_jusqu_a"] == 1_000.0 + pilote.REPOS_APRES_ECHEC_DU_BANC_S and not etat["banc"].get("echecs")
    attente = pilote.prochaine_action(etat, _contexte(maintenant=1_100.0))
    assert attente["action"] == "ATTENDRE" and "Certificateur dépose ses barres" in attente["pourquoi"]


def test_le_banc_rallume_par_florent_cherche_ailleurs_quand_le_corpus_copy_vault_est_explore(tmp_path: Path) -> None:
    """9/12/2026, Florent : « Pour le banc des hypothèses oui si ça peut nous permettre d'avoir potentiellement un pnl
    positif ! ». Le banc reprend quand le moteur Copy-Vault n'a plus rien à chercher ; les juges HLP et portage restent
    coupés (pas demandés)."""
    action = pilote.prochaine_action(_etat(_expl(4, ouverte=False)), _contexte(coffre_en_remplissage=True))
    assert action["action"] == "BANC_DES_HYPOTHESES"
    texte = pilote._en_ce_moment({}, action)
    assert "DISABLED_BY_SCOPE" not in texte and "banc des hypothèses" in texte and "REGISTRE_DES_STRATEGIES" in texte


def test_un_suivi_quotidien_qui_ne_part_pas_est_dit_a_l_ecran(monkeypatch, capsys) -> None:
    """11/12/2026 (revue du chemin du labo) : un lancement du suivi quotidien qui casse ne doit pas arreter la recherche,
    mais il ne doit pas non plus disparaitre en silence : sinon le compte papier ne serait plus suivi sans que personne le voie."""
    import types

    faux = types.ModuleType("suivi_quotidien_labo")

    def lancer_si_du(_racine):
        raise OSError("disque plein")

    faux.lancer_si_du = lancer_si_du
    monkeypatch.setitem(sys.modules, "suivi_quotidien_labo", faux)
    assert pilote.lancer_le_suivi_quotidien(Path(".")) is False, "une panne du suivi n'arrete jamais la recherche"
    dit = capsys.readouterr()
    assert "suivi quotidien" in (dit.out + dit.err) and "disque plein" in (dit.out + dit.err)


def test_une_source_du_coffre_refusee_compte_comme_un_echec_et_non_comme_une_pause_memoire(tmp_path: Path) -> None:
    """11/12/2026 (revue du chemin du labo) : sans ``--contrat-lanceur``, la phase 1 rend 3 pour TOUT arret, et le pilote
    lit 3 comme « memoire : reprise au tour suivant », sans attente ni echec compte. Depuis que la phase 1 s'arrete aussi
    sur une source du coffre refusee (SOURCE_COFFRE_INCOMPLETE), le pilote l'aurait relancee sans fin. Il demande donc les
    codes distincts : « non mesurable » compte comme un echec (trois, puis six heures de patience), la memoire reste une
    simple reprise."""
    def code_de_la_phase_1(commande: list[str], motif: str) -> int:      # le contrat de labo_deux_phases, imite
        contrat = "--contrat-lanceur" in commande
        if motif == "RAM_INSUFFISANTE":
            return 33 if contrat else 3
        if motif == "SOURCE_TELECHARGEMENTS_EN_ATTENTE":
            return 35 if contrat else 3
        return 34 if contrat else 3

    for motif, echecs in (("SOURCE_COFFRE_INCOMPLETE", 1), ("RAM_INSUFFISANTE", 0),
                          ("SOURCE_TELECHARGEMENTS_EN_ATTENTE", 0)):
        racine = tmp_path / motif
        outils = _Outils(racine)

        def lancer(commande, *, lourd=False, sortie=None, outils=outils, motif=motif):
            resultat = outils.lancer(commande, lourd=lourd, sortie=sortie)
            if "--phase" in commande and commande[commande.index("--phase") + 1] == "1":
                resultat["code"] = code_de_la_phase_1([str(c) for c in commande], motif)
            return resultat

        conducteur = pilote.Pilote(racine, lancer=lancer, observer=lambda _e: _contexte(), lire_les_essais=lambda _e: None,
                                   lire_le_jugement=lambda _e: None, dire=lambda _t: None, heure=lambda: "15:30",
                                   candidats=lambda _r: [])
        dossier = racine / "runtime" / "labo_deux_phases_x"
        dossier.mkdir(parents=True)
        (dossier / "plan_tranches.json").write_text(json.dumps({"tranches": [[0, 1]], "couverture": {"premier_ms": 0,
                                                                                                      "dernier_ms": 1}}),
                                                   encoding="utf-8")
        conducteur.ecrire_l_etat(_etat(_expl(1), preparation={"dossier": str(dossier), "depuis_utc": "", "echecs": 0}))
        assert conducteur.un_tour()["action"] == "PREPARER_CORPUS"
        etat = conducteur.lire_l_etat()
        assert etat["preparation"]["echecs"] == echecs, motif
        if motif == "SOURCE_TELECHARGEMENTS_EN_ATTENTE":
            assert etat["preparation"]["dossier"] == str(dossier)
            reprise = etat["preparation"]["reessayer_apres"]
            assert pilote.prochaine_action(etat, {**_contexte(), "maintenant": reprise - 1})["action"] == "ATTENDRE"
            assert pilote.prochaine_action(etat, {**_contexte(), "maintenant": reprise})["action"] == "PREPARER_CORPUS"


def test_les_codes_de_la_phase_1_lus_par_le_pilote_sont_ceux_de_son_contrat() -> None:
    import labo_deux_phases

    assert (pilote.PHASE_1_REPRISE_MEMOIRE, pilote.PHASE_1_NON_MESURABLE) == (labo_deux_phases.LAB_RETRY_RAM,
                                                                             labo_deux_phases.LAB_NON_MESURABLE)
    assert labo_deux_phases._code_arret_preparation("SOURCE_TELECHARGEMENTS_EN_ATTENTE", contrat_lanceur=True) == 35


def test_apres_stagnation_un_seul_pivot_borne_avant_d_attendre():
    etat = _etat(_expl(4, ouverte=False))
    etat["exploration"]["cerveau"] = {"lot": 4, "lots_sans_progres": 3, "progresse": False}
    action = pilote.prochaine_action(etat, _contexte())
    assert action["action"] == "EXPLORER" and action["pivot_train"] is True
    assert pilote.prochaine_action(etat, _contexte(jours_neufs=3))["action"] == "PREPARER_CORPUS"
    assert pilote.prochaine_action(etat, _contexte(memoire_libre_go=2))["action"] == "ATTENDRE"
    etat["exploration"]["pivot_train"] = "en_cours"
    assert pilote.prochaine_action(etat, _contexte())["pivot_train"] is True
    etat["exploration"]["pivot_train"] = "termine"
    assert pilote.prochaine_action(etat, _contexte()).get("pivot_train") is not True


def test_recherche_diversifiee_apres_pivot_ne_s_arrete_pas_sur_un_lot_negatif():
    etat = _etat(_expl(5, ouverte=False))
    etat["exploration"].update(pivot_train="termine", cerveau={"lots_sans_progres": 4, "progresse": False})
    action = pilote.prochaine_action(etat, _contexte())
    assert action["action"] == "EXPLORER" and action.get("diversifier") is True
    etat["exploration"]["lots"] = pilote.LOTS_MAX
    assert pilote.prochaine_action(etat, _contexte())["action"] == "BANC_DES_HYPOTHESES"


def test_le_pilote_fait_le_menage_du_labo_et_le_dit(tmp_path: Path) -> None:
    """14/12/2026, Florent : « que ça soit resupprimé aussi quand on n'en a plus besoin ». Le pilote demande le ménage
    (``tools/labo_menage.py``) à chaque tour ; l'outil garde sa règle (une fois par 20 heures) et dit ce qu'il a fait."""
    outils, demandes, dit = _Outils(tmp_path), [], []

    def menage(racine: Path) -> str | None:
        demandes.append(Path(racine))
        return "Ménage du labo : 2 fichiers périmés compressés" if len(demandes) == 1 else None

    conducteur = pilote.Pilote(tmp_path, lancer=outils.lancer, observer=lambda _e: _contexte(poussee_en_cours=True),
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=dit.append,
                               heure=lambda: "15:00", candidats=lambda _r: [], menage=menage)
    conducteur.ecrire_l_etat(_etat(_expl(1)))
    conducteur.un_tour()
    conducteur.un_tour()
    assert demandes == [tmp_path.resolve(), tmp_path.resolve()]
    assert any("Ménage du labo" in t for t in dit)
    journal = [json.loads(x) for x in (tmp_path / pilote.DOSSIER / pilote.JOURNAL).read_text(encoding="utf-8").splitlines()]
    assert [j["action"] for j in journal] == ["MENAGE", "ATTENDRE"], "note une fois, quand il a vraiment fait quelque chose"


def test_sans_menage_branche_le_pilote_ne_touche_a_aucun_fichier(tmp_path: Path) -> None:
    conducteur = _pilote(tmp_path, _Outils(tmp_path), _contexte(poussee_en_cours=True))
    assert conducteur.menage is None


def test_un_menage_qui_casse_n_arrete_jamais_la_recherche(monkeypatch, capsys) -> None:
    import types

    faux = types.ModuleType("labo_menage")

    def faire_le_menage_si_du(_racine):
        raise OSError("disque plein")

    faux.faire_le_menage_si_du = faire_le_menage_si_du
    monkeypatch.setitem(sys.modules, "labo_menage", faux)
    assert pilote.lancer_le_menage(Path(".")) is None
    sortie = capsys.readouterr()
    assert "ménage" in (sortie.out + sortie.err) and "disque plein" in (sortie.out + sortie.err)


# 14/12/2026 : le coffre est figé (Certificateur arrêté) ; le corpus neuf vient des JOURS TÉLÉCHARGÉS.
def _lancer_telechargements(outils: _Outils, dossier: Path):
    def lancer(commande, *, lourd=False, sortie=None):
        resultat = outils.lancer(commande, lourd=lourd, sortie=sortie)
        if "--dossier-du-rejeu" in commande:
            Path(commande[commande.index("--dossier-du-rejeu") + 1]).write_text(str(dossier), encoding="utf-8")
            dossier.mkdir(parents=True)
        if any(str(c).endswith("plan_jours_telecharges.py") for c in commande):
            Path(commande[commande.index("--sortie") + 1]).write_text(json.dumps(
                {"tranches": [[1_795_046_400_000, 1_795_053_599_999]],
                 "couverture": {"premier_ms": 1_795_046_400_000, "dernier_ms": 1_796_169_599_999}}), encoding="utf-8")
        return resultat
    return lancer


def test_en_mode_telechargements_le_corpus_neuf_vient_des_jours_telecharges(tmp_path: Path) -> None:
    outils = _Outils(tmp_path)
    dossier = tmp_path / "runtime" / "labo_deux_phases_20261214_150000"
    conducteur = pilote.Pilote(tmp_path, lancer=_lancer_telechargements(outils, dossier),
                               observer=lambda _e: _contexte(jours_neufs=2.4), lire_les_essais=lambda _e: None,
                               lire_le_jugement=lambda _e: None, dire=lambda _t: None, heure=lambda: "15:00",
                               candidats=lambda _r: [], source_du_corpus=pilote.TELECHARGEMENTS)
    ancien = _expl(4, ouverte=False)
    ancien["depuis_utc"] = "2026-11-19"
    conducteur.ecrire_l_etat(_etat(ancien))
    assert conducteur.un_tour()["action"] == "PREPARER_CORPUS"
    assert [a[0] for a in outils.appels] == ["labo_deux_phases.py", "plan_jours_telecharges.py", "labo_deux_phases.py"]
    _choix, plan, tranches = (a[1] for a in outils.appels)
    assert plan[plan.index("--depuis-utc") + 1] == "2026-11-19" and "--depuis-le-coffre" not in plan
    assert "--telechargements" in tranches and tranches[tranches.index("--phase") + 1] == "1"
    assert Path(conducteur.lire_l_etat()["exploration"]["corpus"]) == dossier / "phase1"
    assert conducteur.lire_l_etat()["exploration"]["source"] == pilote.TELECHARGEMENTS


def test_en_mode_coffre_rien_ne_change(tmp_path: Path) -> None:
    assert pilote.Pilote(tmp_path).source_du_corpus == pilote.COFFRE


def test_en_mode_telechargements_le_plan_candidat_compte_les_jours_telecharges(tmp_path: Path) -> None:
    outils = _Outils(tmp_path)
    conducteur = pilote.Pilote(tmp_path, lancer=outils.lancer, source_du_corpus=pilote.TELECHARGEMENTS)
    conducteur._plan_du_coffre("2026-11-19")
    ((nom, commande, lourd),) = outils.appels
    assert nom == "plan_jours_telecharges.py" and lourd is False
    assert commande[commande.index("--depuis-utc") + 1] == "2026-11-19"
    assert Path(commande[commande.index("--sortie") + 1]) == tmp_path.resolve() / pilote.DOSSIER / "plan_candidat.json"


def test_le_telechargement_des_jours_neufs_est_demande_a_chaque_tour_et_dit_quand_il_part(tmp_path: Path) -> None:
    dits, demandes = [], []
    conducteur = pilote.Pilote(tmp_path, lancer=_Outils(tmp_path).lancer, observer=lambda _e: _contexte(poussee_en_cours=True),
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=dits.append,
                               heure=lambda: "15:00", candidats=lambda _r: [],
                               telechargement=lambda r: demandes.append(r) or True)
    conducteur.un_tour()
    assert demandes == [tmp_path.resolve()]
    assert any("télécharg" in d.lower() for d in dits)


def test_un_telechargement_qui_casse_n_arrete_jamais_la_recherche(monkeypatch, capsys) -> None:
    import types

    faux = types.ModuleType("plan_jours_telecharges")

    def telecharger_si_du(_racine):
        raise OSError("réseau coupé")

    faux.telecharger_si_du = telecharger_si_du
    monkeypatch.setitem(sys.modules, "plan_jours_telecharges", faux)
    assert pilote.lancer_les_telechargements(Path(".")) is False
    sortie = capsys.readouterr()
    assert "réseau coupé" in (sortie.out + sortie.err)


def test_le_pilote_lance_a_la_main_prepare_ses_corpus_depuis_les_telechargements(monkeypatch) -> None:
    import pytest

    vus = {}

    class Capture(Exception):
        pass

    def faux_pilote(racine, **options):
        vus.update(options)
        raise Capture

    monkeypatch.setattr(pilote, "Pilote", faux_pilote)
    with pytest.raises(Capture):
        pilote.main([".", "--une-passe"])
    assert vus["source_du_corpus"] == pilote.TELECHARGEMENTS and vus["telechargement"] is pilote.lancer_les_telechargements
    vus.clear()
    with pytest.raises(Capture):
        pilote.main([".", "--etat"])
    assert vus["source_du_corpus"] == pilote.TELECHARGEMENTS and vus["telechargement"] is None, "--etat ne lance rien"


def test_un_corpus_d_une_autre_source_est_remplace_sans_attendre_deux_jours_neufs() -> None:
    action = pilote.prochaine_action(_etat(_expl(4, ouverte=True)), _contexte(jours_neufs=-0.4, corpus_d_une_autre_source=True))
    assert action["action"] == "PREPARER_CORPUS" and "téléchargements" in action["pourquoi"]
    assert pilote.prochaine_action(_etat(_expl(4, ouverte=True)), _contexte(jours_neufs=-0.4))["action"] == "EXPLORER"


def test_le_pilote_reconnait_un_corpus_venu_d_une_autre_source(tmp_path: Path) -> None:
    ancien = _expl()                                      # préparé avant le 14/12 : sans source notée, donc le coffre
    assert pilote.Pilote(tmp_path, source_du_corpus=pilote.TELECHARGEMENTS)._corpus_d_une_autre_source(_etat(ancien)) is True
    assert pilote.Pilote(tmp_path)._corpus_d_une_autre_source(_etat(ancien)) is False
    from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL

    # 15/12/2026 : un corpus téléchargé note aussi les règles du pont sous lesquelles il a été fait.
    neuf = {**_expl(), "source": pilote.TELECHARGEMENTS, "regles_du_pont": dict(TL.REGLES_DU_PONT)}
    assert pilote.Pilote(tmp_path, source_du_corpus=pilote.TELECHARGEMENTS)._corpus_d_une_autre_source(_etat(neuf)) is False
    assert pilote.Pilote(tmp_path, source_du_corpus=pilote.TELECHARGEMENTS)._corpus_d_une_autre_source(_etat(None)) is False


def test_le_bilan_dit_que_le_corpus_vient_des_jours_telecharges() -> None:
    import labo_autonome_textes as textes

    contexte = _contexte(jours_neufs=-0.4, corpus_d_une_autre_source=True, source_du_corpus=pilote.TELECHARGEMENTS)
    action = pilote.prochaine_action(_etat(_expl(4)), contexte)
    assert action["action"] == "PREPARER_CORPUS" and action["source"] == pilote.TELECHARGEMENTS
    bilan = pilote.bilan_en_clair(_etat(_expl(4)), action, heure="15:40", contexte=contexte, candidats=[])
    assert "à partir des jours téléchargés" in bilan and "LES JOURS TÉLÉCHARGÉS" in bilan and "LE COFFRE" not in bilan
    assert textes is not None


def _origine_des_preenregistrements(racine: Path) -> None:
    origine = racine / pilote.ORIGINE_DES_PREENREGISTREMENTS
    origine.mkdir(parents=True, exist_ok=True)
    for nom in pilote.PREENREGISTREMENTS:
        (origine / nom).write_text(json.dumps({"nom": nom, "leaders_geles": ["0xa", "0xb"]}), encoding="utf-8")


def _ruban_des_bougies(racine: Path, ecrit_le_ms: int) -> None:
    ruban = racine / pilote.RUBAN_DES_BOUGIES_5M
    ruban.parent.mkdir(parents=True, exist_ok=True)
    ruban.write_text("{}\n", encoding="utf-8")
    os.utime(ruban, (ecrit_le_ms / 1000, ecrit_le_ms / 1000))


def test_en_mode_telechargements_les_juges_8h_lisent_les_jours_telecharges_sous_un_avenant(tmp_path: Path) -> None:
    """14/12/2026 : coffre figé. Les juges « gros ordres 8 h » n'avaient encore rien mesuré (TROP TOT) : leurs signaux
    viennent désormais des jours téléchargés, pour TOUTE leur fenêtre (une seule source), dans un dossier neuf ; la règle
    (protocoles, leaders gelés) est recopiée à l'octet et un avenant dit ce qui change, écrit avant toute mesure."""
    import hashlib
    outils = _Outils(tmp_path)
    _origine_des_preenregistrements(tmp_path)
    _plan_candidat(tmp_path, "2026-12-10")                       # fin des jours téléchargés
    _ruban_des_bougies(tmp_path, _ms("2026-12-14"))
    conducteur = pilote.Pilote(tmp_path, lancer=outils.lancer, source_du_corpus=pilote.TELECHARGEMENTS)
    assert conducteur._preparer_les_signaux_des_juges()["pret"] is True
    espace = tmp_path / pilote.ESPACE_DES_JUGES_8H_TELECHARGEMENTS
    plan = json.loads((espace / "plan_tranches.json").read_text(encoding="utf-8"))
    assert plan["source"] == pilote.TELECHARGEMENTS and len(plan["tranches"]) == 5 * 8, "du 3/12 au 8/12 (10/12 - 48 h)"
    phase1 = [a[1] for a in outils.appels if a[0] == "labo_deux_phases.py"][-1]
    assert "--telechargements" in phase1 and "--sans-carnets" in phase1
    assert phase1[phase1.index("--sortie") + 1] == str(espace / "phase1")
    origine = tmp_path / pilote.ORIGINE_DES_PREENREGISTREMENTS
    avenant = json.loads((espace / pilote.AVENANT_DES_JUGES_8H).read_text(encoding="utf-8"))
    for nom in pilote.PREENREGISTREMENTS_DES_JUGES_8H:
        assert (espace / nom).read_bytes() == (origine / nom).read_bytes(), "la règle gelée est recopiée à l'octet"
        assert avenant["preenregistrements_inchanges"][nom] == hashlib.sha256((origine / nom).read_bytes()).hexdigest()
    assert avenant["avant_toute_mesure"] is True and avenant["paper_read_only"] is True
    # 15/12/2026, contre-audit de Grok Bot (n° 1) : l'avenant ne dit plus « règle inchangée » ; il dit que la LATENCE
    # du signal change (sondage du coffre ~151 s ; ici réception externe + marge) et que les verdicts ne se mélangent pas.
    from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL
    assert "inchangée :" not in avenant["regle"] and "latence" in avenant["regle"] and "jamais mélangés" in avenant["regle"]
    assert avenant["latence_du_signal"]["marge_fill_ms"] == TL.MARGE_FILL_MS
    assert avenant["latence_du_signal"]["coffre_mediane_s"] == 151 and avenant["regles_du_pont"] == TL.REGLES_DU_PONT
    assert f"+ {TL.MARGE_FILL_MS // 1000} s" in avenant["signaux"]
    assert not (tmp_path / pilote.ESPACE_DES_JUGES_8H).exists(), "l'ancien dossier n'est pas touché"
    ecrit = (espace / pilote.AVENANT_DES_JUGES_8H).read_bytes()
    conducteur._preparer_les_signaux_des_juges()
    assert (espace / pilote.AVENANT_DES_JUGES_8H).read_bytes() == ecrit, "l'avenant s'écrit une seule fois"


def test_un_juge_8h_qui_a_deja_mesure_sur_le_coffre_y_reste(tmp_path: Path) -> None:
    """Un seul regard : un verdict déjà écrit sur le coffre ne se refait pas sur une autre source."""
    outils = _Outils(tmp_path)
    ancien = tmp_path / pilote.ESPACE_DES_JUGES_8H
    ancien.mkdir(parents=True)
    (ancien / "GROS_ORDRES_8H_EN_AVANT_RESULTAT.json").write_text("{}", encoding="utf-8")

    def lancer(commande, *, lourd=False, sortie=None):
        resultat = outils.lancer(commande, lourd=lourd, sortie=sortie)
        if "--depuis-le-coffre" in commande:
            Path(commande[commande.index("--sortie") + 1]).write_text(json.dumps(
                {"tranches": [[1, 2]], "couverture": {"dernier_ms": _ms("2026-12-10")}}), encoding="utf-8")
        return resultat

    _plan_candidat(tmp_path, "2026-12-28")
    _ruban_des_bougies(tmp_path, _ms("2026-12-29"))
    conducteur = pilote.Pilote(tmp_path, lancer=lancer, source_du_corpus=pilote.TELECHARGEMENTS)
    conducteur._preparer_les_signaux_des_juges()
    plan = json.loads((ancien / "plan_tranches.json").read_text(encoding="utf-8"))
    assert plan["source"] == pilote.COFFRE and max(f for _d, f in plan["tranches"]) <= _ms("2026-12-08")
    phase1 = [a[1] for a in outils.appels if a[0] == "labo_deux_phases.py"][-1]
    assert "--telechargements" not in phase1
    assert not (tmp_path / pilote.ESPACE_DES_JUGES_8H_TELECHARGEMENTS).exists()


def test_sans_bougies_fraiches_les_creneaux_neufs_des_juges_8h_attendent(tmp_path: Path) -> None:
    """Un créneau n'est préparé que si les bougies couvrent sa fin et les 8 heures qui suivent : sinon ses signaux
    seraient comptés sans prix de sortie."""
    outils = _Outils(tmp_path)
    _plan_candidat(tmp_path, "2026-12-10")
    _ruban_des_bougies(tmp_path, _ms("2026-12-05"))               # dernier passage des bougies : 5/12 00:00
    conducteur = pilote.Pilote(tmp_path, lancer=outils.lancer, source_du_corpus=pilote.TELECHARGEMENTS)
    conducteur._preparer_les_signaux_des_juges()
    plan = json.loads((tmp_path / pilote.ESPACE_DES_JUGES_8H_TELECHARGEMENTS / "plan_tranches.json").read_text(encoding="utf-8"))
    assert max(f for _d, f in plan["tranches"]) <= _ms("2026-12-05") - 8 * 3_600_000
    sans_ruban = tmp_path / "sans_ruban"
    _plan_candidat(sans_ruban, "2026-12-10")
    rendu = pilote.Pilote(sans_ruban, lancer=_Outils(sans_ruban).lancer,
                          source_du_corpus=pilote.TELECHARGEMENTS)._preparer_les_signaux_des_juges()
    assert rendu["pret"] is False and "bougies" in rendu["pourquoi"]


def test_en_mode_telechargements_le_bilan_ne_demande_plus_le_certificateur() -> None:
    contexte = {"aujourd_hui": "2026-12-20", "coffre_jusqu_au": "2026-12-13"}
    assert any("certificateur" in ligne for ligne in textes._ce_qui_depend_de_florent(contexte))
    assert textes._ce_qui_depend_de_florent(dict(contexte, source_du_corpus="TELECHARGEMENTS")) == []


def test_pendant_une_longue_etape_le_pilote_lance_encore_le_telechargement_et_le_suivi_quotidien(tmp_path: Path) -> None:
    """15/12/2026, mesuré : la préparation du corpus (264 tranches de 2 h, ~25 min chacune) est UNE étape de ~4 jours.
    Les services n'étaient demandés qu'entre deux étapes : rien retéléchargé depuis le 14/12 18:32 (jours neufs, prix de
    marque des juges, bougies) et le compte papier non suivi. Pendant l'attente d'un calcul, le pilote les redemande
    (au plus une fois par période ; c'est chaque outil qui sait s'il est dû). Le ménage, lourd, reste entre deux étapes."""
    appels: list[str] = []
    t = [1_796_300_000.0]
    conducteur = pilote.Pilote(tmp_path, lancer=_Outils(tmp_path).lancer, observer=lambda _e: _contexte(),
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=lambda _t: None,
                               heure=lambda: "12:00", candidats=lambda _r: [],
                               suivi_quotidien=lambda _r: appels.append("suivi") is None,
                               menage=lambda _r: appels.append("menage"),
                               telechargement=lambda _r: appels.append("telechargement") is None,
                               horloge=lambda: t[0])
    conducteur.battement_memoire(77)
    conducteur.battement_memoire(77)
    t[0] += pilote.SERVICES_PENDANT_UN_CALCUL_S - 1
    conducteur.battement_memoire(77)
    assert appels == ["suivi", "telechargement"], "pas de rafale : au plus une fois par période"
    t[0] += 2
    conducteur.battement_memoire(77)
    assert appels == ["suivi", "telechargement"] * 2 and "menage" not in appels
    journal = [json.loads(x) for x in (tmp_path / pilote.DOSSIER / pilote.JOURNAL).read_text(encoding="utf-8").splitlines()]
    assert [j["action"] for j in journal] == ["SUIVI_QUOTIDIEN_LANCE", "TELECHARGEMENT_LANCE"] * 2
    assert all(j.get("pendant") == "calcul en cours" for j in journal)


def test_un_service_en_panne_n_empeche_pas_de_dire_la_pause_memoire(tmp_path: Path) -> None:
    dits: list[str] = []

    def en_panne(_r: Path) -> bool:
        raise OSError("disque")

    conducteur = pilote.Pilote(tmp_path, lancer=_Outils(tmp_path).lancer, observer=lambda _e: _contexte(),
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=dits.append,
                               heure=lambda: "12:00", candidats=lambda _r: [], telechargement=en_panne)
    garde = tmp_path / pilote.JOURNAL_DU_GARDE
    garde.parent.mkdir(parents=True)
    garde.write_text(json.dumps({"raison": "PAUSE_MEMOIRE_BASSE", "libre_go": 1.7, "en_pause": [77], "reprise_a_go": 3.71,
                                 "a": 1_796_230_000.0}) + chr(10), encoding="utf-8")
    conducteur.battement_memoire(77)
    assert any("pause" in d for d in dits)


def test_une_panne_de_service_pendant_un_calcul_est_notee_au_journal(tmp_path: Path) -> None:
    """15/12/2026, contre-audit de Grok Bot : le battement avale les erreurs (labo_autonome_machine) ; une panne de
    service doit donc se lire au journal du pilote, pas seulement à l'écran."""
    def en_panne(_r: Path) -> bool:
        raise OSError("disque")

    conducteur = pilote.Pilote(tmp_path, lancer=_Outils(tmp_path).lancer, observer=lambda _e: _contexte(),
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=lambda _t: None,
                               heure=lambda: "12:00", candidats=lambda _r: [], telechargement=en_panne)
    conducteur.battement_memoire(77)
    journal = [json.loads(x) for x in (tmp_path / pilote.DOSSIER / pilote.JOURNAL).read_text(encoding="utf-8").splitlines()]
    assert [j["action"] for j in journal] == ["SERVICE_EN_PANNE"]
    assert "OSError: disque" in journal[0]["erreur"] and journal[0]["pendant"] == "calcul en cours"


def test_une_preparation_faite_sous_d_autres_regles_du_pont_est_perimee_et_recommencee(tmp_path: Path) -> None:
    """15/12/2026 : la marge du signal passe de 20 à 40 s (contre-audit de Grok Bot). Les tranches déjà préparées
    avec 20 s ne doivent ni être reprises ni être complétées avec 40 s : le dossier est déclaré PÉRIMÉ (gardé sur le
    disque, rien n'est effacé) et un corpus neuf commence, qui note ses règles."""
    from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL

    outils = _Outils(tmp_path)
    ancien = tmp_path / "runtime" / "labo_deux_phases_20261214_183709"
    (ancien / "phase1" / "t001").mkdir(parents=True)
    neuf = tmp_path / "runtime" / "labo_deux_phases_20261215_120000"
    conducteur = pilote.Pilote(tmp_path, lancer=_lancer_telechargements(outils, neuf),
                               observer=lambda _e: _contexte(jours_neufs=2.4), lire_les_essais=lambda _e: None,
                               lire_le_jugement=lambda _e: None, dire=lambda _t: None, heure=lambda: "12:00",
                               candidats=lambda _r: [], source_du_corpus=pilote.TELECHARGEMENTS)
    etat = _etat(None)
    etat["preparation"] = {"dossier": str(ancien), "depuis_utc": "2026-11-22", "echecs": 0,
                           "commencee_le": "2026-12-14T18:37:09+0100"}
    conducteur._preparer_corpus(etat)
    assert (ancien / "phase1" / "t001").is_dir(), "rien n'est effacé"
    assert "PÉRIMÉ" in (ancien / pilote.PERIME_REGLES_DU_PONT).read_text(encoding="utf-8")
    assert [a[0] for a in outils.appels][0] == "labo_deux_phases.py" and "--neuf" in outils.appels[0][1]
    assert etat["exploration"]["regles_du_pont"] == TL.REGLES_DU_PONT
    assert Path(etat["exploration"]["corpus"]) == neuf / "phase1"
    journal = [json.loads(x) for x in (tmp_path / pilote.DOSSIER / pilote.JOURNAL).read_text(encoding="utf-8").splitlines()]
    assert journal[0]["action"] == "PREPARATION_PERIMEE" and journal[0]["dossier"] == str(ancien)


def test_une_preparation_sous_les_memes_regles_reprend_dans_son_dossier(tmp_path: Path) -> None:
    from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL

    outils = _Outils(tmp_path)
    dossier = tmp_path / "runtime" / "labo_deux_phases_20261215_120000"
    (dossier / "phase1").mkdir(parents=True)
    (dossier / "plan_tranches.json").write_text(json.dumps({"tranches": [[1, 2]]}), encoding="utf-8")
    conducteur = pilote.Pilote(tmp_path, lancer=outils.lancer, observer=lambda _e: _contexte(jours_neufs=2.4),
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=lambda _t: None,
                               heure=lambda: "12:00", candidats=lambda _r: [], source_du_corpus=pilote.TELECHARGEMENTS)
    etat = _etat(None)
    etat["preparation"] = {"dossier": str(dossier), "depuis_utc": "2026-11-22", "echecs": 0,
                           "commencee_le": "2026-12-15T12:00:00+0100", "regles_du_pont": dict(TL.REGLES_DU_PONT)}
    conducteur._preparer_corpus(etat)
    assert [a[0] for a in outils.appels] == ["labo_deux_phases.py"] and "--phase" in outils.appels[0][1]
    assert not (dossier / pilote.PERIME_REGLES_DU_PONT).exists()


def test_un_corpus_fini_sous_d_autres_regles_du_pont_compte_comme_une_autre_source(tmp_path: Path) -> None:
    from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL

    conducteur = pilote.Pilote(tmp_path, source_du_corpus=pilote.TELECHARGEMENTS)
    vieux = _expl(4)
    vieux["source"] = pilote.TELECHARGEMENTS
    assert conducteur._corpus_d_une_autre_source(_etat(vieux)) is True, "sans règles notées : d'avant le 15/12"
    vieux["regles_du_pont"] = dict(TL.REGLES_DU_PONT)
    assert conducteur._corpus_d_une_autre_source(_etat(vieux)) is False


# ---------------------------------------------------------------- 15/12/2026 : une pause mémoire du MOTEUR n'est pas un échec
def test_une_pause_memoire_du_moteur_n_est_pas_un_echec_et_ne_ferme_pas_le_corpus(tmp_path: Path) -> None:
    """Le 13/12, trois « [PAUSE MEMOIRE] la sélection déjà figée dépasse la RAM disponible » (code 3, sans
    ``--contrat-lanceur``) ont été comptés comme trois échecs du moteur : la recherche sur le corpus a été FERMÉE alors
    que le moteur n'avait rien raté. Le lot demande les codes distincts ; 33 = reprise quand la mémoire revient."""
    outils = _Outils(tmp_path, codes={"labo_deux_phases.py": 33})
    conducteur = _pilote(tmp_path, outils, _contexte())
    conducteur.ecrire_l_etat(_etat(_expl(1, echecs=2)))
    resultat = conducteur.un_tour()
    assert resultat["action"] == "EXPLORER"
    assert "--contrat-lanceur" in outils.appels[0][1]
    assert [a[0] for a in outils.appels] == ["labo_deux_phases.py"], "pas de juge sur un lot qui n'a pas tourné"
    expl = conducteur.lire_l_etat()["exploration"]
    assert expl["echecs_de_suite"] == 2 and expl["ouverte"] is True and expl["lots"] == 1
    journal = [json.loads(x) for x in (tmp_path / pilote.DOSSIER / pilote.JOURNAL).read_text(encoding="utf-8").splitlines()]
    assert "mémoire" in json.dumps(journal[-1]["resultat"], ensure_ascii=False)


def test_un_vrai_refus_du_moteur_compte_toujours_comme_un_echec(tmp_path: Path) -> None:
    outils = _Outils(tmp_path, codes={"labo_deux_phases.py": 34})
    conducteur = _pilote(tmp_path, outils, _contexte())
    conducteur.ecrire_l_etat(_etat(_expl(1, echecs=2)))
    conducteur.un_tour()
    expl = conducteur.lire_l_etat()["exploration"]
    assert expl["echecs_de_suite"] == 3 and expl["ouverte"] is False


def test_le_pilote_attend_la_memoire_que_le_moteur_exige_vraiment(tmp_path: Path) -> None:
    """Le moteur ne lance un lot que si sa sélection figée tient dans 40 % de la mémoire libre : 3,74 Go -> 9,35 Go
    libres. Le pilote, lui, demandait son seuil de pause + le poids du dernier lot (~6 Go) : il lançait, le moteur
    refusait. Le besoin du moteur entre dans la mémoire requise."""
    import pytest

    espace = tmp_path / "rejeu"
    espace.mkdir()
    (espace / "TAILLE_SELON_LA_MEMOIRE.json").write_text(json.dumps({"tient": True, "memoire_estimee_go": 3.74}),
                                                         encoding="utf-8")
    assert pilote.memoire_requise_pour_explorer({"poids_go": 3.55}, pause_go=2.5, espace=espace) == pytest.approx(9.35)
    assert pilote.memoire_requise_pour_explorer({"poids_go": 3.55}, pause_go=2.5, espace=tmp_path / "vide") == 6.05
    (espace / "TAILLE_SELON_LA_MEMOIRE.json").write_text("{illisible", encoding="utf-8")
    assert pilote.memoire_requise_pour_explorer({}, pause_go=2.5, espace=espace) == 4.5
    source = Path(pilote.__file__).read_text(encoding="utf-8")
    assert "memoire_requise_pour_explorer(expl" in source


def test_une_preparation_reprise_le_dit_au_lieu_d_annoncer_un_corpus_neuf() -> None:
    """16/12/2026 : après chaque relance, l'écran disait « Je prépare un corpus neuf » alors que le pilote reprenait le
    MÊME dossier à la tranche 93 sur 264. Une reprise se dit comme telle ; un corpus qui commence garde son texte."""
    reprise = pilote.prochaine_action(_etat(None, preparation={"dossier": "runtime/labo_deux_phases_20261215_200026"}),
                                      _contexte())
    assert reprise["action"] == "PREPARER_CORPUS" and reprise["dossier"]
    texte = pilote._en_ce_moment({}, {**reprise, "source": "TELECHARGEMENTS"})
    assert "Je reprends la préparation du corpus" in texte and "corpus neuf à partir" not in texte
    assert "labo_deux_phases_20261215_200026" in texte and "jours téléchargés" in texte
    neuf = pilote._en_ce_moment({}, {"action": "PREPARER_CORPUS", "dossier": None, "source": "TELECHARGEMENTS"})
    assert neuf.startswith("Je prépare un corpus neuf à partir des jours téléchargés")
