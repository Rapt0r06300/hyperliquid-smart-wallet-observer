#!/usr/bin/env python3
"""COFFRE TOUJOURS À JOUR, SANS GÊNER LE PC (12/12/2026).

DEMANDE DE FLORENT, le 12/12/2026 : « Il faut trouver absolument une solution pour récupérer toutes les données
nécessaires jusqu'à la date d'aujourd'hui. On doit toujours être à jour au niveau du coffre-fort pour le laboratoire. »
Puis, sur la façon de faire : « Je te laisse choisir, mais il faut qu'on puisse utiliser le laboratoire avec l'IA et ne
pas ralentir mon PC toute la journée ni la nuit je travaille avec ça, il faut pas le perturber ».

CE QUE FAIT CET OUTIL, lancé par une tâche planifiée Windows (toutes les 6 h, sans fenêtre : pythonw) :
* si un passage du Certificateur tourne déjà : il ne fait RIEN (jamais deux passages) ;
* si la mémoire disponible est sous ``SEUIL_MEMOIRE_O`` : il reporte au créneau suivant (le labo et son IA d'abord) ;
* sinon il lance LE Certificateur (``Certificateur Coffre Fort.cmd``), le MÊME passage complet qu'à la main :
  rattrapage des trous à la seconde depuis les vraies sources, scellement, catalogue et plan du labo. Aucune version
  allégée : la qualité des données ne baisse pas. Sans fenêtre (CV_NO_OPEN), sans publication GitHub
  (CV_SANS_PUBLICATION), sans pause finale (CV_NO_PAUSE) ;
* il le garde DISCRET jusqu'à sa fin : classe de priorité INACTIVE (IDLE) dès la création, puis, toutes les quelques
  secondes, chaque processus et chaque fil de son arbre en priorité inactive, disque et mémoire en priorité très basse.
  Le Certificateur ne prend alors que le processeur et le disque que personne d'autre n'utilise ;
* il écrit son état dans ``runtime/data/coffre_a_jour_automatique.json`` et la sortie du passage dans
  ``runtime/logs/coffre_a_jour_automatique/``.

Le Certificateur reste le maître des données : cet outil ne lit ni n'écrit le coffre, il choisit seulement le MOMENT.
``--installer`` / ``--retirer`` / ``--etat`` : la tâche planifiée ``\\Alina\\Coffre a jour``.

16/12/2026 : c'est le LABO qui certifie (Florent : « le labo doit tout faire sauf être le moteur », « Il doit être
entièrement autonome »). Le pilote du labo demande le passage par ``certifier_si_du`` ; la tâche planifiée, désactivée
le 14/12, le reste (un seul déclencheur).
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import psutil

RACINE = Path(__file__).resolve().parents[1]
LANCEUR = "Certificateur Coffre Fort.cmd"
ETAT = Path("runtime") / "data" / "coffre_a_jour_automatique.json"
JOURNAUX = Path("runtime") / "logs" / "coffre_a_jour_automatique"
NOM_TACHE = r"\Alina\Coffre a jour"
SCHEMA = "hypersmart.coffre_a_jour_automatique.v1"
#: mémoire DISPONIBLE minimale pour lancer un passage : en dessous, le labo (et son IA) passent d'abord
SEUIL_MEMOIRE_O = 8 << 30
HEURES_PAR_DEFAUT = 6
#: outils du Certificateur dont la présence seule signale un passage en cours (même lancés à la main)
OUTILS_DU_CERTIFICATEUR = ("sceller_coffre_local.py", "rattrapage_complet.py")
#: 13/12/2026 : RATTRAPAGE.cmd (voie rapide du labo) rattrape et scelle lui-même : sa console est aussi un passage
LANCEURS = (LANCEUR, "RATTRAPAGE.cmd")
#: ``--en-cours`` rend ce code quand un passage tourne déjà (le même que « déjà en cours » de rattrapage_complet.py)
CODE_DEJA_EN_COURS = 3

_IDLE_PRIORITY_CLASS = 0x00000040
_CREATE_NO_WINDOW = 0x08000000
_CREATE_NEW_PROCESS_GROUP = 0x00000200
#: schtasks répond dans la page de code OEM de la console (« é » = 0x82), pas en UTF-8
_SORTIE_CONSOLE = "oem"


def _est_un_passage(nom: str, ligne: str) -> bool:
    nom = (nom or "").lower()
    ligne_min = (ligne or "").lower()
    if nom == "cmd.exe" and any(lanceur.lower() in ligne_min for lanceur in LANCEURS):
        return True
    return nom.startswith("python") and any(outil in ligne_min for outil in OUTILS_DU_CERTIFICATEUR)


def certificateur_en_cours(processus: Iterable[tuple[str, str]]) -> bool:
    """Vrai si un passage du Certificateur tourne : sa console ``cmd.exe`` ou l'un de ses outils lourds."""
    return any(_est_un_passage(nom, ligne) for nom, ligne in processus)


def _ancetres() -> set[int]:
    """La console qui m'a lancé et ses parents : RATTRAPAGE.cmd ne doit pas se trouver « déjà en cours » lui-même."""
    with contextlib.suppress(Exception):
        return {p.pid for p in psutil.Process().parents()}
    return set()


def dire_si_en_cours(processus: Iterable[tuple[str, str]] | None = None) -> int:
    """``--en-cours`` : 0 si aucun passage ne tourne, ``CODE_DEJA_EN_COURS`` sinon, en disant lequel."""
    vus = list(processus) if processus is not None else _processus_du_systeme(exclure=_ancetres())
    en_cours = [(nom, ligne) for nom, ligne in vus if _est_un_passage(nom, ligne)]
    if not en_cours:
        print("[LIBRE] Aucun passage du Certificateur ni rattrapage en cours.", flush=True)
        return 0
    for nom, ligne in en_cours[:5]:
        print(f"[DEJA EN COURS] {nom} : {' '.join(ligne.split())[:170]}", flush=True)
    return CODE_DEJA_EN_COURS


def decider(*, en_cours: bool, memoire_disponible_o: int, seuil_o: int = SEUIL_MEMOIRE_O) -> tuple[bool, str]:
    if en_cours:
        return False, "DEJA_EN_COURS"
    if int(memoire_disponible_o) < int(seuil_o):
        return False, "MEMOIRE_INSUFFISANTE"
    return True, "LANCE"


def environnement(base: Mapping[str, str]) -> dict[str, str]:
    env = dict(base)
    env.update({"CV_NO_OPEN": "1", "CV_NO_PAUSE": "1", "CV_SANS_PUBLICATION": "1", "CV_AUTOMATIQUE": "1"})
    return env


def ligne_de_commande(lanceur: Path) -> str:
    # /s + guillemets doublés : cmd garde le chemin entier même avec des espaces (« Projet invest »).
    return f'cmd.exe /d /s /c ""{lanceur}""'


def _processus_du_systeme(exclure: Iterable[int] = ()) -> list[tuple[str, str]]:
    ignores = {os.getpid(), *exclure}
    vus: list[tuple[str, str]] = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        if p.info["pid"] in ignores:
            continue
        with contextlib.suppress(Exception):
            vus.append((p.info["name"] or "", " ".join(p.info["cmdline"] or [])))
    return vus


# --- discrétion : processeur, disque et mémoire en priorité très basse --------------------------------------------
class _PrioriteMemoire(ctypes.Structure):
    _fields_ = [("MemoryPriority", ctypes.c_ulong)]


_MEMORY_PRIORITY_VERY_LOW = 1
_THREAD_PRIORITY_IDLE = -15
_k32: Any = None


def _kernel32() -> Any:
    global _k32
    if _k32 is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenThread.restype = ctypes.c_void_p
        k.OpenThread.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        k.OpenProcess.restype = ctypes.c_void_p
        k.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        k.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
        k.SetThreadInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
        k.SetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        _k32 = k
    return _k32


def _memoire_tres_basse_processus(pid: int) -> bool:
    k = _kernel32()
    h = k.OpenProcess(0x0200, 0, pid)                     # PROCESS_SET_INFORMATION
    if not h:
        return False
    try:
        m = _PrioriteMemoire(_MEMORY_PRIORITY_VERY_LOW)
        return bool(k.SetProcessInformation(h, 0, ctypes.byref(m), ctypes.sizeof(m)))   # ProcessMemoryPriority
    finally:
        k.CloseHandle(h)


def _fil_inactif(tid: int) -> bool:
    k = _kernel32()
    h = k.OpenThread(0x0020 | 0x0040, 0, tid)              # THREAD_SET_INFORMATION | THREAD_QUERY_INFORMATION
    if not h:
        return False
    try:
        m = _PrioriteMemoire(_MEMORY_PRIORITY_VERY_LOW)
        k.SetThreadInformation(h, 0, ctypes.byref(m), ctypes.sizeof(m))                 # ThreadMemoryPriority
        return bool(k.SetThreadPriority(h, _THREAD_PRIORITY_IDLE))
    finally:
        k.CloseHandle(h)


def rendre_discret(processus: Iterable[psutil.Process], *, fils_deja: set[int]) -> dict[str, int]:
    """Classe IDLE, disque très bas, mémoire très basse, chaque fil en priorité inactive. Idempotent."""
    bilan = {"processus": 0, "fils": 0, "refus": 0}
    for p in processus:
        try:
            if p.nice() != psutil.IDLE_PRIORITY_CLASS:
                p.nice(psutil.IDLE_PRIORITY_CLASS)
            if p.ionice() != psutil.IOPRIO_VERYLOW:
                p.ionice(psutil.IOPRIO_VERYLOW)
            if not _memoire_tres_basse_processus(p.pid):
                bilan["refus"] += 1
            bilan["processus"] += 1
            for t in p.threads():
                if t.id in fils_deja:
                    continue
                if _fil_inactif(t.id):
                    fils_deja.add(t.id)
                    bilan["fils"] += 1
                else:
                    bilan["refus"] += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return bilan


# --- état -----------------------------------------------------------------------------------------------------------
def _lire_etat(racine: Path, etat_rel: Path = ETAT) -> dict[str, Any]:
    try:
        d = json.loads((racine / etat_rel).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _ecrire_etat(racine: Path, etat: Mapping[str, Any], etat_rel: Path = ETAT) -> None:
    chemin = racine / etat_rel
    chemin.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=chemin.name + ".", suffix=".tmp", dir=chemin.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(dict(etat), f, ensure_ascii=False, indent=2)
        for essai in range(20):
            try:
                os.replace(tmp, chemin)
                return
            except PermissionError:
                time.sleep(0.05 * (essai + 1))
        raise PermissionError(f"état non remplacé : {chemin}")
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def _maintenant_ms() -> int:
    return int(time.time() * 1000)


def lancer_et_garder(racine: Path, *, pas_s: float = 5.0, etat: dict[str, Any],
                     nom_lanceur: str = LANCEUR, etat_rel: Path = ETAT,
                     journaux_rel: Path = JOURNAUX) -> dict[str, Any]:
    """Lance le passage complet (IDLE, sans fenêtre), le garde discret jusqu'à sa fin, rend son bilan."""
    lanceur = racine / nom_lanceur
    if not lanceur.is_file():
        raise FileNotFoundError(lanceur)
    journaux = racine / journaux_rel
    journaux.mkdir(parents=True, exist_ok=True)
    journal = journaux / f"{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.log"
    passage: dict[str, Any] = {"debut_ms": _maintenant_ms(), "journal": str(journal), "code": None, "fin_ms": None}
    with open(journal, "ab") as sortie:
        proc = subprocess.Popen(
            ligne_de_commande(lanceur), cwd=str(racine), env=environnement(os.environ),
            stdin=subprocess.DEVNULL, stdout=sortie, stderr=subprocess.STDOUT,
            creationflags=_IDLE_PRIORITY_CLASS | _CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP,
        )
        passage["pid"] = proc.pid
        etat["dernier_passage"] = passage
        etat["en_cours"] = True
        _ecrire_etat(racine, etat, etat_rel)
        fils_deja: set[int] = set()
        cumul = {"processus_vus": 0, "fils_abaisses": 0, "refus": 0}
        racine_proc = psutil.Process(proc.pid)
        while proc.poll() is None:
            try:
                arbre = [racine_proc, *racine_proc.children(recursive=True)]
            except psutil.NoSuchProcess:
                break
            b = rendre_discret(arbre, fils_deja=fils_deja)
            cumul["processus_vus"] = max(cumul["processus_vus"], b["processus"])
            cumul["fils_abaisses"] += b["fils"]
            cumul["refus"] += b["refus"]
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=pas_s)
        passage["code"] = proc.wait()
    passage["fin_ms"] = _maintenant_ms()
    passage["discretion"] = cumul
    etat["en_cours"] = False
    return passage


def passage(racine: Path, *, processus: Sequence[tuple[str, str]] | None = None,
            memoire_disponible_o: int | None = None, seuil_o: int = SEUIL_MEMOIRE_O,
            pas_s: float = 5.0, nom_lanceur: str = LANCEUR,
            en_cours: Callable[[Sequence[tuple[str, str]]], bool] = certificateur_en_cours,
            etat_rel: Path = ETAT, journaux_rel: Path = JOURNAUX, schema: str = SCHEMA) -> dict[str, Any]:
    """``en_cours``, ``etat_rel``, ``journaux_rel``, ``schema`` : 13/12/2026, réutilisé par
    ``telechargements_a_jour_automatique`` (TELECHARGER_DONNEES.cmd, son propre état et ses propres journaux)."""
    racine = Path(racine)
    vus = list(processus) if processus is not None else _processus_du_systeme()
    memoire = int(psutil.virtual_memory().available if memoire_disponible_o is None else memoire_disponible_o)
    lancer, raison = decider(en_cours=en_cours(vus), memoire_disponible_o=memoire, seuil_o=seuil_o)
    etat = _lire_etat(racine, etat_rel)
    etat["schema"] = schema
    etat["derniere_decision"] = {"ms": _maintenant_ms(), "raison": raison, "memoire_disponible_o": memoire,
                                 "seuil_memoire_o": int(seuil_o)}
    if not lancer:
        _ecrire_etat(racine, etat, etat_rel)
        return etat
    etat["dernier_passage"] = lancer_et_garder(racine, pas_s=pas_s, etat=etat, nom_lanceur=nom_lanceur,
                                               etat_rel=etat_rel, journaux_rel=journaux_rel)
    _ecrire_etat(racine, etat, etat_rel)
    return etat


# --- Optional legacy launcher helper; the autonomous lab does not call it -------------------------------
# The operator-triggered Certificateur is canonical. Keep this helper for compatibility with existing disabled-task
# installations; it is not wired into the laboratory or the manual Certificateur launcher.
LANCEMENT_PAR_LE_LABO = Path("runtime") / "labo_autonome" / "CERTIFICATION_LANCEE.json"
JOURNAL_DU_LABO = JOURNAUX / "demandes_du_labo.log"
#: options de cet outil qui ne lancent AUCUN passage (simples contrôles ou réglage de la tâche)
_OPTIONS_SANS_PASSAGE = ("--en-cours", "--etat", "--installer", "--retirer")
_BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


def gardien_en_cours(processus: Iterable[tuple[str, str]]) -> bool:
    """Vrai si cet outil garde déjà un passage (demandé par le labo ou par l'ancienne tâche planifiée). Un simple
    contrôle (``--en-cours``, ``--etat``…) ou un terminal qui cite le nom n'en est pas un."""
    for nom, ligne in processus:
        if not (nom or "").lower().startswith("python"):
            continue
        mots = [m.strip('"').replace("\\", "/").rsplit("/", 1)[-1].lower() for m in (ligne or "").split()]
        if "coffre_a_jour_automatique.py" in mots and not any(option in mots for option in _OPTIONS_SANS_PASSAGE):
            return True
    return False


def _poussee_en_cours() -> bool:
    from labo_autonome_machine import _processus, classer_les_processus

    return bool(classer_les_processus(_processus(), les_miens=set())["poussee_en_cours"])


def certifier_si_du(racine: Path, *, popen: Callable[..., Any] | None = None, maintenant: float | None = None,
                    processus: Callable[[], Iterable[tuple[str, str]]] | None = None,
                    memoire_disponible_o: int | None = None, poussee: Callable[[], bool] | None = None,
                    seuil_o: int = SEUIL_MEMOIRE_O, heures: int = HEURES_PAR_DEFAUT) -> bool:
    """Lance le passage complet (détaché, sans fenêtre, gardé discret par ``passage``) s'il est dû. Vrai s'il vient de
    partir. Jamais deux passages, jamais pendant une poussée GitHub. Le témoin n'est écrit qu'APRÈS un lancement réussi :
    un lancement raté, ou une mémoire qui manque, se réessaie au tour suivant au lieu d'attendre 6 heures."""
    racine = Path(racine)
    t = time.time() if maintenant is None else float(maintenant)
    try:
        dernier = float(json.loads((racine / LANCEMENT_PAR_LE_LABO).read_text(encoding="utf-8"))["ts"])
    except (OSError, ValueError, KeyError, TypeError):
        dernier = None
    if dernier is not None and t - dernier < heures * 3600:
        return False
    if (poussee or _poussee_en_cours)():
        return False
    vus = list((processus or _processus_du_systeme)())
    if certificateur_en_cours(vus) or gardien_en_cours(vus):
        return False
    # Ne pas certifier pendant qu'une phase du labo lit les téléchargements, qu'une archive
    # CryptoHFTData est en cours, ou qu'un envoi lit/copier les mêmes données.
    import cryptohftdata_au_besoin as telechargements
    import labo_envoi_github as envoi

    if telechargements.telechargement_en_cours(vus):
        return False
    if envoi.envoi_en_cours([{"nom": nom, "commande": ligne} for nom, ligne in vus], racine):
        return False
    memoire = int(psutil.virtual_memory().available if memoire_disponible_o is None else memoire_disponible_o)
    if memoire < int(seuil_o):
        return False
    _lancer_pour_le_labo(racine, popen, t)
    return True


def _lancer_pour_le_labo(racine: Path, popen: Callable[..., Any] | None, t: float) -> None:
    journal = racine / JOURNAL_DU_LABO
    journal.parent.mkdir(parents=True, exist_ok=True)
    with journal.open("ab") as sortie:
        (popen or subprocess.Popen)(
            [sys.executable, "-X", "utf8", "-I", str(RACINE / "tools" / "coffre_a_jour_automatique.py"),
             "--root", str(racine)],
            stdout=sortie, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=str(racine),
            creationflags=_CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP | _BELOW_NORMAL_PRIORITY_CLASS)
    (racine / LANCEMENT_PAR_LE_LABO).parent.mkdir(parents=True, exist_ok=True)
    (racine / LANCEMENT_PAR_LE_LABO).write_text(json.dumps({"ts": t}), encoding="utf-8")


# --- tâche planifiée --------------------------------------------------------------------------------------------------
def xml_tache(*, pythonw: Path, script: Path, racine: Path, heures: int, debut: str,
              description: str | None = None) -> str:
    arguments = f'"{script}" --root "{racine}"'
    if description is None:
        description = (f"Coffre toujours a jour pour le labo (Florent, 12/12/2026) : toutes les {heures} h, un passage "
                       "complet du Certificateur, discret (priorite inactive, disque et memoire tres bas), jamais deux "
                       f"a la fois, reporte si la memoire manque. Etat : {ETAT}")
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{escape(description)}</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <Repetition>
        <Interval>PT{int(heures)}H</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>{escape(debut)}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(str(pythonw))}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      <WorkingDirectory>{escape(str(racine))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _prochain_creneau(heures: int, *, maintenant: dt.datetime | None = None, decalage_h: int = 0) -> str:
    """Premier créneau à XX:30 au moins 10 minutes dans le futur, aligné sur des multiples de ``heures`` depuis 00:30
    (+ ``decalage_h`` : 13/12/2026, les téléchargements tombent ENTRE deux passages du Certificateur)."""
    t = maintenant or dt.datetime.now()
    jour = t.replace(hour=0, minute=30, second=0, microsecond=0) + dt.timedelta(hours=int(decalage_h))
    while jour < t + dt.timedelta(minutes=10):
        jour += dt.timedelta(hours=int(heures))
    return jour.strftime("%Y-%m-%dT%H:%M:%S")


def installer(racine: Path, *, heures: int, nom_tache: str = NOM_TACHE, script: Path | None = None,
             description: str | None = None, decalage_h: int = 0) -> int:
    pythonw = racine / "tools" / "python" / "pythonw.exe"
    script = script or racine / "tools" / Path(__file__).name
    texte = xml_tache(pythonw=pythonw, script=script, racine=racine, heures=heures,
                      debut=_prochain_creneau(heures, decalage_h=decalage_h), description=description)
    fd, tmp = tempfile.mkstemp(suffix=".xml")
    os.close(fd)
    try:
        Path(tmp).write_text(texte, encoding="utf-16")
        r = subprocess.run(["schtasks", "/Create", "/TN", nom_tache, "/XML", tmp, "/F"], capture_output=True, text=True,
                       encoding=_SORTIE_CONSOLE, errors="replace")
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
    print((r.stdout or "") + (r.stderr or ""), end="")
    return r.returncode


def retirer(nom_tache: str = NOM_TACHE) -> int:
    r = subprocess.run(["schtasks", "/Delete", "/TN", nom_tache, "/F"], capture_output=True, text=True,
                       encoding=_SORTIE_CONSOLE, errors="replace")
    print((r.stdout or "") + (r.stderr or ""), end="")
    return r.returncode


def afficher_etat(racine: Path, nom_tache: str = NOM_TACHE, etat_rel: Path = ETAT) -> int:
    r = subprocess.run(["schtasks", "/Query", "/TN", nom_tache, "/V", "/FO", "LIST"], capture_output=True, text=True,
                       encoding=_SORTIE_CONSOLE, errors="replace")
    lignes = [ligne for ligne in (r.stdout or "").splitlines()
              if ligne.split(":", 1)[0].strip() in {"Nom de la tâche", "TaskName", "Prochaine exécution",
                                                    "Next Run Time", "Statut", "Status", "Dernier résultat",
                                                    "Last Result", "Heure de la dernière exécution", "Last Run Time"}]
    print("\n".join(lignes) if lignes else "Tâche planifiée absente.")
    print(json.dumps(_lire_etat(racine, etat_rel), ensure_ascii=False, indent=2))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--installer", action="store_true", help="installer (ou remplacer) la tâche planifiée")
    p.add_argument("--retirer", action="store_true", help="retirer la tâche planifiée")
    p.add_argument("--etat", action="store_true", help="afficher la tâche planifiée et le dernier passage")
    p.add_argument("--heures", type=int, default=HEURES_PAR_DEFAUT)
    p.add_argument("--en-cours", action="store_true",
                   help=f"dire si un passage tourne déjà (code {CODE_DEJA_EN_COURS}) ; 0 sinon ; ne lance rien "
                        "(13/12/2026 : contrôle de départ de RATTRAPAGE.cmd)")
    a = p.parse_args(argv)
    if a.en_cours:
        return dire_si_en_cours()
    racine = Path(a.root).resolve()
    if a.installer:
        return installer(racine, heures=a.heures)
    if a.retirer:
        return retirer()
    if a.etat:
        return afficher_etat(racine)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    etat = passage(racine)
    code = (etat.get("dernier_passage") or {}).get("code") if etat["derniere_decision"]["raison"] == "LANCE" else 0
    return int(code or 0)


if __name__ == "__main__":
    raise SystemExit(main())
