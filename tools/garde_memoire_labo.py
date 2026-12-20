r"""GARDE MEMOIRE D'UN PASSAGE DU LABO (1/12/2026). Les collecteurs passent d'abord.

POURQUOI. Le 1/12, ``LANCER_LAB_QUANT_COPY_VAULT.cmd once`` a ete lance a cote des collecteurs : sa premiere etape
(``etude_copiabilite.py``) a pris 4,65 Go en 45 secondes et la memoire libre de la machine est tombee a 0,0 Go. Les
collecteurs ont survecu (Windows a pagine leur memoire), mais c'etait une question de secondes. Le labo n'avait AUCUNE
garde memoire sur cette etape.

CE QUE FAIT CE GARDE. Il surveille UNE fenetre : celle du lanceur du labo (``--parent`` : la fenetre qui l'a lance par
``start /B`` ; ou ``--pid``). Toutes les ``--periode-s`` secondes il lit la memoire libre. Sous ``--seuil-go`` :
  * il arrete l'ETAPE LOURDE du labo -- l'enfant direct de la fenetre dont l'arbre contient un Python de plus de
    ``--rss-min-mo`` -- avec tout son arbre ; le lanceur passe alors a la suite et dit pourquoi ;
  * il ne touche NI a lui-meme, NI au surveillant de fermeture du lanceur (petit), NI a aucun processus hors de cette
    fenetre : il ne cherche personne par son nom, il ne connait que la fenetre qu'on lui a donnee ;
  * si la memoire manque sans que le labo pese, il n'arrete rien et le note une fois par minute ;
  * il ecrit en clair, dans ``--marqueur``, ce qui a ete arrete et pourquoi (le lanceur l'affiche a la fin) ;
  * il continue de veiller (les etapes suivantes du lanceur sont gardees aussi) et s'arrete quand la fenetre se ferme.

Un numero de processus seul ne suffit pas : Windows les reutilise. La fenetre est identifiee par son numero ET son
instant de creation ; si l'un des deux change, le garde s'arrete sans rien toucher. Aucun collecteur n'est jamais vise.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
JOURNAL = Path("runtime") / "reports" / "copy_vault_quant_lab" / "GARDE_MEMOIRE_LABO.ndjson"
#: 1/12 : a 2,5 Go et 1,5 s, la memoire libre etait deja a 1,32 Go au moment de l'arret (le labo prend ~1 Go/s).
SEUIL_GO, PERIODE_S, RSS_MIN_MO, RAPPEL_S = 3.0, 1.0, 300.0, 60.0


def identite(pid: int, *, processus=psutil.Process) -> float | None:
    """Instant de creation du processus : avec son numero, il l'identifie (un numero seul est reutilise par Windows)."""
    try:
        return float(processus(pid).create_time())
    except psutil.Error:
        return None


def meme_fenetre(pid: int, origine: float | None, *, processus=psutil.Process) -> bool:
    """La fenetre surveillee est-elle toujours LA MEME (meme numero ET meme instant de creation) ?"""
    return origine is not None and identite(pid, processus=processus) == origine


def fenetre_appelante(moi=None, *, niveaux: int = 3) -> int | None:
    """Numero de la fenetre ``cmd.exe`` qui a lance ce garde, en remontant au plus ``niveaux`` parents : le relais
    « py » ou le Python d'un venv s'intercalent parfois. Aucune fenetre cmd : None, et rien n'est garde."""
    p = psutil.Process() if moi is None else moi
    for _ in range(niveaux):
        try:
            p = p.parent()
            if p is None:
                return None
            if p.name().lower() == "cmd.exe":
                return p.pid
        except psutil.Error:
            return None
    return None


def etapes_lourdes(pid_fenetre: int, *, rss_min_mo: float = RSS_MIN_MO, moi: int | None = None,
                   processus=psutil.Process) -> list:
    """Les processus a arreter : pour chaque enfant DIRECT de la fenetre dont l'arbre contient au moins un Python de plus
    de ``rss_min_mo`` Mo, cet enfant et tout son arbre. Le garde lui-meme (``moi``) et les petits assistants du lanceur
    ne sont jamais vises."""
    moi = os.getpid() if moi is None else moi
    try:
        enfants = processus(pid_fenetre).children()
    except psutil.Error:
        return []
    a_arreter: list = []
    for enfant in enfants:
        if enfant.pid == moi:
            continue
        try:
            arbre = [p for p in [enfant, *enfant.children(recursive=True)] if p.pid != moi]
            lourd = any(p.name().lower().startswith("python") and p.memory_info().rss >= rss_min_mo * 1e6 for p in arbre)
        except psutil.Error:
            continue
        if lourd:
            a_arreter.extend(arbre)
    return a_arreter


def _ecrire(journal: Path, ligne: dict) -> None:
    journal.parent.mkdir(parents=True, exist_ok=True)
    with journal.open("a", encoding="utf-8", newline="\n") as h:
        h.write(json.dumps(ligne, ensure_ascii=False) + "\n")


def _message(libre_go: float, seuil_go: float, nombre: int) -> str:
    return (f"[MEMOIRE] Le labo a ete arrete pour proteger les collecteurs : il ne restait que {libre_go:.1f} Go de\n"
            f"          memoire libre (seuil {seuil_go:.1f} Go) ; {nombre} processus du labo arretes.\n"
            "          Rien n'est casse, aucune donnee n'est perdue, les collecteurs continuent.\n"
            "          Relancer le labo quand la machine est moins chargee.\n")


def veiller(pid: int, *, seuil_go: float, periode_s: float, journal: Path, memoire=None, dormir=time.sleep,
            vivant=psutil.pid_exists, descendants=etapes_lourdes, continuer: bool = False, marqueur: Path | None = None,
            horloge=time.time) -> dict:
    """Veille tant que ``vivant(pid)``. Sous le seuil : arrete ``descendants(pid)`` (rien s'il n'y a rien de lourd).
    ``continuer`` : reste en veille apres une intervention (sinon rend le bilan de la premiere)."""
    memoire = memoire or (lambda: psutil.virtual_memory().available / 1e9)
    plus_bas, interventions, dernier_rappel = float("inf"), 0, None
    while vivant(pid):
        libre = memoire()
        plus_bas = min(plus_bas, libre)
        if libre < seuil_go:
            cibles = descendants(pid)
            if cibles:
                arretes = []
                for p in cibles:
                    try:
                        p.kill()
                        arretes.append(p.pid)
                    except psutil.Error:
                        continue
                interventions += 1
                bilan = {"raison": "MEMOIRE_BASSE", "libre_go": round(libre, 2), "seuil_go": seuil_go, "arretes": arretes,
                         "a": horloge()}
                _ecrire(journal, bilan)
                if marqueur is not None:
                    marqueur.parent.mkdir(parents=True, exist_ok=True)
                    with marqueur.open("a", encoding="utf-8", newline="\n") as h:
                        h.write(_message(libre, seuil_go, len(arretes)))
                if not continuer:
                    return bilan
            elif dernier_rappel is None or horloge() - dernier_rappel >= RAPPEL_S:
                dernier_rappel = horloge()                       # la memoire manque, mais le labo n'y est pour rien
                _ecrire(journal, {"raison": "MEMOIRE_BASSE_HORS_LABO", "libre_go": round(libre, 2), "seuil_go": seuil_go,
                                  "a": dernier_rappel})
        dormir(periode_s)
    return {"raison": "FENETRE_FERMEE", "interventions": interventions,
            "plus_bas_go": None if plus_bas == float("inf") else round(plus_bas, 2), "a": horloge()}


def seuils_adaptes(total_go: float) -> tuple[float, float]:
    """(pause, reprise) en Go, selon la memoire de LA machine : pause sous 5 % de la RAM (jamais moins de 1,5 Go),
    reprise 1,5 Go plus haut. Aucun chiffre fixe : 2/12/2026, « adapte-toi toujours a ma RAM »."""
    pause = round(max(1.5, 0.05 * float(total_go)), 2)
    return pause, round(pause + 1.5, 2)


def rendre_la_memoire(pid: int) -> bool:
    """Demande a Windows de reprendre la memoire PHYSIQUE d'un processus en pause : elle part au fichier d'echange et
    reviendra a la demande, rien n'est perdu. Faux si cela n'a pas pu se faire (ou hors Windows)."""
    if os.name != "nt":
        return False
    try:
        import ctypes

        poignee = ctypes.windll.kernel32.OpenProcess(0x0400 | 0x0100, False, int(pid))   # lire l'etat + regler le quota
        if not poignee:
            return False
        try:
            return bool(ctypes.windll.psapi.EmptyWorkingSet(poignee))
        finally:
            ctypes.windll.kernel32.CloseHandle(poignee)
    except Exception:  # noqa: BLE001 - un garde ne tombe jamais pour une memoire qu'il n'a pas pu rendre
        return False


def _encore_en_vie(p) -> bool:
    """Tâche L : un processus mis en pause existe-t-il encore ? ``is_running`` de psutil compare aussi l'instant de
    création (un numéro réutilisé ne compte pas). Un zombie est mort. Accès refusé ou méthode absente : compté vivant
    (prudent : la reprise attend comme avant)."""
    try:
        en_vie = getattr(p, "is_running", None)
        if callable(en_vie) and not en_vie():
            return False
        statut = getattr(p, "status", None)
        if callable(statut) and statut() == psutil.STATUS_ZOMBIE:
            return False
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:
        return True
    return True


def _poids_en_pause(en_pause: list, poids_avant: list[float]) -> tuple[list[int], list[float]]:
    """Tâche L : rangs des processus en pause encore vivants, et poids de chacun en Go : le plus grand de son poids
    AVANT la pause et de son poids actuel (un processus qui grossit relève le seuil ; une mémoire rendue pendant la
    pause ne l'abaisse pas, il la reprendra en revenant)."""
    rangs, poids = [], []
    for i, (p, avant) in enumerate(zip(en_pause, poids_avant)):  # noqa: B905 (remplies et vidées ensemble)
        if not _encore_en_vie(p):
            continue
        maintenant = 0.0
        try:
            maintenant = p.memory_info().rss / 1e9
        except psutil.NoSuchProcess:
            continue
        except (psutil.Error, AttributeError):
            pass
        rangs.append(i)
        poids.append(max(float(avant), maintenant))
    return rangs, poids


def veiller_en_adaptant(pid: int, *, seuil_pause_go: float, seuil_reprise_go: float, periode_s: float, journal: Path,
                        memoire=None, dormir=time.sleep, vivant=psutil.pid_exists, descendants=etapes_lourdes,
                        rendre=rendre_la_memoire, marqueur: Path | None = None, horloge=time.time,
                        confirmations: int = 2, poids_min_mo: float = 0.0) -> dict:
    """Le garde qui S'ADAPTE (2/12/2026). Sous ``seuil_pause_go`` : l'etape lourde du labo est mise EN PAUSE et rend sa
    memoire physique -- elle n'est pas arretee, rien n'est a recharger. Quand la memoire tient au-dessus de
    ``seuil_reprise_go`` (``confirmations`` lectures de suite, car elle oscille), l'etape reprend ou elle en etait.
    Si la fenetre se ferme pendant une pause, tout est repris avant de partir : rien ne reste fige.
    ``poids_min_mo`` : seuls les processus d'au moins cette memoire sont mis en pause. Suspendre un pilote de 30 Mo ne
    rend rien, et suspendu il ne peut plus dire que le labo est en pause (2/12/2026)."""
    memoire = memoire or (lambda: psutil.virtual_memory().available / 1e9)
    plus_bas, pauses, dernier_rappel, suite = float("inf"), 0, None, 0
    reprise_a_go = float(seuil_reprise_go)
    en_pause: list = []
    poids_avant: list[float] = []                 # tâche L : poids de chaque processus AVANT sa pause

    def noter(texte: str) -> None:
        if marqueur is not None:
            marqueur.parent.mkdir(parents=True, exist_ok=True)
            with marqueur.open("a", encoding="utf-8", newline="\n") as h:
                h.write(texte)

    def reprendre() -> list[int]:
        repris = []
        for p in reversed(en_pause):
            try:
                p.resume()
                repris.append(p.pid)
            except psutil.Error:
                continue
        en_pause.clear()
        poids_avant.clear()
        return repris

    try:
        while vivant(pid):
            libre = memoire()
            plus_bas = min(plus_bas, libre)
            if en_pause:
                # tâche L : seuil de reprise recalculé à CHAQUE tour avec les seuls processus en pause encore vivants
                # (15/12/2026 : un processus mort pendant la pause laissait le seuil à 9,22 Go pour 7,6 Go libres).
                rangs, poids = _poids_en_pause(en_pause, poids_avant)
                if not rangs:
                    disparus = [p.pid for p in en_pause]
                    en_pause.clear()
                    poids_avant.clear()
                    ancien, reprise_a_go, suite = reprise_a_go, float(seuil_reprise_go), 0
                    _ecrire(journal, {"raison": "PAUSE_FINIE_PROCESSUS_DISPARUS", "libre_go": round(libre, 2),
                                      "disparus": disparus, "ancien_seuil_go": ancien, "a": horloge()})
                    noter("[MEMOIRE] Les processus du labo mis en pause ont disparu : le garde ne les attend plus.\n")
                else:
                    en_pause[:] = [en_pause[i] for i in rangs]
                    poids_avant[:] = poids
                    nouveau = round(seuil_pause_go + sum(poids) + (seuil_reprise_go - seuil_pause_go), 2)
                    if nouveau != reprise_a_go:
                        _ecrire(journal, {"raison": "REPRISE_RECALCULEE", "libre_go": round(libre, 2),
                                          "ancien_seuil_go": reprise_a_go, "seuil_go": nouveau,
                                          "en_pause": [p.pid for p in en_pause], "poids_go": round(sum(poids), 2),
                                          "a": horloge()})
                        if nouveau > reprise_a_go:
                            suite = 0                    # une lecture haute sous l'ancien seuil ne vaut plus
                        reprise_a_go = nouveau
            if en_pause:
                suite = suite + 1 if libre >= reprise_a_go else 0
                if suite >= confirmations:
                    repris, suite = reprendre(), 0
                    _ecrire(journal, {"raison": "REPRISE_MEMOIRE_REVENUE", "libre_go": round(libre, 2),
                                      "seuil_go": reprise_a_go, "repris": repris, "a": horloge()})
                    noter(f"[MEMOIRE] Le labo reprend ou il en etait : {libre:.1f} Go libres.\n")
            elif libre < seuil_pause_go:
                cibles = descendants(pid)
                if poids_min_mo > 0.0:
                    lourdes = []
                    for p in cibles:
                        with contextlib.suppress(psutil.Error, AttributeError):
                            if p.memory_info().rss >= poids_min_mo * 1e6:
                                lourdes.append(p)
                    cibles = lourdes
                if cibles:
                    poids_go = 0.0
                    for p in cibles:
                        poids_p = 0.0
                        with contextlib.suppress(psutil.Error, AttributeError):
                            poids_p = p.memory_info().rss / 1e9          # AVANT la pause : ce qu'il reprendra en revenant
                        try:
                            p.suspend()
                        except psutil.Error:
                            continue
                        poids_go += poids_p                              # tâche L : seuls les processus vraiment en pause
                        en_pause.append(p)
                        poids_avant.append(poids_p)
                        rendre(p.pid)
                    # Un labo en pause a rendu sa memoire : elle PARAIT libre. La reprise attend donc que la memoire
                    # libre couvre aussi son poids, sinon il reviendrait la prendre et retomberait aussitot en pause.
                    reprise_a_go = round(seuil_pause_go + poids_go + (seuil_reprise_go - seuil_pause_go), 2)
                    pauses, suite = pauses + 1, 0
                    _ecrire(journal, {"raison": "PAUSE_MEMOIRE_BASSE", "libre_go": round(libre, 2), "seuil_go": seuil_pause_go,
                                      "en_pause": [p.pid for p in en_pause], "poids_go": round(poids_go, 2),
                                      "reprise_a_go": reprise_a_go, "a": horloge()})
                    noter(f"[MEMOIRE] Le labo est en pause pour laisser la memoire aux collecteurs : il ne restait que "
                          f"{libre:.1f} Go libres.\n          Il reprendra seul a {reprise_a_go:.1f} Go. Rien n'est "
                          "perdu, rien n'est a relancer.\n")
                elif dernier_rappel is None or horloge() - dernier_rappel >= RAPPEL_S:
                    dernier_rappel = horloge()                   # la memoire manque, mais le labo n'y est pour rien
                    _ecrire(journal, {"raison": "MEMOIRE_BASSE_HORS_LABO", "libre_go": round(libre, 2),
                                      "seuil_go": seuil_pause_go, "a": dernier_rappel})
            dormir(periode_s)
    finally:
        if en_pause:
            reprendre()                                          # jamais un processus laisse fige derriere soi
    return {"raison": "FENETRE_FERMEE", "pauses": pauses,
            "plus_bas_go": None if plus_bas == float("inf") else round(plus_bas, 2), "a": horloge()}


def attendre_memoire(seuil_go: float, *, max_s: float | None = None, memoire=None, dormir=time.sleep,
                     horloge=time.time, dire=None, periode_s: float = 10.0, confirmations: int = 2,
                     rappel_s: float = RAPPEL_S) -> bool:
    """Attend que la memoire libre TIENNE au-dessus de ``seuil_go`` (``confirmations`` lectures de suite), sans rien
    arreter. Rend False si ``max_s`` est depasse.

    Le 1/12/2026 le garde a arrete trois fois la fenetre du rejeu : la machine passait sous 3 Go libres pour des
    raisons exterieures au labo, et la memoire oscillait de 0,0 a 12 Go en dix secondes. Une seule lecture haute ne
    suffit donc pas. Avec cette attente, le lanceur reprend seul au lieu de laisser une fenetre a relancer a la main.
    """
    memoire = memoire or (lambda: psutil.virtual_memory().available / 1e9)
    debut, dernier_rappel, suite = horloge(), None, 0
    while True:
        libre = memoire()
        suite = suite + 1 if libre >= seuil_go else 0
        if suite >= confirmations:
            return True
        maintenant = horloge()
        if max_s is not None and maintenant - debut >= max_s:
            return False
        if dire is not None and (dernier_rappel is None or maintenant - dernier_rappel >= rappel_s):
            dernier_rappel = maintenant
            dire(f"[ATTENTE MEMOIRE] {libre:.1f} Go libres ; le labo reprendra a {seuil_go:.1f} Go. "
                 "Rien n'est casse : les collecteurs passent d'abord.")
        dormir(periode_s)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    cible = ap.add_mutually_exclusive_group(required=True)
    cible.add_argument("--pid", type=int, help="numero de la fenetre du lanceur du labo")
    cible.add_argument("--parent", action="store_true", help="surveiller la fenetre qui a lance ce garde")
    cible.add_argument("--attendre-go", type=float, default=None,
                       help="ne rien surveiller : attendre que la memoire libre tienne au-dessus de ce seuil (Go)")
    ap.add_argument("--max-min", type=float, default=0.0, help="avec --attendre-go : delai maximal en minutes (0 = aucun)")
    ap.add_argument("--seuil-go", type=float, default=SEUIL_GO)
    ap.add_argument("--periode-s", type=float, default=PERIODE_S)
    ap.add_argument("--rss-min-mo", type=float, default=RSS_MIN_MO)
    ap.add_argument("--marqueur", default=None, help="fichier ou ecrire, en clair, ce qui a ete arrete et pourquoi")
    ap.add_argument("--adapter", action="store_true",
                    help="mettre le labo en pause et lui faire rendre sa memoire au lieu de l'arreter (aussi : "
                         "ALINA_LAB_GARDE_ADAPTE=1) ; les seuils suivent la memoire de la machine")
    ap.add_argument("--root", default=str(ROOT))
    a = ap.parse_args(argv)
    if a.attendre_go is not None:
        revenue = attendre_memoire(a.attendre_go, max_s=a.max_min * 60.0 if a.max_min else None,
                                   dire=lambda message: print(message, flush=True))
        return 0 if revenue else 3
    pid = fenetre_appelante() if a.parent else a.pid
    origine = identite(pid) if pid is not None else None
    if origine is None:
        return 0                                                 # aucune fenetre a surveiller : rien a garder
    journal = Path(a.root) / JOURNAL
    marqueur = Path(a.marqueur) if a.marqueur else None
    if a.adapter or os.environ.get("ALINA_LAB_GARDE_ADAPTE", "").strip() == "1":
        pause, reprise = seuils_adaptes(psutil.virtual_memory().total / 1e9)
        _ecrire(journal, {"raison": "DEMARRAGE_ADAPTE", "fenetre": pid, "garde": os.getpid(), "seuil_pause_go": pause,
                          "seuil_reprise_go": reprise, "a": time.time()})
        bilan = veiller_en_adaptant(pid, seuil_pause_go=pause, seuil_reprise_go=reprise, periode_s=a.periode_s,
                                    journal=journal, vivant=lambda p: meme_fenetre(p, origine),
                                    descendants=lambda p: etapes_lourdes(p, rss_min_mo=a.rss_min_mo), marqueur=marqueur,
                                    poids_min_mo=a.rss_min_mo)
        print(json.dumps(bilan, ensure_ascii=False), flush=True)
        return 0
    _ecrire(journal, {"raison": "DEMARRAGE", "fenetre": pid, "garde": os.getpid(), "seuil_go": a.seuil_go, "a": time.time()})
    bilan = veiller(pid, seuil_go=a.seuil_go, periode_s=a.periode_s, journal=journal,
                    vivant=lambda p: meme_fenetre(p, origine),
                    descendants=lambda p: etapes_lourdes(p, rss_min_mo=a.rss_min_mo),
                    continuer=True, marqueur=Path(a.marqueur) if a.marqueur else None)
    print(json.dumps(bilan, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
