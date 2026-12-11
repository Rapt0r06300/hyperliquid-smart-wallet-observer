"""Index mono-fichier pour essais comparatifs. Aucun lanceur du labo ne l'utilise."""

from __future__ import annotations

import hashlib
from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hl_observer.backtesting import coffre_tranches


class IndexRefuse(ValueError):
    """Le lecteur experimental ne peut pas garantir la provenance du resultat."""


def _identite(statut):
    return statut.st_dev, statut.st_ino, statut.st_size, statut.st_mtime_ns, statut.st_ctime_ns


def _verifier_sha(chemin: Path, attendu: str):
    try:
        avant = _identite(chemin.stat())
        with chemin.open("rb") as flux:
            lu = hashlib.file_digest(flux, "sha256").hexdigest()
        apres = _identite(chemin.stat())
    except OSError as exc:
        raise IndexRefuse("SOURCE_ILLISIBLE") from exc
    if lu != attendu or avant != apres:
        raise IndexRefuse("SHA_DIVERGENT")
    return apres


@dataclass(frozen=True)
class IndexCarnets:
    """Index temporaire d'un shard et d'un ensemble FIXE de marches.

    Les compteurs refletent un parcours complet de la fenetre, pas une lecture partielle.
    Les resultats gardent l'ordre source, meme si les horloges sont desordonnees.
    """

    _chemin: Path
    _sha: str
    _lignes: tuple[dict[str, Any], ...]
    _instants: tuple[int, ...]
    _ordre_source: tuple[int, ...]
    _audit: dict[str, Any]

    @classmethod
    def construire(
        cls, racine: Path, entree: Mapping[str, Any], *, famille: str,
        coins: Sequence[str], max_lignes: int = 100_000,
    ) -> IndexCarnets:
        if not coins or type(max_lignes) is not int or max_lignes < 1:
            raise IndexRefuse("PERIMETRE_INVALIDE")
        racine = Path(racine).resolve()
        chemin = (racine / str(entree.get("shard") or "")).resolve()
        try:
            chemin_rel = chemin.relative_to(racine)
        except ValueError as exc:
            raise IndexRefuse("HORS_COFFRE") from exc
        sha = entree.get("sha256")
        if not isinstance(sha, str) or len(sha) != 64:
            raise IndexRefuse("SHA_ABSENT")
        identite = _verifier_sha(chemin, sha)
        audit: dict[str, Any] = {}
        lignes: list[dict[str, Any]] = []
        instants: list[tuple[int, int]] = []
        source = coffre_tranches.flux(
            racine, [{"shard": str(chemin_rel)}], famille=famille, coins=coins,
            verifier_sha=False, compteurs=audit,
        )
        try:
            with closing(source):
                for ligne in source:
                    if len(lignes) >= max_lignes:
                        raise IndexRefuse("LIMITE_LIGNES")
                    ts = coffre_tranches.instant_de(ligne, famille)
                    if ts is None:
                        raise IndexRefuse("HORLOGE_INCOHERENTE")
                    instants.append((ts, len(lignes)))
                    lignes.append(ligne)
        except coffre_tranches.TrancheInvalide as exc:
            # 10/12/2026 : le flux strict refuse le lot entier (ligne sans horloge, sans marché, illisible) : même motif.
            refus = audit.get("shards_refuses") or [{}]
            raise IndexRefuse(str(refus[0].get("motif") or "SOURCE_INCOMPLETE")) from exc
        if audit["shards_lus"] != 1 or audit["shards_refuses"]:
            motif = next(iter(audit["shards_refuses"]), {}).get("motif", "SOURCE_INCOMPLETE")
            raise IndexRefuse(motif)
        if _verifier_sha(chemin, sha) != identite:
            raise IndexRefuse("SOURCE_MODIFIEE_PENDANT_INDEXATION")
        instants.sort()
        return cls(chemin, sha, tuple(lignes), tuple(ts for ts, _ in instants),
                   tuple(pos for _, pos in instants), audit)

    def lire(
        self, debut_ms: int | None, fin_ms: int | None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        _verifier_sha(self._chemin, self._sha)
        i = bisect_left(self._instants, int(debut_ms)) if debut_ms is not None else 0
        j = bisect_right(self._instants, int(fin_ms)) if fin_ms is not None else len(self._instants)
        positions = sorted(self._ordre_source[i:j])
        lignes = [deepcopy(self._lignes[pos]) for pos in positions]
        audit = deepcopy(self._audit)
        audit["lignes_hors_fenetre"] = len(self._lignes) - len(lignes)
        return lignes, audit
