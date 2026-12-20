"""LE PILOTE DU LABO : il decide seul de la suite, apprend de ses essais et dit ou il en est. PAPER, lecture seule.

POURQUOI. Florent, le 2/12/2026 : « Ameliore a bloc le labo il doit tout gerer seul il doit etre autonome et s'ameliorer
tout seul », puis « et il doit nous amener vers un pnl ultra positif ». Jusque-la chaque lot du moteur, chaque passage
des juges et chaque corpus neuf demandaient quelqu'un devant l'ecran.

CE QU'IL FAIT, tour apres tour, AVEC LES OUTILS DU LABO (meme moteur, meme registre d'essais, memes juges) :
  1. il laisse passer une poussee GitHub et tout autre calcul du labo deja ouvert ;
  2. une fois par jour, il passe les juges des tests en avant (ils repondent « trop tot » tant que leurs jours manquent
     et n'ecrivent leur verdict qu'une fois) ;
  3. quand le coffre a fini de se remplir et porte au moins deux jours de plus que le corpus, il prepare un corpus neuf ;
  4. il lance un lot du moteur sur le corpus courant, puis le juge pre-enregistre des durees longues ;
  5. il APPREND : apres quatre lots sans un seul essai en gain il ferme le corpus (il n'y brule plus d'essais, que la
     correction pour essais multiples lui ferait payer), sauf tant que l'hypothese pre-enregistree peut y etre jugee ;
     il retient le poids et la duree reels de ses lots et attend la memoire qu'il lui faut, sans seuil fixe ;
  6. il ecrit ou il en est, en clair et en dollars (``runtime/labo_autonome/OU_EN_EST_LE_LABO.txt``).

CE QU'IL NE FAIT PAS. Il ne promet aucun gain : il cherche, mesure et dit. Il ne promeut rien : un essai en gain sur
les jours d'apprentissage n'est « pas encore une preuve », et un candidat ne passe que par son critere ecrit d'avance.
Il n'envoie aucun ordre, ne lit aucune cle, n'arrete ni les collecteurs ni le certificateur, ne pousse rien.

16/12/2026, Florent : « Finalement le labo doit certifier aussi le labo doit tout faire sauf être le moteur » ; « Il doit
être entièrement autonome ». Il LANCE donc lui-même le passage complet du Certificateur (au plus toutes les 6 heures,
discret, jamais deux : ``coffre_a_jour_automatique.certifier_si_du``), comme ses autres services de fond. Retiré le 16/12
à 07:34 (ancienne règle du 2/12, « je lance le certificateur moi-même ») ; remis à 13:4x, Florent : « comme tu veux ».
16/12/2026, Florent : « TELECHARGER_TOUT_CRYPTOHFTDATA doit être aussi dans le labo en cas de besoin ! ». Il lance
donc aussi, EN CAS DE BESOIN, le même travail que ce .cmd (``cryptohftdata_au_besoin.lancer_si_besoin`` : ce qui
manque seulement, jamais les ~690 Go d'office ; la clé du compte gratuit est lue par le téléchargeur seul).
Le labo n'envoie aucun ordre et ne touche à aucune clé privée.

    python tools/labo_autonome.py            (tourne jusqu'a la fermeture de la fenetre)
    python tools/labo_autonome.py --etat     (dit ou il en est, sans rien lancer)
    Arret propre entre deux etapes : creer runtime/labo_autonome/ARRET.txt
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import shutil
import sys
import time
import traceback
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent))

import meilleure_strategie  # noqa: E402
import replication_region_essais as juge  # noqa: E402
from labo_autonome_coffre import (  # noqa: E402, F401 - reexportes : les tests et le bilan les lisent ici
    FAMILLES_UTILES,
    MARCHES_EXTERNES,
    STABILITE_MIN_S,
    avancement_du_coffre,
    coffre_utile_stable,
    dernier_scellement_utile,
    fraicheur_des_donnees,
    jours_neufs,
)
from labo_autonome_machine import (  # noqa: E402, F401 - reexportes : les tests les lisent ici
    MOTEURS,
    PAPIER,
    POUSSEES,
    _arbre,
    _memoire_libre_go,
    _processus,
    classer_les_processus,
    lancer_un_outil,
)
from labo_autonome_textes import (  # noqa: E402
    JOURS_NEUFS_MIN,
    NOMS_DES_JUGES,
    _derniere_ligne,
    _en_ce_moment,
    _fr,
    _jour,
    _lire_json,
    bilan_en_clair,
    candidats_du_compte_papier,
    ce_que_le_cerveau_a_appris,
    mesures_hors_moteur,
)

RACINE = Path(__file__).resolve().parents[1]
DOSSIER = Path("runtime") / "labo_autonome"
#: D'où vient un corpus neuf. 14/12/2026 : le Certificateur est arrêté, le coffre figé ; le labo lit les JOURS
#: TÉLÉCHARGÉS (fills SQD validés + réception et carnets CryptoHFTData lus à la demande, `--telechargements`).
COFFRE, TELECHARGEMENTS = "COFFRE", "TELECHARGEMENTS"
ETAT, JOURNAL, BILAN, ARRET, VERROU = "ETAT.json", "JOURNAL.ndjson", "OU_EN_EST_LE_LABO.txt", "ARRET.txt", "VERROU.json"
#: Ce que le garde memoire ecrit quand il met le labo en pause ou le reprend (``garde_memoire_labo.JOURNAL``).
JOURNAL_DU_GARDE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "GARDE_MEMOIRE_LABO.ndjson"
SCHEMA = "hypersmart.labo_autonome.v1"

TAILLE_DU_LOT = 64
#: Sans aucun essai en gain apres ce nombre de lots, le corpus est ferme : chaque essai de plus se paie en correction.
LOTS_SANS_GAIN = 4
#: Tant que l'hypothese pre-enregistree peut encore etre jugee sur ce corpus (30 essais dans sa region, deux par lot).
LOTS_POUR_L_HYPOTHESE = 20
LOTS_MAX = 40
ECHECS_MAX = 3
ATTENTE_S = 60.0
ATTENTE_APRES_ERREUR_S = 300.0
#: Apres trois echecs de suite, la preparation d'un corpus n'est retentee qu'apres ce delai : sinon le pilote ouvrirait
#: un dossier neuf a chaque tour tant que la cause dure.
DELAI_APRES_ABANDON_S = 6 * 3_600.0
#: 11/12/2026 (revue du chemin du labo) : codes de la phase 1 sous ``--contrat-lanceur`` (``labo_deux_phases.LAB_RETRY_RAM``
#: et ``LAB_NON_MESURABLE``). Sans ce drapeau elle rend 3 pour TOUT arret : une source du coffre refusee
#: (SOURCE_COFFRE_INCOMPLETE) passait pour une pause memoire et la preparation repartait sans fin, sans echec compte.
PHASE_1_REPRISE_MEMOIRE, PHASE_1_NON_MESURABLE, PHASE_1_ATTENTE_SOURCE = 33, 34, 35
DELAI_ATTENTE_SOURCE_S = 15 * 60.0
#: 16/12/2026, Florent : « Le laboratoire il est planté ». Le garde avait suspendu la préparation à 06:38 et attendait
#: 23 Go libres pour la reprendre, ce qui n'arrive jamais (Windows garde, compressée, la mémoire du suspendu) : six
#: heures figé. Une préparation se reprend tranche par tranche : passé ce délai de pause, le pilote l'arrête et la
#: relance légère au tour suivant, dans le même dossier, sans compter d'échec. Une pause normale dure une minute (04:48).
PAUSE_SANS_ISSUE_S = 30 * 60.0
ERREURS_MAX = 5
#: Un corpus pese environ 1 Go pour dix jours et rien n'est jamais efface : en dessous, le pilote n'en ecrit pas.
DISQUE_MIN_GO = 20.0
PLAN_VALABLE_S = 1_800.0
#: 15/12/2026 : pendant un calcul lourd (une préparation de corpus dure des jours), le pilote redemande ses services de
#: fond au plus une fois par cette période ; c'est chaque outil qui sait s'il est dû (téléchargement 6 h, suivi 20 h).
SERVICES_PENDANT_UN_CALCUL_S = 600.0
#: 15/12/2026 : « on ne voit pas ce qui se passe en temps réel » : l'avancement du calcul (EN_DIRECT.json), au plus
#: une ligne par période, et seulement s'il a changé
EN_DIRECT_TOUTES_LES_S = 30.0
#: 15/12/2026 : posé dans un dossier de préparation fait sous d'autres règles du pont (marges de réception) : il n'est
#: plus repris ni complété ; il reste sur le disque, tel quel.
PERIME_REGLES_DU_PONT = "PERIME_REGLES_DU_PONT.txt"
#: Les protocoles des tests en avant ont ete ecrits une fois, dans ce dossier ; un corpus neuf en recoit la copie.
ORIGINE_DES_PREENREGISTREMENTS = Path("runtime") / "labo_deux_phases_20261201_230653"
PREENREGISTREMENTS = ("TALENT_DES_LEADERS_EN_AVANT_PREENREGISTREMENT.json", "GROS_ORDRES_8H_EN_AVANT_PREENREGISTREMENT.json",
                      "GROS_ORDRES_8H_EN_AVANT_90_JOURS_PREENREGISTREMENT.json")
#: 4/12/2026 (n° 308) — FENETRE GLISSANTE DU MOTEUR. Le corpus repartait toujours du 19/11 : il grossissait chaque jour
#: (3,5 min par tranche) et la memoire du lot avec lui. Le moteur ne lit plus que les 21 derniers jours scelles.
FENETRE_DU_MOTEUR_JOURS = 21
#: Le juge « leaders suivis 5 minutes » lit le corpus du moteur, carnets compris ; ses jours de test commencent le 29/11
#: (14 au plus). Tant que son verdict n'est pas rendu, la fenetre ne commence pas apres ce jour-la.
PREMIER_JOUR_DU_JUGE_DES_LEADERS = "2026-11-29"
#: 4/12/2026 — LE LABO NE S'ARRÊTE JAMAIS (Florent : « quand je lance le labo il ne doit jamais s'arrêter »). Quand
#: le moteur n'a plus rien à chercher, le pilote lance un passage du BANC DES HYPOTHÈSES au lieu d'attendre. Mémoire
#: supposée d'un passage tant qu'elle n'est pas mesurée, et repos quand le banc n'a plus rien de neuf.
MEMOIRE_DU_BANC_GO = 2.5
REPOS_DU_BANC_S = 6 * 3_600.0
REPOS_APRES_ECHEC_DU_BANC_S = 1_800.0
RESULTAT_DU_JUGE_DES_LEADERS = "TALENT_DES_LEADERS_EN_AVANT_RESULTAT.json"
#: Les deux juges « gros ordres 8 h » (28 puis 90 jours a partir du 3/12) ne lisent que des SIGNAUX (prix : bougies du
#: coffre). Ils ont leur propre dossier, prepare sans carnets en creneaux fixes de 3 h : noms stables, le dossier ne fait
#: que s'allonger, rien n'est refait, et leur verdict y est ecrit une seule fois.
ESPACE_DES_JUGES_8H = Path("runtime") / "labo_autonome" / "juges_gros_ordres_8h"
DEBUT_DES_JUGES_8H = "2026-12-03"
PREENREGISTREMENTS_DES_JUGES_8H = PREENREGISTREMENTS[1:]
PAS_DES_TRANCHES_DES_JUGES_MS = 3 * 3_600_000
#: Un creneau n'est prepare qu'une fois clos depuis 48 h : un rattrapage du coffre peut encore arriver apres coup, et un
#: creneau prepare trop tot resterait incomplet (la reprise ne refait jamais une tranche deja preparee).
MARGE_DES_JUGES_MS = 48 * 3_600_000
#: 14/12/2026 — COFFRE FIGÉ (place disque ; décision déléguée par Florent : « je te laisse décider le meilleur pour
#: nous »). Les deux juges 8 h n'avaient encore RIEN mesuré (« TROP TOT », 6 jours sur 28) : leurs signaux viennent des
#: jours TÉLÉCHARGÉS, pour toute leur fenêtre depuis le 3/12 (une seule source), dans ce dossier neuf ; protocoles et
#: leaders gelés recopiés à l'octet, avenant écrit avant toute mesure. L'ancien dossier reste tel quel (preuve). Un juge
#: qui aurait déjà écrit son verdict sur le coffre y reste (un seul regard).
ESPACE_DES_JUGES_8H_TELECHARGEMENTS = Path("runtime") / "labo_autonome" / "juges_gros_ordres_8h_telechargements"
AVENANT_DES_JUGES_8H = "AVENANT_SOURCE_TELECHARGEMENTS.json"
#: le ruban des bougies de 5 minutes (même outil que celles du coffre), lu par les juges après la fin du coffre
RUBAN_DES_BOUGIES_5M = Path("runtime") / "history" / "candles_5m.jsonl"
#: un créneau clos depuis 48 h n'est préparé que si les bougies couvrent sa fin + 8 h + 10 min : 48 - 8,2 = 39 h
FRAICHEUR_DES_BOUGIES_MS = 39 * 3_600_000


def _ms_du_jour(jour: str) -> int:
    """Minuit UTC du jour « AAAA-MM-JJ », en millisecondes."""
    import calendar

    return calendar.timegm(time.strptime(jour, "%Y-%m-%d")) * 1000


def depuis_glissant(depuis_origine: str, dernier_ms: Any, *, plancher: str | None,
                    jours: int = FENETRE_DU_MOTEUR_JOURS) -> str:
    """Le premier jour UTC du corpus du moteur : les ``jours`` derniers jours scelles, jamais avant le jour d'origine,
    et jamais apres ``plancher`` (un juge lit encore ce jour-la). Sans fin de coffre lue : le jour d'origine, inchange."""
    try:
        fin_s = float(dernier_ms) / 1000.0
    except (TypeError, ValueError):
        return depuis_origine
    if fin_s <= 0:
        return depuis_origine
    glissant = time.strftime("%Y-%m-%d", time.gmtime(fin_s - jours * 86_400))
    if plancher:
        glissant = min(glissant, plancher)
    return max(depuis_origine, glissant) if depuis_origine else glissant


def tranches_des_juges(debut_ms: int, dernier_ms: Any, *, pas_ms: int = PAS_DES_TRANCHES_DES_JUGES_MS,
                       marge_ms: int = MARGE_DES_JUGES_MS) -> list[tuple[int, int]]:
    """Les creneaux fixes [debut, fin] a preparer pour les juges : depuis ``debut_ms``, de ``pas_ms`` chacun, seulement
    ceux qui sont clos depuis ``marge_ms`` a la fin du coffre. Le plan ne fait que s'allonger d'un jour a l'autre."""
    try:
        limite = float(dernier_ms) - marge_ms
    except (TypeError, ValueError):
        return []
    nombre = int((limite - debut_ms) // pas_ms)
    return [(debut_ms + k * pas_ms, debut_ms + (k + 1) * pas_ms - 1) for k in range(max(0, nombre))]


# ====================================================================================== la decision (pure)
def juger_l_exploration(expl: Mapping[str, Any]) -> tuple[bool, str | None]:
    """Faut-il encore chercher sur ce corpus ? ``(ouverte, raison de la fermeture)``. C'est ici que le labo apprend."""
    lots, essais = int(expl.get("lots") or 0), int(expl.get("essais") or 0)
    if int(expl.get("echecs_de_suite") or 0) >= ECHECS_MAX:
        return False, f"{ECHECS_MAX} échecs de suite du moteur sur ce corpus : je n'insiste pas (détail dans le journal)"
    if lots >= LOTS_MAX:
        return False, f"{LOTS_MAX} lots : le moteur a rendu ce qu'il pouvait sur ce corpus"
    # L'ESPOIR, c'est un essai dont MEME l'estimation prudente du moteur est en gain. Un gain moyen seul (le 2/12/2026 :
    # +0,005 USD par jour, estimation prudente -0,95) est ce que rend par hasard le meilleur de cent essais sans effet.
    if int(expl.get("prometteurs") or 0) > 0 or lots < LOTS_SANS_GAIN:
        return True, None
    # LE CERVEAU (2/12/2026) : chaque lot est desormais choisi d'apres les precedents. Tant que le meilleur resultat par
    # trade s'ameliore, fermer le corpus serait arreter l'apprentissage en route ; sans progres, les regles d'avant.
    if (expl.get("cerveau") or {}).get("progresse"):
        return True, None
    verdict, jours = expl.get("verdict_R"), expl.get("jours_actifs_max")
    exiges, essais_min = juge.HYPOTHESE["jours_actifs_min"], juge.HYPOTHESE["essais_min"]
    jugeable = jours is None or jours >= exiges
    if jugeable and verdict in (None, "TROP_PEU_D_ESSAIS", "TEMOINS_ABSENTS"):
        if lots < LOTS_POUR_L_HYPOTHESE:
            return True, None
        return False, (f"{LOTS_POUR_L_HYPOTHESE} lots sans aucun essai solide ({essais} essais) et l'hypothèse des durées "
                       f"longues n'a toujours pas ses {essais_min} essais")
    positifs = int(expl.get("positifs") or 0)
    base = (f"aucun essai en gain sur {essais} essais" if not positifs else
            f"{positifs} essai{'s' if positifs > 1 else ''} en gain en moyenne sur {essais}, mais aucun dont l'estimation prudente "
            "soit positive")
    if not jugeable:
        return False, (f"{base} ; l'hypothèse des durées longues n'est pas jugeable sur ce corpus ({jours} jours actifs, "
                       f"il en faut {exiges})")
    return False, f"{base} ; hypothèse des durées longues : {verdict}"


def memoire_requise_pour_explorer(expl: Mapping[str, Any], *, pause_go: float, espace: Path) -> float:
    """La mémoire libre (Go) qu'il faut pour lancer un lot du moteur. 15/12/2026 : le moteur ne lance un lot que si sa
    sélection figée (``TAILLE_SELON_LA_MEMOIRE.json`` de l'espace) tient dans ``PART_DE_LA_MEMOIRE_LIBRE`` de la mémoire
    libre ; le pilote ne demandait que son seuil de pause + le poids du dernier lot. Le 13/12, il a lancé trois lots que
    le moteur a refusés (pause mémoire), comptés comme trois échecs : la recherche sur le corpus s'est fermée."""
    requise = float(pause_go) + float(expl.get("poids_go") or expl.get("poids_estime_go") or 2.0)
    try:
        choix = json.loads((Path(espace) / "TAILLE_SELON_LA_MEMOIRE.json").read_text(encoding="utf-8"))
        estimee = float(choix["memoire_estimee_go"])
    except (OSError, ValueError, KeyError, TypeError):
        return round(requise, 2)
    from hl_observer.backtesting.copy_vault_labo_budget import PART_DE_LA_MEMOIRE_LIBRE

    return round(max(requise, estimee / PART_DE_LA_MEMOIRE_LIBRE), 2)


def apprendre_du_lot(expl: Mapping[str, Any], *, code: int, stats: Mapping[str, Any] | None,
                     jugement: Mapping[str, Any] | None, duree_s: float, pic_go: float,
                     cerveau: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Ce que le pilote retient d'un lot : essais, meilleur, duree et poids REELS. Un lot en echec ou qui n'ajoute rien
    compte comme un echec. ``cerveau`` : ce que le cerveau du labo a conclu du lot (``CERVEAU_BILAN.json``). Rend un
    NOUVEL etat d'exploration."""
    neuf = dict(expl)
    if isinstance(cerveau, Mapping) and cerveau.get("lot") is not None:
        neuf["cerveau"] = {cle: cerveau.get(cle) for cle in ("lot", "lots_sans_progres", "progresse", "meilleur_pb", "mediane_pb_du_lot")}
    ajoutes = int(stats["essais"]) - int(expl.get("essais") or 0) if stats else 0
    if code == 0 and stats is not None and ajoutes > 0:
        neuf.update(lots=int(expl.get("lots") or 0) + 1, essais=int(stats["essais"]), comptes=int(stats["comptes"]),
                    positifs=int(stats["positifs"]), prometteurs=int(stats.get("prometteurs") or 0), meilleur=stats["meilleur"],
                    jours_actifs_max=stats.get("jours_actifs_max"), echecs_de_suite=0)
        ancienne = expl.get("duree_lot_s")
        neuf["duree_lot_s"] = round(duree_s if ancienne is None else 0.7 * float(ancienne) + 0.3 * duree_s, 1)
        if pic_go and pic_go > 0.0:
            neuf["poids_go"] = round(float(pic_go), 2)
    else:
        neuf["echecs_de_suite"] = int(expl.get("echecs_de_suite") or 0) + 1
    if jugement:
        neuf["verdict_R"], neuf["essais_R"] = jugement.get("verdict"), jugement.get("essais_R")
    neuf["ouverte"], neuf["raison"] = juger_l_exploration(neuf)
    return neuf


def prochaine_action(etat: Mapping[str, Any], contexte: Mapping[str, Any]) -> dict[str, Any]:
    """LA decision du tour : ATTENDRE, JUGER_EN_AVANT, PREPARER_CORPUS, EXPLORER ou BANC_DES_HYPOTHESES (4/12/2026 :
    chercher ailleurs plutot qu'attendre), avec sa raison en clair. Coupé le 6/12 (« Copy-Vault seul »), le banc est RALLUMÉ
    le 9/12/2026 par Florent (« oui si ça peut nous permettre d'avoir potentiellement un pnl positif ! »)."""
    def attendre(pourquoi: str) -> dict[str, Any]:
        return {"action": "ATTENDRE", "pourquoi": pourquoi}

    if contexte.get("poussee_en_cours"):
        return attendre("une poussée GitHub est en cours : je lui laisse la machine et je reprends après")
    if contexte.get("autre_moteur"):
        return attendre("un autre calcul du labo tourne déjà dans une autre fenêtre : je ne le double pas")
    libre, requise = contexte.get("memoire_libre_go"), contexte.get("memoire_requise_go")
    if libre is not None and requise is not None and libre < requise:
        memoire = attendre(f"la mémoire libre est de {_fr(libre)} Go, il en faut {_fr(requise)} Go pour lancer ce calcul sans "
                           "gêner les collecteurs : j'attends qu'elle revienne")
    else:
        memoire = None
    if etat.get("jugements_en_avant_le") != contexte.get("aujourd_hui"):
        # 19/12/2026 : les juges du jour ont pris 74 min le 18/12 avant tout calcul. Un corpus partiel est fait pour
        # démarrer vite : son PREMIER lot passe avant eux, et ils passent juste après, le même jour.
        if memoire is None and partiel_a_explorer(etat) and not int((etat.get("exploration") or {}).get("lots") or 0):
            return {"action": "EXPLORER", "pourquoi": "premier lot sur les jours déjà préparés (corpus partiel) : "
                                                      "les juges du jour passent juste après"}
        return {"action": "JUGER_EN_AVANT", "pourquoi": "les juges des tests en avant passent une fois par jour"}
    exploration, preparation = etat.get("exploration"), etat.get("preparation")
    disque = contexte.get("disque_libre_go")
    plein = None
    if disque is not None and disque < DISQUE_MIN_GO:
        plein = attendre(f"le disque n'a plus que {_fr(disque)} Go libres : je ne prépare pas de corpus neuf "
                         f"(il en faut {DISQUE_MIN_GO:.0f})")
    if preparation:
        if partiel_a_explorer(etat):
            return memoire or {"action": "EXPLORER", "pourquoi": "les jours déjà préparés forment un corpus partiel : "
                                                                  "je l'explore avant de reprendre la préparation du reste"}
        reprise_source, maintenant = preparation.get("reessayer_apres"), contexte.get("maintenant")
        if type(reprise_source) in (int, float) and type(maintenant) in (int, float) and maintenant < reprise_source:
            return attendre("des fichiers de marché ne sont pas encore disponibles : reprise du même corpus à "
                            + time.strftime("%H:%M", time.localtime(reprise_source)))
        return plein or memoire or {"action": "PREPARER_CORPUS", "dossier": preparation.get("dossier"),
                                    "pourquoi": "je reprends la préparation du corpus neuf là où elle s'est arrêtée",
                                    **({"source": contexte["source_du_corpus"]} if "source_du_corpus" in contexte else {})}
    # Le certificateur ne bloque un corpus neuf que s'il scelle encore ce que le corpus lit.
    neufs = contexte.get("jours_neufs")
    remplissage = bool(contexte.get("coffre_en_remplissage")) and not contexte.get("coffre_utile_stable")
    # 14/12/2026 : un corpus venu d'une AUTRE source que celle du pilote (le coffre, quand le pilote lit les
    # téléchargements) est remplacé sans attendre deux jours neufs : il ne voyait que 0,85 % des renforcements.
    autre_source = bool(contexte.get("corpus_d_une_autre_source")) and exploration is not None
    a_preparer = exploration is None or (neufs is not None and neufs >= JOURS_NEUFS_MIN) or autre_source
    abandon, maintenant = etat.get("preparation_abandonnee_a"), contexte.get("maintenant")
    patiente = None
    if isinstance(abandon, (int, float)) and isinstance(maintenant, (int, float)) and maintenant - abandon < DELAI_APRES_ABANDON_S:
        patiente = attendre("la préparation d'un corpus a échoué trois fois de suite : je réessaie à "
                            f"{time.strftime('%H:%M', time.localtime(abandon + DELAI_APRES_ABANDON_S))} (détail au journal)")
    if a_preparer and not remplissage and plein is None and patiente is None:
        return memoire or {"action": "PREPARER_CORPUS", "dossier": None,
                           **({"source": contexte["source_du_corpus"]} if "source_du_corpus" in contexte else {}), "pourquoi": (
            "aucun corpus prêt : j'en prépare un" if exploration is None
            else ("le corpus courant ne vient pas de la source du labo ("
                  + ("le coffre" if contexte.get("source_du_corpus") == COFFRE else "les téléchargements")
                  + ") : j'en prépare un neuf") if autre_source
            else f"la source porte {_fr(neufs)} jours de plus que le corpus : j'en prépare un neuf")}
    if exploration is not None and exploration.get("ouverte"):
        return memoire or {"action": "EXPLORER", "pourquoi": "lot suivant du moteur sur le corpus courant"}
    if a_preparer and patiente is not None:
        return patiente
    if a_preparer and plein is not None:
        return plein
    if exploration is not None and not a_preparer and not remplissage:
        cerveau = exploration.get("cerveau") or {}
        sans_progres = cerveau.get("lots_sans_progres")
        lots = int(exploration.get("lots") or 0)
        if (exploration.get("pivot_train") in (None, "en_cours")
                and not exploration.get("echecs_de_suite") and LOTS_SANS_GAIN <= lots < LOTS_MAX
                and type(sans_progres) is int and sans_progres >= 3 and cerveau.get("progresse") is False):
            return plein or memoire or {"action": "EXPLORER", "pivot_train": True,
                                       "pourquoi": "stagnation : comparer une nouvelle hypothese a son temoin (4 essais TRAIN)"}
        if (exploration.get("pivot_train") == "termine" and lots < LOTS_MAX
                and int(exploration.get("echecs_de_suite") or 0) < ECHECS_MAX
                and type(sans_progres) is int and sans_progres >= 3 and cerveau.get("progresse") is False):
            return plein or memoire or {"action": "EXPLORER", "diversifier": True,
                                       "pourquoi": "stagnation : essayer des regions nouvelles mesurees par le modele statistique"}
    def chercher_ailleurs(pourquoi: str) -> dict[str, Any]:
        repos = etat.get("banc_repos_jusqu_a")
        if isinstance(repos, (int, float)) and isinstance(maintenant, (int, float)) and maintenant < repos:
            a = time.strftime('%H:%M', time.localtime(repos))
            if etat.get("banc_attend_le_certificateur"):
                return attendre(f"{pourquoi} ; le banc des hypothèses attend que le Certificateur dépose ses barres dans le "
                                f"coffre (étape 3ter) : il réessaie à {a}")
            return attendre(f"{pourquoi} ; le banc des hypothèses n'a rien de neuf avant {a}")
        requise = contexte.get("memoire_requise_banc_go")
        if libre is not None and requise is not None and libre < requise:
            return attendre(f"{pourquoi} ; pour chercher ailleurs il faut {_fr(requise)} Go libres, il y en a {_fr(libre)} Go : "
                            "j'attends qu'elle revienne")
        return {"action": "BANC_DES_HYPOTHESES", "pourquoi": f"{pourquoi} : en attendant, je cherche ailleurs (banc des hypothèses)"}

    if a_preparer:
        return chercher_ailleurs("le coffre se remplit encore : je prépare le corpus neuf dès qu'il a fini")
    nb_essais = int((exploration or {}).get("essais") or 0)
    return chercher_ailleurs(f"recherche suspendue apres {nb_essais} essais sur ce corpus, sans exploration exhaustive ; "
                            "j'attends des jours neufs dans le coffre")


def naissance_du_processus(pid: int) -> float | None:
    """L'instant de création d'un processus (Windows réutilise les numéros) ; None s'il n'existe plus."""
    try:
        return psutil.Process(int(pid)).create_time()
    except (psutil.Error, ValueError, TypeError):
        return None


def pause_en_cours(lignes: Iterable[str], pids: set[int], *, depuis: float | None = None) -> dict[str, Any] | None:
    """La pause memoire que le garde a posee sur l'un de ``pids`` et qu'il n'a pas encore levee ; ``None`` sinon.
    ``lignes`` : la fin de son journal. Une ligne illisible (en cours d'ecriture) est ignoree.

    16/12/2026 : ``depuis`` = naissance du calcul. Une pause posée AVANT ne peut pas être la sienne : Windows réutilise
    les numéros (une pause du 15/12 21:38 sur le n° 8004, jamais levée, a été dite le 16/12 04:13 pour un calcul neuf)."""
    pause: dict[str, Any] | None = None
    for ligne in lignes:
        try:
            j = json.loads(ligne)
        except ValueError:
            continue
        if not isinstance(j, dict):
            continue
        if j.get("raison") == "PAUSE_MEMOIRE_BASSE":
            concerne = bool(pids & {int(p) for p in j.get("en_pause") or [] if isinstance(p, int)})
            if depuis is not None:
                try:
                    concerne = concerne and float(j.get("a")) >= depuis - 1.0
                except (TypeError, ValueError):
                    concerne = False
            pause = {"depuis": j.get("a"), "libre_go": j.get("libre_go"), "reprise_a_go": j.get("reprise_a_go")} if concerne else None
        elif j.get("raison") == "REPRISE_MEMOIRE_REVENUE":
            pause = None
    return pause


def nouvelle_exploration(corpus: Path, espace: Path, *, plan: Mapping[str, Any] | None, depuis_utc: str,
                        source: str = COFFRE) -> dict[str, Any]:
    couverture = (plan or {}).get("couverture") or {}
    return {"corpus": str(corpus), "espace": str(espace), "depuis_utc": depuis_utc, "source": source,
            "du": _jour(couverture.get("premier_ms")), "au": _jour(couverture.get("dernier_ms")),
            "lots": 0, "essais": 0, "comptes": 0, "positifs": 0, "prometteurs": 0, "meilleur": None, "jours_actifs_max": None,
            "verdict_R": None, "essais_R": None, "ouverte": True, "raison": None, "echecs_de_suite": 0,
            "duree_lot_s": None, "poids_go": None}


def partiel_a_explorer(etat: Mapping[str, Any]) -> bool:
    """19/12/2026 (Florent : « on ne peut pas se permettre d'attendre plusieurs journées avant que le labo démarre ») :
    vrai si l'exploration ouverte est un corpus PARTIEL de la préparation en cours (``labo_corpus_partiel``). Il passe
    alors avant elle ; la préparation reprend là où elle s'est arrêtée quand il est fermé."""
    preparation, exploration = etat.get("preparation"), etat.get("exploration")
    return bool(isinstance(preparation, Mapping) and isinstance(exploration, Mapping) and exploration.get("ouverte")
                and exploration.get("corpus_partiel_de")
                and exploration.get("corpus_partiel_de") == preparation.get("dossier"))


def ouvrir_le_corpus_partiel(etat: Mapping[str, Any], dossier: Path, *, plan: Mapping[str, Any], source: str,
                             revision: str) -> dict[str, Any]:
    """L'état du pilote avec le corpus partiel ``dossier`` pour exploration. L'exploration précédente va à l'historique ;
    la préparation reste telle quelle et reprendra là où elle s'est arrêtée."""
    preparation = etat.get("preparation")
    if not isinstance(preparation, Mapping) or not preparation.get("dossier"):
        raise ValueError("aucune préparation en cours : pas de corpus partiel")
    de = str((plan.get("corpus_partiel") or {}).get("de") or "")
    if not de or Path(de) != Path(str(preparation["dossier"])):
        raise ValueError("ce corpus partiel ne vient pas de la préparation en cours")
    neuf = dict(etat)
    ancienne = etat.get("exploration")
    if ancienne:
        neuf["historique"] = [*list(etat.get("historique") or []), {
            cle: ancienne.get(cle) for cle in ("du", "au", "corpus", "espace", "lots", "essais", "positifs", "meilleur", "raison")}]
    expl = nouvelle_exploration(Path(dossier) / "phase1", Path(dossier), plan=plan,
                                depuis_utc=str(preparation.get("depuis_utc") or ""), source=source)
    expl.update(corpus_partiel_de=str(preparation["dossier"]), corpus_revision=revision)
    if preparation.get("regles_du_pont") is not None:
        expl["regles_du_pont"] = preparation["regles_du_pont"]
    neuf["exploration"] = expl
    return neuf


def memoire_requise(etat: Mapping[str, Any], *, pause_go: float, pour_explorer: Callable[[], float]) -> float:
    """La mémoire libre qu'il faut au prochain calcul : celle d'une préparation, ou celle d'un lot du moteur quand il y a
    une exploration à mener (19/12/2026 : y compris un corpus partiel pendant une préparation)."""
    if (etat.get("preparation") and not partiel_a_explorer(etat)) or not etat.get("exploration"):
        return max(pause_go + 1.0, 3.0)          # la preparation s'arrete d'elle-meme sous 2,5 Go libres
    return pour_explorer()


# ====================================================================================== ce que la machine fait
def lire_les_essais(racine: Path, espace: Path) -> dict[str, Any] | None:
    """Ce que le moteur a enregistre pour la campagne de ce dossier de rejeu (essais, en gain, meilleur, jours actifs)."""
    try:
        journal = juge.campagne_de(Path(espace), Path(racine)) / "TRIALS.jsonl"
        return meilleure_strategie.meilleure(juge.lire_essais(journal)) if journal.is_file() else None
    except (OSError, ValueError, KeyError):
        return None


def lire_le_jugement(espace: Path) -> dict[str, Any] | None:
    try:
        dernier = json.loads((Path(espace) / juge.JOURNAL).read_text(encoding="utf-8").splitlines()[-1])
        return {"verdict": dernier["verdict"]["verdict"], "essais_R": dernier["mesure"]["R"]["essais"]}
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None


def _corpus_lisible(dossier: Path) -> tuple[float, Path, dict[str, Any], str, dict[str, tuple[int, int]]] | None:
    """Un dossier ``labo_deux_phases_*`` dont chaque tranche appartient au plan, AUCUNE manquante ni étrangère (noms
    seulement, sans relire les rubans) : (fin du plan, corpus, plan, depuis, tranches attendues), sinon None."""
    from labo_deux_phases import _nom_de_tranche, _tranches_du_plan

    plan, corpus = _lire_json(dossier / "plan_tranches.json"), dossier / "phase1"
    if not isinstance(plan, dict) or not corpus.is_dir():
        return None
    try:
        bornes = _tranches_du_plan(dossier / "plan_tranches.json")
        brut = plan.get("tranches") or plan.get("plan") or []
        if not isinstance(brut, list) or not bornes or len(bornes) != len(brut):
            return None
        attendu = {_nom_de_tranche(i, debut, fin): (debut, fin)
                   for i, (debut, fin) in enumerate(bornes, start=1) if 0 <= debut < fin}
        if len(attendu) != len(bornes):
            return None
        presents = {p.name for p in corpus.iterdir() if p.is_dir()}
        if presents != set(attendu):
            return None
        demande = _lire_json(dossier / "DEMANDE.json") or {}
        fin = float((plan.get("couverture") or {}).get("dernier_ms") or 0)
        if not math.isfinite(fin):
            return None
        return fin, corpus, plan, str(demande.get("depuis_utc") or ""), attendu
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _rubans_verifies(corpus: Path, attendu: Mapping[str, tuple[int, int]]) -> bool:
    """Chaque tranche relue contre son manifeste et ses empreintes (le contrôle physique de la phase 2)."""
    from labo_deux_phases import TranchePreparéeInvalide, verifier_tranche_preparee

    try:
        for nom, fenetre in attendu.items():
            verifier_tranche_preparee(corpus / nom, attendue=fenetre, identite=nom)
    except (OSError, ValueError, TranchePreparéeInvalide):
        return False
    return True


def corpus_verifie(dossier: Path) -> tuple[Path, dict[str, Any], str] | None:
    """19/12/2026 : ce seul dossier, s'il est un corpus complet qui passe le contrôle physique ; sinon None."""
    lu = _corpus_lisible(Path(dossier))
    if lu is None or not _rubans_verifies(lu[1], lu[4]):
        return None
    return lu[1], lu[2], lu[3]


def trouver_le_corpus(racine: Path) -> tuple[Path, dict[str, Any], str] | None:
    """Le corpus le plus recent dont chaque tranche appartient au plan et passe la vérification physique."""
    trouves = [lu for dossier in (Path(racine) / "runtime").glob("labo_deux_phases_*")
               if (lu := _corpus_lisible(dossier)) is not None]
    for _fin, corpus, plan, depuis, attendu in sorted(trouves, key=lambda t: (t[0], str(t[1])), reverse=True):
        if _rubans_verifies(corpus, attendu):
            return corpus, plan, depuis
    return None


def trouver_l_espace(racine: Path, corpus: Path) -> Path:
    """Reprend seulement une campagne liée aux rubans actuels, même si le chemin a changé."""
    from hl_observer.backtesting.copy_vault_labo_deux_phases import (
        MANIFESTE,
        _actifs_du_corpus,
        provenance_telechargements_du_corpus,
    )
    from hl_observer.backtesting.copy_vault_local_lab import (
        _source_asset_inventory_error,
        _source_selection_digest,
    )

    racine, corpus = Path(racine), Path(corpus)
    actifs, _vides = _actifs_du_corpus(racine, corpus)
    source, provenance_sha = provenance_telechargements_du_corpus(corpus)
    identites = sorted((a["dataset_id"], a["family"], a["bytes"], a["sha256"]) for a in actifs)
    tranches = sum(1 for p in corpus.iterdir() if p.is_dir())

    def compatible(manifeste: Any) -> bool:
        if (not isinstance(manifeste, dict) or manifeste.get("max_leaders")
                or manifeste.get("paper_read_only") is not True
                or manifeste.get("real_execution") is not False
                or manifeste.get("safe_catalog_status") != "LOCAL_CERTIFIED"
                or manifeste.get("exploratory_only") is not True
                or manifeste.get("champion_eligible") is not False
                or manifeste.get("tranches") != tranches
                or _source_asset_inventory_error(manifeste)):
            return False
        declares = manifeste["verified_source_assets"]
        identites_declarees = sorted((a["dataset_id"], a["family"], a["bytes"], a["sha256"])
                                    for a in declares)
        return (identites_declarees == identites
                and manifeste.get("source_du_corpus", "COFFRE") == source
                and manifeste.get("source_provenance_sha256") == provenance_sha
                and manifeste["selection_digest"] == _source_selection_digest(
                    manifeste["source_index_sha256"], actifs, provenance_sha256=provenance_sha))

    def journal_lie(chemin: Path, digest: str) -> bool:
        if chemin.is_symlink() or not chemin.is_file():
            return False
        vu = False
        try:
            with chemin.open(encoding="utf-8") as flux:
                for ligne in flux:
                    if not ligne.strip():
                        continue
                    resultat = json.loads(ligne)
                    if (not isinstance(resultat, dict)
                            or resultat.get("schema") != "hypersmart.labo_deux_phases.resultat.v1"
                            or resultat.get("selection_digest") != digest):
                        return False
                    vu = True
        except (OSError, ValueError):
            return False
        return vu

    candidats = []
    for dossier in [*(racine / "runtime").glob("labo_adapte_*"), corpus.parent]:
        fichier = dossier / "SAFE_INPUT_MANIFEST.json"
        if (dossier.is_symlink() or fichier.is_symlink()
                or (dossier / "PERIME_LIRE_AVANT.txt").exists()):
            continue
        manifeste = _lire_json(fichier)
        resultats = dossier / "RESULTATS_PHASE2.jsonl"
        if compatible(manifeste) and journal_lie(resultats, manifeste["selection_digest"]):
            with contextlib.suppress(OSError):
                candidats.append((resultats.stat().st_mtime, dossier))
    if candidats:
        return max(candidats, key=lambda ligne: (ligne[0], str(ligne[1])))[1]

    original = corpus.parent
    fichier_original = original / "SAFE_INPUT_MANIFEST.json"
    if (not (original / "RESULTATS_PHASE2.jsonl").exists()
            and (not fichier_original.exists() or compatible(_lire_json(fichier_original)))):
        return original

    # Ce nom n'est qu'un espace de reprise : la preuve reste le manifeste écrit par la phase 2.
    empreinte = hashlib.sha256()
    empreinte.update((original / "plan_tranches.json").read_bytes())
    for dossier in sorted(p for p in corpus.iterdir() if p.is_dir()):
        empreinte.update(dossier.name.encode("utf-8"))
        empreinte.update((dossier / MANIFESTE).read_bytes())
    base = racine / "runtime" / f"labo_adapte_{empreinte.hexdigest()}"
    for numero in range(1, 1001):
        dossier = base if numero == 1 else Path(f"{base}_{numero}")
        if not dossier.exists():
            return dossier
        if (not (dossier / "RESULTATS_PHASE2.jsonl").exists()
                and compatible(_lire_json(dossier / "SAFE_INPUT_MANIFEST.json"))):
            return dossier
    raise RuntimeError("AUCUN_ESPACE_DE_REPRISE_SANS_CONFLIT")


def revision_des_manifestes(corpus: Path) -> str:
    """Signature légère du plan et des manifestes ; les rubans sont vérifiés avant tout rejeu."""
    corpus = Path(corpus)
    empreinte = hashlib.sha256((corpus.parent / "plan_tranches.json").read_bytes())
    for dossier in sorted(p for p in corpus.iterdir() if p.is_dir()):
        if dossier.is_symlink():
            raise OSError(f"tranche liée symboliquement : {dossier}")
        empreinte.update(dossier.name.encode("utf-8"))
        empreinte.update((dossier / "MANIFESTE.json").read_bytes())
    return empreinte.hexdigest()


# ====================================================================================== le pilote
class Verrou:
    """Un seul pilote a la fois : deux pilotes lanceraient deux moteurs sur la meme campagne."""

    def __init__(self, racine: Path) -> None:
        self.fichier = Path(racine) / DOSSIER / VERROU

    @staticmethod
    def _vivant(pid: int, ne_a: float | None) -> bool:
        try:
            return ne_a is not None and abs(psutil.Process(int(pid)).create_time() - float(ne_a)) < 2.0
        except (psutil.Error, ValueError, TypeError):
            return False

    def prendre(self, *, vivant: Callable[[int, float | None], bool] | None = None) -> bool:
        connu = _lire_json(self.fichier)
        if isinstance(connu, dict) and connu.get("pid") is not None and (vivant or self._vivant)(connu["pid"], connu.get("ne_a")):
            return False
        self.fichier.parent.mkdir(parents=True, exist_ok=True)
        self.fichier.write_text(json.dumps({"pid": os.getpid(), "ne_a": psutil.Process().create_time(),
                                            "pris_le": time.strftime("%Y-%m-%dT%H:%M:%S%z")}), encoding="utf-8")
        return True


class Pilote:
    """Un tour = observer, decider, faire, apprendre, ecrire. Les outils sont injectables pour etre verifies."""

    def __init__(self, racine: Path, *, lancer: Callable[..., dict[str, Any]] | None = None,
                 observer: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
                 lire_les_essais: Callable[[Path], dict[str, Any] | None] | None = None,
                 lire_le_jugement: Callable[[Path], dict[str, Any] | None] | None = None,
                 dire: Callable[[str], None] | None = None, heure: Callable[[], str] | None = None,
                 candidats: Callable[[Path], list[str]] | None = None,
                 titrer: Callable[[str], None] | None = None,
                 suivi_quotidien: Callable[[Path], bool] | None = None,
                 menage: Callable[[Path], str | None] | None = None,
                 horloge: Callable[[], float] | None = None,
                 telechargement: Callable[[Path], bool] | None = None,
                 source_du_corpus: str = COFFRE,
                 envoi_github: Callable[[Path], bool] | None = None,
                 certification: Callable[[Path], bool] | None = None,
                 tout_cryptohftdata: Callable[[Path], bool] | None = None) -> None:
        self.racine = Path(racine).resolve()
        self.dossier = self.racine / DOSSIER
        self.lancer = lancer or (lambda commande, **options: lancer_un_outil(commande, racine=self.racine,
                                                                             battement=self.battement_memoire, **options))
        self.observer = observer or self._observer_la_machine
        self.lire_les_essais = lire_les_essais or (lambda espace: lire_les_essais_(self.racine, espace))
        self.lire_le_jugement = lire_le_jugement or lire_le_jugement_
        self.dire = dire or (lambda texte: print(f"[{time.strftime('%H:%M:%S')}] {texte}", flush=True))
        self.heure = heure or (lambda: time.strftime("%H:%M"))
        self.candidats = candidats or candidats_du_compte_papier
        self.titrer = titrer
        #: Le passage quotidien du labo (compte papier de 100 USD, suivis geles). ``None`` : rien n'est lance (tests).
        self.suivi_quotidien = suivi_quotidien
        #: Le ménage du labo (14/12/2026, ``tools/labo_menage.py``) : le périmé compressé sans perte, le cache mort retiré.
        #: ``None`` : rien n'est touché (tests, lecture seule).
        self.menage = menage
        #: Le téléchargement des jours neufs (14/12/2026, ``plan_jours_telecharges.telecharger_si_du``). ``None`` : rien.
        self.telechargement = telechargement
        #: L'envoi des DONNÉES BRUTES vers GitHub (15/12/2026, ``labo_envoi_github.envoyer_si_du``) : « c'est le laboratoire
        #: qui doit s'occuper de faire ça ». Copies seulement : mesures et gains du labo restent sur le PC. ``None`` : rien.
        self.envoi_github = envoi_github
        #: Le passage complet du Certificateur (16/12/2026, ``coffre_a_jour_automatique.certifier_si_du``) : « le labo
        #: doit certifier aussi […] il doit être entièrement autonome » (Florent). ``None`` : rien n'est lancé (tests).
        self.certification = certification
        #: Le « tout CryptoHFTData » EN CAS DE BESOIN (16/12/2026, ``cryptohftdata_au_besoin.lancer_si_besoin``) : le même
        #: travail que TELECHARGER_TOUT_CRYPTOHFTDATA.cmd, borné à ce qui manque. ``None`` : rien n'est lancé (tests).
        self.tout_cryptohftdata = tout_cryptohftdata
        if source_du_corpus not in (COFFRE, TELECHARGEMENTS):
            raise ValueError(f"source du corpus inconnue : {source_du_corpus!r}")
        self.source_du_corpus = source_du_corpus
        self.horloge = horloge or time.time
        self._attente: str | None = None
        self._fraicheur: tuple[float, dict[str, str | None]] | None = None
        self._en_cours: tuple[Mapping[str, Any], Mapping[str, Any], Mapping[str, Any]] | None = None
        self._pause: dict[str, Any] | None = None
        self._arrete_en_pause = False
        self._revision_verifiee: tuple[Path, str] | None = None
        self._services_a: float | None = None
        self._en_direct: tuple[float, str] | None = None

    # ---------------------------------------------------------------- l'etat, le journal, le bilan
    def lire_l_etat(self) -> dict[str, Any]:
        etat = _lire_json(self.dossier / ETAT)
        if isinstance(etat, dict):
            expl = etat.get("exploration")
            if isinstance(expl, dict) and expl.get("corpus") and expl.get("espace"):
                corpus = self._chemin(expl["corpus"])
                # Les corpus de production sont ceux de trouver_le_corpus. Les états de test ou
                # historiques qui pointent d'autres espaces gardent leur contrat de compatibilité.
                if corpus.name == "phase1" and corpus.parent.name.startswith("labo_deux_phases_"):
                    # Une préparation tout juste ouverte peut n'avoir encore aucun ruban : le
                    # contrôle physique de la phase 2 refusera alors son exécution. Sans reçu
                    # ni résultat à reprendre, il n'y a pas d'ancienne leçon à réinjecter.
                    espace = self._chemin(expl["espace"])
                    if (not corpus.is_dir() or not any(
                            (p / "MANIFESTE.json").is_file() for p in corpus.iterdir() if p.is_dir())) \
                            and not (espace / "RESULTATS_PHASE2.jsonl").exists():
                        return etat
                    try:
                        revision = revision_des_manifestes(corpus)
                    except (OSError, ValueError):
                        revision = None
                    identite = (corpus, revision)
                    if revision is not None and identite == self._revision_verifiee \
                            and expl.get("corpus_revision") == revision:
                        return etat
                    if (revision is not None and expl.get("corpus_partiel_de")
                            and expl.get("corpus_revision") == revision and corpus_verifie(corpus.parent) is not None):
                        # 19/12/2026 : un corpus PARTIEL s'arrête avant sa préparation, il n'est donc jamais « le plus
                        # récent » de trouver_le_corpus. Il est gardé s'il passe le même contrôle physique.
                        self._revision_verifiee = identite
                        return etat
                    # Une fois au démarrage, vérification physique de chaque ruban via _etat_initial.
                    # Une réécriture du plan/manifeste réactive ce contrôle pendant la même session.
                    frais = self._etat_initial()
                    nouveau = frais.get("exploration")
                    if (revision is not None and isinstance(nouveau, dict)
                            and nouveau.get("corpus_revision") == revision
                            and self._chemin(nouveau["corpus"]) == corpus
                            and self._chemin(nouveau["espace"]) == self._chemin(expl["espace"])
                            and expl.get("corpus_revision") == revision):
                        self._revision_verifiee = identite
                        return etat
                    etat.setdefault("historique", []).append({
                        cle: expl.get(cle) for cle in
                        ("du", "au", "corpus", "espace", "lots", "essais", "positifs", "meilleur", "raison")
                    } | {"raison_reprise": "GENERATION_DU_CORPUS_MODIFIEE_OU_INVALIDE"})
                    etat["exploration"] = nouveau
                    self.ecrire_l_etat(etat)
                    if isinstance(nouveau, dict) and nouveau.get("corpus_revision"):
                        self._revision_verifiee = (self._chemin(nouveau["corpus"]), nouveau["corpus_revision"])
                    return etat
            return etat
        frais = self._etat_initial()
        nouveau = frais.get("exploration")
        if isinstance(nouveau, dict) and nouveau.get("corpus_revision"):
            self._revision_verifiee = (self._chemin(nouveau["corpus"]), nouveau["corpus_revision"])
        return frais

    def ecrire_l_etat(self, etat: Mapping[str, Any]) -> None:
        self.dossier.mkdir(parents=True, exist_ok=True)
        provisoire = self.dossier / (ETAT + ".tmp")
        provisoire.write_text(json.dumps({**etat, "schema": SCHEMA, "ecrit_le": time.strftime("%Y-%m-%dT%H:%M:%S%z")},
                                         ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        provisoire.replace(self.dossier / ETAT)

    def _etat_initial(self) -> dict[str, Any]:
        etat: dict[str, Any] = {"jugements_en_avant_le": None, "exploration": None, "preparation": None, "historique": [], "juges": {}}
        trouve = trouver_le_corpus(self.racine)
        if trouve is not None:
            corpus, plan, depuis = trouve
            espace = trouver_l_espace(self.racine, corpus)
            expl = nouvelle_exploration(corpus, espace, plan=plan, depuis_utc=depuis)
            expl["corpus_revision"] = revision_des_manifestes(corpus)
            stats = self.lire_les_essais(espace)
            if stats:
                expl.update(essais=int(stats["essais"]), comptes=int(stats["comptes"]), positifs=int(stats["positifs"]),
                            prometteurs=int(stats.get("prometteurs") or 0),
                            meilleur=stats["meilleur"], jours_actifs_max=stats.get("jours_actifs_max"),
                            lots=int(stats["essais"]) // TAILLE_DU_LOT)
            jugement = self.lire_le_jugement(espace)
            if jugement:
                expl["verdict_R"], expl["essais_R"] = jugement.get("verdict"), jugement.get("essais_R")
            self._retenir_la_selection(expl)
            expl["ouverte"], expl["raison"] = juger_l_exploration(expl)
            etat["exploration"] = expl
        return etat

    def _journal(self, ligne: Mapping[str, Any]) -> None:
        self.dossier.mkdir(parents=True, exist_ok=True)
        with (self.dossier / JOURNAL).open("a", encoding="utf-8", newline="\n") as flux:
            flux.write(json.dumps({"a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **ligne}, ensure_ascii=False) + "\n")

    def _bilan(self, etat: Mapping[str, Any], action: Mapping[str, Any], contexte: Mapping[str, Any]) -> str:
        texte = bilan_en_clair(etat, action, heure=self.heure(), contexte=contexte, candidats=self.candidats(self.racine),
                               mesures=mesures_hors_moteur(self.racine), appris=ce_que_le_cerveau_a_appris(self.racine))
        if self.titrer is not None:
            expl = etat.get("exploration") or {}
            self.titrer("LABO AUTONOME (PAPER) - " + meilleure_strategie.titre(
                {"essais": int(expl.get("essais") or 0), "meilleur": expl.get("meilleur")}))
        self.dossier.mkdir(parents=True, exist_ok=True)
        provisoire = self.dossier / (BILAN + ".tmp")
        provisoire.write_text(texte, encoding="utf-8")
        provisoire.replace(self.dossier / BILAN)
        return texte

    def _montrer_en_direct(self, maintenant: float, pids: set[int]) -> None:
        """L'avancement du calcul en cours (tranche, fichiers, débit, fin estimée), écrit par le calcul lui-même.

        16/12/2026 : seulement s'il est écrit par le calcul que le pilote attend (``pids`` : lui et ses enfants). Après la
        relance de 04:13, la fenêtre montrait « tranche 81/264 » du calcul arrêté à 04:12 pendant que passaient les juges."""
        if self._en_direct is not None and maintenant - self._en_direct[0] < EN_DIRECT_TOUTES_LES_S:
            return
        from hl_observer.ops import en_direct

        etat = en_direct.lire(self.racine)
        if not isinstance(etat, dict) or etat.get("pid") not in pids:
            return
        texte = en_direct.ligne(etat, maintenant=maintenant)
        if texte is None or (self._en_direct is not None and texte == self._en_direct[1]):
            return
        self._en_direct = (maintenant, texte)
        self.dire(texte)

    def battement_memoire(self, pid: int) -> None:
        """Appele pendant un calcul lourd : dit, une seule fois, que le garde a mis le labo en pause faute de memoire, puis
        qu'il l'a repris ; le bilan le montre tant que la pause dure. Lecture seule du journal du garde.

        15/12/2026 : redemande aussi le suivi quotidien et le téléchargement des jours neufs (au plus une fois par
        ``SERVICES_PENDANT_UN_CALCUL_S``) : une préparation de corpus est UNE étape de plusieurs jours, et ils ne partaient
        qu'entre deux étapes. Le ménage, lourd, reste entre deux étapes."""
        maintenant = self.horloge()
        pids = {pid, *(p.pid for p in _arbre(pid))}
        self._montrer_en_direct(maintenant, pids)
        if self._services_a is None or maintenant - self._services_a >= SERVICES_PENDANT_UN_CALCUL_S:
            self._services_a = maintenant
            for demander in (self._demander_le_suivi_quotidien, self._demander_le_telechargement,
                             self._demander_l_envoi_github, self._demander_la_certification,
                             self._demander_le_tout_cryptohftdata):
                try:
                    demander(pendant="calcul en cours")
                except Exception as erreur:  # noqa: BLE001 - un service rendu, jamais une raison de taire la pause ni d'arreter
                    self.dire(f"Un service de fond n'a pas pu partir ({type(erreur).__name__}: {erreur}) : le calcul continue.")
                    with contextlib.suppress(OSError):           # le battement avale les erreurs : le journal les garde
                        self._journal({"action": "SERVICE_EN_PANNE", "erreur": f"{type(erreur).__name__}: {erreur}",
                                       "pendant": "calcul en cours"})
        try:
            with (self.racine / JOURNAL_DU_GARDE).open("rb") as flux:
                flux.seek(0, os.SEEK_END)
                flux.seek(max(0, flux.tell() - 8_192))
                lignes = flux.read().decode("utf-8", errors="replace").splitlines()
        except OSError:
            lignes = []
        pause = pause_en_cours(lignes, pids, depuis=naissance_du_processus(pid))
        if (pause is not None and not self._arrete_en_pause and self._en_cours is not None
                and self._en_cours[1].get("action") == "PREPARER_CORPUS"
                and maintenant - float(pause.get("depuis") or maintenant) >= PAUSE_SANS_ISSUE_S):
            self._arreter_la_preparation_en_pause(pid, pause, maintenant)
        if (pause is None) == (self._pause is None):
            return
        self._pause = pause
        if pause is not None:
            self.dire(f"En pause : il ne restait que {_fr(float(pause.get('libre_go') or 0.0))} Go de mémoire libre. Le labo reprendra "
                      f"seul à {_fr(float(pause.get('reprise_a_go') or 0.0))} Go ; rien n'est arrêté, les collecteurs passent d'abord.")
        else:
            self.dire("La mémoire est revenue : le labo a repris où il en était.")
        if self._en_cours is not None:
            etat, action, contexte = self._en_cours
            self._bilan(etat, action, {**contexte, "pause_memoire": pause})

    def _arreter_la_preparation_en_pause(self, pid: int, pause: Mapping[str, Any], maintenant: float) -> None:
        """La préparation en pause depuis ``PAUSE_SANS_ISSUE_S`` est arrêtée (enfants d'abord) ; ``_preparer_corpus`` le
        lira comme un arrêt pour la mémoire : reprise au tour suivant, dans le même dossier, aucun échec compté."""
        self._arrete_en_pause = True
        for processus in reversed(_arbre(pid)):
            with contextlib.suppress(psutil.Error):
                processus.kill()
        minutes = (maintenant - float(pause.get("depuis") or maintenant)) / 60
        self.dire(f"En pause depuis {minutes:.0f} min sans pouvoir reprendre (il faudrait "
                  f"{_fr(float(pause.get('reprise_a_go') or 0.0))} Go libres) : j'arrête ce calcul et je le reprends "
                  "léger au prochain tour, dans le même dossier ; rien de ce qui est fait n'est perdu.")
        with contextlib.suppress(OSError):
            self._journal({"action": "PAUSE_SANS_ISSUE", "depuis": pause.get("depuis"), "minutes": round(minutes),
                           "libre_go": pause.get("libre_go"), "reprise_a_go": pause.get("reprise_a_go")})

    def _python(self, outil: str, *arguments: Any) -> list[str]:
        return [sys.executable, "-X", "utf8", "-W", "ignore", str(self.racine / "tools" / outil), *(str(a) for a in arguments)]

    def _chemin(self, chemin: str | Path) -> Path:
        chemin = Path(chemin)
        return chemin if chemin.is_absolute() else self.racine / chemin

    def _retenir_la_selection(self, expl: dict[str, Any]) -> None:
        choix = _lire_json(self._chemin(expl["espace"]) / "TAILLE_SELON_LA_MEMOIRE.json")
        if isinstance(choix, dict) and "min_notionnel_leader_usd" in choix:
            expl["selection_min_usd"] = choix["min_notionnel_leader_usd"]
            if expl.get("poids_go") is None and choix.get("memoire_estimee_go"):
                expl["poids_estime_go"] = choix["memoire_estimee_go"]

    # ---------------------------------------------------------------- observer
    def _plan_du_coffre(self, depuis_utc: str) -> dict[str, Any] | None:
        """Le plan que le coffre permettrait aujourd'hui (2 s, lecture seule), refait au plus toutes les 30 minutes."""
        fichier = self.dossier / "plan_candidat.json"
        try:
            frais = time.time() - fichier.stat().st_mtime < PLAN_VALABLE_S
        except OSError:
            frais = False
        if not frais:
            self.lancer(self._commande_du_plan(depuis_utc, fichier), lourd=False,
                        sortie=self.dossier / "juges" / "plan_du_coffre.txt")
        plan = _lire_json(fichier)
        return plan if isinstance(plan, dict) else None

    def _commande_du_plan(self, depuis_utc: str, sortie: Path) -> list[str]:
        """Le plan des tranches : lu dans l'index du coffre, ou (14/12/2026) dans les jours téléchargés et validés."""
        if self.source_du_corpus == TELECHARGEMENTS:
            return self._python("plan_jours_telecharges.py", self.racine, "--depuis-utc", depuis_utc, "--sortie", sortie)
        return self._python("conduire_labo_par_tranches.py", self.racine, "--depuis-le-coffre", "--depuis-utc", depuis_utc,
                            "--sortie", sortie)

    def _corpus_d_une_autre_source(self, etat: Mapping[str, Any]) -> bool:
        """Vrai si le corpus courant vient d'une autre source que celle du pilote (sans source notée : le coffre).
        15/12/2026 : en mode téléchargements, un corpus fait sous d'autres règles du pont compte aussi comme tel."""
        expl = etat.get("exploration")
        if not expl:
            return False
        if (expl.get("source") or COFFRE) != self.source_du_corpus:
            return True
        regles = self._regles_du_pont()
        return regles is not None and expl.get("regles_du_pont") != regles

    def _regles_du_pont(self) -> dict[str, Any] | None:
        """Les règles du pont téléchargements -> labo (marges de réception...) ; ``None`` en mode coffre."""
        if self.source_du_corpus != TELECHARGEMENTS:
            return None
        from hl_observer.backtesting.copy_vault_telechargements_vers_labo import REGLES_DU_PONT

        return dict(REGLES_DU_PONT)

    def _observer_la_machine(self, etat: Mapping[str, Any]) -> dict[str, Any]:
        import garde_memoire_labo as garde

        miens = {os.getpid(), *(p.pid for p in _arbre(os.getpid()))}
        contexte: dict[str, Any] = {"aujourd_hui": time.strftime("%Y-%m-%d"), **classer_les_processus(_processus(), les_miens=miens)}
        expl = etat.get("exploration")
        contexte["jours_neufs"] = None
        contexte["source_du_corpus"] = self.source_du_corpus
        contexte["corpus_d_une_autre_source"] = self._corpus_d_une_autre_source(etat)
        if expl:
            contexte["jours_neufs"] = jours_neufs(_lire_json(self._chemin(expl["corpus"]).parent / "plan_tranches.json"),
                                                  self._plan_du_coffre(str(expl.get("depuis_utc") or "")))
        pause, _reprise = garde.seuils_adaptes(psutil.virtual_memory().total / 1e9)
        requise = memoire_requise(etat, pause_go=pause, pour_explorer=lambda: memoire_requise_pour_explorer(
            expl, pause_go=pause, espace=self._chemin(expl["espace"])))
        contexte["memoire_requise_go"] = round(requise, 1)
        contexte["memoire_requise_banc_go"] = round(pause + float((etat.get("banc") or {}).get("poids_go") or MEMOIRE_DU_BANC_GO), 1)
        if contexte.get("coffre_en_remplissage"):
            contexte["coffre_pct"] = avancement_du_coffre(self.racine)
            contexte["coffre_utile_scelle_a"] = dernier_scellement_utile(self.racine)
            contexte["coffre_utile_stable"] = coffre_utile_stable(contexte["coffre_utile_scelle_a"], time.time())
        with contextlib.suppress(OSError):
            contexte["disque_libre_go"] = round(shutil.disk_usage(self.racine).free / 1e9, 1)
        if self._fraicheur is None or time.time() - self._fraicheur[0] > PLAN_VALABLE_S:      # l'index pese 33 Mo : au plus
            self._fraicheur = (time.time(), fraicheur_des_donnees(self.racine))             # une lecture par demi-heure
        contexte.update(self._fraicheur[1])
        contexte["memoire_libre_go"] = _memoire_libre_go()
        contexte["maintenant"] = self.horloge()
        return contexte

    # ---------------------------------------------------------------- les trois actions
    def _explorer(self, etat: dict[str, Any], *, pivot_train: bool = False) -> dict[str, Any]:
        expl = etat["exploration"]
        espace, corpus = self._chemin(expl["espace"]), self._chemin(expl["corpus"])
        # --cerveau (2/12/2026) : l'outil compose le lot d'apres les essais passes (IA locale allumee le temps d'une
        # question), puis ecrit ce qu'il a appris. S'il tombe, le lot suit la suite du moteur, comme avant.
        lot = self.lancer(self._python("labo_deux_phases.py", self.racine, "--phase", "2", "--plan",
                                        corpus.parent / "plan_tranches.json", "--sortie", corpus, "--espace", espace,
                                       "--budget-memoire", "auto", "--resultats", espace / "RESULTATS_PHASE2.jsonl",
                                       "--journal", espace / "phase2.log", "--max-trials", 4 if pivot_train else TAILLE_DU_LOT, "--cerveau",
                                       "--contrat-lanceur", *(("--pivot-train",) if pivot_train else ())), lourd=True)
        if lot["code"] == PHASE_1_REPRISE_MEMOIRE:
            # 15/12/2026 : pause mémoire du moteur (sa sélection ne tient pas dans la mémoire libre) : PAS un échec ; le
            # pilote attend que la mémoire revienne (``memoire_requise_pour_explorer``), le corpus reste ouvert.
            return {**lot, "pause": "mémoire : le moteur attend qu'elle revienne, ce n'est pas un échec",
                    "lots": expl.get("lots"), "essais": expl.get("essais"), "positifs": expl.get("positifs"),
                    "meilleur_usd_par_jour": (expl.get("meilleur") or {}).get("usd_par_jour"),
                    "verdict_R": expl.get("verdict_R"), "ouverte": expl.get("ouverte"), "raison": expl.get("raison")}
        stats = jugement = cerveau = None
        if lot["code"] == 0:
            self.lancer(self._python("replication_region_essais.py", "--espace", espace), lourd=False,
                        sortie=self.dossier / "juges" / "durees_longues.txt")
            stats, jugement = self.lire_les_essais(espace), self.lire_le_jugement(espace)
            cerveau = _lire_json(espace / "CERVEAU_BILAN.json")
        neuf = apprendre_du_lot(expl, code=lot["code"], stats=stats, jugement=jugement, duree_s=lot["duree_s"], pic_go=lot["pic_go"],
                                cerveau=cerveau if isinstance(cerveau, dict) else None)
        self._retenir_la_selection(neuf)
        etat["exploration"] = neuf
        meilleur = (neuf.get("meilleur") or {}).get("usd_par_jour")
        return {**lot, "lots": neuf["lots"], "essais": neuf["essais"], "positifs": neuf["positifs"], "meilleur_usd_par_jour": meilleur,
                "verdict_R": neuf.get("verdict_R"), "ouverte": neuf["ouverte"], "raison": neuf.get("raison")}

    def _banc(self, etat: dict[str, Any]) -> dict[str, Any]:
        """Un passage du banc des hypotheses (affiche dans la fenetre du labo) ; le pilote retient son poids reel et se
        repose quand le banc n'a plus rien de neuf (code 4) ou qu'il a echoue."""
        # 11/12/2026 : la zone que les lois laissent ouverte, SEULE (réglage laissé à Claude par Florent) : zone mesurée =
        # code 4 = repos ; la grammaire réfutée ne ferait que relever la barre de Bonferroni des pistes futures.
        resultat = self.lancer(self._python("banc_des_hypotheses.py", "--passage", "--zone-ouverte"), lourd=True)
        banc = dict(etat.get("banc") or {})
        if resultat["code"] == 0:
            banc["passages"] = int(banc.get("passages") or 0) + 1
            if resultat.get("pic_go"):
                banc["poids_go"] = round(max(float(resultat["pic_go"]), 0.5), 2)
            etat.pop("banc_repos_jusqu_a", None)
        else:
            # 4 : plus rien de neuf (repos long) ; 2 : un autre passage tourne, 5 : les barres ne sont pas encore dans le
            # coffre, le Certificateur les y déposera (4/12/2026) — repos court, ce ne sont pas des échecs.
            repos = REPOS_DU_BANC_S if resultat["code"] == 4 else REPOS_APRES_ECHEC_DU_BANC_S
            if resultat["code"] not in (2, 4, 5):
                banc["echecs"] = int(banc.get("echecs") or 0) + 1
            etat["banc_repos_jusqu_a"] = self.horloge() + repos
        etat["banc_attend_le_certificateur"] = resultat["code"] == 5
        etat["banc"] = banc
        return dict(resultat)

    def _juger_en_avant(self, etat: dict[str, Any], contexte: Mapping[str, Any]) -> dict[str, Any]:
        # 11/12/2026 : les juges EN AVANT PAPER du portage et de HLP repassent (coupes le 6/12, « Copy-Vault seul ») :
        # decision deleguee par Florent (« peut-etre que copie volt ne suffit pas »). Ils jugent leurs suivis ecrits
        # d'avance, rien d'autre ; le moteur et le tableau des scores restent Copy-Vault seul (active_scope).
        juges: list[tuple[str, list[str]]] = [
            ("hlp_papier", self._python("goal2_hlp.py", "--lire", "--segment", "papier")),
            ("hlp_prospectif", self._python("goal2_hlp.py", "--segment", "prospectif", "--sans-registre")),
            ("portage_lots", self._python("portage_suivi_en_avant.py", "--root", self.racine)),
            ("portage_regle_gelee", self._python("portage_regle_gelee_en_avant.py", "--juger", "--root", self.racine)),
            ("portage_marge_portefeuille", self._python("portage_marge_portefeuille_en_avant.py", "--juger", "--root",
                                                       self.racine)),
        ]
        expl = etat.get("exploration")
        dossier: Path | None = None
        verdict = self._verdict_des_leaders()
        if expl:
            dossier = self._chemin(expl["corpus"]).parent
            origine = self.racine / ORIGINE_DES_PREENREGISTREMENTS
            for nom in PREENREGISTREMENTS:           # un corpus neuf recoit la copie des protocoles ecrits d'avance
                if not (dossier / nom).exists() and (origine / nom).is_file():
                    shutil.copy2(origine / nom, dossier / nom)
            # 4/12/2026 (n° 308) : UN SEUL REGARD. Le verdict s'ecrit une fois dans le dossier du corpus ; un corpus neuf
            # lui offrirait un second regard. Il est garde a part et recopie avant que le juge repasse.
            if verdict.is_file() and dossier.is_dir() and not (dossier / RESULTAT_DU_JUGE_DES_LEADERS).exists():
                shutil.copy2(verdict, dossier / RESULTAT_DU_JUGE_DES_LEADERS)
            juges.append(("leaders_5_min", self._python("talent_des_leaders.py", "--mesurer", "--variante", "en_avant",
                                                        "--espace", dossier)))
        signaux = self._preparer_les_signaux_des_juges()
        if signaux["pret"]:
            juges8 = self._espace_des_juges_8h()
            juges += [
                ("gros_ordres_8h", self._python("derive_longue_apres_signal.py", "--mesurer", "--variante", "en_avant", "--espace", juges8)),
                ("gros_ordres_8h_90_jours", self._python("gros_ordres_tenus_8_heures.py", "--mesurer", "--variante", "second_regard",
                                                         "--espace", juges8)),
            ]
        else:
            self.dire(f"   Juges des gros ordres 8 h : pas encore jugés ({signaux['pourquoi']}).")
        rendus = etat.setdefault("juges", {})
        for nom, commande in juges:
            sortie = self.dossier / "juges" / f"{nom}.txt"
            passe = self.lancer(commande, lourd=False, sortie=sortie)
            rendus[nom] = {"code": passe["code"], "duree_s": passe["duree_s"], "statut": "EXECUTED",
                           "derniere_ligne": _derniere_ligne(sortie)}
            self.dire(f"   {NOMS_DES_JUGES.get(nom, nom)} : {rendus[nom]['derniere_ligne'] or 'rien affiché'}"
                      + ("" if passe["code"] in (0, 3) else f" [code {passe['code']}]"))
        if dossier is not None and (dossier / RESULTAT_DU_JUGE_DES_LEADERS).is_file() and not verdict.exists():
            verdict.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dossier / RESULTAT_DU_JUGE_DES_LEADERS, verdict)
        etat["jugements_en_avant_le"] = contexte.get("aujourd_hui")
        return {"code": 0, "juges": {nom: j["code"] for nom, j in rendus.items()}, "signaux_des_juges": signaux}

    def _verdict_des_leaders(self) -> Path:
        """Ou le verdict du juge « leaders 5 min » est garde, hors de tout corpus (4/12/2026, n° 308)."""
        return self.dossier / "juges" / "resultats" / RESULTAT_DU_JUGE_DES_LEADERS

    def _fin_du_coffre(self) -> Any:
        """La fin des données du COFFRE, où les juges 8 h lisent leurs signaux (protocole écrit d'avance).

        14/12/2026 : quand le pilote lit les téléchargements, `plan_candidat.json` dit la fin des TÉLÉCHARGEMENTS ; y borner
        les juges ferait préparer à vide des jours que le coffre n'a pas. Le plan du coffre est alors lu à part (2 s, lecture
        seule), refait au plus toutes les 30 minutes."""
        if self.source_du_corpus == COFFRE:
            fichier = self.dossier / "plan_candidat.json"
        else:
            fichier = self.dossier / "plan_du_coffre_des_juges.json"
            try:
                frais = time.time() - fichier.stat().st_mtime < PLAN_VALABLE_S
            except OSError:
                frais = False
            if not frais:
                self.lancer(self._python("conduire_labo_par_tranches.py", self.racine, "--depuis-le-coffre", "--depuis-utc",
                                         DEBUT_DES_JUGES_8H, "--sortie", fichier), lourd=False,
                            sortie=self.dossier / "juges" / "plan_du_coffre_des_juges.txt")
        plan = _lire_json(fichier)
        return (plan.get("couverture") or {}).get("dernier_ms") if isinstance(plan, dict) else None

    def _juges_8h_sur_les_telechargements(self) -> bool:
        """Vrai quand les juges 8 h lisent les jours téléchargés : pilote en mode téléchargements, et aucun verdict
        déjà écrit sur le coffre (un seul regard)."""
        if self.source_du_corpus == COFFRE:
            return False
        return not any((self.racine / ESPACE_DES_JUGES_8H).glob("*RESULTAT*.json"))

    def _espace_des_juges_8h(self) -> Path:
        return self.racine / (ESPACE_DES_JUGES_8H_TELECHARGEMENTS if self._juges_8h_sur_les_telechargements()
                              else ESPACE_DES_JUGES_8H)

    def _ecrire_l_avenant_des_juges_8h(self, espace: Path) -> None:
        """L'avenant des juges 8 h, écrit UNE fois, avant toute mesure : ce qui change (la source) et ce qui ne change
        pas (protocoles et leaders gelés, recopiés à l'octet : leurs empreintes y sont)."""
        chemin = espace / AVENANT_DES_JUGES_8H
        if chemin.exists():
            return
        from hl_observer.backtesting.copy_vault_telechargements_vers_labo import MARGE_FILL_MS, REGLES_DU_PONT

        contenu = {
            "schema": "hypersmart.avenant_juges_gros_ordres_8h.v1",
            "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "avant_toute_mesure": True,
            "preuve_avant_toute_mesure": (f"aucun verdict dans {ESPACE_DES_JUGES_8H.as_posix()} ; les deux juges répondaient "
                                          "TROP TOT (6 jours sur 28) : rien mesuré, rien écrit"),
            "preenregistrements_inchanges": {nom: hashlib.sha256((espace / nom).read_bytes()).hexdigest()
                                             for nom in PREENREGISTREMENTS_DES_JUGES_8H if (espace / nom).is_file()},
            # 15/12/2026, contre-audit de Grok Bot (n° 1) : ce qui change, c'est aussi la LATENCE du signal.
            "regle": ("mêmes leaders gelés, même protocole, même graine, même code de mesure ; CE QUI CHANGE : la source, "
                      "et avec elle la latence du signal (voir latence_du_signal) ; les verdicts sur le coffre et sur les "
                      "téléchargements sont jamais mélangés (dossiers séparés, jamais comparés comme une seule série)"),
            "latence_du_signal": {
                "coffre_mediane_s": 151, "coffre": "97 % des fills reçus par sondage REST, 151 s après en médiane",
                "telechargements": "trade vu par CryptoHFTData (~0,4 s en médiane) + marge_fill_ms",
                "marge_fill_ms": MARGE_FILL_MS,
                "consequence": ("le signal arrive ~1 à 2 minutes plus tôt que dans le coffre, comme pour un suiveur branché "
                                "en direct ; c'est plus favorable au suiveur, donc ces verdicts ne se lisent pas comme ceux "
                                "du coffre")},
            "regles_du_pont": dict(REGLES_DU_PONT),
            "signaux": ("fills TÉLÉCHARGÉS (SQD Portal, tous les fills des comptes du labo) pour TOUTE la fenêtre depuis le "
                        f"3/12 : une seule source ; réception = heure observée par CryptoHFTData pour le même trade "
                        f"+ {MARGE_FILL_MS // 1000} s (au-delà du p99,9 de notre propre retard WS, +38,7 s) ; prouvés "
                        "identiques au coffre sur le recouvrement (25/11, 74 103 fills sur 74 103) et plus complets"),
            "prix": ("bougies de 5 minutes du coffre jusqu'à sa dernière, puis le ruban runtime/history/candles_5m.jsonl "
                     "écrit par le MÊME outil (backfill_candles_vaults, REST_BACKFILL_5M) que le coffre recevait"),
            "pourquoi": "coffre figé le 14/12/2026 (place disque) : il n'aurait plus reçu aucun jour",
            "ancien_dossier": f"{ESPACE_DES_JUGES_8H.as_posix()} (gardé tel quel)",
            "paper_read_only": True, "real_execution": False}
        with chemin.open("x", encoding="utf-8", newline="\n") as flux:
            flux.write(json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True) + "\n")

    def _preparer_les_signaux_des_juges(self) -> dict[str, Any]:
        """Prolonge le dossier des juges « gros ordres 8 h » : creneaux fixes de 3 h depuis le 3/12, clos depuis 48 h,
        prepares SANS carnets ; seuls les creneaux neufs sont faits (la phase 1 reprend les autres).
        14/12/2026 : en mode téléchargements, dossier neuf lu sur les jours téléchargés (voir ESPACE_DES_JUGES_8H_...)."""
        telecharges = self._juges_8h_sur_les_telechargements()
        espace = self._espace_des_juges_8h()
        espace.mkdir(parents=True, exist_ok=True)
        origine = self.racine / ORIGINE_DES_PREENREGISTREMENTS
        for nom in PREENREGISTREMENTS_DES_JUGES_8H:
            if not (espace / nom).exists() and (origine / nom).is_file():
                shutil.copy2(origine / nom, espace / nom)
        if telecharges:
            self._ecrire_l_avenant_des_juges_8h(espace)
            plan_des_jours = _lire_json(self.dossier / "plan_candidat.json")
            dernier = ((plan_des_jours.get("couverture") or {}).get("dernier_ms")
                       if isinstance(plan_des_jours, dict) else None)
            try:
                bougies_ms = (self.racine / RUBAN_DES_BOUGIES_5M).stat().st_mtime * 1000
            except OSError:
                return {"pret": False, "code": None, "tranches": 0,
                        "pourquoi": "bougies de 5 minutes absentes (runtime/history/candles_5m.jsonl)"}
            try:
                dernier = min(float(dernier), bougies_ms + FRAICHEUR_DES_BOUGIES_MS)
            except (TypeError, ValueError):
                dernier = None
        else:
            dernier = self._fin_du_coffre()
        tranches = tranches_des_juges(_ms_du_jour(DEBUT_DES_JUGES_8H), dernier)
        if not tranches:
            return {"pret": False, "code": None, "tranches": 0,
                    "pourquoi": "aucun créneau clos depuis 48 h (et couvert par les bougies)" if telecharges
                    else "aucun créneau clos depuis 48 h dans le coffre"}
        plan = espace / "plan_tranches.json"
        plan.write_text(json.dumps({
            "schema": "hypersmart.plan_tranches_juges.v1", "debut_utc": DEBUT_DES_JUGES_8H,
            "pas_ms": PAS_DES_TRANCHES_DES_JUGES_MS, "marge_ms": MARGE_DES_JUGES_MS, "fin_des_donnees_ms": dernier,
            "source": TELECHARGEMENTS if telecharges else COFFRE,
            "tranches": [list(t) for t in tranches], "sans_carnets": True,
            "paper_read_only": True, "real_execution": False}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        passe = self.lancer(self._python("labo_deux_phases.py", self.racine, "--phase", "1", "--plan", plan,
                                         "--sortie", espace / "phase1", "--sans-carnets", "--journal", espace / "phase1.log",
                                         *(["--telechargements"] if telecharges else [])),
                            lourd=True, sortie=self.dossier / "juges" / "signaux_des_juges.txt")
        pret = passe["code"] == 0
        return {"pret": pret, "code": passe["code"], "tranches": len(tranches),
                "pourquoi": "" if pret else f"préparation incomplète (code {passe['code']}), reprise au prochain passage"}

    def _preparer_corpus(self, etat: dict[str, Any]) -> dict[str, Any]:
        preparation = etat.get("preparation")
        regles = self._regles_du_pont()
        if preparation and regles is not None and preparation.get("regles_du_pont") != regles:
            # 15/12/2026 : des tranches faites sous d'autres règles du pont ne se complètent jamais avec celles-ci.
            ancien = Path(preparation["dossier"])
            with contextlib.suppress(OSError):
                (ancien / PERIME_REGLES_DU_PONT).write_text(
                    "PÉRIMÉ : préparé sous d'autres règles du pont téléchargements -> labo.\n"
                    f"Notées : {json.dumps(preparation.get('regles_du_pont'), ensure_ascii=False)}\n"
                    f"Actuelles : {json.dumps(regles, ensure_ascii=False)}\n"
                    "Ce dossier n'est plus repris ni complété ; il reste tel quel (rien n'est effacé).\n", encoding="utf-8")
            self.dire(f"Préparation en cours faite sous d'autres règles du pont : {ancien.name} est déclaré périmé "
                      "(gardé tel quel), je recommence un corpus neuf.")
            self._journal({"action": "PREPARATION_PERIMEE", "dossier": str(ancien),
                           "regles_notees": preparation.get("regles_du_pont"), "regles": regles})
            etat["preparation"] = preparation = None
            etat["echecs_de_preparation"] = 0

        def echec(etape: str, code: int) -> dict[str, Any]:
            """Un echec de plus ; au troisieme, CE dossier est abandonne (il reste sur le disque) et le pilote patiente."""
            echecs = int(etat.get("echecs_de_preparation") or 0) + 1
            etat["echecs_de_preparation"] = echecs
            if etat.get("preparation"):
                etat["preparation"]["echecs"] = echecs
            if echecs >= ECHECS_MAX:
                etat["preparation"], etat["echecs_de_preparation"] = None, 0
                etat["preparation_abandonnee_a"] = self.horloge()
            return {"code": code, "etape": etape, "echecs": echecs}

        if not preparation:
            depuis = str((etat.get("exploration") or {}).get("depuis_utc") or "")
            # 4/12/2026 (n° 308) : fenetre glissante. La fin du coffre vient du plan que l'observateur a deja lu
            # (refait au plus toutes les 30 minutes) ; sans lui, rien ne change.
            plan_du_coffre = _lire_json(self.dossier / "plan_candidat.json")
            dernier = ((plan_du_coffre.get("couverture") or {}).get("dernier_ms")
                       if isinstance(plan_du_coffre, dict) else None)
            depuis = depuis_glissant(depuis, dernier, plancher=None if self._verdict_des_leaders().is_file()
                                     else PREMIER_JOUR_DU_JUGE_DES_LEADERS)
            fichier = self.dossier / "dossier_du_rejeu.txt"
            self.dossier.mkdir(parents=True, exist_ok=True)
            choix = self.lancer(self._python("labo_deux_phases.py", self.racine, "--dossier-du-rejeu", fichier, "--depuis-utc", depuis,
                                             "--neuf"), lourd=False, sortie=self.dossier / "juges" / "choix_du_dossier.txt")
            try:
                dossier = fichier.read_text(encoding="utf-8").strip()
            except OSError:
                dossier = ""
            if choix["code"] != 0 or not dossier:
                return echec("choix du dossier", choix["code"] or 2)
            preparation = {"dossier": dossier, "depuis_utc": depuis, "echecs": 0, "commencee_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                           **({"regles_du_pont": regles} if regles is not None else {})}
            etat["preparation"] = preparation
            self.ecrire_l_etat(etat)                 # garde avant l'etape longue : une fenetre fermee reprendra ici
        dossier, plan = Path(preparation["dossier"]), Path(preparation["dossier"]) / "plan_tranches.json"
        if not plan.exists():
            passe = self.lancer(self._commande_du_plan(preparation["depuis_utc"], plan), lourd=False,
                                sortie=self.dossier / "juges" / "plan_du_corpus.txt")
            if passe["code"] != 0 or not plan.exists():
                return echec("plan des tranches", passe["code"] or 2)
        tranches = self.lancer(self._python("labo_deux_phases.py", self.racine, "--phase", "1", "--plan", plan, "--sortie", dossier / "phase1",
                                            "--journal", dossier / "phase1.log", "--contrat-lanceur",
                                            *(["--telechargements"] if self.source_du_corpus == TELECHARGEMENTS else [])),
                               lourd=True)
        # La preparation s'est arretee d'elle-meme faute de memoire : pas un echec. Tout autre arret (PHASE_1_NON_MESURABLE :
        # source du coffre refusee, plan illisible) en est un : trois, puis le pilote patiente.
        if self._arrete_en_pause:                   # arrêtée par le pilote après une pause sans issue : idem
            self._arrete_en_pause = False
            return {**tranches, "code": PHASE_1_REPRISE_MEMOIRE,
                    "etape": "tranches (pause mémoire sans issue : reprise au prochain tour)"}
        if tranches["code"] in (3, PHASE_1_REPRISE_MEMOIRE):
            return {**tranches, "etape": "tranches (mémoire : reprise au prochain tour)"}
        if tranches["code"] == PHASE_1_ATTENTE_SOURCE:
            preparation["reessayer_apres"] = self.horloge() + DELAI_ATTENTE_SOURCE_S
            return {**tranches, "etape": "tranches à reprendre : publication CryptoHFTData en attente"}
        preparation.pop("reessayer_apres", None)
        if tranches["code"] != 0:
            return {**echec("tranches", tranches["code"]), "duree_s": tranches["duree_s"]}
        ancienne = etat.get("exploration")
        if ancienne:
            etat.setdefault("historique", []).append({cle: ancienne.get(cle) for cle in
                                                      ("du", "au", "corpus", "espace", "lots", "essais", "positifs", "meilleur", "raison")})
        etat["exploration"] = nouvelle_exploration(dossier / "phase1", dossier, plan=_lire_json(plan), depuis_utc=preparation["depuis_utc"],
                                                   source=self.source_du_corpus)
        if preparation.get("regles_du_pont") is not None:
            etat["exploration"]["regles_du_pont"] = preparation["regles_du_pont"]
        etat["preparation"], etat["echecs_de_preparation"] = None, 0
        etat.pop("preparation_abandonnee_a", None)
        return {**tranches, "etape": "corpus prêt", "corpus": str(dossier / "phase1")}

    # ---------------------------------------------------------------- un tour, puis la boucle
    def _demander_le_suivi_quotidien(self, **note: Any) -> None:
        if self.suivi_quotidien is not None and self.suivi_quotidien(self.racine):
            self.dire("Passage quotidien du labo lancé en arrière-plan (compte papier de 100 $, suivis gelés).")
            self._journal({"action": "SUIVI_QUOTIDIEN_LANCE", **note})

    def _demander_le_telechargement(self, **note: Any) -> None:
        if self.telechargement is not None and self.telechargement(self.racine):
            self.dire("Téléchargement des jours neufs lancé en arrière-plan (fills complets des comptes du labo, sans clé).")
            self._journal({"action": "TELECHARGEMENT_LANCE", **note})

    def _demander_l_envoi_github(self, **note: Any) -> None:
        if self.envoi_github is not None and self.envoi_github(self.racine):
            self.dire("Envoi des données brutes vers GitHub lancé en arrière-plan (copies du coffre et des ticks ; "
                      "les mesures et les gains du labo restent sur le PC).")
            self._journal({"action": "ENVOI_GITHUB_LANCE", **note})

    def _demander_la_certification(self, **note: Any) -> None:
        if self.certification is not None and self.certification(self.racine):
            self.dire("Passage complet du Certificateur lancé par le labo en arrière-plan (discret, sans fenêtre) : "
                      "rattrapage, scellement, catalogue ; l'envoi vers GitHub suit un passage réussi.")
            self._journal({"action": "CERTIFICATION_LANCEE", **note})

    def _demander_le_tout_cryptohftdata(self, **note: Any) -> None:
        if self.tout_cryptohftdata is not None and self.tout_cryptohftdata(self.racine):
            self.dire("CryptoHFTData complet lancé en arrière-plan pour ce qui manque au labo (le travail de "
                      "TELECHARGER_TOUT_CRYPTOHFTDATA : téléchargement avec la clé du compte gratuit, lue par le "
                      "téléchargeur seul, puis certification EXTERNE ; sans fenêtre).")
            self._journal({"action": "TOUT_CRYPTOHFTDATA_LANCE", **note})

    def un_tour(self) -> dict[str, Any]:
        self._demander_le_suivi_quotidien()
        if self.menage is not None:
            fait = self.menage(self.racine)
            if fait:
                self.dire(fait)
                self._journal({"action": "MENAGE", "bilan": fait})
        self._demander_le_telechargement()
        self._demander_l_envoi_github()
        self._demander_la_certification()
        self._demander_le_tout_cryptohftdata()
        etat = self.lire_l_etat()
        contexte = self.observer(etat)
        action = prochaine_action(etat, contexte)
        self._bilan(etat, action, contexte)          # dit ce qu'il va faire AVANT de le faire : un lot dure vingt minutes
        self._en_cours, self._pause, self._arrete_en_pause = (etat, action, contexte), None, False
        if action["action"] == "ATTENDRE":
            if action["pourquoi"] != self._attente:
                self._attente = action["pourquoi"]
                self.dire(f"J'attends : {action['pourquoi']}.")
                self._journal({"action": "ATTENDRE", "pourquoi": action["pourquoi"]})
            if not (self.dossier / ETAT).exists():
                self.ecrire_l_etat(etat)
            return action
        self._attente = None
        self.dire(_en_ce_moment(etat, action))
        if action["action"] == "EXPLORER":
            if action.get("pivot_train"):
                etat["exploration"]["pivot_train"] = "en_cours"
                self.ecrire_l_etat(etat)
                resultat = self._explorer(etat, pivot_train=True)
                etat["exploration"]["pivot_train"] = "termine"
            else:
                resultat = self._explorer(etat)
        elif action["action"] == "JUGER_EN_AVANT":
            resultat = self._juger_en_avant(etat, contexte)
        elif action["action"] == "BANC_DES_HYPOTHESES":
            resultat = self._banc(etat)
        else:
            resultat = self._preparer_corpus(etat)
        self.ecrire_l_etat(etat)
        self._journal({"action": action["action"], "pourquoi": action.get("pourquoi"), "resultat": resultat})
        action = {**action, "code": resultat.get("code")}
        self._bilan(etat, prochaine_action(etat, contexte), contexte)
        expl = etat.get("exploration") or {}
        if action["action"] == "EXPLORER":
            self.dire(">>> " + meilleure_strategie.phrase({"essais": int(expl.get("essais") or 0), "comptes": int(expl.get("comptes") or 0),
                                                            "positifs": int(expl.get("positifs") or 0), "meilleur": expl.get("meilleur")}))
            if not expl.get("ouverte"):
                self.dire(f"Recherche fermée sur ce corpus : {expl.get('raison')}.")
        return action

    def tourner(self, *, dormir: Callable[[float], None] = time.sleep, tours_max: int | None = None) -> int:
        tours = erreurs = 0
        while tours_max is None or tours < tours_max:
            demande = self.dossier / ARRET
            if demande.exists():
                self.dire("Arrêt demandé (ARRET.txt) : je m'arrête ici. Tout ce qui est fait est gardé.")
                with contextlib.suppress(OSError):
                    demande.replace(self.dossier / "ARRET.pris_en_compte.txt")
                return 0
            tours += 1
            try:
                action = self.un_tour()
            except Exception as erreur:  # noqa: BLE001 - le labo tourne des jours sans personne : noter, attendre, reprendre
                erreurs += 1
                with contextlib.suppress(OSError):
                    self._journal({"action": "ERREUR_DU_PILOTE", "erreur": f"{type(erreur).__name__}: {erreur}",
                                   "trace": traceback.format_exc()[-2000:], "de_suite": erreurs})
                if erreurs >= ERREURS_MAX:
                    self.dire(f"{ERREURS_MAX} erreurs de suite ({type(erreur).__name__}) : je m'arrête, le détail est au journal.")
                    return 5
                self.dire(f"Erreur imprévue ({type(erreur).__name__}) : notée au journal ; je reprends dans "
                          f"{ATTENTE_APRES_ERREUR_S / 60:.0f} min.")
                dormir(ATTENTE_APRES_ERREUR_S)
                continue
            erreurs = 0
            # Une attente, ou une action en echec (hors « 3 » : preparation interrompue par la memoire, reprise au tour suivant).
            if action["action"] == "ATTENDRE" or action.get("code") not in (None, 0, 3):
                dormir(ATTENTE_S)
        return 0


def lancer_le_suivi_quotidien(racine: Path) -> bool:
    """Demande au passage quotidien du labo de partir s'il est du (sa regle : au plus une fois par 20 heures, un seul a
    la fois, en arriere-plan et en priorite basse). Vrai s'il vient d'etre lance. Une erreur ici n'arrete pas le pilote."""
    try:
        import suivi_quotidien_labo

        return bool(suivi_quotidien_labo.lancer_si_du(Path(racine)))
    except Exception as erreur:  # noqa: BLE001 - le suivi quotidien est un service rendu, jamais une raison d'arreter la recherche
        # 11/12/2026 : dit a l'ecran, sinon le compte papier cesserait d'etre suivi sans que personne le voie.
        print(f"[{time.strftime('%H:%M:%S')}] Le suivi quotidien n'a pas pu partir ({type(erreur).__name__}: {erreur}) : "
              "la recherche continue, il sera retente au prochain tour.", flush=True)
        return False


def lancer_le_menage(racine: Path) -> str | None:
    """Le ménage du labo s'il est dû (sa règle : au plus une fois par 20 heures, 25 Go au plus). Rend la phrase à dire.
    Une panne ici n'arrête jamais la recherche, mais elle est dite à l'écran."""
    try:
        import labo_menage

        return labo_menage.faire_le_menage_si_du(Path(racine))
    except Exception as erreur:  # noqa: BLE001 - le ménage est un service rendu, jamais une raison d'arrêter la recherche
        print(f"[{time.strftime('%H:%M:%S')}] Le ménage du labo n'a pas pu se faire ({type(erreur).__name__}: {erreur}) : "
              "la recherche continue, il sera retenté au prochain tour.", flush=True)
        return None


def lancer_les_telechargements(racine: Path) -> bool:
    """Le téléchargement des jours neufs s'il est dû (au plus toutes les 6 heures, en arrière-plan). Vrai s'il vient de
    partir. Une panne ici n'arrête jamais la recherche, mais elle est dite à l'écran."""
    try:
        import plan_jours_telecharges

        return bool(plan_jours_telecharges.telecharger_si_du(Path(racine)))
    except Exception as erreur:  # noqa: BLE001 - un service rendu, jamais une raison d'arrêter la recherche
        print(f"[{time.strftime('%H:%M:%S')}] Le téléchargement des jours neufs n'a pas pu partir ({type(erreur).__name__}: "
              f"{erreur}) : la recherche continue, il sera retenté au prochain tour.", flush=True)
        return False


def lancer_l_envoi_github(racine: Path) -> bool:
    """L'envoi des données brutes vers GitHub s'il est dû (au plus toutes les 6 heures, en arrière-plan, jamais pendant une
    poussée ni en double). Vrai s'il vient de partir. Une panne ici n'arrête jamais la recherche, mais elle est dite."""
    racine = Path(racine).resolve()
    if racine != RACINE.resolve():
        print(f"[{time.strftime('%H:%M:%S')}] Envoi vers GitHub refusé : seule la racine canonique du dépôt est autorisée ",
              f"({racine}).", flush=True)
        return False
    try:
        import labo_envoi_github

        return bool(labo_envoi_github.envoyer_si_du(racine))
    except Exception as erreur:  # noqa: BLE001 - un service rendu, jamais une raison d'arrêter la recherche
        print(f"[{time.strftime('%H:%M:%S')}] L'envoi vers GitHub n'a pas pu partir ({type(erreur).__name__}: {erreur}) : "
              "la recherche continue, il sera retenté au prochain tour.", flush=True)
        return False


def lancer_la_certification(racine: Path) -> bool:
    """Le passage complet du Certificateur s'il est dû (au plus toutes les 6 heures, détaché, discret ; jamais deux, jamais
    pendant une poussée, reporté si la mémoire manque). Vrai s'il vient de partir. Une panne ici n'arrête jamais la
    recherche, mais elle est dite à l'écran."""
    try:
        import coffre_a_jour_automatique

        return bool(coffre_a_jour_automatique.certifier_si_du(Path(racine)))
    except Exception as erreur:  # noqa: BLE001 - un service rendu, jamais une raison d'arrêter la recherche
        print(f"[{time.strftime('%H:%M:%S')}] Le passage du Certificateur n'a pas pu partir ({type(erreur).__name__}: "
              f"{erreur}) : la recherche continue, il sera retenté au prochain tour.", flush=True)
        return False


def lancer_le_tout_cryptohftdata(racine: Path) -> bool:
    """Le travail de TELECHARGER_TOUT_CRYPTOHFTDATA.cmd s'il y a un besoin (au plus toutes les 6 heures, détaché, sans
    fenêtre ; jamais deux, jamais pendant le Certificateur ni une poussée). Vrai s'il vient de partir. Une panne ici
    n'arrête jamais la recherche, mais elle est dite à l'écran."""
    try:
        import cryptohftdata_au_besoin

        return bool(cryptohftdata_au_besoin.lancer_si_besoin(Path(racine)))
    except Exception as erreur:  # noqa: BLE001 - un service rendu, jamais une raison d'arrêter la recherche
        print(f"[{time.strftime('%H:%M:%S')}] CryptoHFTData (en cas de besoin) n'a pas pu partir "
              f"({type(erreur).__name__}: {erreur}) : la recherche continue, il sera retenté au prochain tour.", flush=True)
        return False


lire_les_essais_ = lire_les_essais
lire_le_jugement_ = lire_le_jugement


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Le pilote du labo : il cherche, juge et dit ou il en est, seul. PAPER, lecture seule.")
    ap.add_argument("racine", nargs="?", type=Path, default=RACINE)
    ap.add_argument("--etat", action="store_true", help="dit ou il en est et ce qu'il ferait, sans rien lancer")
    ap.add_argument("--une-passe", action="store_true", help="fait un seul tour puis s'arrete")
    a = ap.parse_args(argv)
    # 14/12/2026 : corpus depuis les TÉLÉCHARGEMENTS (coffre figé). Preuves du 25/11 12 h avant la bascule : fills SQD
    # identiques à ceux du coffre (74 103/74 103, 0 écart) et 93 369 de plus ; carnets identiques au même instant
    # (milieu, fourchette, capacité) ; 345 des 346 métaordres copiables du coffre retrouvés, 20 324 au total.
    pilote = Pilote(a.racine, titrer=None if a.etat else meilleure_strategie._titrer,
                    suivi_quotidien=None if a.etat else lancer_le_suivi_quotidien,
                    menage=None if a.etat else lancer_le_menage,
                    telechargement=None if a.etat else lancer_les_telechargements,
                    source_du_corpus=TELECHARGEMENTS,
                    envoi_github=None if a.etat else lancer_l_envoi_github,
                    certification=None if a.etat else lancer_la_certification,
                    tout_cryptohftdata=None if a.etat else lancer_le_tout_cryptohftdata)
    if a.etat:
        etat = pilote.lire_l_etat()
        contexte = pilote.observer(etat)
        print(bilan_en_clair(etat, prochaine_action(etat, contexte), heure=pilote.heure(), contexte=contexte,
                             candidats=pilote.candidats(pilote.racine), mesures=mesures_hors_moteur(pilote.racine),
                             appris=ce_que_le_cerveau_a_appris(pilote.racine)))
        return 0
    verrou = Verrou(pilote.racine)
    if not verrou.prendre():
        print("Le labo autonome tourne déjà dans une autre fenêtre : je n'en lance pas un second.")
        return 4
    print("=== LABO AUTONOME - PAPER / LECTURE SEULE - aucun ordre, aucune clé ===", flush=True)
    print(f"    Où il en est, en clair : {pilote.dossier / BILAN}", flush=True)
    print("    Fermer cette fenêtre l'arrête ; tout ce qui est fait est gardé. Les collecteurs passent d'abord.", flush=True)
    try:
        return pilote.tourner(tours_max=1 if a.une_passe else None)
    except KeyboardInterrupt:
        print("\nArrêt demandé au clavier. Tout ce qui est fait est gardé.", flush=True)
        return 130
    finally:
        with contextlib.suppress(OSError):
            verrou.fichier.unlink()


if __name__ == "__main__":
    raise SystemExit(main())
