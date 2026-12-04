"""Porte commune de lecture des rubans du coffre : gzip, zstd ou en clair (4/12/2026, n° 270).

DEMANDE DE FLORENT, le 4/12/2026 : « pour le ztd ou un truc comme ça pour la compression je suis ok », puis
« met le dans le certificateur ».
Mesure du 4/12 (un fichier représentatif par famille, pondéré par le poids de chaque famille) : zstd 19 gagne 34 % sur
le gzip actuel du coffre (≈ 22 Go), zstd 9 en gagne 20 %. Mais des dizaines de modules ouvrent leurs fichiers avec
``gzip.open`` ou les cherchent par « *.jsonl.gz » : convertir un seul fragment avant qu'ils sachent lire zstd les
casserait, ou pire, leur ferait MANQUER ce fragment sans rien dire. L'ordre est donc :
  1. cette porte commune ;
  2. les lecteurs du coffre passent par elle (``ouvrir_lecture`` au lieu de ``gzip.open``, ``lister_rubans`` au lieu
     d'un motif « *.jsonl.gz ») ;
  3. le Certificateur convertit, et refuse tant qu'un lecteur n'est pas prêt.

``ouvrir_lecture`` a EXACTEMENT la signature et le comportement de ``gzip.open`` en lecture (mode « rb » par défaut,
même encodage par défaut, mêmes fins de ligne) : le remplacement ne change aucun octet lu. Le format se reconnaît à
ses PREMIERS OCTETS, jamais au seul nom. ``convertir_en_zstd`` écrit À CÔTÉ, relit, compare le contenu (SHA-256) et
ne retire jamais l'original lui-même.

Bibliothèque standard seulement (Python 3.14 : ``compression.zstd``) : rien à télécharger. PAPER / lecture seule.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import os
from pathlib import Path
from typing import IO, Any

MAGIE_GZIP = b"\x1f\x8b"
MAGIE_ZSTD = b"\x28\xb5\x2f\xfd"
#: Niveau d'une conversion : le coffre est écrit une fois et lu souvent ; 19 est le niveau mesuré le plus serré.
NIVEAU_ZSTD = 19
#: Les rubans compressés du coffre, sous leurs deux formes.
SUFFIXES_RUBANS = (".jsonl.gz", ".jsonl.zst")
_BLOC = 1 << 20


class ConversionNonIdentique(RuntimeError):
    """La relecture du fichier zstd ne rend pas exactement le contenu d'origine : rien n'est gardé."""


def _tete(source: Any) -> bytes:
    """Les 4 premiers octets d'un chemin, ou d'un fichier déjà ouvert (sans avancer sa position)."""
    if isinstance(source, (str, bytes, os.PathLike)):
        with open(source, "rb") as flux:
            return flux.read(4)
    if hasattr(source, "peek"):
        return bytes(source.peek(4)[:4])
    position = source.tell()
    tete = source.read(4)
    source.seek(position)
    return tete


def format_de(chemin: Any) -> str:
    """« gzip », « zstd » ou « clair », d'après les premiers octets du fichier (chemin ou fichier ouvert)."""
    tete = _tete(chemin)
    if tete.startswith(MAGIE_GZIP):
        return "gzip"
    if tete.startswith(MAGIE_ZSTD):
        return "zstd"
    return "clair"


def ouvrir_lecture(filename: Any, mode: str = "rb", compresslevel: int = 9, encoding: str | None = None,
                   errors: str | None = None, newline: str | None = None) -> IO[Any]:
    """``gzip.open`` pour la LECTURE (mêmes paramètres, dans le même ordre ; chemin ou fichier déjà ouvert), qui lit
    aussi zstd et le clair. ``compresslevel`` n'a pas d'effet en lecture, comme dans ``gzip.open``. Toute écriture
    est refusée."""
    del compresslevel
    if mode not in ("r", "rb", "rt"):
        raise ValueError(f"ouvrir_lecture ne fait que lire : mode {mode!r} refusé")
    format_ = format_de(filename)
    deja_ouvert = not isinstance(filename, (str, bytes, os.PathLike))
    if format_ == "gzip":
        brut: IO[bytes] = gzip.open(filename, "rb")  # noqa: SIM115 - la porte RENVOIE le flux ouvert, comme gzip.open
    elif format_ == "zstd":
        from compression import zstd

        brut = zstd.open(filename, "rb")  # noqa: SIM115 - idem
    else:
        brut = filename if deja_ouvert else open(filename, "rb")  # noqa: SIM115 - idem
    if mode != "rt":
        return brut
    return io.TextIOWrapper(brut, encoding, errors, newline)    # exactement ce que fait gzip.open en « rt »


def est_un_ruban_compresse(nom: str | Path) -> bool:
    """Vrai pour « X.jsonl.gz » et « X.jsonl.zst » ; faux pour un index, un fichier partiel ou un ruban en clair."""
    return str(nom).endswith(SUFFIXES_RUBANS)


def nom_sans_compression(nom: str | Path) -> str:
    """« X.jsonl.zst » et « X.jsonl.gz » donnent tous deux « X.jsonl »."""
    texte = Path(nom).name
    for suffixe in SUFFIXES_RUBANS:
        if texte.endswith(suffixe):
            return texte[: -len(suffixe)] + ".jsonl"
    return texte


def cle_d_origine(entree: Any) -> str:
    """La clé STABLE d'un shard de l'index, pour ranger ce qu'on en DÉRIVE (barres, caches). ``sha256`` est l'empreinte
    du FICHIER : la conversion zstd la change et garde l'ancienne dans ``compression.sha256_depuis``. Ranger un dérivé
    par ``sha256`` faisait relire un shard converti comme neuf — et, là où une minute vue dans deux fichiers s'additionne
    (flux d'ordres), le compter deux fois (trouvé le 4/12/2026)."""
    compression = entree.get("compression") if isinstance(entree, dict) else None
    if isinstance(compression, dict) and isinstance(compression.get("sha256_depuis"), str) and compression["sha256_depuis"]:
        return compression["sha256_depuis"]
    return str(entree["sha256"])


def lister_rubans(dossier: str | Path, *, recursif: bool = False) -> list[Path]:
    """Les rubans compressés d'un dossier (gzip ET zstd), triés : ce qu'un motif « *.jsonl.gz » rendait, plus zstd."""
    dossier = Path(dossier)
    if not dossier.is_dir():
        return []
    trouves = dossier.rglob("*") if recursif else dossier.iterdir()
    return sorted(p for p in trouves if est_un_ruban_compresse(p.name) and p.is_file())


def _empreinte_du_contenu(chemin: str | Path) -> tuple[str, int, int]:
    """SHA-256 du contenu décompressé, nombre de lignes et nombre d'octets décompressés."""
    sha, lignes, octets = hashlib.sha256(), 0, 0
    with ouvrir_lecture(chemin, "rb") as flux:
        while bloc := flux.read(_BLOC):
            sha.update(bloc)
            lignes += bloc.count(b"\n")
            octets += len(bloc)
    return sha.hexdigest(), lignes, octets


def _sha256_fichier(chemin: str | Path) -> str:
    sha = hashlib.sha256()
    with open(chemin, "rb") as flux:
        while bloc := flux.read(_BLOC):
            sha.update(bloc)
    return sha.hexdigest()


def convertir_en_zstd(source: str | Path, destination: str | Path, *, niveau: int = NIVEAU_ZSTD,
                      fils: int = 0) -> dict[str, Any]:
    """Écrit ``destination`` (zstd) depuis ``source`` (gzip, zstd ou clair), puis la RELIT et compare le contenu.

    Jamais d'écrasement d'un fichier existant, jamais de retrait de ``source`` ; l'écriture passe par un fichier
    ``.partiel`` renommé seulement après vérification. Une relecture différente lève ``ConversionNonIdentique`` et
    ne laisse rien derrière elle. ``fils`` > 0 : compression sur plusieurs cœurs (même format, lisible pareil)."""
    from compression import zstd

    reglage: dict[str, Any] = {"level": niveau}
    if fils > 0:
        reglage = {"options": {zstd.CompressionParameter.compression_level: niveau,
                               zstd.CompressionParameter.nb_workers: fils}}

    source, destination = Path(source), Path(destination)
    if destination.exists():
        raise FileExistsError(f"{destination} existe déjà : rien n'est remplacé")
    partiel = destination.with_name(destination.name + ".partiel")
    avant = source.stat()
    sha_fichier_source = _sha256_fichier(source)
    sha_source, lignes, octets = _empreinte_du_contenu(source)
    try:
        with ouvrir_lecture(source, "rb") as entree, zstd.open(partiel, "wb", **reglage) as sortie:
            while bloc := entree.read(_BLOC):
                sortie.write(bloc)
        sha_relu, lignes_relues, octets_relus = _empreinte_du_contenu(partiel)
        if (sha_relu, lignes_relues, octets_relus) != (sha_source, lignes, octets):
            raise ConversionNonIdentique(f"{source} : relecture différente ({sha_relu[:12]} au lieu de {sha_source[:12]})")
        apres = source.stat()
        if (apres.st_size, apres.st_mtime_ns) != (avant.st_size, avant.st_mtime_ns):
            raise ConversionNonIdentique(f"{source} a changé pendant la conversion : rien n'est gardé")
        if destination.exists():
            raise FileExistsError(f"{destination} est apparu pendant la conversion : rien n'est remplacé")
        os.replace(partiel, destination)
    except BaseException:
        partiel.unlink(missing_ok=True)
        raise
    return {"source": str(source), "destination": str(destination), "format_source": format_de(source),
            "sha256_contenu": sha_source, "lignes": lignes, "octets_contenu": octets,
            "octets_source": avant.st_size, "sha256_fichier_source": sha_fichier_source,
            "octets_zstd": destination.stat().st_size, "sha256_fichier_zstd": _sha256_fichier(destination),
            "niveau": niveau}


__all__ = ["MAGIE_GZIP", "MAGIE_ZSTD", "NIVEAU_ZSTD", "SUFFIXES_RUBANS", "ConversionNonIdentique", "cle_d_origine",
           "convertir_en_zstd", "est_un_ruban_compresse", "format_de", "lister_rubans", "nom_sans_compression", "ouvrir_lecture"]
