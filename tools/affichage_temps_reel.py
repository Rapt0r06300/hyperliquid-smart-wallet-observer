#!/usr/bin/env python3
"""ECRAN UNIQUE — tout ce que les collecteurs recoltent, en temps reel.

Decouvre AUTOMATIQUEMENT tous les flux `.jsonl` de `runtime/data/` (toutes les ameliorations :
fills WS/poll/noeud/TWAP/estimes, L2, BBO, trades, bougies, positions, explorer, venues,
asset-ctx, liquidations, vaults, etc.), affiche pour chacun le total + le debit + la fraicheur,
l'etat des collecteurs (superviseur / poll / explorer) et les derniers fills. Lecture seule :
n'ecrit rien, n'interfere pas. Ctrl+C pour quitter.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import json
import os
import subprocess
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]

# Libelles lisibles pour les flux connus : nom_fichier -> (libelle, est_flux_de_fills)
LABELS: dict[str, tuple[str, bool]] = {
    "vault_fills_live.jsonl": ("Fills WS (live)", True),
    "vault_fills_poll.jsonl": ("Fills poll (REST)", True),
    "vault_fills.jsonl": ("Fills consolides", True),
    "leader_fills_bruts.jsonl": ("Fills leaders bruts", True),
    "node_fills_tape.jsonl": ("Fills noeud local", True),
    "explorer_inferred_fills.jsonl": ("Fills estimes explorer", True),
    "copy_vault_twap_lane.jsonl": ("Fills TWAP", True),
    "fills_journal.jsonl": ("Journal fills", True),
    "copy_vault_l2_tape.jsonl": ("Carnets L2", False),
    "raw_l2_lifecycle.jsonl": ("L2 cycle de vie", False),
    "metaorder_l2_tape.jsonl": ("L2 metaordres", False),
    "bbo_tape.jsonl": ("BBO (top of book)", False),
    "copy_vault_bbo_lane.jsonl": ("BBO lane", False),
    "copy_vault_trades_lane.jsonl": ("Trades marche", False),
    "copy_vault_candle_lane.jsonl": ("Bougies (OHLCV)", False),
    "copy_vault_positions_lane.jsonl": ("Positions leaders", False),
    "vault_snapshots.jsonl": ("Snapshots vaults", False),
    "vault_episodes.jsonl": ("Episodes vaults", False),
    "vault_ledger.jsonl": ("Ledger vaults", False),
    "explorer_tx_tape.jsonl": ("Explorer (activite)", False),
    "asset_ctx_tape.jsonl": ("Asset-ctx (OI/funding)", False),
    "hl_allmids_tape.jsonl": ("Prix (allMids)", False),
    "carnet_venues.jsonl": ("Carnets venues", False),
    "dispersion_venues.jsonl": ("Dispersion venues", False),
    "liquidations_confirmees.jsonl": ("Liquidations", False),
    "overshoots_liquidation.jsonl": ("Overshoots liquidation", False),
    "lead_lag_event_decisions.jsonl": ("Lead-lag decisions", False),
    "metaorder_shadow_ledger.jsonl": ("Metaorder shadow", False),
    "userfills_integrity_diagnostics.jsonl": ("Diag. integrite fills", False),
    "userfills_unclassified.jsonl": ("Fills non classes", False),
    "recap_historique.jsonl": ("Recap historique", False),
}

# Flux produits PAR LOT (batch), pas en continu : le collecteur `backfill-fills`
# (tools/backfill_vault_fills.py) ne tourne qu'une fois toutes les 4 h (interval=14400s).
# Entre deux passes, un debit "0.0/s" et un age qui grimpe sont NORMAUX, pas un blocage.
# On les affiche comme un lot avec l'heure de la prochaine passe ; si la passe est en
# retard (collecteur mort), l'ecran le signale explicitement.
CADENCE_LOT: dict[str, float] = {
    "vault_ledger.jsonl": 14400.0,
    "vault_episodes.jsonl": 14400.0,
    "vault_fills.jsonl": 14400.0,
}


def _duree_courte(secondes: float) -> str:
    s = int(secondes)
    if s and s % 3600 == 0:
        return f"{s // 3600}h"
    if s and s % 60 == 0:
        return f"{s // 60}min"
    return f"{s}s"


def _frais_lot(chemin: str, cadence: float, maj: float | None, maintenant: float) -> str:
    """Libelle de fraicheur pour un flux par lot : prochaine passe, ou retard si due."""
    dernier: float | None
    try:
        dernier = os.path.getmtime(chemin)   # survit aux redemarrages de l'ecran
    except OSError:
        dernier = maj
    cad = _duree_courte(cadence)
    if not dernier:
        return f"lot {cad}"
    prochaine = dernier + cadence
    hpro = time.strftime("%H:%M", time.localtime(prochaine))
    reste = prochaine - maintenant
    if reste >= 0:
        return f"lot {cad} - prochaine ~{hpro}"
    return f"lot {cad} - attendue ~{hpro} (RETARD {int((-reste) // 60)}min)"


def label_pour(nom: str) -> tuple[str, bool]:
    if nom in LABELS:
        return LABELS[nom]
    base = nom[:-6] if nom.endswith(".jsonl") else nom
    joli = base.replace("_", " ").strip()
    joli = (joli[:1].upper() + joli[1:]) if joli else nom
    return joli, ("fill" in nom.lower())


def _nb(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def formater_fill(obj: dict) -> str | None:
    """Rend une ligne lisible pour un fill, ou None si non pertinent."""
    coin = obj.get("coin")
    px = _nb(obj.get("px") or obj.get("price"))
    sz = _nb(obj.get("sz") or obj.get("size"))
    if not coin or px is None or sz is None:
        return None
    signe = obj.get("signe")
    side = str(obj.get("side") or "").strip().lower()
    ag = str(obj.get("aggressor_side") or "").strip().lower()
    dire = str(obj.get("dir") or "").strip().lower()
    if signe in (1, "1") or side in ("b", "buy", "bid") or ag.startswith("b") or dire.startswith(("open long", "close short")):
        sens = "ACHAT"
    elif signe in (-1, "-1") or side in ("a", "s", "sell", "ask") or ag.startswith("s") or dire.startswith(("open short", "close long")):
        sens = "VENTE"
    else:
        sens = "  -  "
    vault = str(obj.get("vault") or obj.get("user") or "")
    court = (vault[:6] + ".." + vault[-4:]) if len(vault) > 12 else vault
    ts = obj.get("ts_ms") or obj.get("exchange_ts_ms") or obj.get("observed_at_ms") or obj.get("time")
    heure = "  --:--  "
    if isinstance(ts, (int, float)) and ts > 1e12:
        try:
            heure = datetime.datetime.fromtimestamp(ts / 1000).strftime("%H:%M:%S")
        except (OSError, ValueError, OverflowError):
            pass
    valeur = px * sz
    return f"{heure}  {sens:<5} {str(coin):<7} px={px:<11.6g} sz={sz:<11.6g} ~{valeur:>9.0f}$  {court}"


def _cls():
    os.system("cls" if os.name == "nt" else "clear")


_nettoyage_fait = False


# DEPLACE le 21/11/2026 dans `tools/collecteurs_balayage.py` : le chemin d'arret du
# watchdog a besoin du meme selecteur, et il ne doit pas dependre de cet ECRAN. Code
# inchange ; les noms prives restent exposes ici pour les appelants et tests existants.
try:
    import collecteurs_balayage as _balayage  # noqa: E402
except ImportError:  # importe comme `tools.affichage_temps_reel`
    from tools import collecteurs_balayage as _balayage  # noqa: E402

# Affectations, et non imports aliases : les deux tuples ne sont plus LUS ici (la
# fonction qui les lisait a demenage), et un import non utilise est une erreur de lint.
_MARQUEURS_COLLECTEUR = _balayage.MARQUEURS_COLLECTEUR
_MARQUEURS_EXCLUS = _balayage.MARQUEURS_EXCLUS
_pids_collecteurs_a_tuer = _balayage.pids_collecteurs_a_tuer
_lister_processus_projet = _balayage.lister_processus_projet


def _arreter_collecteurs(root: Path, *, timeout: float = 60) -> list[int]:
    """Arrêt IMMÉDIAT et garanti des collecteurs du projet. Ne bloque jamais sur
    du travail lourd ; renvoie les PID tués."""
    def _run(*cmd: str, t: float = 30) -> None:
        try:
            subprocess.run(list(cmd), timeout=t,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            pass

    data = root / "runtime" / "data"
    try:
        (data / "stop_collecteurs.flag").write_text("1", encoding="utf-8")
    except OSError:
        pass
    # 1) invalider le bail (les survivants sortent en secondes)
    cible = root / "tools" / "watch_economic_collectors.py"
    if cible.exists():
        try:
            subprocess.run([sys.executable, "-B", str(cible), "--root", str(root), "--stop"],
                           cwd=str(root), timeout=timeout,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            pass
    # 2) balayage robuste : tuer tout collecteur du projet encore vivant (arbre),
    #    indépendamment de l'état de campagne (qui peut être vide) et du titre de fenêtre.
    tues: list[int] = []
    for pid in _pids_collecteurs_a_tuer(_lister_processus_projet(),
                                        self_pid=os.getpid(), racine=root):
        _run("taskkill", "/PID", str(pid), "/T", "/F")
        tues.append(pid)
    # 3) fenêtres nommées éventuelles + nettoyage des fichiers d'état
    for titre in ("ALINA-SUPERVISOR", "ALINA-EXPLORER-AUTO", "ALINA-POLL-LEADERS", "ALINA-ASSET-CTX"):
        _run("taskkill", "/FI", f"WINDOWTITLE eq {titre}*", "/T", "/F")
    for nom in ("explorer_autonome.pid", "poll_leaders.pid", "collecteurs.lock", "stop_collecteurs.flag"):
        try:
            (data / nom).unlink()
        except OSError:
            pass
    return tues


def _lancer_scellage_detache(root: Path):
    """Scellage coffre -> archivage -> rapport dans un process DÉTACHÉ (non bloquant).

    Lourd : sorti du chemin d'arrêt pour garantir une fermeture instantanée. Survit
    à la fermeture de l'écran et du .cmd. Ordre garanti (sceller AVANT archiver/reset).
    Renvoie le chemin du log, ou None si rien à lancer.
    """
    scripts = [str(root / "tools" / s) for s in
               ("sceller_coffre_local.py", "archiver_tapes.py", "rapport_collecteurs.py")
               if (root / "tools" / s).exists()]
    if not scripts:
        return None
    log = root / "runtime" / "logs" / "arret_scellage.log"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        fh = open(log, "a", encoding="utf-8")
    except OSError:
        fh = subprocess.DEVNULL
    # Un python détaché qui enchaîne les scripts en ordre (évite tout quoting cmd).
    chaine = (
        "import subprocess,sys;"
        f"scripts={scripts!r};root={str(root)!r};"
        "[subprocess.run([sys.executable,'-B',s,'--root',root],cwd=root) for s in scripts]"
    )
    flags = 0
    if os.name == "nt":
        flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                 | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    try:
        subprocess.Popen([sys.executable, "-B", "-c", chaine], cwd=str(root),
                         stdout=fh, stderr=subprocess.STDOUT,
                         creationflags=flags, close_fds=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return log


def _ouvrir_suivi_coffre(root: Path) -> None:
    """Ouvre l'écran de suivi coffre dans une NOUVELLE fenêtre (best-effort).

    Permet de suivre la certification détachée (%, débit, ETA) même après la
    fermeture de l'écran des collecteurs. Ne bloque jamais, n'échoue jamais fort.
    """
    cmd = root / "SUIVI_COFFRE.cmd"
    try:
        if os.name == "nt" and cmd.exists():
            # 'start' ouvre une console séparée qui survit à la fermeture de cet écran.
            subprocess.Popen(["cmd", "/c", "start", "", str(cmd)], cwd=str(root),
                             creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                             close_fds=True)
        elif (root / "tools" / "suivi_coffre.py").exists():
            subprocess.Popen([sys.executable, "-B", str(root / "tools" / "suivi_coffre.py")],
                             cwd=str(root), close_fds=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


def nettoyer_session(root: Path) -> None:
    """Arrêt PROPRE piloté par Python, INSTANTANÉ et garanti.

    Chemin d'arrêt découplé : (1) on stoppe immédiatement TOUS les collecteurs du
    projet (balayage par ligne de commande + kill arbre), puis (2) on lance le
    scellage/archivage/rapport — lourd — en TÂCHE DE FOND détachée. Ainsi un Ctrl+C
    (ou 'q') ne se coince jamais sur le scellage, et aucun collecteur n'est laissé
    orphelin. Idempotent.
    """
    global _nettoyage_fait
    if _nettoyage_fait:
        return
    _nettoyage_fait = True
    print("\n  [arret] Stop IMMEDIAT de tous les collecteurs du projet...", flush=True)
    tues = _arreter_collecteurs(root)
    print(f"  [arret] {len(tues)} collecteur(s) arrete(s). Collecte stoppee.", flush=True)
    log = _lancer_scellage_detache(root)
    if log:
        _ouvrir_suivi_coffre(root)   # ouvre l'écran de suivi (%, débit, ETA) automatiquement
    # Marqueur : le .cmd sait que le nettoyage est pris en charge (pas de double
    # scellage). Le lanceur le supprime au prochain demarrage.
    try:
        (root / "runtime" / "data" / ".session_nettoyee").write_text("1", encoding="utf-8")
    except OSError:
        pass
    if log:
        print("  [arret] Certification + archivage lances EN TACHE DE FOND (non bloquant).",
              flush=True)
        print("          Suivi en direct : double-clic  SUIVI_COFFRE.cmd  (%, debit, ETA)", flush=True)
        print(f"          (log brut : {log})", flush=True)
    else:
        print("  [arret] (scellage non lance : scripts absents)", flush=True)


def _attendre_ou_quitter(duree: float) -> bool:
    """Attend `duree` secondes ; renvoie True si l'utilisateur a appuye sur 'q'.

    Sur Windows, 'q' permet un arret PROPRE sans declencher le prompt cmd
    « Terminer le programme (O/N) ? » (qui, repondu O, tue le batch avant le
    nettoyage et laisse les collecteurs de fond orphelins).
    """
    try:
        import msvcrt  # Windows uniquement
    except ImportError:
        time.sleep(duree)
        return False
    fin = time.time() + duree
    while time.time() < fin:
        if msvcrt.kbhit():
            touche = msvcrt.getch()
            if touche in (b"q", b"Q"):
                return True
        time.sleep(0.05)
    return False


#: 5/12/2026 : alertes d'écriture refusée (écrites par `collecte_fiable.ajouter_atomique`), récentes = moins de 30 min
ALERTE_RECENTE_MS = 30 * 60 * 1000


def lignes_ecritures_refusees(data_dir: Path, *, maintenant_ms: int | None = None) -> list[str]:
    """5/12/2026 : l'écran disait « 19/19 actifs » pendant 4 jours de trades perdus (WinError 665, fichier trop morcelé).
    Une écriture refusée depuis moins de 30 min s'affiche en clair, avec le ruban de suite où la collecte continue.
    Lecture seule ; dossier absent ou alerte illisible : rien."""
    import json as _json

    maintenant_ms = int(time.time() * 1000) if maintenant_ms is None else int(maintenant_ms)
    dossier = Path(data_dir).parent / "alertes_ecriture"
    lignes: list[str] = []
    try:
        fichiers = sorted(dossier.glob("*.json"))
    except OSError:
        return []
    for f in fichiers:
        try:
            a = _json.loads(f.read_text(encoding="utf-8"))
            age_ms = maintenant_ms - int(a.get("derniere_ms") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        if not 0 <= age_ms <= ALERTE_RECENTE_MS:
            continue
        ruban = f.name[:-5] if f.name.endswith(".json") else f.name
        code = "665" if "665" in str(a.get("erreur") or "") else str(a.get("erreur") or "?")[:40]
        suite = a.get("suite")
        lignes.append(f"  !! ECRITURE REFUSEE : {ruban} (erreur {code}) - {int(a.get('nombre') or 0)} fois, "
                      f"derniere il y a {age_ms // 60000} min -> "
                      + (f"la collecte continue dans {suite}" if suite else "DONNEES NON ECRITES"))
    return lignes


def _et(ok: bool) -> str:
    """L etat tel qu il est OBSERVE : la presence d un fichier de verrou ou de PID.

    Corrige le 22/11/2026. Cette fonction disait « ACTIF » pour
    `(data_dir / "collecteurs.lock").exists()`. Un verrou PRESENT n est pas un processus
    VIVANT : un arret brutal le laisse derriere lui, et l ecran affirmait alors une collecte
    qui ne tournait plus. Toute la reparation du lanceur cette nuit reposait sur cette
    distinction, et `tools/etat_collecte_reel.py` existe precisement pour la trancher (il nomme
    meme l etat `PROCESSUS_VIVANTS_MAIS_AUCUNE_DONNEE_FRAICHE`).

    On ne mesure RIEN de plus ici — un ecran rafraichi toutes les deux secondes ne doit pas
    verifier des identites de processus. On dit seulement ce qu on voit : un verrou.
    """
    return "verrou present" if ok else "aucun verrou"


def etat_processus(fichier: Path, motif: str, *, processus=None) -> str:
    """7/12/2026 — Florent : « Aucun écran ne doit bug ». « verrou présent » restait affiché pour un programme mort
    (verrou oublié après un plantage). Le PID du fichier (nombre, ou JSON ``{"pid": …}``) est VÉRIFIÉ : vivant ET bon
    programme (``motif`` dans sa ligne de commande, contre la réutilisation d'un PID) → actif ; sinon ARRÊTÉ ;
    impossible à vérifier → dit tel quel. Coût : une lecture de processus, moins d'une milliseconde."""
    if not fichier.exists():
        return "aucun verrou"
    try:
        brut = fichier.read_text(encoding="utf-8").strip()
        pid = int(json.loads(brut)["pid"]) if brut.startswith("{") else int(brut)
    except (OSError, ValueError, KeyError, TypeError):
        return "verrou présent (PID illisible)"
    try:
        import psutil
    except ImportError:
        return f"verrou présent (PID {pid}, non vérifié)"
    try:
        ligne = " ".join(str(x) for x in (processus or psutil.Process)(pid).cmdline()).lower()
    except psutil.AccessDenied:
        return f"verrou présent (PID {pid}, non vérifié)"
    except Exception:  # noqa: BLE001 - NoSuchProcess, ZombieProcess… : le programme ne tourne pas
        return f"ARRÊTÉ (verrou oublié, PID {pid})"
    if motif.lower() in ligne:
        return f"actif (PID {pid})"
    return f"ARRÊTÉ (PID {pid} = un autre programme)"


def ligne_flux_vides(vides: int, *, un_collecteur_au_moins: bool) -> str:
    """La ligne des flux a zero ligne. Vide si aucun flux n est concerne.

    « En attente de donnees » est une PROMESSE : elle n a de sens que si quelque chose collecte.
    Quand aucun verrou n est present, ces flux n attendent rien — et le dire evite a l operateur
    de croire que la collecte est en cours de demarrage alors qu elle est eteinte.
    """
    if vides <= 0:
        return ""
    if un_collecteur_au_moins:
        return f"    (+ {vides} flux encore vides, en attente de donnees)"
    return f"    (+ {vides} flux vides : aucun verrou de collecteur, rien n arrivera)"


#: UN RUBAN N'EST JAMAIS CHARGÉ EN ENTIER (1/12/2026). L'écran lisait chaque ruban d'un seul `read()` puis
#: `splitlines()` : sans conséquence tant que les rubans repartent de zéro à chaque session. Après un plantage du
#: terminal ils n'avaient pas été déposés au coffre — 59,5 Go dans 31 fichiers, dont un de 15,12 Go : 33 Go lus en
#: quatre minutes, jusqu'à 38 Go réservés, 0,0 Go libre à côté des collecteurs. Lecture par blocs, et au plus un
#: budget par ruban et par passage : l'historique se rattrape en quelques minutes, à mémoire constante.
BLOC_LECTURE = 4 * 1024 * 1024
BUDGET_PAR_PASSAGE = 64 * 1024 * 1024
QUEUE_FILLS = 64


def lire_nouveautes(fich: Path, pos: int, *, garder_lignes: int = 0, budget: int | None = None,
                    bloc: int | None = None) -> tuple[int, int, list[str], bool]:
    """Compte les lignes ENTIÈRES ajoutées à `fich` depuis `pos`, sans jamais charger le ruban.

    Rend `(nouvelle_position, lignes, dernières_lignes, à_jour)`. `dernières_lignes` : les `garder_lignes` dernières
    lignes lues, pour afficher les fills (rien n'est gardé si on ne le demande pas). `à_jour` : la fin du ruban a été
    atteinte ; sinon le budget du passage est épuisé et la suite vient au passage suivant. Une ligne que le
    collecteur est en train d'écrire n'est ni comptée ni perdue : la position s'arrête avant elle.
    """
    budget = BUDGET_PAR_PASSAGE if budget is None else int(budget)
    bloc = BLOC_LECTURE if bloc is None else int(bloc)
    lignes, lu, a_jour = 0, 0, False
    queue: collections.deque[bytes] = collections.deque(maxlen=max(0, garder_lignes))
    reste = b""
    with fich.open("rb") as fh:
        fh.seek(pos)
        while lu < budget:
            morceau = fh.read(min(bloc, budget - lu))
            if not morceau:
                a_jour = True
                break
            lu += len(morceau)
            donnees = reste + morceau
            coupe = donnees.rfind(b"\n") + 1
            if not coupe:
                reste = donnees
                continue
            lignes += donnees.count(b"\n", 0, coupe)
            if garder_lignes:
                queue.extend(donnees[:coupe].split(b"\n")[-(garder_lignes + 1):-1])
            pos += coupe
            reste = donnees[coupe:]
    return pos, lignes, [x.decode("utf-8", errors="replace") for x in queue], a_jour


def boucle(data_dir: Path, *, intervalle: float = 2.0, n_derniers: int = 10) -> int:
    offsets: dict[str, int] = {}
    totaux: dict[str, int] = {}
    precedents: dict[str, int] = {}
    maj_ts: dict[str, float] = {}
    meta: dict[str, tuple[str, bool]] = {}   # path -> (label, est_fill)
    premiere_vue: set[str] = set()
    derniers_fills: list[str] = []
    rattrapes: set[str] = set()              # rubans dont l'historique a été lu jusqu'au bout au moins une fois
    total_initial: int | None = None
    try:
        while True:
            for fich in sorted(data_dir.glob("*.jsonl")):
                cle = str(fich)
                if cle not in meta:
                    meta[cle] = label_pour(fich.name)
                    totaux.setdefault(cle, 0)
                    precedents.setdefault(cle, 0)
                est_fill = meta[cle][1]
                try:
                    taille = fich.stat().st_size
                except OSError:
                    rattrapes.add(cle)      # ruban disparu : rien à rattraper, il ne bloque pas le total
                    continue
                pos = offsets.get(cle, 0)
                if taille < pos:            # fichier reecrit -> repart de 0
                    pos = 0
                if taille <= pos:
                    offsets[cle] = pos
                    rattrapes.add(cle)
                    continue
                try:
                    # JAMAIS le ruban entier : par blocs, au plus un budget par passage (`lire_nouveautes`).
                    offsets[cle], lignes, dernieres, a_jour = lire_nouveautes(
                        fich, pos, garder_lignes=QUEUE_FILLS if est_fill else 0)
                except OSError:
                    continue
                totaux[cle] += lignes
                if a_jour:
                    if lignes and cle in rattrapes:
                        maj_ts[cle] = time.time()   # du NEUF, pas l'historique relu au démarrage
                    rattrapes.add(cle)
                for ligne in dernieres:
                    try:
                        obj = json.loads(ligne)
                    except (ValueError, TypeError):
                        continue
                    if isinstance(obj, dict):
                        txt = formater_fill(obj)
                        if txt:
                            derniers_fills.append(txt)
            derniers_fills[:] = derniers_fills[-n_derniers:]

            # --- rendu ---
            _cls()
            maintenant = time.time()
            print("=" * 74)
            print("  ALINA - ECRAN UNIQUE : TOUS LES COLLECTEURS + TOUTES LES DONNEES")
            print(f"  {time.strftime('%Y-%m-%d %H:%M:%S')}    >>> Appuyez sur  q  pour ARRETER proprement <<<")
            print("=" * 74)
            # 7/12/2026 (« Aucun écran ne doit bug ») : chaque état est VÉRIFIÉ sur son processus.
            etat_sup = etat_processus(data_dir / "collecteurs.lock", "LANCER_COLLECTEURS")
            etat_poll = etat_processus(data_dir / "poll_leaders.pid", "collecter_userfills_poll")
            etat_expl = etat_processus(data_dir / "explorer_autonome.pid", "explorer_autonome")
            sup, poll, expl = (e.startswith("actif") for e in (etat_sup, etat_poll, etat_expl))
            print(f"  Superviseur   : {etat_sup}")
            print(f"  Poll leaders  : {etat_poll}")
            print(f"  Explorer auto : {etat_expl}")
            for ligne_alerte in lignes_ecritures_refusees(data_dir):
                print(ligne_alerte)
            print("-" * 74)

            actifs = sorted(meta, key=lambda c: (-(totaux.get(c, 0) > 0), -totaux.get(c, 0), c))
            grand_total = 0
            vides = 0
            for cle in actifs:
                label = meta[cle][0]
                t = totaux.get(cle, 0)
                grand_total += t
                if t == 0:
                    vides += 1
                    continue
                nom = os.path.basename(cle)
                if cle not in rattrapes:    # historique encore en lecture : ni débit ni fraîcheur inventés
                    precedents[cle] = t
                    print(f"    {label:<24} {t:>10d}  [lecture de l'historique...]")
                    continue
                cadence_lot = CADENCE_LOT.get(nom)
                if cadence_lot:   # flux par lot : "0.0/s" entre passes est NORMAL
                    premiere_vue.add(cle)
                    precedents[cle] = t
                    frais = _frais_lot(cle, cadence_lot, maj_ts.get(cle), maintenant)
                    print(f"    {label:<24} {t:>10d}  [{frais}]")
                    continue
                if cle not in premiere_vue:   # 1re frame : pas de debit gonfle par l'historique
                    premiere_vue.add(cle)
                    precedents[cle] = t
                    dps = 0.0
                else:
                    dps = (t - precedents.get(cle, 0)) / intervalle
                    precedents[cle] = t
                barre = "*" if dps > 0 else " "
                age = maintenant - maj_ts[cle] if cle in maj_ts else None
                if age is None:
                    frais = "    --   "
                elif age < intervalle * 1.5:
                    frais = "a l'instant"
                else:
                    frais = f"il y a {int(age):>4d}s"
                print(f"  {barre} {label:<24} {t:>10d}  ({dps:>6.1f}/s)  {frais}")
            ligne_vides = ligne_flux_vides(vides, un_collecteur_au_moins=any((sup, poll, expl)))
            if ligne_vides:
                print(ligne_vides)
            if total_initial is None and all(c in rattrapes for c in meta):
                total_initial = grand_total   # compté une fois l'historique lu : pas de « nouveaux » gonflés
            nouveaux = (f"{grand_total - total_initial:>8d}" if total_initial is not None
                        else "(lecture de l'historique...)")
            print("-" * 74)
            print(f"  TOTAL : {grand_total:>11d} enregistrements   |   "
                  f"NOUVEAUX cette session : {nouveaux}")
            print("=" * 74)
            print(f"  Derniers fills :")
            if derniers_fills:
                for f in derniers_fills:
                    print(f"   {f}")
            else:
                print("   (en attente de fills...)")
            print("=" * 74, flush=True)
            if _attendre_ou_quitter(intervalle):
                nettoyer_session(data_dir.parent.parent)
                return 0
    except KeyboardInterrupt:
        # Ctrl+C : on nettoie IMMEDIATEMENT depuis Python, avant que le prompt
        # « Terminer O/N ? » du .cmd ne puisse tuer le batch sans nettoyage.
        nettoyer_session(data_dir.parent.parent)
        return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Ecran unique temps reel de la collecte (lecture seule).")
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--intervalle", type=float, default=2.0)
    args = p.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    data_dir = Path(args.root) / "runtime" / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return boucle(data_dir, intervalle=max(0.5, args.intervalle))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
