"""Recensement : les magasins audités en même temps, même rapport (5/12/2026).

Florent : « Il faut que le certificateur soit beaucoup plus rapide », « Ne baisse jamais la qualité des données »,
« 1 et 2 » (2 = auditer les magasins en même temps), « 6/8 cœur autorisé à hauteur de 60% de leur puissance ».

Le parcours des magasins prenait ~19 min, deux fois par passage, magasin APRÈS magasin. Chaque magasin est audité
de façon indépendante par `recensement_donnees._auditer_magasins_physiques` (ses compteurs repartent de zéro à chaque
magasin, son résultat va dans sa fiche `inventaire_physique`, les erreurs s'additionnent). Ici, chaque processus de
travail appelle CETTE fonction d'origine, inchangée, sur UN magasin ; le catalogue SAFE est audité à côté par
`_auditer_catalogue_safe`, inchangée aussi. Les fiches sont rangées dans l'ordre d'origine, les échecs avalés comptés
par les processus sont rapatriés dans cet ordre : rapport identique au parcours un par un (seule la durée change).

Sans budget CPU (6 cœurs sur 8 à 60 %, `budget_cpu_certificateur`), ou avec moins de 2 processus : le parcours
d'origine, un magasin après l'autre, exactement comme avant. Un processus qui tombe : son magasin est refait ici,
à l'identique, et l'incident est COMPTÉ.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any


def auditer_magasins_et_catalogue(root: Path, magasins: dict[str, dict[str, Any]], *, verifier_sha: bool,
                                  max_listes: int, progress_callback: Callable[[dict[str, Any]], None] | None,
                                  travailleurs: int = 0) -> tuple[int, dict[str, Any]]:
    """(erreurs des magasins, audit du catalogue SAFE) — le même résultat que les deux appels d'origine."""
    from hl_observer.datasets import recensement_donnees as RD
    from hl_observer.ops.echec_silencieux import noter

    parallele = int(travailleurs or 0) >= 2 and bool(magasins)
    if parallele:
        try:
            from hl_observer.ops.budget_cpu_certificateur import borner_ce_processus

            borner_ce_processus()
        except Exception as exc:  # noqa: BLE001 — budget refusé : un par un, jamais au-dessus de la limite
            noter("datasets/recensement_parallele.py:budget_cpu_refuse", exc)
            parallele = False
    if not parallele:                             # le parcours d'origine, mot pour mot
        erreurs = RD._auditer_magasins_physiques(root, magasins, verifier_sha=verifier_sha, max_listes=max_listes,
                                                 progress_callback=progress_callback)
        return erreurs, RD._auditer_catalogue_safe(root, progress_callback=progress_callback)
    return _en_parallele(root, magasins, verifier_sha=verifier_sha, max_listes=max_listes,
                         progress_callback=progress_callback, travailleurs=int(travailleurs))


def _un_magasin_isole(argument: tuple[str, str, dict[str, Any], bool, int]) -> tuple[dict[str, Any], int, Any]:
    """Dans un processus de travail : la fonction d'origine sur UN magasin, et les échecs avalés qu'elle a comptés."""
    racine, rel, info, verifier_sha, max_listes = argument
    from hl_observer.datasets import recensement_donnees as RD
    from hl_observer.ops import echec_silencieux as E

    avant = E.instantane()
    erreurs = RD._auditer_magasins_physiques(Path(racine), {rel: info}, verifier_sha=verifier_sha,
                                             max_listes=max_listes, progress_callback=None)
    return info, erreurs, E.ecart(avant)


def _catalogue_isole(racine: str) -> tuple[dict[str, Any], Any]:
    from hl_observer.datasets import recensement_donnees as RD
    from hl_observer.ops import echec_silencieux as E

    avant = E.instantane()
    return RD._auditer_catalogue_safe(Path(racine), progress_callback=None), E.ecart(avant)


def _en_parallele(root: Path, magasins: dict[str, dict[str, Any]], *, verifier_sha: bool, max_listes: int,
                  progress_callback: Callable[[dict[str, Any]], None] | None,
                  travailleurs: int) -> tuple[int, dict[str, Any]]:
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor, wait

    from hl_observer.datasets import recensement_donnees as RD
    from hl_observer.ops import echec_silencieux as E

    ordre = list(magasins)
    resultats: dict[str, tuple[dict[str, Any], int, Any]] = {}
    catalogue: tuple[dict[str, Any], Any] | None = None
    with ProcessPoolExecutor(max_workers=max(2, min(int(travailleurs), len(ordre) + 1)),
                             mp_context=multiprocessing.get_context("spawn")) as pool:
        futurs = {pool.submit(_un_magasin_isole, (str(root), rel, magasins[rel], verifier_sha, max_listes)): rel
                  for rel in ordre}
        futurs[pool.submit(_catalogue_isole, str(root))] = None
        restants = set(futurs)
        while restants:
            faits, restants = wait(restants, timeout=1.0)
            for futur in faits:
                rel = futurs[futur]
                try:
                    valeur = futur.result()
                except Exception as exc:  # noqa: BLE001 — processus tombé : refait ici plus bas, à l'identique,
                    E.noter("datasets/recensement_parallele.py:audit_refait_sur_place", exc)   # et COMPTÉ
                    continue
                if rel is None:
                    catalogue = valeur
                else:
                    resultats[rel] = valeur
            if progress_callback is not None:
                encore = sorted(str(futurs[f] or "catalogue SAFE") for f in restants)
                progress_callback({"stage": "PARCOURS_MAGASINS", "magasin": "en parallele : " + (", ".join(encore) or
                                   "fin"), "dossiers": 0, "fichiers": 0, "chemin": ""})
    erreurs = 0
    for rel in ordre:                             # l'ordre d'origine : fiches et échecs comptés comme un par un
        if rel in resultats:
            info, n, delta = resultats[rel]
            magasins[rel].clear()
            magasins[rel].update(info)
            E.fusionner(delta)
            erreurs += n
        else:
            erreurs += RD._auditer_magasins_physiques(root, {rel: magasins[rel]}, verifier_sha=verifier_sha,
                                                      max_listes=max_listes, progress_callback=progress_callback)
    if catalogue is None:
        return erreurs, RD._auditer_catalogue_safe(root, progress_callback=progress_callback)
    catalogue_safe, delta = catalogue
    E.fusionner(delta)
    return erreurs, catalogue_safe


__all__ = ["auditer_magasins_et_catalogue"]
