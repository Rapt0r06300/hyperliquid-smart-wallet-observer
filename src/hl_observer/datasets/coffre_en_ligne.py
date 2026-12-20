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

Bibliothèque standard seulement ; numpy, s'il est là, pour la table compacte des gros index (tâche Q, 2e partie :
sans lui, comme avant). PAPER / lecture seule : rien n'est envoyé, aucune clé.
"""
from __future__ import annotations

import bisect
import datetime as dt
import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.request
from collections import defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

DEPOT = "Rapt0r06300/hyperliquid-smart-wallet-observer"
INDEX = Path("runtime") / "donnees_en_ligne" / "EN_LIGNE.ndjson"
#: les ticks (des millions de petits fichiers) ont leur propre index : celui du coffre reste léger pour le labo
INDEX_TICKS = Path("runtime") / "donnees_en_ligne" / "EN_LIGNE_TICKS.ndjson"
#: 16/12/2026, Florent : « toutes les données de mon ordinateur et tous les téléchargements iront là-bas ». Les
#: données des TIERS (CryptoHFTData, gionuibk, Binance…) vont dans un dépôt PRIVÉ (leurs licences interdisent de
#: republier ; un stockage pour soi est permis), avec leur propre index ; elles en reviennent par ``gh`` (connecté).
DEPOT_PRIVE = "Rapt0r06300/donnees-privees-labo"
INDEX_TIERS = Path("runtime") / "donnees_en_ligne" / "EN_LIGNE_TIERS.ndjson"
PREFIXE_TIERS = "tiers-"
#: 20/12/2026, Florent : « Aucune famille oubliée ni aucun octet ». Les dossiers locaux qu'aucune autre famille
#: n'envoie (rapports, recherche, catalogue, corpus du labo, Hydromancer…) vont au dépôt PRIVÉ, dans
#: « dossier-<groupe>-<mois>.prive », avec leur propre index.
INDEX_DOSSIERS = Path("runtime") / "donnees_en_ligne" / "EN_LIGNE_DOSSIERS.ndjson"
PREFIXE_DOSSIERS = "dossier-"
#: 18/12/2026, Florent : « remplir le dépôt privé GitHub avec chaque seconde chaque tick chaque bougie chaque donnée »,
#: puis « Oui » : nos données (coffre, ticks) partent désormais au dépôt PRIVÉ, dans des releases « <release>.prive »
#: (puis « .prive.suite2 »…). Le nom de release dit le dépôt ; nos anciennes pièces restent au public, lues comme avant.
MARQUE_PRIVE = ".prive"
_SUITE_DU_TAG = re.compile(r"\.suite(?:[2-9]|[1-9][0-9]+)$")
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
    fd, nom_partiel = tempfile.mkstemp(prefix=f".{chemin.name}.", suffix=".partiel", dir=chemin.parent)
    os.close(fd)
    partiel = Path(nom_partiel)
    try:
        with urllib.request.urlopen(requete, timeout=DELAI_S) as reponse, open(partiel, "wb") as sortie:
            shutil.copyfileobj(reponse, sortie, _BLOC)
        os.replace(partiel, chemin)
    finally:
        partiel.unlink(missing_ok=True)


def morceaux_de(ligne: dict[str, Any]) -> list[dict[str, Any]]:
    """Les pièces GitHub d'un paquet : une seule, ou des morceaux « .001 », « .002 »… recollés dans l'ordre."""
    return ligne.get("morceaux") or [{"nom": ligne["piece"], "sha256": ligne["sha256_piece"], "taille": ligne["taille_piece"]}]


class _LecteurIndexFlux:
    """Read NDJSON objects without materializing their potentially large fichiers array."""

    def __init__(self, fichier):
        self.fichier = fichier
        self.texte = ""
        self.pos = 0
        self.fin = False
        self.decodeur = json.JSONDecoder(parse_constant=self._constante)

    @staticmethod
    def _constante(valeur):
        raise ValueError(f"constante JSON invalide : {valeur}")

    def _charger(self):
        if self.fin:
            return False
        bloc = self.fichier.read(65_536)
        if any(c in bloc for c in ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")):
            raise ValueError("séparateur de lignes ambigu dans l'index")
        self.texte = self.texte[self.pos:] + bloc
        self.pos = 0
        self.fin = not bloc
        return bool(bloc)

    def voir(self):
        while self.pos >= len(self.texte) and not self.fin:
            self._charger()
        return self.texte[self.pos:self.pos + 1]

    def espace(self):
        while self.voir() in (" ", "\t"):
            self.pos += 1

    def attendre(self, attendu):
        self.espace()
        if self.voir() != attendu:
            raise ValueError(f"index JSON : {attendu!r} attendu")
        self.pos += 1

    def valeur(self):
        self.espace()
        while True:
            try:
                objet, fin = self.decodeur.raw_decode(self.texte, self.pos)
                if fin == len(self.texte) and not self.fin:
                    self._charger()
                    continue
                if fin < len(self.texte) and self.texte[fin] not in " \t\r\n,:]}":
                    raise ValueError("fin de valeur JSON invalide")
                if fin - self.pos > 1_048_576 or any(c in self.texte[self.pos:fin] for c in "\r\n"):
                    raise ValueError("valeur JSON hors budget ou multiligne")
                self.pos = fin
                return objet
            except json.JSONDecodeError:
                reste = self.texte[self.pos:]
                if "\n" in reste or len(reste) >= 1_048_576 or self.fin:
                    raise ValueError("valeur JSON invalide ou hors budget") from None
                self._charger()

    def fin_ligne(self):
        self.espace()
        if self.voir() == "\r":
            self.pos += 1
            if self.voir() != "\n":
                raise ValueError("séparateur de lignes ambigu dans l'index")
        if self.voir() == "\n":
            self.pos += 1
        elif self.voir():
            raise ValueError("fin de ligne d'index invalide")


def fichiers_index_en_flux(chemin: Path):
    """Yield validated file entries, with bounded JSON values and full record validation.

    Consumers must exhaust the iterator before using the result. A malformed
    trailing record invalidates the entire index.
    """
    with Path(chemin).open("r", encoding="utf-8", newline="") as fichier:
        lecteur = _LecteurIndexFlux(fichier)
        while True:
            lecteur.espace()
            if not lecteur.voir():
                return
            if lecteur.voir() in ("\r", "\n"):
                lecteur.fin_ligne()
                continue
            lecteur.attendre("{")
            meta, noms, nombre = {}, set(), 0
            lecteur.espace()
            if lecteur.voir() != "}":
                while True:
                    nom = lecteur.valeur()
                    if not isinstance(nom, str) or nom in noms:
                        raise ValueError("clé d'index invalide ou répétée")
                    noms.add(nom)
                    lecteur.attendre(":")
                    if nom == "fichiers":
                        lecteur.attendre("[")
                        lecteur.espace()
                        if lecteur.voir() != "]":
                            while True:
                                entree = lecteur.valeur()
                                if not isinstance(entree, dict) or not all(
                                        k in entree for k in ("chemin", "sha256", "octets")):
                                    raise ValueError("fichier d'index incomplet")
                                nombre += 1
                                yield entree
                                lecteur.espace()
                                if lecteur.voir() != ",":
                                    break
                                lecteur.pos += 1
                        lecteur.attendre("]")
                    else:
                        meta[nom] = lecteur.valeur()
                    lecteur.espace()
                    if lecteur.voir() != ",":
                        break
                    lecteur.pos += 1
            lecteur.attendre("}")
            if not {"tag", "piece", "sha256_piece", "fichiers"} <= noms:
                raise ValueError("entrée d'index incomplète")
            if nombre:
                morceaux_de(meta)
            lecteur.fin_ligne()


def depot_du_tag(tag: str) -> str:
    """Le dépôt d'une pièce, lu dans son nom de release : « tiers-* » et « *.prive » (suites comprises) au PRIVÉ ;
    les autres (nos pièces envoyées avant le 18/12/2026) au public."""
    tag = str(tag)
    return (DEPOT_PRIVE if tag.startswith((PREFIXE_TIERS, PREFIXE_DOSSIERS))
            or _SUITE_DU_TAG.sub("", tag).endswith(MARQUE_PRIVE) else DEPOT)


def index_de_tag(tag: str) -> Path:
    """L'index où une pièce est inscrite : celui des tiers pour ``tiers-*`` (dépôt privé), celui des ticks pour
    ``ticks-locaux-*``, celui du coffre sinon."""
    if str(tag).startswith(PREFIXE_TIERS):
        return INDEX_TIERS
    if str(tag).startswith(PREFIXE_DOSSIERS):
        return INDEX_DOSSIERS
    return INDEX_TICKS if str(tag).startswith("ticks-") else INDEX


def telecharger_gh_prive(tag: str, nom: str, chemin: Path) -> None:
    """Une pièce du dépôt PRIVÉ, par ``gh`` (connecté au compte de Florent ; aucune clé lue ici). Écrit à côté, puis
    en place : un téléchargement coupé ne laisse jamais une pièce partielle sous son vrai nom."""
    if not _nom_piece_sur(tag) or not _nom_piece_sur(nom):
        raise PieceRefusee("Nom de pièce ou de release invalide")
    chemin = Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".gh_prive.", dir=chemin.parent) as dossier:
        r = subprocess.run([shutil.which("gh") or "gh", "release", "download", tag, "--repo", DEPOT_PRIVE,
                            "--pattern", nom, "--dir", dossier], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=3600)
        recu = Path(dossier) / nom
        if r.returncode != 0 or not recu.is_file():
            raise PieceRefusee(f"gh n'a pas rendu {tag}/{nom} : {(r.stderr or '').strip()[:200]}")
        os.replace(recu, chemin)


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


# --------------------------------------------------------------------------------------------- tâche K (16/12/2026)
# EN_LIGNE_TICKS.ndjson inscrit environ 480 000 fichiers : ``lire_index`` le relit et le décode en entier (≈ 2,6 s et
# ≈ 580 Mo à chaque appel, mesure synthétique). ``ramener`` et ``inscrits_sous`` passent maintenant par un INDEX DES
# PLACES : chemin -> position (octet) de la ligne qui l'inscrit en dernier. Il est bâti une fois par version du fichier
# (même lecture, mêmes contrôles que ``lire_index``) ; ensuite seules les lignes utiles sont relues. Mêmes réponses :
#   - au moindre doute (ligne invalide, caractère que ``splitlines`` couperait autrement, fichier modifié pendant la
#     lecture), on repasse par ``lire_index`` tel qu'avant : même résultat, mêmes erreurs ;
#   - la version du fichier est reconnue par (volume, inode, taille, dates de modification et de changement en ns) ;
#   - ``lire_index`` lui-même ne change pas.
_SAUTS_SPLITLINES = (b"\r", b"\x0b", b"\x0c", b"\x1c", b"\x1d", b"\x1e", b"\xc2\x85", b"\xe2\x80\xa8", b"\xe2\x80\xa9")
_PLACES_GARDEES = 3                                          # les index du coffre, des ticks et des tiers
#: un index modifié moins de 3 s avant sa lecture n'est pas gardé (comme git : une réécriture sur place dans la même
#: tranche d'horloge laisserait taille et dates identiques). Il sera relu au prochain appel.
_DELAI_SUR_NS = 3 * 10**9
_PLACES: dict[str, tuple[tuple[int, ...], dict[str, int], list[str]]] = {}
_VERROU_PLACES = threading.Lock()


def _version(chemin: Path) -> tuple[int, ...]:
    st = os.stat(chemin)
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _ligne_texte(brut: bytes) -> str | None:
    """Le texte d'une ligne lue en binaire, tel que ``read_text().splitlines()`` le donnerait ; None si ce n'est pas
    sûr (``\\r`` isolé, ou autre séparateur que ``splitlines`` reconnaît)."""
    if brut.endswith(b"\n"):
        brut = brut[:-1]
    if brut.endswith(b"\r"):
        brut = brut[:-1]
    if any(s in brut for s in _SAUTS_SPLITLINES):
        return None
    return brut.decode("utf-8")


def _batir_places(chemin: Path) -> dict[str, int] | None:
    """Une lecture en flux, ligne par ligne, avec les contrôles de ``lire_index`` ; None au moindre écart."""
    places: dict[str, int] = {}
    try:
        with open(chemin, "rb") as h:
            position = 0
            for brut in h:
                debut, position = position, position + len(brut)
                texte = _ligne_texte(brut)
                if texte is None:
                    return None
                if not texte.strip():
                    continue
                ligne = json.loads(texte)
                if not isinstance(ligne, dict) or not all(k in ligne for k in ("tag", "piece", "sha256_piece", "fichiers")):
                    return None
                if not isinstance(ligne["fichiers"], list):
                    return None
                if ligne["fichiers"]:
                    morceaux_de(ligne)
                for f in ligne["fichiers"]:
                    if (not isinstance(f, dict) or not all(k in f for k in ("chemin", "sha256", "octets"))
                            or not isinstance(f["chemin"], str)):
                        return None
                    places[f["chemin"]] = debut
    except Exception:  # noqa: BLE001 — toute surprise : on repasse par lire_index, qui dira la même chose qu'avant
        return None
    return places


def _places(racine: str | Path, index: Path) -> tuple[Path, tuple[int, ...], dict[str, int], list[str]] | None:
    """(fichier, version, places, chemins triés) de l'index, à jour ; None : passer par ``lire_index``."""
    chemin = Path(racine) / index
    try:
        version = _version(chemin)
        cle = str(chemin.resolve())
    except (OSError, RuntimeError):
        return None
    with _VERROU_PLACES:
        connu = _PLACES.get(cle)
        if connu is not None and connu[0] == version:
            return chemin, connu[0], connu[1], connu[2]
    places = _batir_places(chemin)
    if places is None:
        return None
    try:
        if _version(chemin) != version:                      # modifié pendant la lecture
            return None
    except OSError:
        return None
    tries = sorted(places)
    if time.time_ns() - version[3] < _DELAI_SUR_NS:
        return chemin, version, places, tries                # juste, mais pas gardé
    with _VERROU_PLACES:
        _PLACES.pop(cle, None)
        while len(_PLACES) >= _PLACES_GARDEES:
            _PLACES.pop(next(iter(_PLACES)))
        _PLACES[cle] = (version, places, tries)
    return chemin, version, places, tries


def _index_pour(racine: str | Path, index: Path, chemins: Iterable[str], *, freres: bool) -> dict[str, dict[str, Any]]:
    """La part de ``lire_index(racine, index)`` dont ``ramener`` a besoin : les entrées de ``chemins`` et, avec
    ``freres``, celles des autres fichiers de leurs pièces. Chaque entrée est celle que ``lire_index`` rendrait."""
    chemins = list(chemins)
    compacte = _avec_compact(racine, index, lambda table: _index_pour_compact(table, chemins, freres))
    if compacte is not _PAS_COMPACT:                         # tâche Q : gros index, sans dict de 9,5 M de chemins
        return compacte
    connu = _places(racine, index)
    if connu is None:
        return lire_index(racine, index)
    chemin, version, places, _tries = connu
    lues: dict[int, dict[str, Any]] = {}
    sortie: dict[str, dict[str, Any]] = {}
    try:
        with open(chemin, "rb") as h:
            def entree(rel: str) -> dict[str, Any] | None:
                debut = places.get(rel)
                if debut is None:
                    return None
                ligne = lues.get(debut)
                if ligne is None:
                    h.seek(debut)
                    texte = _ligne_texte(h.readline())
                    if texte is None:
                        raise ValueError("ligne d'index changée")
                    ligne = lues[debut] = json.loads(texte)
                trouve = None
                for f in ligne["fichiers"]:
                    if f["chemin"] == rel:
                        trouve = f
                if trouve is None:
                    raise ValueError("ligne d'index changée")
                return {"tag": ligne["tag"], "piece": ligne["piece"], "sha256": trouve["sha256"],
                        "octets": trouve["octets"], "sha256_piece": ligne["sha256_piece"],
                        "morceaux": morceaux_de(ligne), "fichiers": ligne["fichiers"]}

            for rel in chemins:
                if rel not in sortie:
                    e = entree(rel)
                    if e is not None:
                        sortie[rel] = e
            if freres:
                for e in list(sortie.values()):
                    for f in e["fichiers"]:
                        if f["chemin"] not in sortie:
                            frere = entree(f["chemin"])
                            if frere is not None:
                                sortie[f["chemin"]] = frere
        if _version(chemin) != version:
            raise ValueError("index modifié pendant la lecture")
    except Exception:  # noqa: BLE001 — l'index a bougé : une lecture complète, comme avant
        return lire_index(racine, index)
    return sortie


# ------------------------------------------------------------------------------- tâche Q, 2e partie (17/12/2026)
# L'index des TICKS inscrit 9,5 M de fichiers sur 816 lignes (2,3 Go ; mesure du 17/12). L'index des places de la
# tâche K en fait un dict de 9,5 M chemins et une liste triée, gardés en cache : plus de 2 Go, de quoi faire tomber les
# collecteurs (incident du 1/12). Au-delà de ``PLACES_COMPACTES_DES_OCTETS``, une TABLE COMPACTE la remplace :
#   - empreinte 64 bits de chaque chemin -> numéro de la DERNIÈRE ligne qui l'inscrit (tableaux numpy triés,
#     12 octets par chemin) ;
#   - dossier -> numéros des lignes qui y inscrivent un fichier (6 436 dossiers) ; et les lignes qui inscrivent un
#     chemin écrit avec « \\ » ou « ./ » (la porte des ticks les normalise : elle doit les voir).
# Chaque réponse relit les lignes utiles et y retrouve le chemin lui-même : deux chemins de même empreinte ne trompent
# pas (on cherche alors dans les lignes de son dossier). Mêmes contrôles à la construction que ``_batir_places`` ; au
# moindre doute (ligne douteuse, numpy absent, index qui change pendant chaque lecture), le chemin d'avant, inchangé :
# mêmes réponses, mêmes erreurs. Les petits index (coffre, tiers) gardent l'index des places.
PLACES_COMPACTES_DES_OCTETS = 256 << 20
_COMPACTS_GARDES = 2
_ESSAIS_COMPACT = 3
_COMPACTS: dict[str, tuple[tuple[int, ...], Any]] = {}
_BOUGE = object()                     # l'index a changé pendant la construction : réessayer
_PAS_COMPACT = object()               # l'appelant reprend le chemin d'avant


class _LigneChangee(Exception):
    """La ligne relue à sa place n'est plus celle que la table a notée : l'index a bougé."""


def _empreinte_compacte(rel: str) -> int:
    return int.from_bytes(hashlib.blake2b(rel.encode("utf-8", "surrogatepass"), digest_size=8).digest(), "little")


class _TableCompacte:
    """Table compacte d'un gros index (voir plus haut). Ne garde ni chemin ni ligne : seulement des numéros."""

    def __init__(self, chemin: Path, version: tuple[int, ...], cles: Any, numeros: Any, debuts: list[int],
                 dossiers: dict[str, list[int]], non_simples: list[int]) -> None:
        self.chemin, self.version = chemin, version
        self.cles, self.numeros, self.debuts = cles, numeros, debuts
        self.dossiers, self.non_simples = dossiers, non_simples

    @classmethod
    def batir(cls, chemin: Path, version: tuple[int, ...]) -> _TableCompacte | None:
        """Une lecture en flux, ligne par ligne, avec les contrôles de ``_batir_places`` ; None au moindre écart."""
        try:
            import numpy as np
        except ImportError:
            return None
        from array import array

        empreintes, numeros = array("Q"), array("I")
        debuts: list[int] = []
        dossiers: dict[str, list[int]] = {}
        non_simples: list[int] = []
        try:
            with open(chemin, "rb") as h:
                position = 0
                for brut in h:
                    debut, position = position, position + len(brut)
                    texte = _ligne_texte(brut)
                    if texte is None:
                        return None
                    if not texte.strip():
                        continue
                    ligne = json.loads(texte)
                    if not isinstance(ligne, dict) or not all(k in ligne for k in ("tag", "piece", "sha256_piece", "fichiers")):
                        return None
                    if not isinstance(ligne["fichiers"], list):
                        return None
                    if ligne["fichiers"]:
                        morceaux_de(ligne)
                    numero = len(debuts)
                    debuts.append(debut)
                    ici: set[str] = set()
                    simple = True
                    for f in ligne["fichiers"]:
                        if (not isinstance(f, dict) or not all(k in f for k in ("chemin", "sha256", "octets"))
                                or not isinstance(f["chemin"], str)):
                            return None
                        rel = f["chemin"]
                        empreintes.append(_empreinte_compacte(rel))
                        numeros.append(numero)
                        ici.add(rel.rpartition("/")[0])
                        if simple and ("\\" in rel or rel.startswith("./")):
                            simple = False
                    for d in ici:
                        dossiers.setdefault(d, []).append(numero)
                    if not simple:
                        non_simples.append(numero)
        except Exception:  # noqa: BLE001 — toute surprise : le chemin d'avant, qui dira la même chose qu'avant
            return None
        cles = np.frombuffer(empreintes, dtype=np.uint64) if len(empreintes) else np.zeros(0, dtype=np.uint64)
        nums = np.frombuffer(numeros, dtype=np.uintc) if len(numeros) else np.zeros(0, dtype=np.uintc)
        ordre = np.argsort(cles, kind="stable")              # à empreinte égale, l'ordre du fichier : la dernière gagne
        cles, nums = cles[ordre], nums[ordre]
        dernier = np.ones(len(cles), dtype=bool)
        dernier[:-1] = cles[1:] != cles[:-1]
        return cls(chemin, version, cles[dernier], nums[dernier], debuts, dossiers, non_simples)

    def numero(self, rel: str) -> int | None:
        """La dernière ligne inscrivant un chemin de même empreinte que ``rel`` ; None : ``rel`` n'est pas inscrit."""
        import numpy as np

        e = np.uint64(_empreinte_compacte(rel))
        i = int(np.searchsorted(self.cles, e))
        return int(self.numeros[i]) if i < len(self.cles) and self.cles[i] == e else None

    def lignes_pour(self, prefixes: tuple[str, ...]) -> list[int]:
        """Les lignes où peut se trouver une clé qui commence par l'un des ``prefixes``, et celles des clés écrites
        avec « \\ » ou « ./ »."""
        numeros = set(self.non_simples)
        for d, lignes in self.dossiers.items():
            dd = d + "/" if d else ""
            if any(dd.startswith(p) or p.startswith(dd) for p in prefixes):
                numeros.update(lignes)
        return sorted(numeros)


def _relire(h: Any, debut: int) -> dict[str, Any]:
    h.seek(debut)
    texte = _ligne_texte(h.readline())
    if texte is None:
        raise _LigneChangee("ligne d'index changée")
    ligne = json.loads(texte)
    if not isinstance(ligne, dict) or not isinstance(ligne.get("fichiers"), list):
        raise _LigneChangee("ligne d'index changée")
    return ligne


def _compact(racine: str | Path, index: Path) -> Any:
    """La table compacte à jour d'un GROS index ; None : index petit, absent ou douteux ; ``_BOUGE`` : il a changé
    pendant la lecture."""
    chemin = Path(racine) / index
    try:
        version = _version(chemin)
        cle = str(chemin.resolve())
    except (OSError, RuntimeError):
        return None
    if version[2] <= PLACES_COMPACTES_DES_OCTETS:
        return None
    with _VERROU_PLACES:
        connu = _COMPACTS.get(cle)
        if connu is not None and connu[0] == version:
            return connu[1]
    table = _TableCompacte.batir(chemin, version)
    try:
        if _version(chemin) != version:
            return _BOUGE
    except OSError:
        return None
    if time.time_ns() - version[3] >= _DELAI_SUR_NS:     # comme les places : un index modifié à l'instant n'est pas gardé
        with _VERROU_PLACES:
            _COMPACTS.pop(cle, None)
            while len(_COMPACTS) >= _COMPACTS_GARDES:
                _COMPACTS.pop(next(iter(_COMPACTS)))
            _COMPACTS[cle] = (version, table)            # un index douteux est noté aussi : pas relu à chaque appel
    return table


def _avec_compact(racine: str | Path, index: Path, faire: Callable[[_TableCompacte], Any]) -> Any:
    """``faire(table)`` sur la table compacte à jour ; ``_PAS_COMPACT`` : reprendre le chemin d'avant. Un index qui
    change pendant la réponse est relu (``_ESSAIS_COMPACT`` fois au plus)."""
    for _ in range(_ESSAIS_COMPACT):
        table = _compact(racine, index)
        if table is _BOUGE:
            continue
        if table is None:
            return _PAS_COMPACT
        try:
            resultat = faire(table)
            if _version(table.chemin) == table.version:
                return resultat
        except Exception:  # noqa: BLE001 — l'index a bougé sous la lecture : relire
            pass
        with _VERROU_PLACES:
            for cle, (_version_connue, connue) in list(_COMPACTS.items()):
                if connue is table:
                    _COMPACTS.pop(cle, None)
    return _PAS_COMPACT


def _index_pour_compact(table: _TableCompacte, chemins: list[str], freres: bool) -> dict[str, dict[str, Any]]:
    lues: dict[int, tuple[dict[str, Any], dict[str, dict[str, Any]]]] = {}
    sortie: dict[str, dict[str, Any]] = {}
    with open(table.chemin, "rb") as h:
        def ligne_no(n: int) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
            connu = lues.get(n)
            if connu is None:
                ligne = _relire(h, table.debuts[n])
                par_chemin: dict[str, dict[str, Any]] = {}
                for f in ligne["fichiers"]:
                    par_chemin[f["chemin"]] = f              # le dernier de la ligne gagne, comme avant
                connu = lues[n] = (ligne, par_chemin)
            return connu

        def entree(rel: str) -> dict[str, Any] | None:
            n = table.numero(rel)
            if n is None:
                return None
            ligne, par_chemin = ligne_no(n)
            trouve = par_chemin.get(rel)
            if trouve is None:                               # même empreinte qu'un autre chemin : son dossier le dira
                for m in reversed(table.dossiers.get(rel.rpartition("/")[0], ())):
                    ligne, par_chemin = ligne_no(m)
                    trouve = par_chemin.get(rel)
                    if trouve is not None:
                        break
                else:
                    return None
            return {"tag": ligne["tag"], "piece": ligne["piece"], "sha256": trouve["sha256"],
                    "octets": trouve["octets"], "sha256_piece": ligne["sha256_piece"],
                    "morceaux": morceaux_de(ligne), "fichiers": ligne["fichiers"]}

        for rel in chemins:
            if rel not in sortie:
                e = entree(rel)
                if e is not None:
                    sortie[rel] = e
        if freres:
            for e in list(sortie.values()):
                for f in e["fichiers"]:
                    if f["chemin"] not in sortie:
                        frere = entree(f["chemin"])
                        if frere is not None:
                            sortie[f["chemin"]] = frere
    return sortie


def _cles_compactes(table: _TableCompacte, prefixes: tuple[str, ...]) -> list[str]:
    """Les clés qui commencent par l'un des ``prefixes``, et celles écrites avec « \\ » ou « ./ », triées."""
    sortie: set[str] = set()
    with open(table.chemin, "rb") as h:
        for n in table.lignes_pour(prefixes):
            for f in _relire(h, table.debuts[n])["fichiers"]:
                rel = f["chemin"]
                if rel.startswith(prefixes) or "\\" in rel or rel.startswith("./"):
                    sortie.add(rel)
    return sorted(sortie)


def _inscrits_sous_compact(table: _TableCompacte, dossier: str, motif: str) -> list[str]:
    import fnmatch

    sortie: set[str] = set()
    with open(table.chemin, "rb") as h:
        for n in table.dossiers.get(dossier[:-1], ()):
            for f in _relire(h, table.debuts[n])["fichiers"]:
                rel = f["chemin"]
                if rel.startswith(dossier) and "/" not in rel[len(dossier):] and fnmatch.fnmatch(rel[len(dossier):], motif):
                    sortie.add(rel)
    return sorted(sortie)


def telecharger_piece_entiere(telecharger: Callable[[str, str, Path], None], tag: str, piece: str,
                              morceaux: list[dict[str, Any]], sha_piece: str, chemin: Path) -> None:
    """Retélécharge une pièce (ses morceaux recollés) dans ``chemin`` ; ``PieceRefusee`` si un morceau ou le tout
    diffère de l'empreinte inscrite (le fichier est alors retiré)."""
    try:
        with tempfile.TemporaryDirectory(dir=chemin.parent) as temporaire, open(chemin, "wb") as entier:
            for m in morceaux:
                morceau = Path(temporaire) / "morceau.partiel"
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
    bilan: dict[str, Any] = {"rendus": [], "refuses": [], "inconnus": []}
    voulus = [str(c).replace("\\", "/") for c in chemins]
    absents = [rel for rel in voulus if not (racine / rel).is_file()]
    if not absents:
        return bilan
    try:
        index_en_ligne = _index_pour(racine, index, absents, freres=freres)   # tâche K : sans tout relire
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
        fd, nom_tar = tempfile.mkstemp(prefix=f".{piece}.entier.", suffix=".partiel", dir=tmp)
        os.close(fd)
        tar_chemin = Path(nom_tar)
        # 18/12/2026 : chaque pièce dans SON dépôt (``depot_du_tag``) : privé par ``gh``, ancienne pièce publique par
        # son lien public. Un ``telecharger`` imposé par l'appelant sert pour toutes, comme avant.
        charger = telecharger or (telecharger_gh_prive if Path(index) == INDEX_TIERS or depot_du_tag(tag) == DEPOT_PRIVE
                                  else telecharger_https)
        try:
            telecharger_piece_entiere(charger, tag, piece, entree["morceaux"], entree["sha256_piece"], tar_chemin)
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
    compacte = _avec_compact(racine, index, lambda table: _inscrits_sous_compact(table, dossier, motif))
    if compacte is not _PAS_COMPACT:                         # tâche Q : les seules lignes de ce dossier
        return compacte
    connu = _places(racine, index)                           # tâche K : les chemins triés, sans tout relire
    if connu is None:
        return sorted(rel for rel in lire_index(racine, index)
                      if rel.startswith(dossier) and "/" not in rel[len(dossier):]
                      and fnmatch.fnmatch(rel[len(dossier):], motif))
    tries = connu[3]
    sortie = []
    for i in range(bisect.bisect_left(tries, dossier), len(tries)):
        rel = tries[i]
        if not rel.startswith(dossier):
            break
        if "/" not in rel[len(dossier):] and fnmatch.fnmatch(rel[len(dossier):], motif):
            sortie.append(rel)
    return sortie


def chemins_inscrits(racine: str | Path, index: Path = INDEX) -> list[str]:
    """Tâche Q : les chemins inscrits à l'index, triés ; exactement ``sorted(lire_index(racine, index))``, mêmes erreurs.

    Passe par l'index des places de la tâche K (bâti une fois par version du fichier, avec les mêmes contrôles) ; au
    moindre doute (index absent, ligne douteuse, fichier modifié pendant la lecture), repli sur ``lire_index`` tel
    quel. Rend une liste neuve : l'appelant peut la modifier sans toucher au cache."""
    compacte = _avec_compact(racine, index, lambda table: _cles_compactes(table, ("",)))
    if compacte is not _PAS_COMPACT:
        return compacte
    connu = _places(racine, index)
    if connu is None:
        return sorted(lire_index(racine, index))
    return list(connu[3])


def chemins_inscrits_sous(racine: str | Path, index: Path = INDEX, prefixes: str | Iterable[str] = "") -> list[str]:
    """Tâche Q (2e partie) : les chemins inscrits qui commencent par l'un des ``prefixes``, plus ceux écrits avec
    « \\ » ou « ./ » (une fois normalisés, ils peuvent y mener : la porte des ticks doit les voir), triés. Exactement
    ``[k for k in chemins_inscrits(racine, index) if ...]``, mêmes erreurs ; sur un gros index, seules les lignes des
    dossiers concernés sont relues."""
    prefixes = (prefixes,) if isinstance(prefixes, str) else tuple(prefixes)
    compacte = _avec_compact(racine, index, lambda table: _cles_compactes(table, prefixes))
    if compacte is not _PAS_COMPACT:
        return compacte
    return [k for k in chemins_inscrits(racine, index) if k.startswith(prefixes) or "\\" in k or k.startswith("./")]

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
