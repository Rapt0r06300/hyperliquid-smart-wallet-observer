"""COFFRE EN LIGNE (15/12/2026) : un fragment du coffre absent du disque revient depuis les releases GitHub, identique.

DEMANDE DE FLORENT, le 15/12/2026 : « le coffre-fort sera sur GitHub » ; « le laboratoire devra savoir où aller chercher
les données sur GitHub et s'en servir correctement » ; « il ne faut rien casser, c'est juste pour libérer de la place ».

``tools/donnees_vers_releases.py`` met nos données en ligne par paquets (une pièce tar par famille et par jour, coupée en
morceaux au-delà de la limite de GitHub) et inscrit chaque fichier, avec son sha256, dans ``EN_LIGNE.ndjson``. Ici, le
chemin inverse, utilisé par le lecteur du labo (``coffre_tranches.flux``) :
  - seuls les chemins inscrits à l'index local reviennent (pas d'index : rien, et aucune requête réseau) ;
  - la pièce est téléchargée UNE fois (lien public de la release, sans clé), chaque morceau puis le tout sont comparés
    à l'empreinte inscrite ; chaque fichier sorti est comparé à la sienne, écrit à côté, puis mis en place ;
  - une pièce abîmée ne rend RIEN : le fragment reste absent et le lecteur refuse la tranche comme avant (fail-closed) ;
  - les frères de la pièce (même famille, même jour) reviennent avec elle : la tranche suivante les lira sans attendre ;
  - chaque retour est noté dans ``RAMENES.ndjson`` pour que le ménage le retire quand le labo n'en a plus besoin.

Bibliothèque standard seulement. PAPER / lecture seule : rien n'est envoyé, aucune clé.
"""
from __future__ import annotations

import datetime as dt
import functools
import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
import urllib.request
from collections import defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

DEPOT = "Rapt0r06300/hyperliquid-smart-wallet-observer"
INDEX = Path("runtime") / "donnees_en_ligne" / "EN_LIGNE.ndjson"
#: les ticks (des millions de petits fichiers) ont leur propre index : celui du coffre reste léger pour le labo
INDEX_TICKS = Path("runtime") / "donnees_en_ligne" / "EN_LIGNE_TICKS.ndjson"
RAMENES = Path("runtime") / "donnees_en_ligne" / "RAMENES.ndjson"
TMP = Path("runtime") / "donnees_en_ligne" / "tmp_labo"
DELAI_S = 120.0
#: familles du coffre que le labo relit sans cesse (corpus, rejeu) : elles restent sur le disque (≈ 8 Go)
FAMILLES_GARDEES = ("fills_forward", "position", "book_l2", "liquidation")
#: un fragment revenu de GitHub repart après ce délai (il revient en 1 à 2 s si on le redemande)
GARDE_DES_RAMENES_S = 24 * 3600.0
_BLOC = 1 << 20
_NOMS_WINDOWS_RESERVES = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{prefixe}{suffixe}" for prefixe in ("COM", "LPT") for suffixe in "123456789¹²³"
})


class PieceRefusee(RuntimeError):
    """Une pièce (ou un fichier qu'elle contient) diffère de l'empreinte inscrite : rien n'est rendu."""


def _chemin_fragment(racine: Path, rel: str) -> Path:
    """Accepte uniquement un chemin relatif canonique situé sous la racine du dépôt."""
    if (not isinstance(rel, str) or not rel or any(c in rel for c in '\\:<>"|?*')
            or any(ord(c) < 32 for c in rel)):
        raise PieceRefusee(f"Chemin de fragment invalide : {rel!r}")
    posix, windows = PurePosixPath(rel), PureWindowsPath(rel)
    if (not posix.parts or posix.is_absolute() or windows.is_absolute() or posix.as_posix() != rel
            or any(p in {".", ".."} or p.split(".", 1)[0].rstrip(" ").upper() in _NOMS_WINDOWS_RESERVES
                   or p.endswith((" ", ".")) for p in posix.parts)):
        raise PieceRefusee(f"Chemin de fragment invalide : {rel!r}")
    base = racine.resolve()
    cible = base.joinpath(*posix.parts)
    # Refuser les liens et jonctions existants, même s'ils restent sous la racine.
    courant = base
    for partie in posix.parts:
        courant = courant / partie
        if courant.is_symlink() or getattr(courant, "is_junction", lambda: False)():
            raise PieceRefusee(f"Lien interdit dans le chemin de fragment : {rel!r}")
    if not cible.resolve().is_relative_to(base):
        raise PieceRefusee(f"Chemin de fragment hors dépôt : {rel!r}")
    return cible


def _nom_piece_sur(nom: str) -> bool:
    return isinstance(nom, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", nom) is not None


def sha256_fichier(chemin: Path) -> str:
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(functools.partial(f.read, _BLOC), b""):
            h.update(bloc)
    return h.hexdigest()


def telecharger_https(tag: str, nom: str, chemin: Path) -> None:
    """Le lien public d'une pièce de release (le dépôt est public : ni clé ni connexion). Écrit à côté, puis en place."""
    requete = urllib.request.Request(f"https://github.com/{DEPOT}/releases/download/{tag}/{nom}",
                                     headers={"User-Agent": "coffre-en-ligne"})
    chemin = Path(chemin)
    partiel = chemin.with_name(f"{chemin.name}.partiel{os.getpid()}")
    try:
        with urllib.request.urlopen(requete, timeout=DELAI_S) as reponse, open(partiel, "wb") as sortie:
            shutil.copyfileobj(reponse, sortie, _BLOC)
        os.replace(partiel, chemin)
    finally:
        partiel.unlink(missing_ok=True)


def morceaux_de(ligne: dict[str, Any]) -> list[dict[str, Any]]:
    """Les pièces GitHub d'un paquet : une seule, ou des morceaux « .001 », « .002 »… recollés dans l'ordre."""
    return ligne.get("morceaux") or [{"nom": ligne["piece"], "sha256": ligne["sha256_piece"], "taille": ligne["taille_piece"]}]


def index_de_tag(tag: str) -> Path:
    """L'index où une pièce est inscrite : celui des ticks pour ``ticks-locaux-*``, celui du coffre sinon."""
    return INDEX_TICKS if str(tag).startswith("ticks-") else INDEX


def lignes_index(racine: Path, index: Path = INDEX) -> list[dict[str, Any]]:
    try:
        texte = (Path(racine) / index).read_text(encoding="utf-8")
    except OSError:
        return []
    return [json.loads(x) for x in texte.splitlines() if x.strip()]


def lire_index(racine: Path, index: Path = INDEX) -> dict[str, dict[str, Any]]:
    """Chemin d'un fichier -> sa pièce en ligne (la dernière inscrite gagne) et la liste des fichiers de cette pièce."""
    sortie: dict[str, dict[str, Any]] = {}
    for ligne in lignes_index(racine, index):
        if not isinstance(ligne, dict) or not all(k in ligne for k in ("tag", "piece", "sha256_piece", "fichiers")):
            raise ValueError("entrée d'index incomplète")
        if not isinstance(ligne["fichiers"], list):
            raise ValueError("liste de fichiers d'index invalide")
        for f in ligne["fichiers"]:
            if not isinstance(f, dict) or not all(k in f for k in ("chemin", "sha256", "octets")):
                raise ValueError("fichier d'index incomplet")
            sortie[f["chemin"]] = {"tag": ligne["tag"], "piece": ligne["piece"], "sha256": f["sha256"],
                                   "octets": f["octets"], "sha256_piece": ligne["sha256_piece"],
                                   "morceaux": morceaux_de(ligne), "fichiers": ligne["fichiers"]}
    return sortie


def telecharger_piece_entiere(telecharger: Callable[[str, str, Path], None], tag: str, piece: str,
                              morceaux: list[dict[str, Any]], sha_piece: str, chemin: Path) -> None:
    """Retélécharge une pièce (ses morceaux recollés) dans ``chemin`` ; ``PieceRefusee`` si un morceau ou le tout
    diffère de l'empreinte inscrite (le fichier est alors retiré)."""
    try:
        with open(chemin, "wb") as entier:
            for m in morceaux:
                morceau = chemin.parent / f"{m['nom']}.{os.getpid()}"
                try:
                    telecharger(tag, m["nom"], morceau)
                    if sha256_fichier(morceau) != m["sha256"]:
                        raise PieceRefusee(f"{tag}/{m['nom']} : empreinte différente de celle inscrite")
                    with open(morceau, "rb") as f:
                        shutil.copyfileobj(f, entier, _BLOC)
                finally:
                    morceau.unlink(missing_ok=True)
        if sha256_fichier(chemin) != sha_piece:
            raise PieceRefusee(f"{tag}/{piece} : empreinte différente de celle inscrite")
    except BaseException:
        chemin.unlink(missing_ok=True)
        raise


def extraire(racine: Path, tar_chemin: Path, voulus: dict[str, str], *, tag: str, piece: str) -> list[str]:
    """Sort de la pièce les fichiers ``voulus`` (chemin -> sha256), en UNE lecture du tar ; chacun est comparé à son
    empreinte, écrit à côté (``.partiel``) puis mis en place. ``PieceRefusee`` au premier écart ou manque."""
    # Valider tout l'index demandé avant la première écriture, y compris les frères.
    for rel in voulus:
        _chemin_fragment(racine, rel)
    reste = dict(voulus)
    rendus: list[str] = []
    with tarfile.open(tar_chemin) as tar:
        for membre in tar:                                   # nom exact, jamais d'extraction en vrac
            attendu = reste.pop(membre.name, None)
            if attendu is None:
                continue
            source = tar.extractfile(membre) if membre.isfile() else None
            if source is None:
                raise PieceRefusee(f"{tag}/{piece} : {membre.name} n'est pas un fichier")
            cible = _chemin_fragment(racine, membre.name)
            cible.parent.mkdir(parents=True, exist_ok=True)
            _chemin_fragment(racine, membre.name)
            fd, nom_partiel = tempfile.mkstemp(prefix=f".{cible.name}.", suffix=".partiel", dir=cible.parent)
            partiel = Path(nom_partiel)
            h = hashlib.sha256()
            try:
                with source, os.fdopen(fd, "wb") as sortie:
                    for bloc in iter(functools.partial(source.read, _BLOC), b""):
                        h.update(bloc)
                        sortie.write(bloc)
                if h.hexdigest() != attendu:
                    raise PieceRefusee(f"{tag}/{piece} : {membre.name} différent de son empreinte inscrite")
                os.utime(partiel, (membre.mtime, membre.mtime))
                _chemin_fragment(racine, membre.name)
                try:
                    # Publication exclusive sur le même volume. Un fichier local apparu
                    # entre-temps ne doit jamais être remplacé.
                    os.link(partiel, cible)
                except FileExistsError:
                    if cible.is_symlink() or not cible.is_file() or sha256_fichier(cible) != attendu:
                        raise PieceRefusee(f"{tag}/{piece} : conflit avec le fichier local {membre.name}") from None
                    continue
            finally:
                partiel.unlink(missing_ok=True)
            rendus.append(membre.name)
    if reste:
        raise PieceRefusee(f"{tag}/{piece} : {len(reste)} fichier(s) introuvable(s) dans la pièce")
    return rendus


def _noter(racine: Path, lignes: list[dict[str, Any]]) -> None:
    cible = Path(racine) / RAMENES
    cible.parent.mkdir(parents=True, exist_ok=True)
    with open(cible, "a", encoding="utf-8", newline="\n") as f:
        for ligne in lignes:
            f.write(json.dumps(ligne, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def ramener(racine: str | Path, chemins: Iterable[str], *, telecharger: Callable[[str, str, Path], None] | None = None,
            dossier_tmp: Path | None = None, freres: bool = True, noter: bool = True,
            index: Path = INDEX) -> dict[str, Any]:
    """Remet sur le disque, depuis GitHub, chaque fragment demandé qui n'y est plus (et, avec ``freres``, les autres
    fichiers absents de la même pièce). Ne lève pas : rend ``rendus``, ``refuses`` (pièce, raison) et ``inconnus``
    (absents de l'index : rien à aller chercher)."""
    racine = Path(racine)
    telecharger = telecharger or telecharger_https
    bilan: dict[str, Any] = {"rendus": [], "refuses": [], "inconnus": []}
    voulus = [str(c).replace("\\", "/") for c in chemins]
    absents = [rel for rel in voulus if not (racine / rel).is_file()]
    if not absents:
        return bilan
    try:
        index_en_ligne = lire_index(racine, index)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        bilan["refuses"].append({"piece": str(index), "raison": f"Index en ligne invalide : {exc}"[:300]})
        return bilan
    par_piece: dict[tuple[str, str], dict[str, Any]] = {}
    a_sortir: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
    for rel in absents:
        entree = index_en_ligne.get(rel)
        if entree is None:
            bilan["inconnus"].append(rel)
            continue
        try:
            _chemin_fragment(racine, rel)
            if not _nom_piece_sur(entree["tag"]) or not _nom_piece_sur(entree["piece"]):
                raise PieceRefusee("Nom de pièce ou de release invalide")
            if any(not _nom_piece_sur(m["nom"]) for m in entree["morceaux"]):
                raise PieceRefusee("Nom de morceau invalide")
            if freres:
                for fichier in entree["fichiers"]:
                    _chemin_fragment(racine, fichier["chemin"])
        except (PieceRefusee, KeyError, TypeError) as exc:
            bilan["refuses"].append({"piece": str(entree.get("piece")), "raison": str(exc)[:300]})
            continue
        cle = (entree["tag"], entree["piece"])
        par_piece[cle] = entree
        a_sortir[cle][rel] = entree["sha256"]
        if freres:
            for f in entree["fichiers"]:
                frere = index_en_ligne.get(f["chemin"])
                if frere is not None and (frere["tag"], frere["piece"]) == cle and not (racine / f["chemin"]).is_file():
                    a_sortir[cle][f["chemin"]] = f["sha256"]
    if not par_piece:
        return bilan
    tmp = Path(dossier_tmp) if dossier_tmp is not None else racine / TMP
    tmp.mkdir(parents=True, exist_ok=True)
    for (tag, piece), entree in sorted(par_piece.items()):
        tar_chemin = tmp / f"{piece}.entier{os.getpid()}"
        try:
            telecharger_piece_entiere(telecharger, tag, piece, entree["morceaux"], entree["sha256_piece"], tar_chemin)
            rendus = extraire(racine, tar_chemin, a_sortir[(tag, piece)], tag=tag, piece=piece)
        except Exception as exc:  # noqa: BLE001 — une pièce en panne ne rend rien ; le lecteur reste fail-closed
            bilan["refuses"].append({"piece": f"{tag}/{piece}", "raison": str(exc)[:300]})
            continue
        finally:
            tar_chemin.unlink(missing_ok=True)
        bilan["rendus"].extend(sorted(rendus))
        if noter and rendus:
            maintenant = dt.datetime.now().astimezone().isoformat(timespec="seconds")
            _noter(racine, [{"chemin": rel, "tag": tag, "piece": piece, "sha256": a_sortir[(tag, piece)][rel],
                             "ramene_le": maintenant} for rel in sorted(rendus)])
    return bilan


def assurer_presents(racine: str | Path, chemins: Iterable[str], *, index: Path = INDEX) -> list[str]:
    """Ramène depuis GitHub ce qui manque parmi ``chemins`` ; rend ceux qui manquent ENCORE (inconnus de l'index ou
    pièce refusée). Un appelant qui doit tout relire (dédoublonnage) refuse de continuer s'il en reste."""
    racine = Path(racine)
    absents = [str(c).replace("\\", "/") for c in chemins if not (racine / str(c)).is_file()]
    if absents:
        ramener(racine, absents, index=index)
    return [c for c in absents if not (racine / c).is_file()]


def inscrits_sous(racine: str | Path, dossier: str, motif: str = "*", *, index: Path = INDEX) -> list[str]:
    """Les fichiers inscrits à l'index directement sous ``dossier`` (chemin relatif) dont le nom suit ``motif``."""
    import fnmatch

    dossier = str(dossier).replace("\\", "/").rstrip("/") + "/"
    return sorted(rel for rel in lire_index(racine, index)
                  if rel.startswith(dossier) and "/" not in rel[len(dossier):]
                  and fnmatch.fnmatch(rel[len(dossier):], motif))


def ramenes_a_rendre(racine: str | Path, *, maintenant: float, garde_s: float = GARDE_DES_RAMENES_S) -> list[str]:
    """Les fragments revenus de GitHub depuis plus de ``garde_s``, encore inscrits en ligne sous la même empreinte et
    relus identiques : ils peuvent repartir du disque (le labo les reprendra s'il les redemande). Jamais ceux des
    ``FAMILLES_GARDEES``."""
    racine = Path(racine)
    try:
        lignes = (racine / RAMENES).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    derniers: dict[str, dict[str, Any]] = {}
    for x in lignes:
        if x.strip():
            ligne = json.loads(x)
            derniers[ligne["chemin"]] = ligne
    index = lire_index(racine) if derniers else {}
    sortie: list[str] = []
    for rel, ligne in sorted(derniers.items()):
        famille = rel.split("/")[4] if rel.count("/") >= 5 else ""
        try:
            quand = dt.datetime.fromisoformat(str(ligne.get("ramene_le"))).timestamp()
        except ValueError:
            continue
        chemin = racine / rel
        if (famille in FAMILLES_GARDEES or maintenant - quand < garde_s or not chemin.is_file()
                or (index.get(rel) or {}).get("sha256") != ligne.get("sha256")):
            continue
        if sha256_fichier(chemin) == ligne.get("sha256"):
            sortie.append(rel)
    return sortie
