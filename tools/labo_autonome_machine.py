"""CE QUE LE PILOTE DU LABO FAIT SUR LA MACHINE : reconnaitre les autres programmes, lancer un outil du labo et l'attendre,
le mettre en pause pendant une poussee GitHub. Separe de ``labo_autonome.py`` le 2/12/2026.

PAPER / lecture seule : aucun ordre, aucune cle. Le pilote ne lance que des outils du labo, avec les variables qui
interdisent toute execution reelle ; il ne touche a aucun processus qui n'est pas le sien.
"""
from __future__ import annotations

import contextlib
import os
import statistics
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

import psutil

RACINE = Path(__file__).resolve().parents[1]
DUREE_MAX_LEGER_S = 3_600.0
#: 15/12/2026 (tache F) : une etape qui depasse ce temps affiche une ligne de vie a l'ecran (etape, avancement, RAM),
#: puis une par periode. Un juge leger ecrit dans un fichier : sans elle, l'ecran restait muet 5 minutes.
LIGNE_DE_VIE_S = 20.0
PAPIER = {"HL_ENABLE_MAINNET_EXECUTION": "0", "HL_ENABLE_TESTNET_EXECUTION": "0", "REAL_MAINNET_TRADING": "false",
          "TESTNET_ONLY": "true", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
MOTEURS = ("labo_deux_phases.py", "alina_quant_lab_console.py", "conduire_labo_par_tranches.py")
POUSSEES = ("alina_git_code_sync.py", "sync_complete_clone.py")


def classer_les_processus(processus: Iterable[Mapping[str, Any]], *, les_miens: set[int]) -> dict[str, bool]:
    """Ce que la machine fait d'autre : une poussee GitHub, le remplissage du coffre, un autre moteur du labo.

    Seul un vrai Python qui EXECUTE l'outil compte : un terminal dont la ligne de commande cite le nom d'un script
    (le texte d'une recherche, d'un script) n'est pas ce script."""
    def python(p: Mapping[str, Any], script: str) -> bool:
        # Le script EXECUTE : un argument dont le nom de fichier est celui de l'outil. Un code passe par « -c » qui ne fait
        # que citer ce nom (une commande de controle) ne compte pas.
        if not str(p.get("nom") or "").lower().startswith("python"):
            return False
        arguments = p.get("arguments") or str(p.get("commande") or "").split()
        return any(str(a).replace("\\", "/").rsplit("/", 1)[-1].strip('"') == script for a in arguments)

    vu = {"poussee_en_cours": False, "coffre_en_remplissage": False, "autre_moteur": False}
    for p in processus:
        nom, commande = str(p.get("nom") or "").lower(), str(p.get("commande") or "")
        if ((nom == "cmd.exe" and ("pousser-github" in commande.lower() or "alina_sync_complete" in commande.lower()))
                or any(python(p, script) for script in POUSSEES)
                or (nom.startswith("git") and (" push" in commande or "send-pack" in commande))):
            vu["poussee_en_cours"] = True
        if python(p, "sceller_coffre_local.py"):
            vu["coffre_en_remplissage"] = True
        if p.get("pid") not in les_miens and any(python(p, script) for script in MOTEURS):
            vu["autre_moteur"] = True
    return vu


def _arbre(pid: int) -> list[psutil.Process]:
    try:
        parent = psutil.Process(pid)
        return [parent, *parent.children(recursive=True)]
    except psutil.Error:
        return []


def _ceder_le_disque(arbre: list[psutil.Process]) -> None:
    """12/12/2026 : un outil lourd et ses enfants passent en priorité DISQUE très basse.

    Sous Windows, la classe CPU « inactive » n'abaisse pas la priorité d'entrées-sorties. Mesure du 12/12 00:45 :
    les juges écrivaient 32 Mo/s de fichiers temporaires à priorité disque normale, et le collecteur natif, dont
    chaque manifeste finit par un fsync, a cessé de battre plus de dix minutes. Le labo attend ; les collecteurs non.
    """
    if os.name != "nt":
        return
    for p in arbre:
        with contextlib.suppress(psutil.Error, OSError, ValueError, AttributeError):
            # 19/12/2026 : sauf ``compact`` (compression sans perte d'une tranche publiée) : Windows compresse avec SA
            # priorité ; en très basse elle restait bloquée derrière les collecteurs (7 s en normale, 0 tick jeté).
            if p.name().lower() == "compact.exe":
                continue
            if p.ionice() != psutil.IOPRIO_VERYLOW:
                p.ionice(psutil.IOPRIO_VERYLOW)


def _processus() -> list[dict[str, Any]]:
    vus = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        arguments = [str(a) for a in (p.info["cmdline"] or [])]
        vus.append({"pid": p.info["pid"], "nom": p.info["name"] or "", "commande": " ".join(arguments), "arguments": arguments})
    return vus


def _memoire_libre_go(lectures: int = 5, pas_s: float = 1.0) -> float:
    """La mediane de quelques lectures : le 1/12 la memoire libre oscillait de 0 a 12 Go en dix secondes."""
    valeurs = []
    for rang in range(lectures):
        valeurs.append(psutil.virtual_memory().available / 1e9)
        if rang + 1 < lectures:
            time.sleep(pas_s)
    return round(statistics.median(valeurs), 1)


def lancer_un_outil(commande: list[str], *, lourd: bool = False, sortie: Path | None = None, racine: Path = RACINE,
                    periode_s: float = 5.0, battement: Callable[[int], None] | None = None) -> dict[str, Any]:
    """Lance un outil du labo et attend sa fin. ``lourd`` : priorite basse, memoire mesuree, et PAUSE pendant une
    poussee GitHub (le labo cede sa memoire, il reprend seul). ``sortie`` : ce que l'outil affiche va dans ce fichier."""
    env = {**os.environ, **PAPIER, "PYTHONPATH": os.pathsep.join([str(racine / "src"), str(racine), str(racine / "tools")])}
    options: dict[str, Any] = {"cwd": str(racine), "env": env, "stdin": subprocess.DEVNULL}
    if lourd and os.name == "nt":
        options["creationflags"] = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)
    flux = None
    if sortie is not None:
        Path(sortie).parent.mkdir(parents=True, exist_ok=True)
        flux = open(sortie, "w", encoding="utf-8", errors="replace")  # noqa: SIM115 - ferme dans le finally
        options.update(stdout=flux, stderr=subprocess.STDOUT)
    debut, pic, tours, en_pause, enfant = time.time(), 0.0, 0, [], None
    vie_a, etape = time.time(), _nom_de_l_etape(commande)
    try:
        enfant = subprocess.Popen([str(c) for c in commande], **options)
        if lourd:
            _ceder_le_disque(_arbre(enfant.pid))
        while True:
            try:
                enfant.wait(timeout=periode_s)
                break
            except subprocess.TimeoutExpired:
                pass
            arbre = _arbre(enfant.pid)
            if lourd:
                _ceder_le_disque(arbre)
            ram = None
            with contextlib.suppress(psutil.Error):
                ram = sum(p.memory_info().rss for p in arbre) / 1e9
                pic = max(pic, ram)
            # Seulement pour une étape qui écrit dans un fichier (muette à l'écran) ; la phase 1 et la phase 2 écrivent
            # déjà dans la fenêtre (Claude, 15/12/2026, en appliquant la tâche F de Grok Bot).
            if sortie is not None and time.time() - vie_a >= LIGNE_DE_VIE_S:
                vie_a = time.time()
                with contextlib.suppress(Exception):          # une ligne de vie n'arrete jamais le calcul
                    print(ligne_de_vie(etape, time.time() - debut, ram, sortie), flush=True)
            tours += 1
            if lourd and battement is not None:
                with contextlib.suppress(Exception):             # dire une pause n'arrete jamais le calcul
                    battement(enfant.pid)
            if not lourd and time.time() - debut > DUREE_MAX_LEGER_S:
                for p in reversed(arbre):
                    with contextlib.suppress(psutil.Error):
                        p.kill()
            if lourd and tours % 3 == 0:
                pousse = classer_les_processus(_processus(), les_miens=set())["poussee_en_cours"]
                if pousse and not en_pause:
                    en_pause = _mettre_en_pause(arbre)
                    print(f"   [{time.strftime('%H:%M:%S')}] poussée GitHub en cours : le labo se met en pause et rend sa mémoire.", flush=True)
                elif en_pause and not pousse:
                    _reprendre(en_pause)
                    en_pause = []
                    print(f"   [{time.strftime('%H:%M:%S')}] poussée terminée : le labo reprend.", flush=True)
    finally:
        _reprendre(en_pause)
        if flux is not None:
            flux.close()
    return {"code": enfant.returncode if enfant is not None else -1, "duree_s": round(time.time() - debut, 1), "pic_go": round(pic, 2)}


def _nom_de_l_etape(commande: list[str]) -> str:
    """Le script lance et ses deux premiers arguments : ce que l'ecran doit nommer."""
    textes = [str(c) for c in commande]
    script = next((i for i, t in enumerate(textes) if t.endswith(".py")), None)
    if script is None:
        return " ".join(Path(t).name for t in textes[:3])
    return " ".join([Path(textes[script]).name, *textes[script + 1:script + 3]])


def _derniere_ligne_ecrite(sortie: Path | None, octets: int = 4_096) -> str:
    """La derniere ligne non vide que l'outil a ecrite dans son fichier (son avancement), lue sans le bloquer."""
    if sortie is None:
        return ""
    try:
        with open(sortie, "rb") as flux:
            flux.seek(0, os.SEEK_END)
            flux.seek(max(0, flux.tell() - octets))
            lignes = [x.strip() for x in flux.read().decode("utf-8", errors="replace").splitlines() if x.strip()]
    except OSError:
        return ""
    return lignes[-1][:160] if lignes else ""


def ligne_de_vie(etape: str, duree_s: float, ram_go: float | None, sortie: Path | None) -> str:
    """« etape, avancement, RAM » : l'avancement est la derniere ligne ecrite par l'outil (vide s'il n'ecrit rien)."""
    avancement = _derniere_ligne_ecrite(sortie) or "(rien d'ecrit encore)"
    return (f"   [vie {time.strftime('%H:%M:%S')}] {etape} | {duree_s:.0f} s | RAM {'?' if ram_go is None else f'{ram_go:.2f} Go'}"
            f" | {avancement}")


def _mettre_en_pause(arbre: list[psutil.Process]) -> list[psutil.Process]:
    import garde_memoire_labo as garde

    arretes = []
    for p in arbre:
        with contextlib.suppress(psutil.Error):
            p.suspend()
            arretes.append(p)
            garde.rendre_la_memoire(p.pid)
    return arretes


def _reprendre(arretes: list[psutil.Process]) -> None:
    for p in arretes:
        with contextlib.suppress(psutil.Error):
            p.resume()
