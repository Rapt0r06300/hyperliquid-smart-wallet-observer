"""Porte des ticks (tache G, audit D P15-P18) : un lecteur de ticks voit la liste COMPLETE, disque + index en ligne.

Avant de lister le disque, chaque lecteur appelle ``ramener_ticks``. La porte :
  1. prend tout ce que l'index en ligne des ticks inscrit sous le dossier (recursivement, par motif de nom) ;
  2. ramene ce qui manque sur le disque (``coffre_en_ligne.assurer_presents``) ;
  3. REFUSE (``TicksIncomplets``) s'il manque encore un seul fichier inscrit.
Le lecteur garde ensuite sa decouverte d'origine : une fois les fichiers revenus, il voit exactement ce qu'il voyait
avant le retrait, d'ou une sortie identique.

Fail-closed : si l'index des ticks existe mais que ``coffre_en_ligne`` est introuvable, la porte refuse. Sans index
(aucun tick n'a jamais ete mis en ligne), la porte ne fait rien et le lecteur se comporte exactement comme avant.

Hypothese (API decrite par Florent, module absent de GitHub au 15/12/2026) : ``fichiers[].chemin`` est relatif a la
racine du depot ; il est normalise ici en ``/`` pour accepter aussi un chemin ecrit avec ``\\``.
"""
from __future__ import annotations

import fnmatch
import importlib
from collections.abc import Callable, Iterable
from pathlib import Path, PurePosixPath
from typing import Any

DOSSIER_DES_TICKS = PurePosixPath("runtime/data/market_ticks")
INDEX_TICKS_PAR_DEFAUT = PurePosixPath("runtime/donnees_en_ligne/EN_LIGNE_TICKS.ndjson")


class TicksIncomplets(RuntimeError):
    """Un fichier de ticks inscrit dans l'index en ligne n'a pas pu etre ramene : lire quand meme perdrait en silence."""


def _module_en_ligne() -> Any | None:
    try:
        return importlib.import_module("hl_observer.datasets.coffre_en_ligne")
    except ImportError:
        return None


def _index(module: Any | None) -> PurePosixPath:
    return PurePosixPath(str(getattr(module, "INDEX_TICKS", INDEX_TICKS_PAR_DEFAUT)).replace("\\", "/"))


def _normaliser(chemin: Any) -> str:
    texte = str(chemin).replace("\\", "/")
    while texte.startswith("./"):
        texte = texte[2:]
    return texte


def racine_des_ticks(dossier_des_ticks: str | Path) -> Path | None:
    """La racine du depot quand ``dossier_des_ticks`` est ``<racine>/runtime/data/market_ticks`` ; sinon None."""
    dossier = Path(dossier_des_ticks)
    parties = DOSSIER_DES_TICKS.parts
    if tuple(dossier.parts[-len(parties):]) != parties:
        return None
    return dossier.parents[len(parties) - 1]


def _cles_inscrites(racine: Path, index: PurePosixPath, module: Any, prefixes: tuple[str, ...]) -> Iterable[str]:
    """Tache Q, 2e partie (17/12/2026) : quand le module sait les donner (``chemins_inscrits_sous``), les seules cles
    qui commencent par un des ``prefixes``, plus celles ecrites avec « \\ » ou « ./ » (normalisees ici, elles peuvent
    y mener) : sur l'index des ticks, seules les lignes de ces dossiers sont relues. Sinon toutes, comme avant."""
    sous = getattr(module, "chemins_inscrits_sous", None)
    if callable(sous):
        return sous(racine, index, prefixes)
    lister = getattr(module, "chemins_inscrits", None)   # tache Q : les seules cles, sans relire tout l'index
    return lister(racine, index) if callable(lister) else module.lire_index(racine, index)


def _ticks_inscrits(racine: str | Path, prefixes: tuple[str, ...], motifs: Iterable[str], module: Any | None) -> list[str]:
    racine = Path(racine)
    module = module if module is not None else _module_en_ligne()
    index = _index(module)
    if not (racine / Path(index)).is_file():
        return []
    if module is None:
        raise TicksIncomplets(f"{index} existe mais hl_observer.datasets.coffre_en_ligne est introuvable : "
                              "impossible de ramener les ticks mis en ligne, lecture refusee.")
    motifs = tuple(motifs)
    inscrits = _cles_inscrites(racine, index, module, prefixes)
    return sorted(c for c in (_normaliser(k) for k in inscrits)
                  if c.startswith(prefixes) and any(fnmatch.fnmatchcase(PurePosixPath(c).name, m) for m in motifs))


def ticks_inscrits(racine: str | Path, *, dossier: str | PurePosixPath = DOSSIER_DES_TICKS,
                   motifs: Iterable[str] = ("*",), module: Any | None = None) -> list[str]:
    """Chemins (relatifs, en ``/``) que l'index en ligne inscrit sous ``dossier``, a toute profondeur, filtres par motif
    sur le NOM du fichier. L'index absent donne [] ; l'index present sans module leve ``TicksIncomplets``."""
    prefixe = str(PurePosixPath(_normaliser(dossier))).rstrip("/") + "/"
    return _ticks_inscrits(racine, (prefixe,), motifs, module)


def ramener_ticks(racine: str | Path, *, dossier: str | PurePosixPath = DOSSIER_DES_TICKS,
                  motifs: Iterable[str] = ("*",), filtre: Callable[[Path], bool] | None = None,
                  module: Any | None = None) -> dict[str, int]:
    """Ramene sur le disque chaque fichier de ticks inscrit en ligne et absent ; refuse s'il en manque encore un.

    ``filtre`` (chemin absolu -> bool) restreint aux fichiers que le lecteur peut reellement lire (fenetre, sous-dossier),
    pour ne pas rapatrier ce qu'il ignorerait de toute facon.
    Rend ``{"inscrits": n, "deja_la": n, "ramenes": n}`` (rien n'est ecrit si tout est deja la)."""
    racine = Path(racine)
    module = module if module is not None else _module_en_ligne()
    inscrits = ticks_inscrits(racine, dossier=dossier, motifs=motifs, module=module)
    if filtre is not None:
        inscrits = [c for c in inscrits if filtre(racine / Path(c))]
    absents = [c for c in inscrits if not (racine / Path(c)).is_file()]
    if absents:
        try:
            encore = list(module.assurer_presents(racine, absents, index=_index(module)) or ())
        except Exception as erreur:  # noqa: BLE001 - toute panne de la porte est un refus, jamais une lecture partielle
            raise TicksIncomplets(f"porte des ticks coupee ({type(erreur).__name__}: {erreur}) : "
                                  f"{len(absents)} fichier(s) inscrit(s) en ligne non ramene(s), lecture refusee.") from erreur
        encore = sorted({_normaliser(c) for c in encore} | {c for c in absents if not (racine / Path(c)).is_file()})
        if encore:
            raise TicksIncomplets(f"{len(encore)} fichier(s) de ticks inscrit(s) en ligne toujours absent(s) apres "
                                  f"rapatriement, lecture refusee ; premier : {encore[0]}")
    return {"inscrits": len(inscrits), "deja_la": len(inscrits) - len(absents), "ramenes": len(absents)}


def ramener_si_ticks(racine: str | Path, chemins: Iterable[str | Path], *, module: Any | None = None,
                     strict_unlisted: bool = False) -> None:
    """Pour un lecteur qui part d'une LISTE (manifeste) : ramene ceux de ces chemins qui sont des ticks inscrits en
    ligne ; refuse si l'un d'eux manque encore. Avec ``strict_unlisted``, refuse aussi un tick absent du disque et de
    l'index en ligne : un manifeste de dataset ne doit jamais devenir une liste partielle. Les chemins hors ticks ne
    sont pas touches."""
    racine = Path(racine).resolve()
    relatifs = []
    for chemin in chemins:
        p = Path(chemin)
        try:
            rel = (p if p.is_absolute() else racine / p).resolve().relative_to(racine).as_posix()
        except ValueError:
            continue
        if rel.startswith(str(DOSSIER_DES_TICKS) + "/") and not (racine / rel).is_file():
            relatifs.append(rel)
    if not relatifs:
        return
    module = module if module is not None else _module_en_ligne()
    # tache Q, 2e partie : les seuls dossiers des chemins demandes (tous sous le dossier des ticks), pas les 9,5 M de
    # cles de l'index : meme reponse pour chacun de ces chemins
    dossiers = tuple(sorted({r.rpartition("/")[0] + "/" for r in relatifs}))
    inscrits = set(_ticks_inscrits(racine, dossiers, ("*",), module))
    a_ramener = [r for r in relatifs if r in inscrits]
    non_inscrits = sorted(set(relatifs) - inscrits)
    if strict_unlisted and non_inscrits:
        raise TicksIncomplets(f"{len(non_inscrits)} fichier(s) de ticks manquant(s) du manifeste absent(s) de l'index "
                              f"en ligne ; lecture refusee ; premier : {non_inscrits[0]}")
    if not a_ramener:
        return
    try:
        encore = list(module.assurer_presents(racine, a_ramener, index=_index(module)) or ())
    except Exception as erreur:  # noqa: BLE001
        raise TicksIncomplets(f"porte des ticks coupee ({type(erreur).__name__}: {erreur}) : lecture refusee.") from erreur
    encore = sorted({_normaliser(c) for c in encore} | {r for r in a_ramener if not (racine / r).is_file()})
    if encore:
        raise TicksIncomplets(f"{len(encore)} fichier(s) de ticks du manifeste toujours absent(s), lecture refusee ; "
                              f"premier : {encore[0]}")
