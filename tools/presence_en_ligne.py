"""MESURE AI (Grok Bot, 16/12/2026) : un fichier des TIERS absent du disque est-il en ligne ?

Depuis le 16/12, les téléchargements partent au dépôt PRIVÉ (index ``EN_LIGNE_TIERS.ndjson``). Le retrait du disque
(``donnees_vers_releases.retirer``) écrit sa preuve dans ``RETIRES`` mais ne touche PAS au manifeste de la source : pour
le manifeste, un fichier retiré ressemble à un fichier perdu. Ce module répond à la seule question utile aux lecteurs :
« absent du disque, mais inscrit en ligne sous la MÊME empreinte (et la même taille) ? ». Si oui, le fichier n'est ni
à retélécharger chez le tiers (gaspillage) ni à ignorer (résultat faux) : il revient par ``coffre_en_ligne.ramener``.

Lecture seule : aucun réseau, aucune clé ; l'index est relu seulement quand sa taille ou sa date change. Un index
illisible vaut « rien n'est en ligne » : chaque lecteur garde alors son comportement d'avant (jamais plus permissif).
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402

_MEMO: dict[tuple[str, int, int], dict[str, dict[str, Any]]] = {}


def index_tiers(root: str | Path) -> dict[str, dict[str, Any]]:
    """Chemin relatif (``runtime/...``, barres obliques) -> entrée de l'index des tiers ; {} si absent ou illisible."""
    p = Path(root) / CEL.INDEX_TIERS
    try:
        st = p.stat()
    except OSError:
        return {}
    cle = (str(Path(root).resolve()), st.st_mtime_ns, st.st_size)
    if cle not in _MEMO:
        try:
            lu = CEL.lire_index(Path(root), CEL.INDEX_TIERS)
        except (OSError, ValueError, KeyError, TypeError):
            lu = {}
        _MEMO.clear()
        _MEMO[cle] = lu
    return _MEMO[cle]


def relatif(root: str | Path, chemin: str | Path) -> str:
    c, r = Path(chemin), Path(root)
    if c.is_absolute() or (str(r) not in ("", ".") and c.is_relative_to(r)):
        c = c.relative_to(r) if c.is_relative_to(r) else c.resolve().relative_to(r.resolve())
    return c.as_posix()


def en_ligne(root: str | Path, chemin: str | Path, *, sha256: str | None = None, octets: int | None = None) -> bool:
    """Vrai si ``chemin`` est inscrit au dépôt privé, avec cette empreinte et cette taille quand elles sont données."""
    e = index_tiers(root).get(relatif(root, chemin))
    if not e:
        return False
    if sha256 is not None and e.get("sha256") != sha256:
        return False
    return not (octets is not None and e.get("octets") != octets)


def noms_en_ligne(root: str | Path, dossier: str | Path, suffixe: str) -> set[str]:
    """Les noms (sans ``suffixe``) inscrits en ligne directement sous ``dossier`` : pour les lecteurs qui listent un
    dossier (``os.listdir``/``glob``) afin de savoir quels jours ils ont."""
    base = relatif(root, dossier).rstrip("/") + "/"
    sortie = set()
    for rel in index_tiers(root):
        if rel.startswith(base) and "/" not in rel[len(base):] and rel.endswith(suffixe):
            sortie.add(rel[len(base):-len(suffixe)] if suffixe else rel[len(base):])
    return sortie


def ramener_absents(root: str | Path, chemins) -> None:
    """16/12/2026 (AJ) : ramène du dépôt privé, en une fois, ceux de ``chemins`` qui manquent sur le disque. Un seul qui
    ne revient pas : ARRÊT (RuntimeError), jamais un résultat calculé sans lui."""
    absents = [Path(c) for c in chemins if not Path(c).is_file()]
    if not absents:
        return
    manquent = CEL.assurer_presents(root, [relatif(root, c) for c in absents], index=CEL.INDEX_TIERS)
    if manquent:
        raise RuntimeError(f"{len(manquent)} fichier(s) des tiers inscrit(s) au dépôt privé mais pas ramené(s) "
                           f"({manquent[0]}{' …' if len(manquent) > 1 else ''}) : arrêt, jamais un résultat sans eux")


def present_ou_ramene(root: str | Path, chemin: str | Path, *, sha256: str | None = None) -> bool:
    """Sur le disque : vrai. Absent mais inscrit au dépôt privé sous la même empreinte : ramené, vrai (ARRÊT s'il ne
    revient pas). Absent et jamais en ligne : faux, le lecteur garde son comportement d'avant."""
    if Path(chemin).is_file():
        return True
    if not en_ligne(root, chemin, sha256=sha256):
        return False
    ramener_absents(root, [chemin])
    return True


__all__ = ["en_ligne", "index_tiers", "noms_en_ligne", "present_ou_ramene", "ramener_absents", "relatif"]
