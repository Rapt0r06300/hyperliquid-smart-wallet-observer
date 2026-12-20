"""Vue en lecture seule des index « en ligne » du Certificateur (tâche H, 15/12/2026).

Un fichier retiré du disque parce qu'il est en ligne à l'identique ne doit plus être
compté « absent » par les audits disque contre index. Cette vue répond à une seule
question : « ce chemin, absent du disque, est-il inscrit en ligne avec exactement
l'empreinte (et la taille) que l'audit attend ? ».

Règles (fail-closed) :
- aucun index en ligne sur le disque : vue inactive, rien ne compte en ligne, les
  rapports restent identiques à l'ancien code ;
- index présent mais module ``coffre_en_ligne`` introuvable, ou lecture en erreur :
  rien ne compte en ligne (les alertes restent), la raison est gardée ;
- un chemin qui existe encore sur le disque (fichier, lien, dossier) n'est jamais
  compté en ligne : l'audit disque garde la main ;
- empreinte attendue absente, ou différente de celle de l'index : pas en ligne ;
- taille attendue fournie et différente : pas en ligne.
Aucun accès réseau ici : seuls les index locaux sont lus, via ``coffre_en_ligne.lire_index``.

Tâche Q (17/12/2026) : ``lire_index`` sur l'index des ticks (2,3 Go, 9,3 M chemins) prenait plus de 10 Go de mémoire.
Un index plus gros que ``LECTURE_ENTIERE_MAX_OCTETS`` est lu EN FLUX (mêmes contrôles ligne à ligne que
``lire_index``) dans une table compacte : par chemin, 16 octets d'empreinte du chemin, 16 de l'empreinte attendue (en
minuscules) et la taille. Mêmes réponses de ``compte`` ; au moindre doute (séparateur que ``splitlines`` couperait
autrement, chemin non normalisé), rien ne compte en ligne et la raison est gardée. Un petit index est lu comme avant.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
from array import array
from pathlib import Path, PurePosixPath
from typing import Any

INDEX_GENERAL = PurePosixPath("runtime/donnees_en_ligne/EN_LIGNE.ndjson")
INDEX_TICKS = PurePosixPath("runtime/donnees_en_ligne/EN_LIGNE_TICKS.ndjson")
MODULE_COFFRE = "hl_observer.datasets.coffre_en_ligne"
_AUTO = object()
#: tâche Q : la vue sait lire un gros index en flux (le relais du Certificateur l'attend avant de le laisser partir)
LECTURE_EN_FLUX = True
LECTURE_ENTIERE_MAX_OCTETS = 256 << 20
_SHA_TEXTE, _OCTETS_ENTIER = 1, 2
_INT64_MIN, _INT64_MAX = -(1 << 63), (1 << 63) - 1


def _normaliser(chemin: Any) -> str | None:
    if not isinstance(chemin, (str, os.PathLike)):
        return None
    texte = os.fspath(chemin).replace("\\", "/")
    while texte.startswith("./"):
        texte = texte[2:]
    if not texte or texte.startswith("/") or ".." in texte.split("/"):
        return None
    return texte


def _empreinte_octets(texte: str) -> bytes:
    return hashlib.blake2b(texte.encode("utf-8", "surrogatepass"), digest_size=16).digest()


def _empreinte(texte: str) -> tuple[int, int]:
    d = _empreinte_octets(texte)
    return int.from_bytes(d[:8], "little"), int.from_bytes(d[8:], "little")


class _TableCompacte:
    """Un gros index lu en flux : chemin normalisé -> (empreinte attendue, octets) de sa dernière inscription."""

    def __init__(self, chemin: Path, module: Any) -> None:
        import numpy as np

        ligne_texte, morceaux_de, empreinte = module._ligne_texte, module.morceaux_de, _empreinte_octets
        cles, shas, octets, drapeaux = bytearray(), bytearray(), array("q"), bytearray()
        sans_texte = bytes(16)
        with open(chemin, "rb") as h:
            for brut in h:
                texte = ligne_texte(brut)
                if texte is None:
                    raise ValueError("séparateur de lignes ambigu dans un gros index en ligne")
                if not texte.strip():
                    continue
                ligne = json.loads(texte)
                if not isinstance(ligne, dict) or not all(k in ligne for k in ("tag", "piece", "sha256_piece", "fichiers")):
                    raise ValueError("entrée d'index incomplète")
                if not isinstance(ligne["fichiers"], list):
                    raise ValueError("liste de fichiers d'index invalide")
                if ligne["fichiers"]:
                    morceaux_de(ligne)
                for f in ligne["fichiers"]:
                    if not isinstance(f, dict) or "chemin" not in f or "sha256" not in f or "octets" not in f:
                        raise ValueError("fichier d'index incomplet")
                    cle = f["chemin"]
                    # déjà normalisé (le cas de tout chemin écrit par l'envoi) : ``_normaliser`` le rendrait tel quel
                    if not (type(cle) is str and cle and "\\" not in cle and ".." not in cle and cle[0] != "/"
                            and not cle.startswith("./")):
                        hash(cle)                           # comme une clé de ``lire_index`` : non hachable = erreur
                        normal = _normaliser(cle)
                        if normal is None:
                            continue
                        if normal != cle:
                            raise ValueError("chemin non normalisé dans un gros index en ligne")
                    cles += empreinte(cle)
                    sha, taille, drapeau = f["sha256"], f["octets"], 0
                    if isinstance(sha, str):
                        shas += empreinte(sha.lower())
                        drapeau = _SHA_TEXTE
                    else:
                        shas += sans_texte
                    if type(taille) is int and _INT64_MIN <= taille <= _INT64_MAX:
                        drapeau |= _OCTETS_ENTIER
                    else:
                        taille = 0
                    octets.append(taille)
                    drapeaux.append(drapeau)
        n = len(octets)
        paires = np.frombuffer(cles, dtype="<u8").reshape(n, 2) if n else np.zeros((0, 2), "<u8")
        hi_, lo_ = paires[:, 0], paires[:, 1]
        ordre = np.lexsort((np.arange(n, dtype=np.int64), lo_, hi_))
        h_s, l_s = hi_[ordre], lo_[ordre]
        dernier = np.ones(n, dtype=bool)                        # la dernière inscription d'un chemin gagne
        dernier[:-1] = (h_s[1:] != h_s[:-1]) | (l_s[1:] != l_s[:-1])
        garde = ordre[dernier]
        del h_s, l_s, ordre, dernier
        self._hi, self._lo = hi_[garde], lo_[garde]                      # triés (hi, lo)
        del paires, hi_, lo_, cles
        s = np.frombuffer(shas, dtype="<u8").reshape(n, 2) if n else np.zeros((0, 2), "<u8")
        self._sha_hi, self._sha_lo = s[garde, 0], s[garde, 1]
        del s, shas
        self._octets = (np.frombuffer(octets, dtype=np.int64) if n else np.zeros(0, np.int64))[garde]
        self._drapeaux = np.frombuffer(bytes(drapeaux), dtype=np.uint8)[garde]
        self._np = np

    def __len__(self) -> int:
        return len(self._hi)

    def position(self, cle: str) -> int | None:
        hi, lo = _empreinte(cle)
        i = int(self._np.searchsorted(self._hi, self._np.uint64(hi), "left"))
        while i < len(self._hi) and int(self._hi[i]) == hi:
            if int(self._lo[i]) == lo:
                return i
            i += 1
        return None

    def compte(self, i: int, sha256: str, octets: Any) -> bool:
        drapeau = int(self._drapeaux[i])
        if not drapeau & _SHA_TEXTE or (int(self._sha_hi[i]), int(self._sha_lo[i])) != _empreinte(sha256.lower()):
            return False
        return octets is None or (bool(drapeau & _OCTETS_ENTIER) and type(octets) is int
                                  and int(self._octets[i]) == octets)


class VueEnLigne:
    """Index en ligne chargés une fois ; ``compte`` est la seule porte."""

    def __init__(self, racine: str | os.PathLike[str], *, module: Any = _AUTO) -> None:
        self.racine = Path(racine)
        self.table: dict[str, Any] = {}
        self._sources: list[dict[str, Any] | _TableCompacte] = []   # dans l'ordre des index : le dernier gagne
        self.raison: str | None = None
        presents = [i for i in (INDEX_GENERAL, INDEX_TICKS) if (self.racine / i).is_file()]
        self.active = bool(presents)
        if not presents:
            return
        if module is _AUTO:
            try:
                module = importlib.import_module(MODULE_COFFRE)
            except ImportError as exc:
                module = None
                self.raison = f"MODULE_COFFRE_EN_LIGNE_ABSENT: {type(exc).__name__}"
        if module is None or not callable(getattr(module, "lire_index", None)):
            self.raison = self.raison or "MODULE_COFFRE_EN_LIGNE_ABSENT"
            return
        table: dict[str, Any] = {}
        sources: list[dict[str, Any] | _TableCompacte] = []
        en_flux = callable(getattr(module, "_ligne_texte", None)) and callable(getattr(module, "morceaux_de", None))
        try:
            for index in presents:
                if en_flux and (self.racine / index).stat().st_size > LECTURE_ENTIERE_MAX_OCTETS:
                    sources.append(_TableCompacte(self.racine / index, module))      # tâche Q
                    continue
                if index == INDEX_GENERAL:
                    lu = module.lire_index(self.racine)
                else:
                    lu = module.lire_index(self.racine, getattr(module, "INDEX_TICKS", Path(index)))
                source: dict[str, Any] = {}
                for chemin, info in dict(lu).items():
                    cle = _normaliser(chemin)
                    if cle is not None:
                        table[cle] = source[cle] = info
                sources.append(source)
        except Exception as exc:  # fail-closed : une lecture douteuse ne vaut rien
            self.raison = f"LECTURE_INDEX_EN_LIGNE_EN_ERREUR: {type(exc).__name__}"
            return
        self.table = table
        self._sources = [s for s in sources if len(s)]

    def _relatif(self, chemin: Any) -> str | None:
        if not isinstance(chemin, (str, os.PathLike)):
            return None
        chemin_path = Path(chemin)
        try:
            chemin = chemin_path.relative_to(self.racine)
        except ValueError:
            if chemin_path.is_absolute():
                return None  # hors de la racine : jamais en ligne
        return _normaliser(chemin)

    def compte(self, chemin: Any, *, sha256: Any, octets: Any = None) -> bool:
        """Vrai seulement si absent du disque ET inscrit en ligne avec la même empreinte."""
        if not self._sources or not isinstance(sha256, str) or not sha256:
            return False
        relatif = self._relatif(chemin)
        if relatif is None:
            return False
        try:
            if os.path.lexists(self.racine / relatif):
                return False
        except (OSError, ValueError):
            return False
        for source in reversed(self._sources):                   # l'index lu en dernier gagne, comme avant
            if isinstance(source, _TableCompacte):
                i = source.position(relatif)
                if i is not None:
                    return source.compte(i, sha256, octets)
            elif relatif in source:
                return self._compte_info(source[relatif], sha256, octets)
        return False

    @staticmethod
    def _compte_info(info: Any, sha256: str, octets: Any) -> bool:
        if not isinstance(info, dict):
            return False
        inscrit = info.get("sha256")
        if not isinstance(inscrit, str) or inscrit.lower() != sha256.lower():
            return False
        if octets is not None:
            taille = info.get("octets")
            if type(taille) is not int or type(octets) is not int or taille != octets:
                return False
        return True

    def champs_raison(self) -> dict[str, str]:
        return {"index_en_ligne_indisponible": self.raison} if self.active and self.raison else {}
