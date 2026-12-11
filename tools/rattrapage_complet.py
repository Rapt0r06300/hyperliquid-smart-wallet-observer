#!/usr/bin/env python3
"""LE RATTRAPAGE COMPLET, EN UNE SEULE COMMANDE, VISIBLE, ET QUI NE SE FAIT PAS TUER.

CE QU'IL REMPLACE
-----------------
Le 15/11, le rattrapage se lancait a la main, passe par passe. Deux passes ont tourne EN PARALLELE
(funding profond + bougies journalieres) et **le systeme les a tuees toutes les deux pour manque de
memoire** apres avoir servi 2 coins sur 261. Il n'y avait ni ordre, ni budget commun, ni garde
memoire, ni etat partage : juste deux commandes lancees cote a cote en esperant que ca tienne.

CE QU'IL FAIT, ET POURQUOI DANS CET ORDRE
-----------------------------------------
1. il MESURE ce qui manque, tache par tache, depuis l'etat des collecteurs (aucune requete) ;
2. il CLASSE par jours-coins gagnes par seconde de requete — ce qui fait passer le pas journalier
   (une requete rend toute l'histoire d'un coin) devant le funding (20,8 jours par requete), et
   respecte la precedence : un funding sans prix en face ne mesure RIEN ;
3. il execute **UNE tache a la fois** (`rattrapage_plan.concurrence()` rend 1, toujours) ;
4. il surveille la memoire entre chaque ligne de sortie et **s'arrete proprement** si elle devient
   critique, au lieu d'attendre que l'OS le tue ;
5. il AFFICHE tout : le plan, l'ETA, une ligne par coin, le bilan. « Pas de cmd muet. »

CE QU'IL REFUSE
---------------
* **tourner deux fois en meme temps** : un verrou de PID. Deux rattrapages concurrents, c'est
  exactement la memoire qui a saute, et deux ecrivains sur le meme etat ;
* **inventer un avancement** : l'avancement se lit de l'etat ECRIT par les passes, jamais d'une
  estimation de ce qu'elles auraient du faire ;
* **continuer apres un arret memoire** : on rend la main, on le DIT, et la passe suivante reprend
  ou celle-ci s'est arretee (l'etat est sauve apres chaque page).

PAPER / LECTURE SEULE. Les seules requetes sont les endpoints publics `candleSnapshot` et
`fundingHistory`. Aucun ordre, aucune cle, aucune signature.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hl_observer.ops import remplacement_patient

RACINE = Path(__file__).resolve().parents[1]

#: 5/12/2026, Florent : « le certificateur doit faire une passe entière et s'arrêter. Pas de boucles. Sans rien oublier ».
#: Appelé par le Certificateur avec --jusqu-au-bout, le rattrapage n'est plus coupé après 40 minutes : chaque tâche va
#: jusqu'à sa propre fin (données complètes jusqu'à maintenant, profondeur atteinte, ou limite de la source dite telle
#: quelle). Ce plafond d'une semaine n'est qu'un garde-fou contre une panne ; chaque tâche ne tourne qu'UNE fois.
JUSQU_AU_BOUT_S = 7 * 24 * 3600.0


#: 6/12/2026 (Florent : « Oui fait tout », sur la proposition : 380 690 heures de carnets à chercher sans compte, au
#: rythme permis, prendraient des jours) : les carnets ont une PART FIXE de 2 h par passage ; la suite reprend au passage
#: suivant, là où celui-ci s'arrête (état sauvé après chaque heure). Le reste du rattrapage va jusqu'au bout.
CARNETS_PAR_PASSE_S = 2 * 3600.0


def budget_des_carnets(part_s: float) -> float:
    return min(float(part_s), CARNETS_PAR_PASSE_S)


def budgets_du_passage(budget_s: float, *, jusqu_au_bout: bool) -> tuple[float, float]:
    """(budget de tout le passage, budget des bougies du comptant) en secondes."""
    if jusqu_au_bout:
        return JUSQU_AU_BOUT_S, JUSQU_AU_BOUT_S
    return float(budget_s), 600.0
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "src"))
sys.path.insert(0, str(RACINE / "tools"))

ETAT_SORTIE = Path("runtime") / "data" / "rattrapage_etat.json"
AUDIT_COFFRE = Path("runtime") / "data" / "rattrapage_audit_coffre.json"
PROGRESSION_LIVE = Path("runtime") / "data" / "rattrapage_progression.json"
VERROU = Path("runtime") / "data" / "rattrapage_complet.lock"
SCHEMA = "hypersmart.rattrapage_complet.v1"
SCHEMA_PROGRESSION_LIVE = "hypersmart.rattrapage_progression.v1"
#: Au-dela, un verrou est considere comme le reste d'un passage tue (le PC coupe les runs longs).
VERROU_PERIME_S = 6 * 3600.0


def _flux_utf8() -> None:
    for flux in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            flux.reconfigure(encoding="utf-8", errors="replace")


def _pid_vivant(pid: int) -> bool:
    """Delegue au verrou partage (voir ``hl_observer.ops.verrou_pid``)."""
    from hl_observer.ops import verrou_pid as VP
    return VP.pid_vivant(pid)


def prendre_le_verrou(root: Path) -> tuple[bool, str]:
    """``(obtenu, explication)``. Un verrou vivant interdit un second rattrapage.

    16/11 — le CORPS de ce verrou vit maintenant dans ``hl_observer.ops.verrou_pid``, parce que le
    scelleur du coffre a besoin du meme : depuis que ce passage scelle lui-meme a la fin, deux
    scellages pouvaient ecrire le meme registre. Un seul verrou, deux outils.
    """
    from hl_observer.ops import verrou_pid as VP
    return VP.prendre(root / VERROU, perime_s=VERROU_PERIME_S, quoi="un rattrapage")


def rendre_le_verrou(root: Path) -> None:
    from hl_observer.ops import verrou_pid as VP
    VP.rendre(root / VERROU)


def charger_etat_collecteurs(root: Path) -> dict[str, dict[str, Any]]:
    from backfill_candles_vaults import ETAT, SCHEMA_ETAT
    try:
        brut = json.loads((root / ETAT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if brut.get("_schema") != SCHEMA_ETAT:
        return {}
    series = brut.get("intervalles")
    return series if isinstance(series, dict) else {}


def coins_du_livre(root: Path) -> list[str]:
    from backfill_candles_vaults import charger_univers, coins_suivis, filtrer_abonnables
    coins, _inconnus = filtrer_abonnables(coins_suivis(root), charger_univers(root))
    return list(coins)


def ecrire_avancement(root: Path, **champs: Any) -> None:
    """Etat lisible par le certificateur et l'ecran de suivi. Ecriture atomique, jamais bloquante."""
    chemin = root / ETAT_SORTIE
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_name(f"{chemin.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps({"_schema": SCHEMA, "maj_ms": int(time.time() * 1000), **champs},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        remplacement_patient.remplacer(tmp, chemin)
    except OSError as exc:
        print(f"[rattrapage] avancement non ecrit ({exc})", flush=True)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)


def ecrire_progression_live(root: Path, **champs: Any) -> None:
    """Expose un battement lisible par SUIVI_COFFRE, sans toucher au statut du certificateur."""
    chemin = Path(root) / PROGRESSION_LIVE
    temporaire: Path | None = None
    try:
        chemin.parent.mkdir(parents=True, exist_ok=True)
        if chemin.is_symlink():
            raise OSError("le fichier de progression est un lien symbolique")
        contenu = json.dumps({
            "schema": SCHEMA_PROGRESSION_LIVE,
            "pid": os.getpid(),
            "updated_ms": int(time.time() * 1000),
            **champs,
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with tempfile.NamedTemporaryFile(mode="wb", dir=chemin.parent,
                                         prefix=chemin.name + ".", suffix=".tmp", delete=False) as flux:
            temporaire = Path(flux.name)
            flux.write(contenu)
            flux.flush()
            os.fsync(flux.fileno())
        remplacement_patient.remplacer(temporaire, chemin)
    except OSError as exc:
        print(f"[rattrapage] progression SUIVI_COFFRE non publiée ({type(exc).__name__})", flush=True)
    finally:
        if temporaire is not None:
            with contextlib.suppress(OSError):
                temporaire.unlink(missing_ok=True)


class ProgressionRattrapage:
    """Maintient un état vivant pendant les phases de rattrapage sans sortie fréquente."""

    def __init__(self, root: Path, *, intervalle_s: float = 1.0) -> None:
        if intervalle_s <= 0:
            raise ValueError("intervalle_s doit être strictement positif")
        self.root = Path(root)
        self.intervalle_s = float(intervalle_s)
        self._champs: dict[str, Any] = {}
        self._verrou = threading.Lock()
        self._arret = threading.Event()
        self._thread: threading.Thread | None = None
        self._demarre = False
        self._termine = False
        self._derniere_ecriture = time.monotonic()

    def demarrer(self, **champs: Any) -> None:
        with self._verrou:
            if self._demarre:
                raise RuntimeError("la progression du rattrapage est déjà démarrée")
            self._champs = {**champs, "active": True}
            self._demarre = True
            ecrire_progression_live(self.root, **self._champs)
        self._thread = threading.Thread(target=self._battre, name="rattrapage-phase-heartbeat", daemon=True)
        self._thread.start()

    def mettre_a_jour(self, **champs: Any) -> None:
        # 6/12/2026 (« Un code plus intelligent et plus rapide ») : 2 écritures disque FORCÉES par tâche de réparation
        # (3 millions sur un plan de 1,5 million) pour un affichage que le battement republie déjà chaque seconde. Une
        # mise à jour change la mémoire ; seul un changement d'étape (stage, sous_etape) s'écrit tout de suite.
        # 6/12/2026, MESURÉ en passe réelle : la sous-étape ALTERNE à chaque tâche (TACHE_RATTRAPAGE, TACHE_TERMINEE) —
        # « écrire à chaque changement de sous-étape » faisait encore 2 écritures forcées par tâche (59 tâches/s, ~7 h).
        # Tout de suite au changement d'ÉTAPE ; sinon au plus une écriture par intervalle ; le battement fait le reste.
        with self._verrou:
            if not self._demarre or self._termine:
                return
            etape = "stage" in champs and champs["stage"] != self._champs.get("stage")
            self._champs.update(champs)
            self._champs["active"] = True
            if etape or time.monotonic() - self._derniere_ecriture >= self.intervalle_s:
                ecrire_progression_live(self.root, **self._champs)
                self._derniere_ecriture = time.monotonic()

    def _battre(self) -> None:
        while not self._arret.wait(self.intervalle_s):
            with self._verrou:
                if self._termine:
                    return
                self._champs["active"] = True
                ecrire_progression_live(self.root, **self._champs)

    def terminer(self, **champs: Any) -> None:
        self._arret.set()
        if self._thread is not None:
            self._thread.join(timeout=max(2.0, self.intervalle_s + 1.0))
        with self._verrou:
            if not self._demarre or self._termine:
                return
            self._champs.update(champs)
            self._champs["active"] = False
            self._termine = True
            ecrire_progression_live(self.root, **self._champs)


def commande_pour(tache_nom: str, serie: str, *, root: Path, budget_s: float,
                  profondeur_jours: float) -> list[str]:
    """La commande exacte d'une tache. Une seule source de verite pour ce qui est lance."""
    outil = str(RACINE / "tools" / "backfill_candles_vaults.py")
    base = [sys.executable, "-X", "utf8", outil, "--root", str(root)]
    if serie == "funding":
        return [*base, "--seulement-funding", "--budget-funding-s", f"{budget_s:.0f}",
                "--profondeur-jours", f"{profondeur_jours:.0f}"]
    return [*base, "--intervalles", serie, "--sans-funding", "--budget-s", f"{budget_s:.0f}"]


#: Respirations successives avant de renoncer a une tache sous pression memoire : 30 s, 1 min,
#: 2 min, 4 min, 8 min — 15,5 min de patience au total. Respirer coute du TEMPS (le budget du
#: passage), jamais une page, jamais un coin, jamais un jour de profondeur.
#:
#: 16/11/2026 — POURQUOI PLUS QU'UNE SEULE ATTENTE DE 30 s. L'ancienne regle etait : une respiration
#: de 30 s, et si la RAM est encore rouge, on tue la tache. A 20:20 la machine avait 2,96 Go libres
#: (9 %) a cause de charges EXTERIEURES ; 30 s n'y ont rien change, et la passe funding est morte
#: avec 17 458 jours-coins encore a creuser.
PATIENCE_MEMOIRE_S: tuple[float, ...] = (30.0, 60.0, 120.0, 240.0, 480.0)

#: Actions possibles sous pression. On ne « degrade » jamais la donnee : on ralentit, on attend,
#: ou on rend la main a la tache suivante — ce qui est deja ecrit reste ecrit.
#: Nombre de taches rendues D'AFFILEE pour la memoire avant d'arreter tout le passage. Une seule
#: tache lourde qui rend la main ne doit pas priver les suivantes, souvent bien plus legeres.
ARRETS_MEMOIRE_AVANT_ABANDON = 2

CONTINUER = "CONTINUER"
RESPIRER = "RESPIRER"
RENDRE_LA_MAIN = "RENDRE_LA_MAIN"


def decider_sous_pression(*, niveau: str, arbre_octets: int, dispo_octets: int,
                          total_octets: int, respirations_faites: int) -> dict[str, Any]:
    """Quoi faire quand la memoire se tend : continuer, respirer, ou rendre la main.

    DEUX REGLES, et la premiere est celle qui manquait.

    1. **Arreter notre tache ne sert a rien si ce n'est pas nous.** La passe funding ecrit chaque
       page sur le disque et ne garde qu'une page en memoire : mesure du 16/11, l'arbre de
       processus d'Alina tenait 0,02 Go sur 24,04 Go utilises. Le gouverneur a vu 2,96 Go libres
       et le rattrapage a tue sa propre tache la plus sage, liberant environ un millieme du
       probleme. Quand le coupable est EXTERIEUR, on continue a travailler : c'est la seule
       decision qui ne detruit rien.

    2. **On retrecit la puissance, jamais les donnees.** Respirer ne coute que du temps. Et
       pendant que le parent respire, le tuyau de sortie de l'enfant se remplit : l'enfant se
       bloque de lui-meme sur un `print`, ENTRE deux pages, apres avoir ecrit et sauve son etat.
       Le ralentissement est donc gratuit en integrite.

    Aucune action n'est jamais prise sur un processus tiers : Alina ne touche que ce qu'elle a
    lance. Si Salad ou le navigateur saturent la machine, c'est a l'operateur de trancher.
    """
    from hl_observer.ops import budget_ram as BR

    if str(niveau).upper() != BR.ROUGE:
        return {"action": CONTINUER, "attente_s": 0.0, "coupable": None,
                "raison": f"memoire {niveau} : rien a faire"}
    faute = BR.coupable_de_la_pression(arbre_octets=arbre_octets, dispo_octets=dispo_octets,
                                       total_octets=total_octets)
    reste = len(PATIENCE_MEMOIRE_S) - max(0, int(respirations_faites))
    if reste > 0:
        attente = PATIENCE_MEMOIRE_S[max(0, int(respirations_faites))]
        return {"action": RESPIRER, "attente_s": float(attente), **faute,
                "raison": (f"RAM rouge ({faute['utilisee_go']} Go utilises, dont "
                           f"{faute['arbre_go']} Go a nous) : respiration {int(respirations_faites) + 1}"
                           f"/{len(PATIENCE_MEMOIRE_S)} de {attente:.0f} s")}
    if faute["coupable"] == "NOUS":
        return {"action": RENDRE_LA_MAIN, "attente_s": 0.0, **faute,
                "raison": (f"RAM rouge et c'est NOUS ({faute['part_arbre']:.0%} de la memoire "
                           f"utilisee) : rendre la main libere vraiment quelque chose")}
    return {"action": CONTINUER, "attente_s": 0.0, **faute,
            "raison": (f"RAM rouge mais la pression est EXTERIEURE (notre arbre tient "
                       f"{faute['arbre_go']} Go sur {faute['utilisee_go']} Go utilises) : "
                       f"s'arreter ne libererait rien, on continue a allure reduite")}


def executer(commande: list[str], *, root: Path, surveiller_memoire=True,
             journal: Path | None = None,
             progression_callback: Callable[[dict[str, Any]], None] | None = None,
             progression_contexte: dict[str, Any] | None = None) -> dict[str, Any]:
    """Lance UNE tache, relaie sa sortie ligne par ligne, et s'arrete si la memoire devient critique.

    S'arreter soi-meme plutot que se faire tuer n'est pas un detail : un processus tue par l'OS ne
    ferme pas son etat proprement, et c'est ce qui est arrive aux deux passes du 15/11. Ici l'etat
    est deja sauve apres chaque page, et l'arret est ANNONCE.
    """
    from hl_observer.ops import budget_ram as BR

    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1"}
    debut = time.time()
    lignes_vues = 0
    arret_memoire = None
    respirations = 0
    attentes_memoire_s = 0.0
    memoire_exterieure_toleree = 0
    consommateurs_dits = False
    sortie_journal = None
    if journal is not None:
        journal.parent.mkdir(parents=True, exist_ok=True)
        sortie_journal = journal.open("a", encoding="utf-8", errors="replace")
    # LE JOURNAL EST DEJA OUVERT QUAND ON LANCE LE PROCESSUS (20/11/2026). Son `close()` vit
    # dans le `finally` plus bas, mais celui-ci ne couvre PAS la creation du processus : si
    # `Popen` leve -- commande absente, ou machine saturee ou Windows ne parvient plus a CREER
    # un processus -- la fonction sortait en laissant le descripteur a la merci du ramasse-
    # miettes. Observe en vrai ce jour-la, pendant le certificateur :
    #
    #     rattrapage_complet.py:466: ResourceWarning: unclosed file <_io.TextIOWrapper name=5>
    #
    # Sous Windows un descripteur qui traine maintient un VERROU sur le journal, et la tache
    # suivante ne peut plus y ecrire. On ferme donc avant de propager, sans rien avaler.
    try:
        proc = subprocess.Popen(commande, cwd=str(root), env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", bufsize=1)
    except BaseException:
        if sortie_journal is not None:
            sortie_journal.close()
        raise
    arret_battement = threading.Event()
    battement_indisponible = threading.Event()
    verrou_battement = threading.Lock()
    progression_tache: dict[str, int] = {
        "lignes_sortie": 0, "derniere_sortie_ms": int(time.time() * 1000),
    }

    def publier_battement(actif: bool) -> None:
        if progression_callback is None or battement_indisponible.is_set():
            return
        with verrou_battement:
            mesures = dict(progression_tache)
        evenement = {
            **(progression_contexte or {}), **mesures,
            "active": actif,
            "stage": "TACHE_RATTRAPAGE" if actif else "TACHE_TERMINEE",
            "pid_tache": proc.pid,
            "code": proc.poll(),
        }
        try:
            progression_callback(evenement)
        except Exception as exc:  # noqa: BLE001 — le tableau de bord ne doit jamais interrompre la collecte
            battement_indisponible.set()
            print(f"[rattrapage] battement SUIVI_COFFRE indisponible ({type(exc).__name__})",
                  flush=True)

    def battre() -> None:
        dernier_message_console = time.monotonic()
        while not arret_battement.wait(1.0):
            actif = proc.poll() is None
            publier_battement(actif)
            maintenant = time.monotonic()
            if actif and maintenant - dernier_message_console >= 15.0:
                with verrou_battement:
                    lignes = progression_tache["lignes_sortie"]
                    dernier_octet = progression_tache["derniere_sortie_ms"]
                silence = max(0, int(time.time() * 1000 - dernier_octet) // 1000)
                tache = (progression_contexte or {}).get("tache", "tâche")
                print(f"[rattrapage] toujours actif : {tache} | {lignes} ligne(s) reçue(s) | "
                      f"aucune nouvelle sortie depuis {silence} s", flush=True)
                dernier_message_console = maintenant
            if not actif:
                break

    if progression_callback is not None:
        publier_battement(True)
        thread_battement = threading.Thread(target=battre, name="rattrapage-heartbeat", daemon=True)
        thread_battement.start()
    else:
        thread_battement = None
    try:
        for ligne in proc.stdout or ():
            texte = ligne.rstrip("\n")
            print(f"  {texte}", flush=True)
            if sortie_journal is not None:
                sortie_journal.write(texte + "\n")
                sortie_journal.flush()
            lignes_vues += 1
            with verrou_battement:
                progression_tache["lignes_sortie"] = lignes_vues
                progression_tache["derniere_sortie_ms"] = int(time.time() * 1000)
            if not surveiller_memoire or lignes_vues % 5:
                continue
            dispo = BR.memoire_disponible_octets()
            total = BR.memoire_totale_octets()
            niveau = BR.niveau_pression(dispo_octets=dispo, total_octets=total)
            if niveau != BR.ROUGE:
                if respirations and niveau == BR.VERT:
                    print("  [rattrapage] la memoire a respire : on repart a pleine allure.",
                          flush=True)
                    respirations = 0
                continue
            verdict = decider_sous_pression(
                niveau=niveau, arbre_octets=BR.memoire_de_l_arbre_octets(),
                dispo_octets=dispo, total_octets=total, respirations_faites=respirations)
            print(f"  [rattrapage] {verdict['raison']}", flush=True)
            if verdict["coupable"] == "EXTERIEUR" and not consommateurs_dits:
                consommateurs_dits = True
                gros = ", ".join(f"{c['nom']} {c['go']} Go" for c in BR.plus_gros_consommateurs(4))
                print(f"  [rattrapage] ce qui tient la RAM : {gros}", flush=True)
                print("  [rattrapage] Alina ne touche AUCUN de ces processus : elle n'agit que sur "
                      "ce qu'elle a lance. A vous de decider si l'un doit ceder.", flush=True)
            if verdict["action"] == RESPIRER:
                respirations += 1
                attentes_memoire_s += verdict["attente_s"]
                # Pendant cette attente, le tuyau de sortie de l'enfant se remplit : il se bloque
                # tout seul sur un `print`, ENTRE deux pages deja ecrites et deja sauvees.
                BR.attendre_que_ca_respire(limite_s=verdict["attente_s"])
                continue
            if verdict["action"] == RENDRE_LA_MAIN:
                arret_memoire = verdict["raison"]
                print("[rattrapage] ARRET VOLONTAIRE : c'est bien NOTRE arbre qui sature. "
                      "L'etat est sauve apres chaque page, la tache reprend au passage suivant.",
                      flush=True)
                proc.terminate()
                break
            # CONTINUER sous pression exterieure : on reste au travail, l'enfant est deja ralenti
            # par la lecture plus lente de sa sortie. Rien n'est degrade, seulement retarde.
            memoire_exterieure_toleree += 1
    finally:
        with contextlib.suppress(Exception):
            code = proc.wait(timeout=120)
        if proc.poll() is None:
            proc.kill()
            code = proc.wait()
        code = proc.returncode
        arret_battement.set()
        if thread_battement is not None:
            thread_battement.join(timeout=2.0)
        publier_battement(False)
        if sortie_journal is not None:
            sortie_journal.close()
    return {"code": code, "duree_s": time.time() - debut, "lignes": lignes_vues,
            "arret_memoire": arret_memoire,
            # Ce qu'a coute la pression memoire, en TEMPS et jamais en donnees.
            "respirations": respirations,
            "attentes_memoire_s": round(attentes_memoire_s, 1),
            "memoire_exterieure_toleree": memoire_exterieure_toleree}


def decider_scellement(faits: list[dict[str, Any]], *, sans_scellement: bool,
                       interrompu: bool = False,
                       appele_par_certificateur: bool = False) -> tuple[bool, str]:
    """Le rattrapage conserve les données sur disque; le Certificateur reste un geste manuel."""
    if appele_par_certificateur:
        return False, ("les données récupérées restent dans runtime/data ; le Certificateur Coffre Fort, "
                       "déjà lancé manuellement, reprend avec son étape de scellement après ce rattrapage.")
    if interrompu:
        return False, ("Ctrl+C : aucune certification automatique. Les données restent sur disque ; "
                       "double-clique sur « Certificateur Coffre Fort.cmd » quand tu le souhaites.")
    if sans_scellement:
        return False, ("--sans-scellement est conservé pour compatibilité ; la certification est "
                       "toujours manuelle via « Certificateur Coffre Fort.cmd ».")
    if not any(x.get("servie") for x in faits):
        return False, "aucune tache servie : rien de neuf a sceller"
    return False, ("rattrapage terminé ; les données restent sur disque et ne sont pas perdues. "
                   "Double-clique sur « Certificateur Coffre Fort.cmd » pour les certifier.")


def sceller_le_coffre(root: Path, *, journal: Path | None = None,
                     surveiller_memoire: bool = True) -> dict[str, Any]:
    """Effectuer explicitement une passe du Certificateur, sans programmation périodique.

    Cette fonction est conservée pour compatibilité avec les intégrations manuelles. Le rattrapage
    lui-même ne l'appelle plus : les données restent sur disque et l'utilisateur choisit quand
    double-cliquer sur ``Certificateur Coffre Fort.cmd``. La certification incrémentale reprend
    aux frontières complètes et préserve les lots déjà validés en cas d'interruption.
    """
    outil = str(RACINE / "tools" / "sceller_coffre_local.py")
    commande = [sys.executable, "-X", "utf8", outil, "--root", str(root)]
    return executer(commande, root=root, journal=journal,
                    surveiller_memoire=surveiller_memoire)


def afficher_alignement(bilan: dict[str, Any]) -> None:
    """Ce que le coffre contient vraiment, face au curseur du rattrapage. Une ligne, ou le detail."""
    statut = bilan.get("statut")
    if statut in ("CURSEUR_ABSENT", "CURSEUR_ILLISIBLE", "COFFRE_ILLISIBLE"):
        print(f"  coffre : {statut} — le plan suit le curseur seul (rien n'est recule sur une lecture ratee)")
        return
    series = ", ".join(f"{s} {n} coins" for s, n in sorted((bilan.get("series_au_coffre") or {}).items()))
    corr = bilan.get("corrections") or []
    if bilan.get("en_attente_de_scellage"):
        print(f"  coffre : {bilan['en_attente_de_scellage']} serie(s)-coin(s) deja sur le disque, pas encore au coffre "
              f"(passage interrompu ?) : elles seront scellees a la fin, PAS redemandees")
    if not corr:
        print(f"  coffre : le curseur correspond a ce que le coffre contient ({series})")
        return
    motifs: dict[str, int] = {}
    for c in corr:
        motifs[c["motif"]] = motifs.get(c["motif"], 0) + 1
    print(f"  coffre : le curseur PROMET {len(corr)} serie(s)-coin(s) ABSENTES du coffre "
          f"({', '.join(f'{m} x{n}' for m, n in sorted(motifs.items()))}) — exemples : "
          + ", ".join(f"{c['serie']}/{c['coin']}" for c in corr[:6]))


def afficher_plan(plan: list[dict[str, Any]], *, debit: float) -> None:
    from hl_observer.ops import rattrapage_plan as RP

    print()
    print("PLAN DE RATTRAPAGE — classe par jours-coins gagnes par seconde de requete")
    print("=" * 88)
    print(f"  {'tache':<18}{'manque (j-coins)':>18}{'requetes':>10}{'cout':>10}"
          f"{'rendement':>12}")
    for ligne in plan:
        heures = ligne["cout_s"] / 3600.0
        cout = f"{heures:.1f} h" if heures >= 1.0 else f"{ligne['cout_s'] / 60:.0f} min"
        print(f"  {ligne['nom']:<18}{ligne['manque_jours_coins']:>18,.0f}"
              f"{ligne['requetes']:>10,}{cout:>10}{ligne['rendement']:>12.2f}")
    print("-" * 88)
    print(f"  TOTAL : {RP.eta_heures(plan):.1f} h de requetes au debit de {debit:.0f} u/min")
    print(f"  (le debit monte tout seul jusqu'a 600 u/min tant que la venue l'accepte : "
          f"l'ETA reel peut etre {600 / max(1.0, debit):.0f}x plus court)")
    for ligne in plan:
        print(f"    - {ligne['nom']} : {ligne['pourquoi']}")
        if ligne["depend_de"]:
            print(f"      depend de {', '.join(ligne['depend_de'])} "
                  "(un funding sans prix en face ne mesure rien)")
    print()


def _travailleurs_de_l_audit() -> int:
    """Processus de l'audit : la règle du scelleur (`scellement_parallele.travailleurs_conseilles` : 6 au plus, 6 Go
    gardés aux collecteurs) ; module absent ou refus : 0 = un par un, comme avant."""
    try:
        import scellement_parallele as SP

        return int(SP.travailleurs_conseilles())
    except Exception:  # noqa: BLE001 - jamais bloquant : l'audit d'avant, sur un seul processus
        return 0


def auditer_coffre_complet(root: Path, *, appele_par_certificateur: bool = False) -> dict[str, Any]:
    """Mesure fraîche du dépôt, du catalogue SAFE complet et des magasins physiques."""
    from hl_observer.datasets import recensement_donnees as RD

    dernier_catalogue = 0
    dernier_projet = 0.0
    dernier_etat: dict[str, Any] = {
        "entrees_vues": 0, "fichiers_de_donnees": 0, "dossiers_vus": 0,
    }
    started_ms = int(time.time() * 1000)
    suite = "SCELLEMENT_DANS_CE_LANCEMENT" if appele_par_certificateur else "CERTIFICATION_MANUELLE_APRES_RATTRAPAGE"

    print("  [audit] Démarrage du parcours local et des magasins de données…", flush=True)
    ecrire_progression_live(root, active=True, stage="PARCOURS_PROJET", started_ms=started_ms,
                            suite=suite, entrees_vues=0, fichiers_de_donnees=0,
                            dossiers_vus=0, chemin=".")

    def progression(etat: dict[str, Any]) -> None:
        nonlocal dernier_catalogue, dernier_projet
        dernier_etat.update(etat)
        if etat.get("stage") == "PARCOURS_PROJET":
            maintenant = time.monotonic()
            if etat.get("entrees_vues") == 0 or maintenant - dernier_projet >= 2.0:
                chemin = str(etat.get("chemin") or ".")
                if len(chemin) > 100:
                    chemin = "…" + chemin[-99:]
                print(f"  [audit] dépôt local : {int(etat.get('entrees_vues') or 0):,} entrées, "
                      f"{int(etat.get('fichiers_de_donnees') or 0):,} fichiers de données, "
                      f"{int(etat.get('dossiers_vus') or 0):,} dossiers | {chemin}".replace(",", " "),
                      flush=True)
                dernier_projet = maintenant
            ecrire_progression_live(
                root, active=True, stage="PARCOURS_PROJET", started_ms=started_ms, suite=suite,
                entrees_vues=int(etat.get("entrees_vues") or 0),
                fichiers_de_donnees=int(etat.get("fichiers_de_donnees") or 0),
                fichiers_de_controle=int(etat.get("fichiers_de_controle") or 0),
                liens_symboliques_non_suivis=int(etat.get("liens_symboliques_non_suivis") or 0),
                dossiers_vus=int(etat.get("dossiers_vus") or 0),
                chemin=str(etat.get("chemin") or "."),
            )
        elif etat.get("stage") == "CATALOGUE_SAFE":
            fait = int(etat.get("partitions_faites") or 0)
            total = int(etat.get("partitions_total") or 0)
            if fait and (fait == total or fait - dernier_catalogue >= 50):
                lignes = int(etat.get("lignes_vérifiées") or 0)
                print(f"  [audit] catalogue SAFE : {fait}/{total} partitions, "
                      f"{lignes:,} lignes vérifiées".replace(",", " "), flush=True)
                dernier_catalogue = fait
            ecrire_progression_live(
                root, active=True, stage="CATALOGUE_SAFE", started_ms=started_ms, suite=suite,
                partitions_faites=fait, partitions_total=total,
                lignes_verifiees=int(etat.get("lignes_vérifiées") or 0),
            )
        elif etat.get("stage") == "PARCOURS_MAGASINS":
            print(f"  [audit] magasin {etat.get('magasin')} : "
                  f"{int(etat.get('fichiers') or 0):,} fichiers / "
                  f"{int(etat.get('dossiers') or 0):,} dossiers parcourus | "
                  f"{str(etat.get('chemin') or '')[-80:]}".replace(",", " "),
                  flush=True)
            ecrire_progression_live(
                root, active=True, stage="PARCOURS_MAGASINS", started_ms=started_ms, suite=suite,
                magasin=str(etat.get("magasin") or ""),
                fichiers=int(etat.get("fichiers") or 0), dossiers=int(etat.get("dossiers") or 0),
                chemin=str(etat.get("chemin") or ""),
            )

    try:
        # 5/12/2026 (Florent : « Fais tout ») : cet audit durait 50 min sur UN processus ; le scelleur fait le même
        # recensement en parallèle (magasins et catalogue SAFE), même résultat, même règle mémoire (collecteurs d'abord).
        # 6/12/2026 (« Le rattrapage doit être ultra rapide sans casser les données ») : mesuré, l'audit des magasins
        # prenait 24 à 27 min à CHAQUE lancement pour ce rapport, que rien ne lit (un message d'erreur du lanceur le
        # cite) ; appelé par le Certificateur, le scelleur refait le recensement complet dans le même passage : ici le
        # parcours seul (≈ 10 s, mêmes verdicts fichier par fichier). Lancé à la main : l'audit complet, comme avant.
        rapport = RD.recenser(Path(root), progress_callback=progression, travailleurs=_travailleurs_de_l_audit(),
                              audit_des_magasins=not appele_par_certificateur)
        rapport["audit_des_magasins"] = ("fait par le scelleur dans ce passage du Certificateur"
                                         if appele_par_certificateur else "fait ici")
    except BaseException:
        ecrire_progression_live(root, active=False, stage="AUDIT_INTERROMPU", started_ms=started_ms,
                                suite=suite,
                                entrees_vues=int(dernier_etat.get("entrees_vues") or 0),
                                fichiers_de_donnees=int(dernier_etat.get("fichiers_de_donnees") or 0),
                                dossiers_vus=int(dernier_etat.get("dossiers_vus") or 0))
        raise
    ecrire_progression_live(
        root, active=False, stage="AUDIT_TERMINE", started_ms=started_ms, suite=suite,
        entrees_vues=int(rapport.get("entrees_parcourues", dernier_etat.get("entrees_vues")) or 0),
        fichiers_de_donnees=int(rapport.get("fichiers_de_donnees", dernier_etat.get("fichiers_de_donnees")) or 0),
        dossiers_vus=int(rapport.get("dossiers_parcourus", dernier_etat.get("dossiers_vus")) or 0),
        cent_pour_cent_global=rapport.get("cent_pour_cent") is True,
    )
    return rapport


def ecrire_audit_coffre(root: Path, rapport: dict[str, Any]) -> dict[str, str]:
    """Conserve le recensement entier avant tout rattrapage réseau, sans écriture partielle."""
    chemin = Path(root) / AUDIT_COFFRE
    chemin.parent.mkdir(parents=True, exist_ok=True)
    contenu = json.dumps(rapport, ensure_ascii=False, indent=1).encode("utf-8")
    temporaire: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=chemin.parent, prefix=chemin.name + ".",
                                         suffix=".tmp", delete=False) as flux:
            temporaire = Path(flux.name)
            flux.write(contenu)
            flux.flush()
            os.fsync(flux.fileno())
        remplacement_patient.remplacer(temporaire, chemin)
    finally:
        if temporaire is not None:
            with contextlib.suppress(OSError):
                temporaire.unlink(missing_ok=True)
    return {"path": str(AUDIT_COFFRE).replace("\\", "/"),
            "sha256": hashlib.sha256(contenu).hexdigest()}


def resume_audit_coffre(rapport: dict[str, Any], reference: dict[str, str] | None = None) -> dict[str, Any]:
    """Résumé durable et borné du recensement : compte tous les trous, garde quelques exemples."""
    totaux = rapport.get("totaux") or {}
    listes = rapport.get("listes") or {}
    magasins = rapport.get("magasins_non_verifies") or {}
    non_resolus = {
        cle: int((totaux.get(cle) or {}).get("fichiers", 0))
        for cle in ("A_SCELLER", "A_PROUVER", "INCONNU", "EXTERNE_NON_MANIFESTE", "EN_COURS")
    }
    return {
        "schema": rapport.get("schema"),
        "genere_ms": rapport.get("genere_ms"),
        "rapport_complet": reference,
        "fichiers_zones_parcourues": rapport.get("fichiers_de_donnees"),
        "couverture_zones_parcourues_pct": rapport.get("couverture_pct"),
        "fichiers_de_controle": int(rapport.get("fichiers_de_controle", 0)),
        "octets_de_controle": int(rapport.get("octets_de_controle", 0)),
        "liens_symboliques_non_suivis": int(rapport.get("liens_symboliques_non_suivis", 0)),
        "echantillons_liens_symboliques": rapport.get("echantillons_liens_symboliques", []),
        "cent_pour_cent_global": rapport.get("cent_pour_cent") is True,
        "non_resolus": non_resolus,
        "exemples": {
            cle: [x.get("fichier") for x in listes.get(cle, [])[:5] if isinstance(x, dict)]
            for cle in ("A_SCELLER", "A_PROUVER", "INCONNU", "EXTERNE_NON_MANIFESTE")
        },
        "magasins_non_verifies": {
            chemin: {
                "statut": info.get("statut"),
                "recu_statut": info.get("recu_statut"),
                "preuve_indicative": info.get("preuve_indicative"),
            }
            for chemin, info in magasins.items() if isinstance(info, dict)
        },
        "preuves_non_relues": int(rapport.get("preuves_non_relues", 0)),
        "erreurs_parcours": int((rapport.get("erreurs_parcours") or {}).get("count", 0)),
        "erreurs_audit_magasins": int(rapport.get("erreurs_audit_magasins", 0)),
        "catalogue_safe": rapport.get("catalogue_safe"),
        "alinasync": rapport.get("alinasync"),
        "magasins_physiques": {
            chemin: {
                "statut": (info.get("inventaire_physique") or {}).get("statut"),
                "fichiers": (info.get("inventaire_physique") or {}).get("fichiers"),
                "octets": (info.get("inventaire_physique") or {}).get("octets"),
                "fichiers_donnees": (info.get("inventaire_physique") or {}).get("fichiers_donnees"),
                "liens_symboliques_non_suivis": (info.get("inventaire_physique") or {}).get(
                    "liens_symboliques_non_suivis"),
                "erreurs_parcours": (info.get("inventaire_physique") or {}).get("erreurs_parcours"),
                "réconciliation_local_index": (info.get("inventaire_physique") or {}).get(
                    "réconciliation_local_index"),
            }
            for chemin, info in magasins.items() if isinstance(info, dict)
        },
    }


def afficher_audit_coffre(rapport: dict[str, Any]) -> None:
    """Montre les trous de toutes les zones reconnues et les limites de preuve des magasins."""
    resume = resume_audit_coffre(rapport)
    print()
    print("AUDIT DU COFFRE — toutes les zones reconnues du dépôt")
    print("=" * 88)
    print(f"  {resume['fichiers_zones_parcourues']:,} fichiers parcourus ; "
          f"{resume['couverture_zones_parcourues_pct']} % des seules zones parcourues")
    if resume["fichiers_de_controle"]:
        print(f"  Métadonnées de contrôle séparées : {resume['fichiers_de_controle']:,} reçus/sidecars, "
              f"{resume['octets_de_controle']:,} octets".replace(",", " "))
    if resume["liens_symboliques_non_suivis"]:
        examples = resume["echantillons_liens_symboliques"][:3]
        detail = f" ; exemples : {', '.join(examples)}" if examples else ""
        print(f"  Scan incomplet : {resume['liens_symboliques_non_suivis']} lien(s) symbolique(s) "
              f"non suivi(s){detail}")
    print("  Couverture globale : " + ("PROUVÉE" if resume["cent_pour_cent_global"] else "NON PROUVÉE"))
    for categorie, nombre in resume["non_resolus"].items():
        if nombre:
            exemples = resume["exemples"].get(categorie) or []
            suite = f" ; exemples : {', '.join(exemples[:3])}" if exemples else ""
            print(f"  {categorie:<23} {nombre:>8,}{suite}")
    if resume["preuves_non_relues"]:
        print(f"  Preuves sans relecture des octets actuels : {resume['preuves_non_relues']:,}")
    if resume["erreurs_parcours"]:
        print(f"  Erreurs d'accès/parcours : {resume['erreurs_parcours']:,}")
    catalogue = resume.get("catalogue_safe") or {}
    print(f"  Catalogue SAFE : {catalogue.get('statut', 'NON VÉRIFIÉ')} | "
          f"{catalogue.get('partitions_vérifiées', 0):,}/{catalogue.get('partitions_déclarées', 0):,} partitions | "
          f"{catalogue.get('lignes_vérifiées', 0):,}/{catalogue.get('lignes_déclarées', '?')} entrées".replace(",", " "))
    if catalogue.get("qualité"):
        print("  Qualité du catalogue : " + ", ".join(
            f"{k} {v:,}".replace(",", " ") for k, v in catalogue["qualité"].items()))
    alinasync = resume.get("alinasync") or {}
    if alinasync:
        physical = alinasync.get("sorties_physiques") or {}
        print(f"  AlinaSync : {alinasync.get('statut')} | mode {alinasync.get('mode', 'INCONNU')} | "
              f"{physical.get('jsonl_fichiers', 0):,} JSONL / "
              f"{physical.get('preuves_fichiers', 0):,} preuves".replace(",", " "))
        gzip_seen = alinasync.get("shards_safe_gzip_physiques")
        gzip_expected = alinasync.get("shards_catalogue_certifies")
        gzip_bytes = alinasync.get("octets_safe_gzip_physiques")
        if gzip_seen is not None or gzip_expected is not None:
            seen_label = f"{gzip_seen:,}" if type(gzip_seen) is int else "INCONNU"
            expected_label = f"{gzip_expected:,}" if type(gzip_expected) is int else "INCONNU"
            bytes_label = (f"{int(gzip_bytes) / (1024 ** 3):.2f} Gio"
                           if type(gzip_bytes) is int else "taille INCONNUE")
            print(f"    Shards SAFE compressés présents : {seen_label}/{expected_label} ; "
                  f"{bytes_label}".replace(",", " "))
        proof_errors = int(physical.get("preuves_invalides", 0))
        size_errors = int(physical.get("jsonl_octets_incoherents", 0))
        hash_errors = int(physical.get("jsonl_sha_differents", 0))
        hash_io_errors = int(physical.get("jsonl_sha_erreurs", 0))
        if proof_errors:
            print(f"    {proof_errors} preuve(s) illisible(s) ou invalide(s)")
        if size_errors:
            print(f"    {size_errors} taille(s) JSONL incohérente(s) avec la preuve")
        if hash_errors or hash_io_errors:
            print(f"    SHA JSONL différents : {hash_errors} ; erreurs de relecture SHA : {hash_io_errors}")
        hash_checked = int(physical.get("jsonl_sha_verifies", 0))
        rehash_requested = physical.get("jsonl_sha_rehash_demande") is True
        print(f"    {alinasync.get('raison', 'état non détaillé')} ; SHA JSONL relus : "
              f"{hash_checked}/{physical.get('jsonl_fichiers', 0) if rehash_requested else 0}")
    for chemin, info in resume["magasins_non_verifies"].items():
        physique = resume["magasins_physiques"].get(chemin, {})
        print(f"  MAGASIN {chemin} : {info['recu_statut'] or info['statut']} | "
              f"{int(physique.get('fichiers') or 0):,} fichiers présents, "
              f"{int(physique.get('octets') or 0) / (1024 ** 3):.2f} Gio".replace(",", " "))
        local = physique.get("réconciliation_local_index") or {}
        if local:
            print(f"    LOCAL_INDEX : {local.get('statut')} | "
                  f"actifs {int(local.get('shards_actifs') or 0):,}, "
                  f"absents {int(local.get('shards_actifs_absents') or 0):,}, "
                  f"non indexés {int(local.get('shards_physiques_non_indexés') or 0):,}, "
                  f"tailles différentes {int(local.get('tailles_différentes') or 0):,}, "
                  f"SHA relus {int(local.get('sha_vérifiés') or 0):,}".replace(",", " "))
            for extra in local.get("exemples_non_indexés", [])[:4]:
                print(f"      À RÉCONCILIER — conservé sur disque, absent des index : {extra}")
        if info.get("preuve_indicative"):
            print(f"    Reçu indicatif : {info['preuve_indicative']} (ne prouve pas seul l'exhaustivité)")
    if resume["magasins_non_verifies"]:
        print("  Le plan de téléchargement ci-dessous couvre bougies et funding ; les autres trous restent "
              "visibles ci-dessus et ne sont pas réputés comblés par ce rattrapage.")
    print()


#: 5/12/2026 — L'ORDRE DU RATTRAPAGE (Florent : « on doit d'abord faire l'inventaire », « tout devra se faire dans un
#: ordre logique »). Chaque étape ne dépend que des précédentes ; il est affiché au début de chaque passage.
ORDRE_DU_RATTRAPAGE = (
    "0. Rubans de collecte : refaits d'un seul tenant s'ils sont trop morcelés sur le disque (ci-dessus)",
    "1. Audit des fichiers du coffre (ci-dessus)",
    "2. Inventaire : ce qu'on a, ce qui manque, la source qui peut le rendre, ce qu'on va télécharger",
    "3. Prix de référence : bougies des contrats, puis du comptant (tout le reste se lit contre un prix)",
    "4. Coût de portage : funding horaire (après les prix : un funding se lit contre un prix)",
    "5. Contexte de marché : mark, oracle, open interest",
    "6. Transactions du marché : trades",
    "7. Carnets : les heures où la collecte était coupée (le plus lourd, après les données légères)",
    "8. Activité des leaders : fills, puis mouvements de fonds (lus avec les prix et carnets ci-dessus)",
    "9. Vers l'avant : bougies et funding jusqu'à maintenant, puis le comptant",
    "10. Bilan ; le Certificateur scelle (2/5) ; le passage suivant relit la carte et VÉRIFIE chaque trou",
)


def garde_des_rubans(root: Path, *, reparer: bool) -> list[dict[str, Any]]:
    """5/12/2026 — 0. RUBANS DE COLLECTE. Un ruban trop morcelé sur le disque ne s'agrandit plus (WinError 665) :
    le collecteur « marché » n'a rien écrit du 1/12 10:05 au 5/12, « L2 des leaders » depuis le 3/12 20:21, sous un
    bilan « vide ». La garde les refait d'un seul tenant, aux mêmes octets, AVANT tout le reste (garde_morcellement.py).
    Jamais fatale : une panne est dite, comptée, et le rattrapage continue."""
    print("  [rattrapage] >>> 0. Rubans de collecte : morcellement du disque", flush=True)
    try:
        import garde_morcellement as GM

        return GM.surveiller(Path(root), reparer=reparer)
    except Exception as exc:  # noqa: BLE001 — jamais fatal
        from hl_observer.ops.echec_silencieux import noter

        noter("tools/rattrapage_complet.py:garde_des_rubans", exc)
        print(f"  [morcellement] ÉCHEC ({type(exc).__name__}: {exc}) : la suite du rattrapage continue.")
        return []


def _par_etapes(etapes: list[tuple[float, str, Any]], budget_s: float) -> dict[str, Any]:
    """Les étapes DANS L'ORDRE ; chacune reçoit sa part du temps qui reste, et le temps qu'une étape n'a pas pris
    passe aux suivantes (jamais perdu)."""
    bilan: dict[str, Any] = {}
    debut = time.time()
    poids_restants = sum(p for p, _n, _f in etapes)
    for poids, nom, fonction in etapes:
        reste = max(0.0, budget_s - (time.time() - debut))
        part = reste * poids / poids_restants if poids_restants > 0 else 0.0
        poids_restants -= poids
        print(f"  [rattrapage] >>> {nom} (budget {part / 60:.0f} min)", flush=True)
        bilan[nom] = fonction(part)
    return bilan


class _LimiteurPartage:
    """7/12/2026 : le limiteur Hyperliquid est partagé par les réparations locales (bougies, funding) et la voie des
    fills, qui tournent désormais ensemble. La réservation d'un créneau se fait sous verrou (jamais deux requêtes sur
    le même créneau, donc jamais plus d'une requête par intervalle au total) ; l'attente se fait hors verrou."""

    def __init__(self, limiteur: Any) -> None:
        self._limiteur = limiteur
        self._verrou = threading.Lock()
        self.intervalle_s = getattr(limiteur, "intervalle_s", 0.0)

    def attente(self, maintenant: float | None = None) -> float:
        with self._verrou:
            return self._limiteur.attente(maintenant)

    def patienter(self, dormir: Callable[[float], Any] | None = None, maintenant: float | None = None) -> float:
        reste = self.attente(maintenant)
        if reste > 0:
            (dormir or time.sleep)(reste)
        return reste


def _en_parallele(locale: tuple[str, Any], voies: list[list[tuple[str, Any]]], budget_s: float) -> dict[str, Any]:
    """7/12/2026 (Florent : « Le rattrapage doit être ultra rapide sans casser les données ») — mesuré dans la passe du
    6/12 : réparations locales 52 min, PUIS carnets 2 h, PUIS fills et mouvements de fonds des heures, bout à bout.

    Les réparations LOCALES (processeur, disque) dans ce fil ; chaque VOIE réseau (une source : ses étapes l'une après
    l'autre) dans son propre fil, en même temps. Le débit pris à chaque source ne change pas (même cadence, même
    limiteur) : seule l'attente cesse de s'additionner. Une panne n'abandonne pas le travail des autres : chacun va au
    bout, puis la première panne est relancée (dite et comptée par l'appelant, comme avant). Une panne LOCALE demande
    aux voies de s'arrêter à leur prochain contrôle (``arret``) : chaque étape finit son fichier ou son vault en cours,
    rien n'est coupé au milieu d'une écriture."""
    debut = time.time()
    arret = threading.Event()
    bilan: dict[str, Any] = {}
    pannes: list[BaseException] = []

    def reste() -> float:
        return max(0.0, budget_s - (time.time() - debut))

    def voie(etapes: list[tuple[str, Any]]) -> None:
        for nom, fonction in etapes:
            if arret.is_set():
                return
            print(f"  [rattrapage] >>> {nom} (en même temps que les réparations locales)", flush=True)
            try:
                bilan[nom] = fonction(reste(), arret)
            except BaseException as exc:  # noqa: BLE001 — relancée par le fil principal, après les autres
                pannes.append(exc)
                return

    fils = [threading.Thread(target=voie, args=(etapes,), name=f"rattrapage-voie-{i}")
            for i, etapes in enumerate(voies)]
    for f in fils:
        f.start()
    nom, fonction = locale
    try:
        print(f"  [rattrapage] >>> {nom} (budget {reste() / 60:.0f} min)", flush=True)
        bilan[nom] = fonction(reste())
    except BaseException as exc:
        arret.set()
        pannes.insert(0, exc)
    finally:
        for f in fils:
            f.join()
    if pannes:
        raise pannes[0]
    ordre = [nom] + [n for etapes in voies for n, _f in etapes]
    return {n: bilan[n] for n in ordre if n in bilan}


ETAPE_CARNETS = "7. Carnets des heures coupées (CryptoHFTData, sans clé)"


def _code_phase_trous(resultat: dict[str, Any], *, plan_seul: bool) -> int:
    """Expose the actual repair phase state to the Certificateur launcher."""
    etat = resultat.get("etat")
    if etat == ("PLAN_SEUL" if plan_seul else "FAIT"):
        return 0
    return 3 if etat == "DEJA_EN_COURS" else 4


def phase_trous(root: Path, *, budget_s: float, plan_seul: bool = False,
                progression_callback: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """5/12/2026 — LE COFFRE, LIGNE PAR LIGNE, À LA SECONDE (Florent : « il ne vérifie pas les données du coffre »,
    « il faut vraiment chercher comme reproduire les données à la seconde », « aucun trou dans aucune donnée »,
    « Il faudra que rattrapage répare tout », « on doit tout vérifier et télécharger ce qu'il nous manque, on doit
    d'abord faire l'inventaire », « tout devra se faire dans un ordre logique »).

    L'INVENTAIRE d'abord (carte des trous lue dans le coffre + ce que chaque source peut rendre), rien n'est téléchargé
    avant ; puis les RÉPARATIONS dans l'ordre de `ORDRE_DU_RATTRAPAGE` ; les lignes vont dans des fichiers que l'étape
    2/5 scelle ; le passage suivant relit la carte et VÉRIFIE. Jamais fatal : une panne est dite, comptée, et la suite
    du rattrapage (vers l'avant) continue."""
    if progression_callback is not None:
        progression_callback({"active": True, "stage": "INVENTAIRE_TROUS", "taches_terminees": 0})
    if not (Path(root) / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").is_file():
        print("  [trous] coffre vide : aucune carte à dresser.")
        return {"etat": "COFFRE_VIDE"}
    print()
    print("=" * 88)
    print("  ORDRE DE CE RATTRAPAGE")
    for ligne in ORDRE_DU_RATTRAPAGE:
        print(f"     {ligne}")
    print("=" * 88)
    try:
        import carnets_externes as CE
        import carte_des_trous as CT
        import rattrapage_trous as RT
        import rattraper_positions as RPOS
        import verifier_fills as VF

        try:
            import scellement_parallele as SP

            travailleurs = SP.travailleurs_conseilles()
        except ImportError:
            travailleurs = 0
        debut = time.time()
        # 2. INVENTAIRE — lecture seule
        print("  [rattrapage] >>> 2. Inventaire", flush=True)
        carte = CT.construire(
            Path(root), travailleurs=travailleurs, budget_s=max(0.0, budget_s * 0.6),
            journal=lambda message: print(message, flush=True),
            **({"progression_callback": progression_callback} if progression_callback is not None else {}),
        )
        CT.afficher(carte)
        print(f"  [trous] carte écrite : {CT.ecrire(Path(root), carte)}")
        taches = RT.plan(carte)
        if progression_callback is not None:
            progression_callback({"active": True, "stage": "PLAN_TROUS_PRET",
                                  "taches_total": len(taches),
                                  "familles_incompletes": len(carte.get("familles_incompletes", []))})
        heures_carnets = CE.heures_a_chercher(carte, now_ms=int(time.time() * 1000),
                                              symboles=CE.symboles_du_site(Path(root)))
        inv = RT.inventaire(carte, taches=taches, heures_carnets=len(heures_carnets),
                            vaults_a_verifier=len(VF.vaults_suivis(Path(root))))
        RT.afficher_inventaire(inv)
        print(f"  [trous] inventaire écrit : {RT.ecrire_inventaire(Path(root), inv)}")
        RT.afficher_registre(carte)
        if plan_seul:                          # --plan : l'inventaire seul, aucun téléchargement
            return {"etat": "PLAN_SEUL", "taches": len(taches),
                    "familles_incompletes": carte.get("familles_incompletes", [])}
        obtenu, mot = prendre_le_verrou(root)
        if not obtenu:
            print(f"  [trous] DEJA EN COURS : {mot} — réparations au passage suivant.")
            return {"etat": "DEJA_EN_COURS", "taches": len(taches)}
        try:
            from hl_observer.collection import collecte_fiable as CF

            limiteur = _LimiteurPartage(CF.Limiteur(1.0))

            def pause() -> None:
                CF.ceder_au_direct()
                CF.prendre_la_pause(limiteur)

            # 3 à 8. RÉPARATIONS — 7/12/2026 : les locales ici ; chaque source réseau dans sa voie, EN MÊME TEMPS
            # (CryptoHFTData : carnets ; Hyperliquid : fills puis mouvements de fonds, au même limiteur partagé)
            if progression_callback is not None:
                progression_callback({"active": True, "stage": "REPARATION_TROUS",
                                      "taches_total": len(taches)})
            bilan = _en_parallele(
                ("3 à 6. Prix, funding, contextes de marché, trades",
                 lambda part: RT.executer(Path(root), taches, budget_s=part, pause=pause,
                                          progression_callback=progression_callback)),
                [[(ETAPE_CARNETS,
                   lambda part, arret: CE.executer(Path(root), carte, budget_s=budget_des_carnets(part),
                                                   arret=arret))],
                 [("8a. Fills des leaders (vérifiés à la source)",
                   lambda part, arret: VF.executer(Path(root), budget_s=part, limiteur=limiteur, arret=arret)),
                  ("8b. Mouvements de fonds des leaders (vérifiés à la source)",
                   lambda part, arret: VF.executer_ledger(Path(root), budget_s=part, limiteur=limiteur,
                                                          arret=arret)),
                  # 8/12/2026 (« on invente pas on rattrape ! ») : depuis les fills vérifiés juste avant, double preuve
                  ("8c. Positions des vaults rattrapées depuis les fills (double preuve)",
                   lambda part, arret: RPOS.executer(Path(root)))]],
                max(0.0, budget_s - (time.time() - debut)))
        finally:
            rendre_le_verrou(root)
        # 10. BILAN de ce passage ; la carte du passage suivant VÉRIFIE chaque trou annoncé comblé
        print("  [trous] BILAN de ce passage (vérifié au passage suivant par la carte) :")
        carnets = bilan.get(ETAPE_CARNETS, {})
        familles_incompletes = carte.get("familles_incompletes", [])
        etat = "PARTIEL" if (
            familles_incompletes or not carnets or carnets.get("arret")
            or carnets.get("heures_a_reprendre", 0) > 0
        ) else "FAIT"
        if progression_callback is not None:
            progression_callback({"active": True, "stage": "REPARATION_TROUS_TERMINEE",
                                  "taches_total": len(taches), "etat": etat})
        for etape, b in bilan.items():
            if isinstance(b, dict) and b and all(isinstance(x, dict) and "manquants_ajoutes" in x for x in b.values()):
                ajoutes = sum(int(x.get("manquants_ajoutes") or 0) for x in b.values())
                print(f"  [trous] {etape} : {len(b)} vault(s) vérifié(s), {ajoutes} absent(s) ajouté(s)")
            else:
                print(f"  [trous] {etape} : {b}")
        return {"etat": etat, "taches": len(taches), "bilan": bilan,
                "heures_carnets_a_reprendre": carnets.get("heures_a_reprendre"),
                "familles_incompletes": familles_incompletes}
    except Exception as exc:  # noqa: BLE001 — jamais fatal : dit, compté, et la suite du rattrapage continue
        from hl_observer.ops.echec_silencieux import noter

        noter("tools/rattrapage_complet.py:phase_trous", exc)
        print(f"  [trous] ÉCHEC ({type(exc).__name__}: {exc}) : la suite du rattrapage continue.")
        if progression_callback is not None:
            progression_callback({"active": True, "stage": "RATTRAPAGE_TROUS_ECHEC",
                                  "erreur": type(exc).__name__})
        return {"etat": "ECHEC", "erreur": type(exc).__name__}


def phase_trous_avec_progression(root: Path, *, budget_s: float, plan_seul: bool,
                                  suite: str) -> dict[str, Any]:
    suivi = ProgressionRattrapage(root)
    suivi.demarrer(stage="INVENTAIRE_TROUS", suite=suite, started_ms=int(time.time() * 1000))

    def publier(evenement: dict[str, Any]) -> None:
        champs = dict(evenement)
        champs.pop("active", None)  # une tâche terminée ne termine pas la phase globale
        sous_etape = champs.pop("stage", "RATTRAPAGE_TROUS")
        suivi.mettre_a_jour(stage="RATTRAPAGE_TROUS", sous_etape=sous_etape, **champs)

    try:
        resultat = phase_trous(root, budget_s=budget_s, plan_seul=plan_seul,
                               progression_callback=publier)
    except BaseException as exc:
        suivi.terminer(stage="RATTRAPAGE_TROUS_INTERRUPPU", erreur=type(exc).__name__)
        raise
    suivi.terminer(stage="RATTRAPAGE_TROUS_TERMINE", etat=resultat.get("etat", "INCONNU"))
    return resultat


def rattraper_carnets_utc(root: Path, jour: str, marches: tuple[str, ...], *,
                          budget_s: float, plan_seul: bool) -> int:
    """Entrée ciblée depuis le Certificateur ; garde le verrou du vrai rattrapage."""
    import carnets_externes as CE

    try:
        heures = CE.heures_du_pilote_utc(
            jour, marches, now_ms=int(time.time() * 1000), symboles=CE.symboles_du_site(root),
        )
    except ValueError as exc:
        print(f"[PILOTE CARNETS] Cible indisponible : {exc}")
        return 2
    if plan_seul:
        print(json.dumps({"jour_utc": jour, "heures_a_verifier": heures,
                          "couverture_continue_prouvee": False}, ensure_ascii=False))
        return 0
    obtenu, mot = prendre_le_verrou(root)
    if not obtenu:
        print(f"[PILOTE CARNETS] DEJA EN COURS : {mot}")
        return 3
    try:
        bilan = CE.executer(root, {}, budget_s=budget_s, pilote_utc=(jour, marches))
    except KeyboardInterrupt:
        print("[PILOTE CARNETS] Interrompu : le passage suivant reprendra les heures restantes.")
        return 130
    except (OSError, ValueError) as exc:
        print(f"[PILOTE CARNETS] Reprise nécessaire : {exc}")
        return 4
    finally:
        rendre_le_verrou(root)
    print(json.dumps(bilan, ensure_ascii=False))
    print("[PILOTE CARNETS] Archives historiques seulement ; ne prouve pas une journée continue.")
    return 4 if bilan.get("arret") or bilan.get("heures_a_reprendre") != 0 else 0


def main(argv: list[str] | None = None) -> int:
    _flux_utf8()
    from hl_observer.ops import budget_ram as BR
    from hl_observer.ops import rattrapage_plan as RP

    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--budget-s", type=float, default=3600.0,
                   help="budget TOTAL de ce passage, toutes taches confondues")
    p.add_argument("--profondeur-jours", type=float, default=1100.0,
                   help="profondeur de funding visee (limite sondee de l'endpoint ~1 095 j)")
    p.add_argument("--taches", default="",
                   help="limiter a ces taches (noms separes par des virgules)")
    p.add_argument("--plan", action="store_true",
                   help="AFFICHER le plan, vérifier tout le catalogue SAFE et inventorier les magasins puis s'arrêter")
    p.add_argument("--sans-garde-memoire", action="store_true",
                   help="ne pas s'arreter sur une memoire critique (deconseille)")
    p.add_argument("--sans-scellement", action="store_true",
                   help="option historique conservée ; la certification du coffre est manuelle")
    p.add_argument("--appel-par-certificateur", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--une-fois", action="store_true", default=True)
    p.add_argument("--jusqu-au-bout", action="store_true",
                   help="passe complète du Certificateur : chaque tâche va jusqu'à sa fin, aucune coupure à 40 min")
    p.add_argument("--carnets-jour-utc", default=os.environ.get("CV_CARNETS_JOUR_UTC", ""),
                   help="pilote d'archives des carnets, date UTC AAAA-MM-JJ terminée")
    p.add_argument("--carnets-marches", default=os.environ.get("CV_CARNETS_MARCHES", ""),
                   help="marchés du pilote, séparés par des virgules")
    a = p.parse_args(argv)
    root = Path(a.root)
    if a.carnets_jour_utc or a.carnets_marches:
        marches = tuple(x.strip() for x in a.carnets_marches.split(",") if x.strip())
        if not a.carnets_jour_utc or not marches:
            p.error("le pilote requiert un jour UTC et au moins un marché")
        if not a.plan and not (float("-inf") < a.budget_s < float("inf") and a.budget_s > 0):
            p.error("le pilote requiert un budget positif et fini")
        return rattraper_carnets_utc(root, a.carnets_jour_utc, marches,
                                   budget_s=a.budget_s, plan_seul=a.plan)
    a.budget_s, budget_comptant = budgets_du_passage(a.budget_s, jusqu_au_bout=a.jusqu_au_bout)

    print("=" * 88)
    print("  RATTRAPAGE COMPLET DES DONNEES — PAPER / LECTURE SEULE")
    duree = ("jusqu'au bout (chaque tâche s'arrête quand elle a fini)" if a.jusqu_au_bout
             else f"budget {a.budget_s / 60:.0f} min")
    print(f"  {time.strftime('%Y-%m-%d %H:%M:%S')} | {duree} | "
          f"une tache a la fois ({RP.concurrence()})")
    print("=" * 88)
    print(f"  {BR.journal_memoire('memoire')}")
    # 5/12/2026 : 0. les rubans de collecte d'abord (un ruban qui ne s'agrandit plus fait taire son collecteur)
    garde_des_rubans(root, reparer=not a.plan)

    try:
        audit_coffre = auditer_coffre_complet(
            root, appele_par_certificateur=a.appel_par_certificateur)
        reference_audit = ecrire_audit_coffre(root, audit_coffre)
    except OSError as exc:
        print(f"[NO_GO] audit complet du coffre non conservé ({type(exc).__name__}); aucune requête de rattrapage lancée.")
        return 4
    resume_coffre = resume_audit_coffre(audit_coffre, reference_audit)
    afficher_audit_coffre(audit_coffre)
    # 5/12/2026 : étapes 2 à 8 (inventaire, puis réparations dans l'ordre) sur la moitié du budget au plus ; le temps
    # pris est retiré du budget de l'étape 9 (vers l'avant) : la durée totale ne change pas.
    debut_trous = time.time()
    suite_trous = ("SCELLEMENT_DANS_CE_LANCEMENT" if a.appel_par_certificateur
                   else "CERTIFICATION_MANUELLE_APRES_RATTRAPAGE")
    resultat_trous = phase_trous_avec_progression(
        root, budget_s=float(a.budget_s) / 2.0, plan_seul=a.plan, suite=suite_trous,
    )
    code_trous = _code_phase_trous(resultat_trous, plan_seul=a.plan)
    suivi_trous = {
        cle: resultat_trous[cle] for cle in
        ("etat", "taches", "heures_carnets_a_reprendre", "familles_incompletes")
        if cle in resultat_trous
    }
    if code_trous:
        print(f"[rattrapage] Trous à reprendre : {resultat_trous.get('etat', 'INCONNU')}. "
              "Les données présentes restent disponibles pour le scellement.")
    a.budget_s = max(0.0, float(a.budget_s) - (time.time() - debut_trous))
    print("  [rattrapage] >>> 9. Vers l'avant : bougies et funding jusqu'à maintenant, puis le comptant", flush=True)

    coins = coins_du_livre(root)
    # LE COFFRE FAIT FOI (22/11/2026). Le curseur dit ce qui a ete DEMANDE ; le coffre, ce que le
    # labo et le moteur peuvent LIRE. Mesure d'abord, en lecture seule ; le curseur n'est recule
    # qu'une fois le verrou pris (plus bas), pour ne jamais ecrire sous un autre rattrapage.
    from hl_observer.ops import rattrapage_coffre as RC
    alignement = RC.aligner_le_curseur_sur_le_coffre(root, ecrire=False)
    afficher_alignement(alignement)
    etat = charger_etat_collecteurs(root)
    if not coins:
        print("[rattrapage] aucun coin suivi (ni fills, ni liste de coins) : rien a rattraper.")
        return 2
    now_ms = int(time.time() * 1000)
    manques = RP.manques(coins=coins, etat=etat, now_ms=now_ms,
                         profondeur_funding_j=a.profondeur_jours)
    demandees = {x.strip() for x in a.taches.split(",") if x.strip()}
    if demandees:
        inconnues = demandees - set(RP.TACHES_PAR_NOM)
        if inconnues:
            print(f"[rattrapage] tache(s) inconnue(s) : {', '.join(sorted(inconnues))}")
            print(f"             connues : {', '.join(RP.TACHES_PAR_NOM)}")
            return 2
        manques = {k: v for k, v in manques.items() if k in demandees}

    plan = RP.ordonner(manques)
    print(f"  {len(coins)} coins suivis | {len(plan)} tache(s) a faire")
    afficher_plan(plan, debit=100.0)
    if not plan:
        print("[rattrapage] bougies et funding : aucune requete manquante selon le curseur et le coffre local.")
        if resume_coffre["cent_pour_cent_global"] and not code_trous:
            etat_global = "A_JOUR"
            print("[rattrapage] audit global du coffre : couverture complète prouvée.")
        else:
            etat_global = "COFFRE_A_VERIFIER"
            print("[rattrapage] le coffre entier garde des trous ou magasins non prouvés ; voir l'audit ci-dessus.")
        ecrire_avancement(root, etat=etat_global, coins=len(coins), taches=[], audit_coffre=resume_coffre,
                          phase_trous=suivi_trous)
        return code_trous
    if a.plan:
        print("[rattrapage] --plan : rien n'a ete lance.")
        ecrire_avancement(root, etat="PLAN_SEUL" if not code_trous else "PLAN_INCOMPLET",
                          coins=len(coins), taches=plan, audit_coffre=resume_coffre, phase_trous=suivi_trous)
        return code_trous

    obtenu, mot = prendre_le_verrou(root)
    if not obtenu:
        # Le mot « REFUS » faisait classer cette ligne NORMALE en panne par les detecteurs
        # d'erreurs (harnais des .cmd, rapport collecteurs). Deux rattrapages a la fois est un
        # ETAT attendu, pas un echec : on le nomme comme tel.
        print(f"[rattrapage] DEJA EN COURS : {mot}.")
        print("             Deux rattrapages a la fois, c'est la memoire qui saute et deux "
              "ecrivains sur le meme etat.")
        return 3
    if mot:
        print(f"[rattrapage] {mot}")
    if alignement.get("corrections"):
        alignement = RC.aligner_le_curseur_sur_le_coffre(root, ecrire=True)
        print(f"[rattrapage] curseur recule sur le coffre : {len(alignement['corrections'])} serie(s)-coin(s) "
              f"seront redemandees (copie de l'ancien curseur : {alignement.get('copie_avant')})")
        etat = charger_etat_collecteurs(root)
        manques = RP.manques(coins=coins, etat=etat, now_ms=now_ms, profondeur_funding_j=a.profondeur_jours)
        if demandees:
            manques = {k: v for k, v in manques.items() if k in demandees}
        plan = RP.ordonner(manques)
        afficher_plan(plan, debit=100.0)

    reparti = RP.repartir_budget(plan, total_s=a.budget_s)
    journal = root / "runtime" / "logs" / "rattrapage" / f"rattrapage_{time.strftime('%Y%m%d_%H%M%S')}.log"
    faits: list[dict[str, Any]] = []
    arret = None
    memoire_consecutives = 0
    # 16/11/2026 — LE BUDGET NON CONSOMME DOIT COULER VERS LA SUITE.
    #
    # Mesure du passage de 18:14 : `funding-profond` avait 26 894 s, s'est arrete sur LIMITE_DEBIT
    # apres 2 400 s, et les 24 494 s restantes ont ete PERDUES — `bougies-4h`, `bougies-1h` et
    # `bougies-5m` ont affiche « budget epuise » alors que 6 h 48 de budget dormaient. La
    # repartition etait calculee une fois pour toutes, au depart.
    #
    # Desormais on recalcule apres CHAQUE tache, sur le temps reellement restant. Une tache qui
    # finit tot rend son budget ; une tache qui deborde le prend a la suivante, ce qui reste juste :
    # le plan est deja trie par rendement.
    debut_passage = time.time()
    try:
        rang = 0
        restantes = list(reparti)
        while restantes:
            ligne = restantes.pop(0)
            rang += 1
            ecoule = time.time() - debut_passage
            reste_total = max(0.0, float(a.budget_s) - ecoule)
            if ligne["sert"] and restantes is not None:
                # Re-partage du temps REELLEMENT restant entre cette tache et les suivantes.
                encore = RP.repartir_budget([ligne, *restantes], total_s=reste_total)
                if encore:
                    ligne = encore[0]
                    restantes = encore[1:]
            if not ligne["sert"]:
                print(f"[rattrapage] {rang}/{len(reparti)} {ligne['nom']} : NON SERVIE "
                      f"({ligne['note']})", flush=True)
                faits.append({**{k: ligne[k] for k in ("nom", "serie", "manque_jours_coins")},
                              "servie": False, "note": ligne["note"]})
                continue
            tache = RP.TACHES_PAR_NOM[ligne["nom"]]
            print()
            print(f"[rattrapage] {rang}/{len(reparti)} >>> {ligne['nom']} | "
                  f"budget {ligne['budget_s'] / 60:.0f} min | "
                  f"manque {ligne['manque_jours_coins']:,.0f} jours-coins | {ligne['note']}",
                  flush=True)
            ecrire_avancement(root, etat="EN_COURS", coins=len(coins), tache=ligne["nom"],
                              rang=rang, total=len(reparti),
                              taches=[{"nom": x["nom"], "budget_s": x["budget_s"]} for x in reparti],
                              audit_coffre=resume_coffre)
            commande = commande_pour(ligne["nom"], tache.serie, root=root,
                                     budget_s=ligne["budget_s"],
                                     profondeur_jours=a.profondeur_jours)
            debut_tache_ms = int(time.time() * 1000)
            suite_rattrapage = ("SCELLEMENT_DANS_CE_LANCEMENT" if a.appel_par_certificateur
                                else "CERTIFICATION_MANUELLE_APRES_RATTRAPAGE")
            bilan = executer(
                commande, root=root, journal=journal,
                surveiller_memoire=not a.sans_garde_memoire,
                progression_callback=lambda evenement: ecrire_progression_live(root, **evenement),
                progression_contexte={"tache": ligne["nom"], "rang": rang,
                                      "total": len(reparti), "started_ms": debut_tache_ms,
                                      "suite": suite_rattrapage},
            )
            faits.append({"nom": ligne["nom"], "serie": tache.serie, "servie": True,
                          "duree_s": bilan["duree_s"], "code": bilan["code"],
                          "arret_memoire": bilan["arret_memoire"]})
            print(f"[rattrapage] {ligne['nom']} termine en {bilan['duree_s'] / 60:.0f} min "
                  f"(code {bilan['code']})", flush=True)
            if bilan["arret_memoire"]:
                memoire_consecutives += 1
                # 16/11 — UNE TACHE RENDUE NE DOIT PAS EMPORTER LES SUIVANTES. Au passage de
                # 19:03, `funding-profond` a consomme 4 485 s avant de rendre la main sur la
                # memoire, et le `break` a prive `bougies-4h`, `-1h` et `-5m` de leur passage —
                # alors que `bougies-1d` n'avait pris qu'UNE seconde. Les taches suivantes sont
                # souvent plus legeres : on leur laisse leur chance.
                if memoire_consecutives >= ARRETS_MEMOIRE_AVANT_ABANDON:
                    arret = "MEMOIRE_CRITIQUE"
                    print(f"[rattrapage] {memoire_consecutives} taches d'affilee rendues pour la "
                          "memoire : on arrete ce passage. L'etat est sauve, tout reprend au "
                          "suivant.", flush=True)
                    break
                print(f"[rattrapage] {ligne['nom']} a rendu la main pour la memoire. On passe a la "
                      "tache suivante (souvent plus legere) : rien de ce qui est ecrit n'est "
                      "perdu.", flush=True)
            else:
                memoire_consecutives = 0
        # 4/12/2026 — BOUGIES DU COMPTANT (Florent : « On ne peut pas le réparer avec rattrapage cmd via certification ? »
        # — « Les cotations au comptant » — « Oui »). Hyperliquid ne garde pas l'historique des prix acheteur/vendeur,
        # seulement les bougies : celles d'une heure de chaque paire au comptant du portage sont ramenées ici, SOUS LE
        # VERROU du rattrapage, et l'étape 2 du Certificateur les scelle dans leur propre famille (candle_comptant).
        # Jamais bloquant : un échec est dit et repris au passage suivant.
        if arret != "MEMOIRE_CRITIQUE":
            try:
                import rattrapage_comptant

                print()
                rattrapage_comptant.rattraper(root, budget_s=budget_comptant, dire=lambda t: print(t, flush=True))
            except Exception as erreur:  # noqa: BLE001 - le comptant ne fait jamais échouer le rattrapage
                print(f"[rattrapage] bougies du comptant non rattrapées ({type(erreur).__name__}) : reprises au passage "
                      "suivant.", flush=True)
    except KeyboardInterrupt:
        # 16/11 — EXIGENCE DE FLORENT : « le rattrapage doit pouvoir etre ferme via Ctrl+C sans
        # perdre aucune donnee ». Sans ce bloc, Ctrl+C remontait une pile d'erreur et sautait
        # l'ecriture de l'avancement : le fichier restait sur « EN_COURS » pour toujours, c'est-a-dire
        # qu'il MENTAIT sur l'etat. Les donnees, elles, etaient deja sauves — ce qui manquait, c'etait
        # de le DIRE et de laisser un etat relisible.
        arret = "CTRL_C"
        print()
        print("[rattrapage] Ctrl+C recu — ARRET PROPRE. Rien de ce qui est ecrit n'est perdu :")
        print("             * chaque page est ecrite en LIGNES ENTIERES sur le ruban avant la suivante ;")
        print("             * l'etat d'avancement est sauve de facon ATOMIQUE apres chaque page ;")
        print("             * le passage suivant reprend exactement ou celui-ci s'arrete.")
    finally:
        rendre_le_verrou(root)

    # L'avancement final se lit de l'etat REELLEMENT ecrit par les passes, pas de ce qu'on
    # esperait qu'elles fassent.
    etat_apres = charger_etat_collecteurs(root)
    restant_brut = RP.manques(coins=coins, etat=etat_apres, now_ms=int(time.time() * 1000),
                              profondeur_funding_j=a.profondeur_jours)
    restant = {k: float((v or {}).get("jours_coins", 0.0)) for k, v in restant_brut.items()}
    avant = {k: float((v or {}).get("jours_coins", 0.0)) for k, v in manques.items()}
    gagnes = {k: max(0.0, avant.get(k, 0.0) - restant.get(k, 0.0)) for k in avant}
    print()
    print("BILAN DU RATTRAPAGE")
    print("=" * 88)
    for nom, gain in sorted(gagnes.items(), key=lambda kv: -kv[1]):
        if gain or nom in {x["nom"] for x in faits if x.get("servie")}:
            print(f"  {nom:<18} +{gain:>12,.0f} jours-coins | reste {restant.get(nom, 0.0):>12,.0f}")
    print(f"  {BR.journal_memoire('memoire')}")
    if arret:
        print(f"  ARRET : {arret} — le passage suivant reprendra ici.")
    scellement: dict[str, Any] = {"fait": False, "note": ""}
    _on_scelle, scellement["note"] = decider_scellement(
        faits, sans_scellement=a.sans_scellement, interrompu=(arret == "CTRL_C"),
        appele_par_certificateur=a.appel_par_certificateur,
    )
    if scellement["note"] and not scellement["fait"]:
        print(f"  coffre : {scellement['note']}")
    etat_final = arret or ("COFFRE_A_VERIFIER" if code_trous else "FINI")
    ecrire_avancement(root, etat=etat_final, coins=len(coins), taches=faits,
                      gagnes_jours_coins=gagnes, restant_jours_coins=restant,
                      scellement=scellement, journal=str(journal), audit_coffre=resume_coffre,
                      phase_trous=suivi_trous)
    ecrire_progression_live(
        root, active=False, stage="RATTRAPAGE_TERMINE",
        suite=("SCELLEMENT_DANS_CE_LANCEMENT" if a.appel_par_certificateur
               else "CERTIFICATION_MANUELLE_APRES_RATTRAPAGE"),
        taches_reussies=sum(1 for resultat in faits if resultat.get("servie") and resultat.get("code") == 0),
        etat=etat_final,
    )
    print(f"  journal : {journal}")
    return 130 if arret == "CTRL_C" else (code_trous or (4 if arret else 0))


if __name__ == "__main__":
    raise SystemExit(main())
