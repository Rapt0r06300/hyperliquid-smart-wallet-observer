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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    cible = ap.add_mutually_exclusive_group(required=True)
    cible.add_argument("--pid", type=int, help="numero de la fenetre du lanceur du labo")
    cible.add_argument("--parent", action="store_true", help="surveiller la fenetre qui a lance ce garde")
    ap.add_argument("--seuil-go", type=float, default=SEUIL_GO)
    ap.add_argument("--periode-s", type=float, default=PERIODE_S)
    ap.add_argument("--rss-min-mo", type=float, default=RSS_MIN_MO)
    ap.add_argument("--marqueur", default=None, help="fichier ou ecrire, en clair, ce qui a ete arrete et pourquoi")
    ap.add_argument("--root", default=str(ROOT))
    a = ap.parse_args(argv)
    pid = fenetre_appelante() if a.parent else a.pid
    origine = identite(pid) if pid is not None else None
    if origine is None:
        return 0                                                 # aucune fenetre a surveiller : rien a garder
    journal = Path(a.root) / JOURNAL
    _ecrire(journal, {"raison": "DEMARRAGE", "fenetre": pid, "garde": os.getpid(), "seuil_go": a.seuil_go, "a": time.time()})
    bilan = veiller(pid, seuil_go=a.seuil_go, periode_s=a.periode_s, journal=journal,
                    vivant=lambda p: meme_fenetre(p, origine),
                    descendants=lambda p: etapes_lourdes(p, rss_min_mo=a.rss_min_mo),
                    continuer=True, marqueur=Path(a.marqueur) if a.marqueur else None)
    print(json.dumps(bilan, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
