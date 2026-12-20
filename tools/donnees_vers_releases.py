r"""NOS DONNÉES -> RELEASES GITHUB (15/12/2026) : le coffre LOCAL et nos ticks natifs, qui n'existent nulle part
ailleurs, partent en paquets vérifiés dans les releases du dépôt, pour que le labo les reprenne à la demande.

    tools\python\python.exe tools\donnees_vers_releases.py                    (plan : ne touche à rien)
    tools\python\python.exe tools\donnees_vers_releases.py --faire            (emballe, envoie, vérifie, indexe)
    tools\python\python.exe tools\donnees_vers_releases.py --faire --seulement coffre

Florent, 15/12/2026 : « Il faut réussir à tout télécharger, même les tics […] sans les garder définitivement pour la
place du disque » ; à « J'envoie nos ticks et notre coffre dans les releases publiques du dépôt GitHub, avant de les
retirer du disque une fois vérifiés ? », il a répondu « 2 » (oui à cet envoi).

18/12/2026 — les releases PUBLIQUES ci-dessus sont PÉRIMÉES pour tout nouvel envoi. Florent : « remplir le dépôt privé
GitHub avec chaque seconde chaque tick chaque bougie chaque donnée », puis « Oui » à : l'envoi du labo met le coffre et
nos ticks au dépôt PRIVÉ ``CEL.DEPOT_PRIVE``. Les nouvelles releases s'appellent ``<release>.prive`` (puis
``.prive.suite2``…) ; les anciennes pièces restent au public (rien n'y est supprimé) et le labo les relit comme avant.
Avant le premier envoi, le dépôt privé est vérifié : privé, à Florent, sans fork ni autre accès (``verifier_depot_prive``).

* Paquet = un tar NON compressé (les fichiers le sont déjà) de fichiers triés, métadonnées fixes : les mêmes fichiers
  donnent les mêmes octets, donc la même empreinte.
  - coffre : release ``coffre-local-<famille>``, pièce ``<famille>__<jour>__p<k>.tar`` (jour UTC de ``ts_min_ms``) ;
  - ticks : release ``ticks-locaux-<place>``, pièce ``<canal>__<jour>__p<k>.tar`` (jour lu dans ``ticks.<min>-…``).
  Une partie ne dépasse pas ``LIMITE_OCTETS`` (GitHub refuse plus de 2 Gio par pièce).
* Après l'envoi, l'empreinte que GitHub publie pour la pièce doit être celle du paquet ; sinon rien n'entre à l'index.
* L'index ``runtime/donnees_en_ligne/EN_LIGNE.ndjson`` dit, pour chaque fichier, sa pièce et son sha256.
* CET OUTIL NE RETIRE RIEN du disque. Le retrait est une étape à part, après une relecture d'essai.
* Jamais un nom qui ressemble à un secret (``env``, ``token``, ``api_key``…).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import functools
import hashlib
import json
import os
import queue
import re
import shutil
import sqlite3
import stat
import sys
import tarfile
import tempfile
import threading
import time
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

# Le chemin inverse (GitHub -> disque) est partagé avec le lecteur du labo.
from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402

LIMITE_OCTETS = 1_500_000_000
LIMITE_MORCEAU = 1_900_000_000                     # GitHub refuse une pièce de plus de 2 Gio
INDEX = CEL.INDEX                                   # coffre
INDEX_TICKS = CEL.INDEX_TICKS                       # ticks : leur propre index
VERIFICATIONS = Path("runtime") / "donnees_en_ligne" / "VERIFICATIONS.ndjson"
RETIRES = Path("runtime") / "donnees_en_ligne" / "RETIRES.ndjson"
#: familles du coffre que le labo relit (corpus, rejeu) : elles restent sur le disque par défaut (≈ 8 Go)
FAMILLES_GARDEES = CEL.FAMILLES_GARDEES
PART_ECHANTILLON_MIN = 0.01                     # au moins 1 % des pièces retéléchargées et relues
INDEX_TAG = "donnees-en-ligne-index"             # l'index lui-même, pour ne pas dépendre du PC
#: 16/12/2026 10:52 : « HTTP 422 ... size must be less than 2147483648 » (GitHub refuse toute pièce de 2 Gio ou plus) :
#: l'index des ticks pesait 2,3 Go. Au-delà de ce seuil, la copie EN LIGNE est compressée en zstd (nom « .zst »), relue
#: identique avant l'envoi ; l'index du PC reste du texte. Pour le relire : ``compression.zstd.decompress``.
INDEX_EN_LIGNE_MAX_OCTETS = 1 << 30
GITHUB_PIECE_MAX_OCTETS = (2 << 30) - 1
NIVEAU_ZSTD_INDEX = 10                           # même index -> mêmes octets : rien n'est renvoyé s'il n'a pas changé
COFFRE_INDEX = Path("runtime") / "coffre_certifie" / "LOCAL_INDEX.json"
TICKS = Path("runtime") / "data" / "market_ticks"
#: 15/12/2026, Florent : « Les mesures et les gains doivent rester sur le pc pour amélioration du labo » ; « l'IA et le
#: labo doivent se servir des tests passés et s'améliorer à chaque passe ». Seules ces DONNÉES BRUTES partent en ligne et
#: peuvent quitter le disque ; un essai, un jugement, un gain, un bilan du labo, jamais, même si un index le citait.
DONNEES_BRUTES = (Path("runtime") / "coffre_certifie" / "local" / "shards", TICKS)
#: 16/12/2026, Florent : « il faudrait télécharger toutes les données et tout envoyer sur GitHub », « toutes les données
#: de mon ordinateur et tous les téléchargements iront là-bas ». Les données des TIERS (téléchargements, carnets
#: CryptoHFTData compactés au coffre externe, cache horaire du labo) partent au dépôt PRIVÉ ``CEL.DEPOT_PRIVE`` :
#: leurs licences interdisent de les republier (CryptoHFTData, gionuibk sans licence…), un stockage pour soi est permis.
TELECHARGEMENTS = Path("runtime") / "history" / "telechargements"
COFFRE_EXTERNE = Path("runtime") / "coffre_certifie" / "externe"
A_LA_DEMANDE = Path("runtime") / "labo_a_la_demande"
#: (dossier, début du nom de groupe) : chaque sous-dossier direct est une source (``_tampon…`` exclu)
DONNEES_TIERCES = ((TELECHARGEMENTS, ""), (COFFRE_EXTERNE, "externe-"), (A_LA_DEMANDE, "a-la-demande-"))
INDEX_TIERS = CEL.INDEX_TIERS
#: 20/12/2026 — Florent : « Absolument toutes nos datas de collecte, rattrapage, téléchargement, tout ce qu'on a dans
#: le dossier en terme de donnée financière », « Aucune famille oubliée ni aucun octet ». Les dossiers qu'aucune autre
#: famille n'envoie partent au dépôt PRIVÉ (« dossier-<groupe>-<mois>.prive », index ``EN_LIGNE_DOSSIERS.ndjson``).
#: ENVOI SEULEMENT : le labo n'en retire rien du disque (leurs lecteurs ne sont pas audités).
#: (dossier, un groupe par sous-dossier direct) ; les fichiers posés à la racine du dossier forment son propre groupe.
INDEX_DOSSIERS = CEL.INDEX_DOSSIERS
DOSSIERS_LOCAUX: tuple[tuple[Path, bool], ...] = (
    (Path("runtime") / "history", True),                  # Hydromancer, Ironflow, Tardis… (téléchargements : tiers)
    (Path("runtime") / "reports", True),
    (Path("runtime") / "research_lab", True),
    (Path("runtime") / "labo_autonome", True),
    (Path("runtime") / "recovery", True),
    (Path("runtime") / "archive", False),
    (Path("runtime") / "archives", False),
    (Path("runtime") / "sauvegardes", False),
    (Path("runtime") / "data" / "bbo_shards_archive", False),
    (Path("catalog"), False),
    (Path("datasets"), True),
)
#: les corpus du labo (``runtime/labo_deux_phases_<date>``…) : un groupe chacun
CORPUS_DU_LABO = ("labo_deux_phases_", "labo_tranches_", "labo_phase1_")
#: ce qu'une autre famille envoie déjà : jamais deux fois
AUTRES_FAMILLES = (TELECHARGEMENTS, TICKS, Path("runtime") / "coffre_certifie", A_LA_DEMANDE)
#: pas des données : un fichier en cours d'écriture ou un verrou ; un dossier de cache de Python ou de Git
PAS_UNE_DONNEE = (".tmp", ".lock", ".partiel", ".part")
DOSSIERS_IGNORES = ("__pycache__", ".git")
MOIS_DU_TAG = re.compile(r"-(?:\d{4}-\d{2}|sans-date)$")
#: seuls ces suffixes partent : un fichier en cours d'écriture (.tmp, .partiel, .admission), un verrou (.lock) ou un
#: témoin « introuvable sur le site » (.introuvable, .absent) n'est pas une donnée et reste sur le PC
SUFFIXES_DE_DONNEES = (".parquet", ".zip", ".gz", ".zst", ".json", ".ndjson", ".jsonl", ".csv", ".arrow")
#: 16/12/2026 — dans les dossiers des tiers, un .json/.ndjson/.jsonl/.csv NON compressé n'est jamais une donnée. Mesuré :
#: 23 fichiers (60,6 Mo), tous de suivi (le MANIFESTE.json de chaque source, JOURS, INDEX, ABSENTS, ERREURS_RESEAU,
#: l'INDEX.ndjson et le MANIFESTE.jsonl du coffre externe). Ils partent en copie (sauvegarde) mais ne quittent JAMAIS le
#: disque : les retirer ferait croire à chaque lecteur que ses données ont disparu (7 étaient déjà en ligne).
SUIVI_DES_TIERS = (".json", ".ndjson", ".jsonl", ".csv")
JOUR_DANS_LE_CHEMIN = re.compile(r"20\d\d-[01]\d-[0-3]\d")
SECRET = re.compile(r"(^|[._-])(env|secret|token|credential|private|mnemonic|seed|api[_-]?key|password)([._-]|$)",
                    re.IGNORECASE)
JOUR_DES_TICKS = re.compile(r"^ticks\.(\d{12,14})-")
#: 18/12/2026 : un collecteur écrit ``….tmp`` puis le renomme aussitôt (morceau, fiche du morceau, manifeste du flux) :
#: jamais une donnée. Listé puis renommé avant l'emballage, il a fait tomber 6 paquets de ticks sur 556 (WinError 2).
EN_COURS_D_ECRITURE = ".tmp"
REFUS_DE_RYTHME = re.compile(r"rate limit|abuse detection|retry-after", re.IGNORECASE)
PIECES_PAR_RELEASE_MAX = 1000                     # limite de GitHub
#: 17/12/2026 : au-delà, une release passe la main à sa suite (« <tag>.suite2 », « .suite3 »…) ; marge gardée pour
#: les morceaux d'une même pièce, qui restent toujours ensemble dans UNE release (l'index n'en note qu'une).
PIECES_PAR_RELEASE_PLEINE = 950
SUITE_DE_RELEASE = re.compile(r"^(?P<base>.+)\.suite(?P<n>[2-9]|[1-9][0-9]+)$")
NOTES_TIERS = ("Copie PRIVÉE de données téléchargées chez des tiers (usage personnel du labo ; licences : ne jamais "
               "rendre public). Pièce = tar non compressé et reproductible ; empreinte vérifiée après l'envoi ; index "
               "runtime/donnees_en_ligne/EN_LIGNE_TIERS.ndjson. PAPER / lecture seule.")
NOTES = ("Copie PRIVÉE de NOS données (collecte locale, introuvables ailleurs) pour que le labo les reprenne à la demande "
         "sans les garder sur le PC. Pièce = tar non compressé et reproductible ; empreinte vérifiée après l'envoi ; index "
         "runtime/donnees_en_ligne/EN_LIGNE.ndjson (coffre) ou EN_LIGNE_TICKS.ndjson (ticks). PAPER / lecture seule.")


class DepotPasPrive(RuntimeError):
    """Le dépôt privé n'est pas (ou plus) exclusif à Florent, ou ne peut pas être vérifié : rien ne part."""


def verifier_depot_prive(api: Any, depot: str = CEL.DEPOT_PRIVE) -> None:
    """18/12/2026 — même contrôle que dot (``migrer_ticks_prive_dot.private_only``) avant tout envoi au dépôt privé :
    privé, à Florent, sans fork, sans autre collaborateur ni invitation. Sinon ``DepotPasPrive`` : rien ne part."""
    if api is None:
        raise DepotPasPrive(f"dépôt privé {depot} invérifiable (aucun accès à l'API) : rien ne part")
    proprietaire = depot.split("/")[0]
    r = api(f"repos/{depot}") or {}
    if (r.get("private") is not True or (r.get("owner") or {}).get("login") != proprietaire
            or r.get("forks_count") != 0):
        raise DepotPasPrive(f"{depot} n'est pas un dépôt privé à {proprietaire} sans fork : rien ne part")
    collaborateurs = [c.get("login") for c in (api(f"repos/{depot}/collaborators?per_page=100") or [])]
    if collaborateurs != [proprietaire] or (api(f"repos/{depot}/invitations?per_page=100") or []) != []:
        raise DepotPasPrive(f"dépôt privé {depot} ouvert à d'autres comptes : rien ne part")


#: 20/12/2026 : chaque création au dépôt (release, pièce) s'inscrit ici AVANT d'être tentée ; la copie public → privé
#: y lit la place qui reste sous la limite de GitHub (≈ 500 créations par heure pour le compte, refus = envoi arrêté).
CREATIONS_GITHUB = Path("runtime") / "donnees_en_ligne" / "CREATIONS_GITHUB.ndjson"


def noter_creation(journal: Path | None, quoi: str, *, horloge: Any = time.time) -> None:
    """Une ligne ``{"t", "pid", "quoi"}`` ajoutée au journal partagé (``quoi`` : debut, release, piece)."""
    if journal is None:
        return
    ligne = json.dumps({"t": round(float(horloge()), 3), "pid": os.getpid(), "quoi": quoi}) + "\n"
    try:
        Path(journal).parent.mkdir(parents=True, exist_ok=True)
        with open(journal, "a", encoding="utf-8", newline="\n") as f:
            f.write(ligne)
    except OSError as exc:                  # le journal ne bloque jamais un envoi ; la copie, elle, reste prudente
        print(f"journal des créations GitHub illisible : {exc}", file=sys.stderr, flush=True)


class GitHubDeuxDepots:
    """18/12/2026 — le client GitHub de l'envoi. Chaque pièce est LUE dans le dépôt que dit son nom de release
    (``CEL.depot_du_tag``) : nos anciennes pièces au public, les « .prive », les « tiers-* » et l'index au privé.
    Il n'ÉCRIT qu'au dépôt privé, après l'avoir vérifié une fois (``verifier_depot_prive``).
    20/12/2026 : avec ``journal``, il inscrit son début puis chaque tentative de création (``CREATIONS_GITHUB``)."""

    def __init__(self, public: Any, prive: Any, *, api: Any = None, journal: Path | None = None) -> None:
        if getattr(prive, "depot", None) != CEL.DEPOT_PRIVE:
            raise ValueError(f"le client privé doit viser {CEL.DEPOT_PRIVE}")
        self.public, self.prive, self.depot = public, prive, CEL.DEPOT_PRIVE
        self._api = api if api is not None else getattr(prive, "_api", None)
        self._verifie: bool | DepotPasPrive = False
        self.journal = journal
        noter_creation(journal, "debut")

    def _lecture(self, tag: str) -> Any:
        if tag == INDEX_TAG or CEL.depot_du_tag(tag) == CEL.DEPOT_PRIVE:
            return self.prive
        if self.public is None:
            raise RuntimeError(f"{tag} : pièce du dépôt public, et ce client n'a pas de dépôt public")
        return self.public

    def _ecriture(self, tag: str | None = None) -> Any:
        if tag is not None and tag != INDEX_TAG and CEL.depot_du_tag(tag) != CEL.DEPOT_PRIVE:
            raise RuntimeError(f"{tag} : nos données ne partent plus au dépôt public (18/12/2026)")
        if isinstance(self._verifie, DepotPasPrive):
            raise self._verifie
        if not self._verifie:
            try:
                verifier_depot_prive(self._api)
            except DepotPasPrive as exc:
                self._verifie = exc
                raise
            self._verifie = True
        return self.prive

    def pieces(self, tag: str) -> Any:
        return self._lecture(tag).pieces(tag)

    def telecharger_piece(self, tag: str, nom: str, chemin: Path) -> None:
        self._lecture(tag).telecharger_piece(tag, nom, chemin)

    def creer_release(self, tag: str, titre: str, notes: str) -> None:
        cible = self._ecriture(tag)
        noter_creation(self.journal, "release")
        cible.creer_release(tag, titre, notes)

    def envoyer(self, tag: str, chemin: Path) -> None:
        cible = self._ecriture(tag)
        noter_creation(self.journal, "piece")       # avant : une tentative ratée peut compter chez GitHub
        cible.envoyer(tag, chemin)

    def renommer_piece(self, identifiant: Any, nom: str) -> None:       # seulement pour l'index, au privé
        self._ecriture().renommer_piece(identifiant, nom)


def client_github(seulement: str | None, *, fabrique: Any = None, journal: Path | None = None) -> GitHubDeuxDepots:
    """Le client de ``main`` : écrit au privé ; lit aussi le public pour nos anciennes pièces (pas pour les tiers)."""
    if fabrique is None:
        import collectes_cloud_vers_releases as CC

        fabrique = CC.GitHubParGh
    public = None if seulement in ("tiers", "dossiers") else fabrique(CEL.DEPOT)
    return GitHubDeuxDepots(public, fabrique(CEL.DEPOT_PRIVE), journal=journal)


PieceRefusee = CEL.PieceRefusee


#: 16/12/2026 : chaque envoi relisait TOUT ce qui est déjà en ligne (180 Go en 16 min ; ≈ 560 Go par passage avec les
#: tiers). Comme l'index de git : (taille, date à la ns, empreinte) d'un fichier relu identique à l'index ; un fichier
#: inchangé n'est plus relu. Le retrait, lui, relit TOUJOURS le fichier avant de le retirer.
DEJA_RELUS = Path("runtime") / "donnees_en_ligne" / "DEJA_RELUS.sqlite"
#: une date plus récente que ça au moment de la lecture n'est jamais retenue (réécriture dans le même tic d'horloge)
RELU_AGE_MIN_NS = 2_000_000_000
#: 20/12/2026 : clés lues par requête quand un lot entier est préchargé (SQLite accepte 999 paramètres au plus)
LOT_SQLITE = 900
#: 20/12/2026 : l'index en ligne d'une famille est republié au plus une fois par heure pendant un envoi (et à la fin)
PUBLIER_INDEX_TOUTES_S = 3600.0


def _cle_de_chemin(rel: str) -> int:
    """8 octets d'empreinte du chemin (16/12/2026 17:15 : le chemin en texte coûtait 350 à 490 octets par fichier, soit
    ≈ 3,3 Go pour les 9,3 millions de ticks). Deux chemins de même clé ne trompent pas : il faudrait EN PLUS même taille,
    même date à la ns et l'empreinte d'index de l'un égale à celle de l'autre."""
    return int.from_bytes(hashlib.blake2b(rel.encode("utf-8"), digest_size=8).digest(), "big", signed=True)


class _DejaRelus:
    """Fichiers déjà relus identiques : clé du chemin -> (octets, mtime_ns, sha256 en binaire). Illisible = vide : tout
    est relu. (Table ``relus2`` ; ``relus``, la première forme avec le chemin en texte, n'est plus lue.)"""

    def __init__(self, root: Path) -> None:
        self.cx: sqlite3.Connection | None = None
        self.en_attente = 0
        self._memo: dict[int, tuple[int, int, bytes]] = {}
        self._precharges: set[int] = set()
        chemin = Path(root) / DEJA_RELUS
        cx = None
        try:
            chemin.parent.mkdir(parents=True, exist_ok=True)
            cx = sqlite3.connect(chemin)
            cx.execute("CREATE TABLE IF NOT EXISTS relus2 "
                       "(cle INTEGER PRIMARY KEY, octets INTEGER, mtime_ns INTEGER, sha256 BLOB)")
            self.cx = cx
        except (OSError, sqlite3.Error) as e:
            print(f"  (fichiers déjà relus : {chemin} illisible ({e}) ; tout est relu, comme avant)")
            if cx is not None:
                cx.close()

    def precharger(self, rels: Iterable[str]) -> None:
        """20/12/2026 : lit D'UN COUP, dans l'ordre des clés (pages voisines de la base), ce que la base sait de ces
        fichiers. Avant : une recherche au hasard par fichier ; à très basse priorité disque, nos 5,8 millions de ticks
        défilaient à 377 par seconde (la 1re place pas finie en 1 h 45). Les réponses de ``identique`` sont les mêmes."""
        if self.cx is None:
            return
        cles = sorted({_cle_de_chemin(r) for r in rels} - self._precharges)
        try:
            for i in range(0, len(cles), LOT_SQLITE):
                lot = cles[i:i + LOT_SQLITE]
                requete = f"SELECT cle, octets, mtime_ns, sha256 FROM relus2 WHERE cle IN ({','.join('?' * len(lot))})"
                for cle, octets, mtime_ns, sha in self.cx.execute(requete, lot):
                    self._memo[cle] = (octets, mtime_ns, sha)
                self._precharges.update(lot)
        except sqlite3.Error:
            return                                  # ce qui n'est pas préchargé est cherché fichier par fichier, comme avant

    def identique(self, rel: str, st: os.stat_result, sha256: str) -> bool:
        if self.cx is None:
            return False
        cle = _cle_de_chemin(rel)
        try:
            attendu = (st.st_size, st.st_mtime_ns, bytes.fromhex(sha256))
            if cle in self._precharges:
                r = self._memo.get(cle)
            else:
                r = self.cx.execute("SELECT octets, mtime_ns, sha256 FROM relus2 WHERE cle = ?", (cle,)).fetchone()
        except (sqlite3.Error, ValueError):
            return False
        return r is not None and tuple(r) == attendu

    def retenir(self, rel: str, st: os.stat_result, sha256: str) -> None:
        if self.cx is None or st.st_mtime_ns > time.time_ns() - RELU_AGE_MIN_NS:
            return
        with contextlib.suppress(sqlite3.Error, ValueError):
            cle, sha = _cle_de_chemin(rel), bytes.fromhex(sha256)
            self.cx.execute("INSERT OR REPLACE INTO relus2 VALUES (?, ?, ?, ?)", (cle, st.st_size, st.st_mtime_ns, sha))
            if cle in self._precharges:
                self._memo[cle] = (st.st_size, st.st_mtime_ns, sha)
            self.en_attente += 1
            if self.en_attente >= 10_000:          # un passage coupé garde ce qu'il a déjà relu
                self.cx.commit()
                self.en_attente = 0

    def fermer(self) -> None:
        if self.cx is not None:
            with contextlib.suppress(sqlite3.Error):
                self.cx.commit()
            self.cx.close()
            self.cx = None
        self._memo.clear()
        self._precharges.clear()


def _deja_identique(root: Path, rel: str, taille: int, empreintes: dict[str, tuple[int, str]],
                    relus: _DejaRelus) -> bool:
    """Le fichier est-il en ligne tel quel ? Relu seulement si sa taille, sa date ou l'empreinte d'index a changé."""
    if rel not in empreintes or empreintes[rel][0] != taille or not empreintes[rel][1]:
        return False
    chemin = Path(root) / rel
    avant = os.stat(chemin)
    if avant.st_size == taille and relus.identique(rel, avant, empreintes[rel][1]):
        return True
    if _sha256_fichier(chemin) != empreintes[rel][1]:
        return False
    apres = os.stat(chemin)
    if (apres.st_size, apres.st_mtime_ns) == (avant.st_size, avant.st_mtime_ns):
        relus.retenir(rel, avant, empreintes[rel][1])
    return True


def _taille(chemin: str) -> int | None:
    """La taille d'un fichier listé ; None s'il n'existe plus. 17/12/2026 13:49 : un fichier de collecteur listé par
    ``os.walk`` puis renommé avant la lecture de sa taille a arrêté tout l'envoi (``FileNotFoundError``). Collecteurs
    EN DIRECT : ils renomment et tournent leurs fichiers sans arrêt ; le prochain envoi le trouve sous son nouveau nom."""
    try:
        return os.path.getsize(chemin)
    except FileNotFoundError:
        return None


def _sha256_fichier(chemin: Path) -> str:
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


@dataclass
class Paquet:
    tag: str
    nom: str
    fichiers: list[str] = field(default_factory=list)
    octets: int = 0


def donnee_brute(rel: str) -> bool:
    """Ce chemin (relatif à la racine) est-il une donnée brute du coffre ou des ticks, donc envoyable et retirable ?"""
    texte = str(rel).replace("\\", "/")
    p = Path(texte)
    if p.is_absolute() or ":" in texte or ".." in p.parts:
        return False
    return any(len(p.parts) > len(b.parts) and p.parts[:len(b.parts)] == b.parts
               for b in (*DONNEES_BRUTES, *(d for d, _g in DONNEES_TIERCES)))


def suivi_des_tiers(rel: str) -> bool:
    """Ce chemin est-il un fichier de SUIVI d'une source des tiers (manifeste, index, journal) ? Hors des dossiers des
    tiers, jamais : la fiche ``.manifest.json`` d'un morceau de ticks part et se retire avec lui."""
    p = Path(str(rel).replace("\\", "/"))
    return p.name.lower().endswith(SUIVI_DES_TIERS) and any(
        len(p.parts) > len(b.parts) and p.parts[:len(b.parts)] == b.parts for b, _g in DONNEES_TIERCES)


def morceau_fini_ou_hors_ticks(rel: str) -> bool:
    """16/12/2026 (question 1 de Grok, tâche M) : sous ``market_ticks``, seuls un morceau fini du dossier ``shards``
    (``….jsonl.gz``) et sa fiche (``….jsonl.gz.manifest.json``) peuvent quitter le disque, même règle que
    ``TickDatasetWriter._lire_les_morceaux``. ``<flux>.current.jsonl`` (encore écrit), ``<flux>.manifest.json``
    (réécrit depuis le disque) et un ``.tmp`` de rotation restent : le collecteur en a besoin. Hors ticks : vrai."""
    p = Path(str(rel).replace("\\", "/"))
    if p.parts[:len(TICKS.parts)] != TICKS.parts:
        return True
    nom = p.name.lower()
    return p.parent.name == "shards" and (nom.endswith(".jsonl.gz") or nom.endswith(".jsonl.gz.manifest.json"))


def _jour(ms: float) -> str:
    return dt.datetime.fromtimestamp(float(ms) / 1000.0, dt.timezone.utc).strftime("%Y-%m-%d")


def _couper(tag: str, prefixe: str, fichiers: list[tuple[str, int]], limite: int, depart: int = 1) -> list[Paquet]:
    paquets: list[Paquet] = []
    courant = Paquet(tag, f"{prefixe}__p{depart}.tar")
    for rel, taille in sorted(fichiers):
        if courant.fichiers and courant.octets + taille > limite:
            paquets.append(courant)
            courant = Paquet(tag, f"{prefixe}__p{depart + len(paquets)}.tar")
        courant.fichiers.append(rel)
        courant.octets += taille
    if courant.fichiers:
        paquets.append(courant)
    return paquets


PIECE_NUMEROTEE = re.compile(r"^(?P<prefixe>.+)__p(?P<k>\d+)\.tar$")


def _lignes_index_en_flux(root: Path, index: Path = INDEX) -> Iterator[dict[str, Any]]:
    """Les lignes de ``CEL.lignes_index``, dans le même ordre et décodées pareil, mais une à la fois.

    16/12/2026 (tâche AB de Grok, appliquée par Claude à 14:5x) : ``lignes_index`` garde le texte entier, sa liste de
    lignes et toutes les lignes décodées ; pour EN_LIGNE_TICKS.ndjson (2,3 Go), mesuré sur 100 Mo du vrai index et
    extrapolé : 4,6 Go de lignes décodées et 9,2 Go au pic, à chaque place (l'envoi en cours pesait 6,6 Go). Ici, une
    ligne à la fois. Mêmes coupures : le flux coupe aux fins de ligne universelles comme ``read_text`` ; ``splitlines``
    sur chaque morceau ajoute les autres séparateurs qu'il reconnaît (``\x85``, ``\u2028``…), possibles avec
    ``ensure_ascii=False``. Fichier absent ou illisible à l'ouverture : rien."""
    try:
        source = open(Path(root) / index, encoding="utf-8")  # noqa: SIM115 - fermé par le with ci-dessous
    except OSError:
        return
    with source:
        for morceau in source:
            for x in morceau.splitlines():
                if x.strip():
                    yield json.loads(x)


def tag_de_base(tag: str) -> str:
    """La release d'origine d'une famille : « x.suite3 » -> « x » (les suites ne changent ni le groupe ni les noms).
    18/12/2026 : « x.prive » et « x.prive.suite3 » (au dépôt privé) -> « x » aussi : même famille, même numérotation."""
    m = SUITE_DE_RELEASE.match(str(tag))
    base = m.group("base") if m else str(tag)
    return base[:-len(CEL.MARQUE_PRIVE)] if base.endswith(CEL.MARQUE_PRIVE) else base


def tag_de_rang(base: str, n: int, *, prive: bool = False) -> str:
    """La n-ième release de la famille ``base`` ; ``prive`` : celle du dépôt privé (« base.prive », « .prive.suiteN »)."""
    base = f"{base}{CEL.MARQUE_PRIVE}" if prive else base
    return base if n == 1 else f"{base}.suite{n}"


#: 20/12/2026 : octets du début et de la fin couverte d'un index, relus pour reconnaître le même fichier, seulement allongé
CARTE_TEMOIN_OCTETS = 65536


def _cle_de_place(chemin: str) -> str:
    """« runtime/data/market_ticks/okx_public_ws/… » -> « runtime/data/market_ticks/okx_public_ws » : la place d'un tick
    (pour les autres familles, un regroupement grossier mais toujours juste : la carte ne fait que réduire les lignes
    relues, chaque ligne relue est filtrée comme avant)."""
    return "/".join(str(chemin).replace("\\", "/").split("/")[:4])


class _CarteIndex:
    """20/12/2026 : pour CHAQUE place de ticks, l'envoi décodait deux fois tout l'index des ticks (3,1 Go). La carte dit
    quelles lignes (début, longueur en octets) parlent de quelle place et de quelle release ; elle est faite une fois,
    puis allongée des seules lignes ajoutées. Un index réécrit (plus court, ou début / fin couverte changés) est
    recartographié en entier. Mêmes coupures que ``_lignes_index_en_flux`` ; une ligne pas encore finie n'est pas
    couverte (elle le sera une fois finie)."""

    def __init__(self, chemin: Path) -> None:
        self.chemin = chemin
        self.couvert = 0
        self.debut = b""
        self.fin = b""
        self.par_place: dict[str, list[tuple[int, int]]] = defaultdict(list)
        self.par_tag: dict[str, list[tuple[int, int]]] = defaultdict(list)
        self.dernier: dict[tuple[str, str], int] = defaultdict(int)

    def meme_fichier(self, f: Any, taille: int) -> bool:
        if taille < self.couvert:
            return False
        f.seek(0)
        if f.read(len(self.debut)) != self.debut:
            return False
        f.seek(self.couvert - len(self.fin))
        return f.read(len(self.fin)) == self.fin

    def allonger(self, f: Any, taille: int) -> list[dict[str, Any]]:
        """Couvre les lignes finies ajoutées depuis la dernière fois ; rend les objets d'une dernière ligne sans fin de
        ligne qui se lit déjà en entier (jamais couverte : relue à chaque fois)."""
        f.seek(self.couvert)
        position = self.couvert
        reste: list[dict[str, Any]] = []
        while position < taille:
            brut = f.readline()
            if not brut:
                break
            if not brut.endswith(b"\n"):
                with contextlib.suppress(ValueError):
                    reste = [json.loads(x) for x in brut.decode("utf-8").splitlines() if x.strip()]
                break
            for objet in _objets_de_ligne(brut):
                self._inscrire(objet, position, len(brut))
            position += len(brut)
        if position > self.couvert:
            self.couvert = position
            f.seek(0)
            self.debut = f.read(min(CARTE_TEMOIN_OCTETS, position))
            f.seek(max(0, position - CARTE_TEMOIN_OCTETS))
            self.fin = f.read(position - max(0, position - CARTE_TEMOIN_OCTETS))
        return reste

    def _inscrire(self, objet: dict[str, Any], debut: int, longueur: int) -> None:
        zone = (debut, longueur)
        for place in {_cle_de_place(x["chemin"]) for x in objet["fichiers"]}:
            if not self.par_place[place] or self.par_place[place][-1] != zone:
                self.par_place[place].append(zone)
        tag = tag_de_base(objet["tag"])
        if not self.par_tag[tag] or self.par_tag[tag][-1] != zone:
            self.par_tag[tag].append(zone)
        m = PIECE_NUMEROTEE.match(str(objet["piece"]))
        if m:
            cle = (tag, m.group("prefixe"))
            self.dernier[cle] = max(self.dernier[cle], int(m.group("k")))


def _objets_de_ligne(brut: bytes) -> list[dict[str, Any]]:
    """Les objets d'une ligne de l'index, coupée comme ``_lignes_index_en_flux`` (fins de ligne universelles)."""
    return [json.loads(x) for x in brut.decode("utf-8").splitlines() if x.strip()]


_CARTES: dict[str, _CarteIndex] = {}


def _carte(root: Path, index: Path) -> tuple[_CarteIndex, Any, list[dict[str, Any]]] | None:
    """La carte de l'index à jour, le fichier ouvert (à fermer par l'appelant) et la dernière ligne sans fin de ligne ;
    None si l'index est absent ou illisible (comme ``_lignes_index_en_flux`` : rien)."""
    chemin = (Path(root) / index).resolve()
    try:
        f = open(chemin, "rb")  # noqa: SIM115 - fermé par l'appelant
    except OSError:
        return None
    try:
        taille = os.fstat(f.fileno()).st_size
        carte = _CARTES.get(str(chemin))
        if carte is None or not carte.meme_fichier(f, taille):
            carte = _CARTES[str(chemin)] = _CarteIndex(chemin)
        reste = carte.allonger(f, taille)
    except BaseException:
        f.close()
        raise
    return carte, f, reste


def _relire_zones(f: Any, zones: Iterable[tuple[int, int]]) -> Iterator[dict[str, Any]]:
    for debut, longueur in sorted(set(zones)):
        f.seek(debut)
        yield from _objets_de_ligne(f.read(longueur))


def _lignes_inscrites(root: Path, index: Path, voulues: set[tuple[str, str]]) -> dict[tuple[str, str], dict[str, Any]]:
    """(release de base, pièce) -> sa DERNIÈRE ligne dans l'index, pour les pièces ``voulues`` ; seules les lignes de ces
    releases sont relues (carte de l'index)."""
    lu = _carte(root, index)
    if lu is None:
        return {}
    carte, f, reste = lu
    with f:
        zones = [z for tag in {t for t, _p in voulues} for z in carte.par_tag.get(tag, ())]
        return {(tag_de_base(x["tag"]), x["piece"]): x for x in (*_relire_zones(f, zones), *reste)
                if (tag_de_base(x["tag"]), x["piece"]) in voulues}


def _deja_en_ligne(root: Path, index: Path = INDEX, *, chemins: Iterable[str] | None = None,
                   ) -> tuple[dict[str, tuple[int, str]], dict[tuple[str, str], int]]:
    """Ce que l'index dit déjà en ligne : chemin -> (octets, SHA-256), et dernier numéro de pièce.
    Une pièce en ligne n'est JAMAIS réécrite : un fichier nouveau (ou changé) part dans la pièce suivante.
    ``chemins`` (tâche AB) : ne garder les empreintes que de ces fichiers ; ``dernier`` reste celui de tout l'index."""
    if chemins is not None:
        return _deja_en_ligne_par_la_carte(root, index, set(chemins))
    voulus = None
    empreintes: dict[str, tuple[int, str]] = {}
    dernier: dict[tuple[str, str], int] = defaultdict(int)
    for ligne in _lignes_index_en_flux(root, index):
        for f in ligne["fichiers"]:
            if voulus is None or f["chemin"] in voulus:
                empreintes[f["chemin"]] = (int(f["octets"]), str(f.get("sha256") or ""))
        m = PIECE_NUMEROTEE.match(str(ligne["piece"]))
        if m:                                       # la numérotation continue d'une release à ses suites
            cle = (tag_de_base(ligne["tag"]), m.group("prefixe"))
            dernier[cle] = max(dernier[cle], int(m.group("k")))
    return empreintes, dernier

def _deja_en_ligne_par_la_carte(root: Path, index: Path, voulus: set[str],
                                ) -> tuple[dict[str, tuple[int, str]], dict[tuple[str, str], int]]:
    """Comme ``_deja_en_ligne`` avec ``chemins``, mais seules les lignes des places de ces chemins sont relues ;
    ``dernier`` vient de la carte (tout l'index), copié : l'appelant peut le modifier sans toucher à la carte."""
    lu = _carte(root, index)
    if lu is None:
        return {}, defaultdict(int)
    carte, f, reste = lu
    empreintes: dict[str, tuple[int, str]] = {}
    dernier: dict[tuple[str, str], int] = defaultdict(int, carte.dernier)
    with f:
        zones = [z for place in {_cle_de_place(c) for c in voulus} for z in carte.par_place.get(place, ())]
        for ligne in _relire_zones(f, zones):
            for x in ligne["fichiers"]:
                if x["chemin"] in voulus:
                    empreintes[x["chemin"]] = (int(x["octets"]), str(x.get("sha256") or ""))
    for ligne in reste:                             # dernière ligne sans fin de ligne, déjà lisible : comptée comme avant
        for x in ligne["fichiers"]:
            if x["chemin"] in voulus:
                empreintes[x["chemin"]] = (int(x["octets"]), str(x.get("sha256") or ""))
        m = PIECE_NUMEROTEE.match(str(ligne["piece"]))
        if m:
            cle = (tag_de_base(ligne["tag"]), m.group("prefixe"))
            dernier[cle] = max(dernier[cle], int(m.group("k")))
    return empreintes, dernier


def _paquets_neufs(root: Path, groupes: dict[tuple[str, str], list[tuple[str, int]]], limite: int,
                   index: Path = INDEX) -> list[Paquet]:
    """Ne garde que les contenus absents ou différents de l'index, numérotés après les pièces existantes."""
    empreintes, dernier = _deja_en_ligne(root, index, chemins=(rel for fs in groupes.values() for rel, _t in fs))
    paquets: list[Paquet] = []
    relus = _DejaRelus(root)
    try:
        # 20/12/2026 : ce que DEJA_RELUS sait des fichiers déjà inscrits à la même taille, lu d'un coup (pages voisines)
        relus.precharger(rel for fs in groupes.values() for rel, taille in fs
                         if rel in empreintes and empreintes[rel][0] == taille and empreintes[rel][1])
        for (tag, prefixe), fs in sorted(groupes.items()):
            # Une taille égale ne prouve pas l'égalité des octets : le contenu est relu, sauf s'il l'a déjà été à
            # cette taille, cette date (à la ns) et cette empreinte d'index (``_deja_identique``).
            neufs = []
            for rel, taille in fs:
                try:
                    if not _deja_identique(root, rel, taille, empreintes, relus):
                        neufs.append((rel, taille))
                except FileNotFoundError:   # disparu depuis la liste (fichier vivant d'un collecteur) : au prochain envoi
                    continue
            if neufs:
                paquets.extend(_couper(tag, prefixe, neufs, limite, depart=dernier[(tag, prefixe)] + 1))
    finally:
        relus.fermer()
    return paquets


def paquets_du_coffre(root: Path, *, limite_octets: int = LIMITE_OCTETS) -> list[Paquet]:
    """Les shards du coffre LOCAL présents sur le disque et pas encore en ligne, par (famille, jour UTC de leur début)."""
    root = Path(root)
    index = json.loads((root / COFFRE_INDEX).read_text(encoding="utf-8"))
    groupes: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
    for s in index.get("shards", []):
        rel = str(s["shard"]).replace("\\", "/")
        chemin = root / rel
        if SECRET.search(Path(rel).name) or not donnee_brute(rel) or not chemin.is_file():
            continue
        jour = _jour(s["ts_min_ms"]) if s.get("ts_min_ms") else ((s.get("jours") or ["sans-date"])[0])
        fam = str(s["famille"])
        groupes[(f"coffre-local-{fam}", f"{fam}__{jour}")].append((rel, chemin.stat().st_size))
    return _paquets_neufs(root, groupes, limite_octets)


def places_des_ticks(root: Path) -> list[str]:
    """Les places de ``market_ticks`` (une release ``ticks-locaux-<place>`` chacune), sans descendre plus bas."""
    base = Path(root) / TICKS
    return sorted(d.name for d in base.iterdir() if d.is_dir()) if base.is_dir() else []


def paquets_des_ticks(root: Path, *, limite_octets: int = LIMITE_OCTETS, places: Iterable[str] | None = None) -> list[Paquet]:
    """Les fichiers de ``market_ticks``, par (place, canal, jour UTC lu dans le nom ``ticks.<min>-…``).

    ``places`` : ne parcourir que ces places. 15/12/2026 : la liste de TOUS les fichiers de ticks tenait 3,3 Go dans
    l'envoi lancé par le labo ; place par place, les paquets sont les mêmes et la mémoire suit la plus grosse place."""
    root = Path(root)
    base = root / TICKS
    groupes: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
    if not base.is_dir():
        return []
    departs = [base] if places is None else [base / place for place in places if (base / place).is_dir()]
    for dossier, _sous, noms in (x for depart in departs for x in os.walk(depart)):
        rel_dossier = Path(dossier).relative_to(root).as_posix()
        morceaux = Path(dossier).relative_to(base).parts
        if len(morceaux) < 2:
            continue
        place, canal = morceaux[0], morceaux[1]
        for nom in noms:
            if SECRET.search(nom) or nom.lower().endswith(EN_COURS_D_ECRITURE):
                continue
            m = JOUR_DES_TICKS.match(nom)
            jour = _jour(int(m.group(1))) if m else "sans-date"
            taille = _taille(os.path.join(dossier, nom))
            if taille is None:
                continue
            groupes[(f"ticks-locaux-{place}", f"{canal}__{jour}")].append((f"{rel_dossier}/{nom}", taille))
    return _paquets_neufs(root, groupes, limite_octets, INDEX_TICKS)


def _sur(texte: str) -> str:
    """Un morceau de nom de release ou de pièce accepté partout (``CEL._nom_piece_sur``)."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", texte).strip("._-") or "x"


def _racines_des_dossiers(root: Path) -> list[tuple[str, Path, bool]]:
    """(groupe, dossier, sous-dossiers à garder dedans ?) de la famille « dossiers », sans descendre plus bas."""
    root = Path(root)
    racines: list[tuple[str, Path, bool]] = []

    def nom(rel: Path) -> str:
        parts = rel.parts[1:] if rel.parts and rel.parts[0] == "runtime" else rel.parts
        return _sur("-".join(parts))

    for rel, par_sous_dossier in DOSSIERS_LOCAUX:
        d = root / rel
        if not d.is_dir():
            continue
        if not par_sous_dossier:
            racines.append((nom(rel), rel, True))
            continue
        racines.append((nom(rel), rel, False))          # les fichiers posés à sa racine
        for e in sorted(os.scandir(d), key=lambda x: x.name):
            sous = rel / e.name
            if e.is_dir(follow_symlinks=False) and e.name not in DOSSIERS_IGNORES and not any(
                    sous == autre or autre.is_relative_to(sous) for autre in AUTRES_FAMILLES):
                racines.append((nom(sous), sous, True))
    if (root / "runtime").is_dir():
        for e in sorted(os.scandir(root / "runtime"), key=lambda x: x.name):
            if e.is_dir(follow_symlinks=False) and e.name.startswith(CORPUS_DU_LABO):
                racines.append((_sur(e.name), Path("runtime") / e.name, True))
    return racines


def sources_des_dossiers(root: Path) -> list[str]:
    """Les groupes de la famille « dossiers » présents (``history-hydromancer``, ``catalog``…)."""
    return sorted({g for g, _d, _r in _racines_des_dossiers(root)})


def paquets_des_dossiers(root: Path, *, limite_octets: int = LIMITE_OCTETS, sources: Iterable[str] | None = None,
                         ) -> list[Paquet]:
    """20/12/2026 — les fichiers des dossiers que n'envoie aucune autre famille, par (groupe, mois) pour la release et
    (premier sous-dossier, mois) pour la pièce. TOUT fichier part (aucun suffixe oublié), sauf un fichier en cours
    d'écriture, un verrou ou un secret ; jamais ce qu'envoient le coffre, les ticks ou les tiers."""
    root = Path(root)
    voulues = None if sources is None else set(sources)
    groupes: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
    for groupe, rel, recursif in _racines_des_dossiers(root):
        if voulues is not None and groupe not in voulues:
            continue
        depart = root / rel
        for dossier, sous, noms in os.walk(depart):
            parties = Path(dossier).relative_to(depart).parts
            if not recursif:
                sous[:] = []
            else:
                sous[:] = sorted(x for x in sous if x not in DOSSIERS_IGNORES and not any(
                    (rel.joinpath(*parties, x)) == autre or autre.is_relative_to(rel.joinpath(*parties, x))
                    for autre in AUTRES_FAMILLES))
            rel_dossier = Path(dossier).relative_to(root).as_posix()
            if any(Path(rel_dossier).is_relative_to(autre) for autre in AUTRES_FAMILLES):
                continue
            premier = _sur(parties[0]) if parties else "racine"
            for n in sorted(noms):
                if n.lower().endswith(PAS_UNE_DONNEE) or SECRET.search(n):
                    continue
                m = JOUR_DANS_LE_CHEMIN.search("/".join((*parties, n)))
                mois = m.group(0)[:7] if m else "sans-date"
                chemin = os.path.join(dossier, n)
                if os.path.islink(chemin):
                    continue
                taille = _taille(chemin)
                if taille is None:
                    continue
                groupes[(f"{CEL.PREFIXE_DOSSIERS}{groupe}-{mois}", f"{premier}__{mois}")].append(
                    (f"{rel_dossier}/{n}", taille))
    return _paquets_neufs(root, groupes, limite_octets, INDEX_DOSSIERS)


def sources_des_tiers(root: Path) -> list[str]:
    """Les groupes de données tierces présents (``sqd_fills``, ``externe-cryptohftdata``…), sans descendre plus bas."""
    groupes = []
    for base, debut in DONNEES_TIERCES:
        d = Path(root) / base
        if d.is_dir():
            groupes += [f"{debut}{_sur(e.name)}" for e in os.scandir(d) if e.is_dir() and not e.name.startswith(("_", "."))]
    return sorted(groupes)


def paquets_des_tiers(root: Path, *, limite_octets: int = LIMITE_OCTETS, sources: Iterable[str] | None = None) -> list[Paquet]:
    """Les données des tiers pas encore en ligne, par (groupe, mois) pour la release et (sous-dossier, mois) pour la
    pièce : 16/12/2026, par jour il y avait 3 307 pièces (441 pour 0,6 Go chez Binance), soit plus de 11 h au seul
    rythme permis par GitHub ; une pièce reste coupée à ``limite_octets``.

    Un jour est lu dans le chemin (``AAAA-MM-JJ``, ``date=AAAA-MM-JJ``), sinon « sans-date ». Jamais : un ``.tmp``, un
    ``.partiel``, un verrou, un témoin ``.introuvable`` (ce ne sont pas des données) ni un dossier ``_tampon…``."""
    root = Path(root)
    voulues = None if sources is None else set(sources)
    groupes: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
    for base, debut in DONNEES_TIERCES:
        d = root / base
        if not d.is_dir():
            continue
        for e in sorted(os.scandir(d), key=lambda x: x.name):
            groupe = f"{debut}{_sur(e.name)}"
            if not e.is_dir() or e.name.startswith(("_", ".")) or (voulues is not None and groupe not in voulues):
                continue
            depart = Path(e.path)
            for dossier, sous, noms in os.walk(depart):
                sous[:] = sorted(x for x in sous if not x.startswith(("_", ".")))
                parties = Path(dossier).relative_to(depart).parts
                rel_dossier = Path(dossier).relative_to(root).as_posix()
                premier = _sur(parties[0]) if parties else "racine"
                for nom in sorted(noms):
                    n = nom.lower()
                    if n.startswith(".") or not n.endswith(SUFFIXES_DE_DONNEES) or SECRET.search(nom):
                        continue
                    m = JOUR_DANS_LE_CHEMIN.search("/".join((*parties, nom)))
                    mois = m.group(0)[:7] if m else "sans-date"
                    taille = _taille(os.path.join(dossier, nom))
                    if taille is None:
                        continue
                    groupes[(f"{CEL.PREFIXE_TIERS}{groupe}-{mois}", f"{premier}__{mois}")].append(
                        (f"{rel_dossier}/{nom}", taille))
    return _paquets_neufs(root, groupes, limite_octets, INDEX_TIERS)


def emballer(root: Path, paquet: Paquet, sortie: Path) -> dict[str, Any]:
    """Écrit le tar reproductible du paquet ; rend son sha256 et l'empreinte de chaque fichier."""
    root, sortie = Path(root), Path(sortie)
    sortie.parent.mkdir(parents=True, exist_ok=True)
    fichiers: list[dict[str, Any]] = []
    with tarfile.open(sortie, "w", format=tarfile.PAX_FORMAT) as tar:
        for rel in paquet.fichiers:
            chemin = root / rel
            st = chemin.stat()
            info = tarfile.TarInfo(rel)
            info.size, info.mtime, info.mode = st.st_size, int(st.st_mtime), 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            h = hashlib.sha256()
            with open(chemin, "rb") as f:
                for bloc in iter(lambda: f.read(1 << 20), b""):
                    h.update(bloc)
            with open(chemin, "rb") as f:
                tar.addfile(info, f)
            fichiers.append({"chemin": rel, "octets": st.st_size, "sha256": h.hexdigest()})
    return {"sha256": _sha256_fichier(sortie), "taille": sortie.stat().st_size, "fichiers": fichiers}


def _lignes_index(root: Path, index: Path = INDEX) -> list[dict[str, Any]]:
    return CEL.lignes_index(root, index)


def lire_index(root: Path, index: Path = INDEX) -> dict[str, dict[str, Any]]:
    """Chemin d'un fichier -> sa pièce en ligne (la dernière inscrite gagne)."""
    return CEL.lire_index(root, index)


def _morceaux(ligne: dict[str, Any]) -> list[dict[str, Any]]:
    return CEL.morceaux_de(ligne)


def _couper_en_morceaux(sortie: Path, limite: int) -> list[dict[str, Any]]:
    """Coupe le tar en morceaux de ``limite`` octets au plus (sans rien changer aux octets) ; le tar est retiré."""
    morceaux: list[dict[str, Any]] = []
    with open(sortie, "rb") as f:
        while True:
            nom = f"{sortie.name}.{len(morceaux) + 1:03d}"
            chemin = sortie.with_name(nom)
            h, taille = hashlib.sha256(), 0
            with open(chemin, "wb") as m:
                while taille < limite:
                    bloc = f.read(min(1 << 20, limite - taille))
                    if not bloc:
                        break
                    h.update(bloc)
                    m.write(bloc)
                    taille += len(bloc)
            if not taille:
                chemin.unlink()
                break
            morceaux.append({"nom": nom, "sha256": h.hexdigest(), "taille": taille})
    sortie.unlink()
    return morceaux


def mettre_en_ligne(gh: Any, root: Path, paquets: list[Paquet], dossier_tmp: Path, *, faire: bool = True,
                    dire: Any = None, limite_morceau: int = LIMITE_MORCEAU, pause_s: float = 0.0,
                    dormir: Any = time.sleep, horloge: Any = time.monotonic) -> dict[str, Any]:
    """Emballe, envoie et vérifie chaque paquet qui n'est pas déjà en ligne à l'identique ; n'efface rien du disque.
    Un paquet plus gros que ``limite_morceau`` part en morceaux, chacun vérifié. Deux débuts d'envoi sont séparés
    d'au moins ``pause_s`` (GitHub refuse au-delà d'environ 500 créations par heure)."""
    root, dossier_tmp = Path(root), Path(dossier_tmp)
    dossier_tmp.mkdir(parents=True, exist_ok=True)
    voulues = {(p.tag, p.nom) for p in paquets}         # tâche AB : seules les lignes de ces pièces servent ici
    deja_inscrits: dict[tuple[str, str], dict[str, Any]] = {}
    for idx in sorted({CEL.index_de_tag(p.tag) for p in paquets}):   # 20/12/2026 : seules les lignes de ces releases
        deja_inscrits.update(_lignes_inscrites(root, idx, voulues))
    bilan: dict[str, Any] = {"paquets": len(paquets), "deja": 0, "a_envoyer": 0, "envoyes": 0, "repris": 0, "octets": 0,
                             "problemes": [], "arrete": None}
    # 16/12/2026 : les données des tiers ne vont JAMAIS au dépôt public (licences). Un client sans dépôt connu ne
    # reçoit rien des tiers.
    # PÉRIMÉ le 18/12/2026 : « les nôtres jamais au dépôt privé (leur index est relu par le lien public) ». Florent :
    # « remplir le dépôt privé GitHub avec chaque seconde chaque tick chaque bougie chaque donnée », puis « Oui » : nos
    # données (coffre, ticks) partent désormais au dépôt PRIVÉ, dans « <release>.prive » ; le labo relit chaque pièce
    # dans le dépôt que dit son nom (``CEL.depot_du_tag``). Elles ne partent plus jamais au dépôt public.
    depot = getattr(gh, "depot", None)
    tags_tiers = {p.tag for p in paquets if p.tag.startswith(CEL.PREFIXE_TIERS)}
    if tags_tiers and depot != CEL.DEPOT_PRIVE:
        bilan["arrete"] = f"données des tiers : dépôt privé {CEL.DEPOT_PRIVE} seulement (licences), pas {depot}"
        return bilan
    if depot == CEL.DEPOT and any(not p.tag.startswith(CEL.PREFIXE_TIERS) for p in paquets):
        bilan["arrete"] = (f"nos données vont désormais au dépôt privé {CEL.DEPOT_PRIVE} (18/12/2026), plus jamais au "
                           f"dépôt public {depot}")
        return bilan
    prive = depot == CEL.DEPOT_PRIVE
    par_tag: dict[str, int] = defaultdict(int)
    for p in paquets:
        par_tag[p.tag] += 1 + p.octets // max(1, limite_morceau)
    trop = {tag: n for tag, n in par_tag.items() if n > PIECES_PAR_RELEASE_MAX}
    if trop:
        bilan["arrete"] = f"plus de {PIECES_PAR_RELEASE_MAX} pièces dans une release : {trop}"
        return bilan
    distants: dict[str, dict[str, dict] | None] = {}
    dernier_envoi: float | None = None
    # 20/12/2026 : le paquet suivant s'emballe PENDANT l'envoi du précédent (un fil d'avance, un paquet d'avance au
    # plus). Le choix de la release, l'envoi, la vérification et l'index restent faits ici, un paquet à la fois, dans
    # l'ordre. Chaque paquet a son dossier : deux groupes de « dossiers » peuvent donner le même nom de pièce.
    verrou = threading.Lock()

    def releases_de(base: str) -> list[str]:
        """La release de la famille puis ses suites existantes, et en dernier la première qui n'existe pas encore."""
        tags, n = [], 1
        while True:
            tag = tag_de_rang(base, n, prive=prive and not base.startswith(CEL.PREFIXE_TIERS))
            with verrou:
                connu = tag in distants
            if not connu:
                pieces = gh.pieces(tag)
                with verrou:
                    distants.setdefault(tag, pieces)
            tags.append(tag)
            with verrou:
                if distants[tag] is None:
                    return tags
            n += 1

    def probleme(ligne: dict[str, Any]) -> None:
        with verrou:
            bilan["problemes"].append(ligne)

    def compter(cle: str, n: int = 1) -> None:
        with verrou:
            bilan[cle] += n

    def a_emballer() -> Iterator[tuple[int, Paquet, dict[str, Any], list[dict[str, Any]], Path]]:
        for i, p in enumerate(paquets, 1):
            if bilan["arrete"]:
                return
            releases_de(p.tag)
            inscrit = deja_inscrits.get((p.tag, p.nom))
            with verrou:
                deja = bool(inscrit and [f["chemin"] for f in inscrit["fichiers"]] == p.fichiers
                            and all(((distants.get(inscrit["tag"]) or {}).get(m["nom"]) or {}).get("digest")
                                    == "sha256:" + m["sha256"] for m in _morceaux(inscrit)))
            if deja:
                compter("deja")
                continue
            if inscrit:                 # ce nom porte déjà d'autres fichiers : le réécrire les perdrait
                probleme({"piece": f"{p.tag}/{p.nom}", "raison": "NOM_DEJA_INSCRIT_POUR_D_AUTRES_FICHIERS"})
                continue
            compter("a_envoyer")
            if not faire:
                continue
            dossier = dossier_tmp / f"{i:06d}"
            shutil.rmtree(dossier, ignore_errors=True)
            dossier.mkdir(parents=True)
            sortie = dossier / p.nom
            try:
                emballe = emballer(root, p, sortie)
                if emballe["taille"] > limite_morceau:
                    morceaux = _couper_en_morceaux(sortie, limite_morceau)
                else:
                    morceaux = [{"nom": p.nom, "sha256": emballe["sha256"], "taille": emballe["taille"]}]
            except Exception as exc:  # noqa: BLE001 — un paquet en panne ne bloque pas les autres
                shutil.rmtree(dossier, ignore_errors=True)
                probleme({"piece": f"{p.tag}/{p.nom}", "raison": f"ERREUR: {exc}"[:300]})
                continue
            except BaseException:
                shutil.rmtree(dossier, ignore_errors=True)
                raise
            yield i, p, emballe, morceaux, dossier

    def envoyer_un(i: int, p: Paquet, emballe: dict[str, Any], morceaux: list[dict[str, Any]], dossier: Path) -> None:
        nonlocal dernier_envoi
        try:
            chaine = releases_de(p.tag)
            # 15/12/2026 : un envoi coupé entre la réception par GitHub et l'écriture de l'index laisse une pièce en
            # ligne que l'index ignore (GitHub refuse alors le même nom). Identique (même SHA-256) : on l'inscrit sans
            # la renvoyer. Autre contenu sous ce nom : jamais écrasée, jamais inscrite. 17/12 : cherchée dans la
            # release ET ses suites (un nom n'existe que dans une seule).
            # 20/12/2026 : une pièce « commencée » (envoi coupé : taille annoncée, AUCUNE empreinte) n'est ni reçue ni un
            # autre contenu ; elle bloque seulement son nom dans SA release. Le paquet va alors, tous ses morceaux
            # ensemble, dans une release de la suite où aucun de ses noms n'est pris. Rien n'est effacé en ligne.
            with verrou:
                ou = {nom: tag for tag in chaine for nom, a in (distants[tag] or {}).items() if (a or {}).get("digest")}
                commencees = {(tag, nom) for tag in chaine for nom, a in (distants[tag] or {}).items()
                              if not (a or {}).get("digest")}
                autres = [m["nom"] for m in morceaux if m["nom"] in ou
                          and ((distants[ou[m["nom"]]] or {})[m["nom"]] or {}).get("digest") != "sha256:" + m["sha256"]]
            if autres:
                probleme({"piece": f"{p.tag}/{p.nom}", "raison": "NOM_PRIS_SUR_GITHUB_PAR_UN_AUTRE_CONTENU",
                          "morceaux": autres})
                return
            recus = {ou[m["nom"]] for m in morceaux if m["nom"] in ou}
            if len(recus) > 1:
                probleme({"piece": f"{p.tag}/{p.nom}", "raison": "MORCEAUX_DANS_PLUSIEURS_RELEASES",
                          "releases": sorted(recus)})
                return
            if any((tag, m["nom"]) in commencees for tag in recus for m in morceaux if m["nom"] not in ou):
                recus = set()                      # la release des morceaux reçus a un morceau commencé : tout repart
                a_envoyer = list(morceaux)
            else:
                a_envoyer = [m for m in morceaux if m["nom"] not in ou]
            # 17/12/2026 : GitHub refuse la 1001e pièce d'une release. Une pièce déjà en partie reçue reste dans sa
            # release ; sinon, la première de la chaîne qui a la place (et où aucun de ces noms n'est pris), ou une
            # nouvelle suite.
            with verrou:
                cible = next(iter(recus), None) or next(
                    t for t in chaine if distants[t] is None
                    or (len(distants[t]) + len(a_envoyer) <= PIECES_PAR_RELEASE_PLEINE
                        and not any(m["nom"] in distants[t] for m in a_envoyer)))
                neuve = distants[cible] is None
            if neuve:
                gh.creer_release(cible, cible, NOTES_TIERS if cible.startswith(CEL.PREFIXE_TIERS) else NOTES)
                with verrou:
                    distants[cible] = {}
            for m in a_envoyer:
                if pause_s and dernier_envoi is not None:
                    attente = pause_s - (horloge() - dernier_envoi)
                    if attente > 0:
                        dormir(attente)
                dernier_envoi = horloge()
                gh.envoyer(cible, dossier / m["nom"])
            en_ligne = gh.pieces(cible)
            with verrou:
                distants[cible] = en_ligne
            en_ligne = en_ligne or {}
            faux = [m["nom"] for m in morceaux if (en_ligne.get(m["nom"]) or {}).get("digest") != "sha256:" + m["sha256"]]
            if faux:
                probleme({"piece": f"{p.tag}/{p.nom}", "raison": "EMPREINTE_DIFFERENTE_SUR_GITHUB", "morceaux": faux})
                return
            ligne = {"tag": cible, "piece": p.nom, "sha256_piece": emballe["sha256"], "taille_piece": emballe["taille"],
                     "fichiers": emballe["fichiers"], "envoye_a": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
            if len(morceaux) > 1:
                ligne["morceaux"] = morceaux
            (root / CEL.index_de_tag(p.tag)).parent.mkdir(parents=True, exist_ok=True)
            with open(root / CEL.index_de_tag(p.tag), "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(ligne, ensure_ascii=False) + "\n")
            if a_envoyer:
                compter("envoyes")
                compter("octets", emballe["taille"])
            else:
                compter("repris")
            if dire:
                dire(f"[{i}/{len(paquets)}] {cible}/{p.nom} : {emballe['taille'] / 1e6:.0f} Mo en ligne"
                     f"{f' ({len(morceaux)} morceaux)' if len(morceaux) > 1 else ''}, empreinte vérifiée"
                     f"{'' if a_envoyer else ' (déjà reçue par GitHub, inscrite sans renvoi)'}")
        except Exception as exc:  # noqa: BLE001 — un paquet en panne ne bloque pas les autres
            probleme({"piece": f"{p.tag}/{p.nom}", "raison": f"ERREUR: {exc}"[:300]})
            if REFUS_DE_RYTHME.search(str(exc)):
                bilan["arrete"] = f"GitHub refuse pour le rythme : {exc}"[:300]
            if isinstance(exc, DepotPasPrive):           # 18/12/2026 : dépôt privé pas (ou plus) exclusif : tout s'arrête
                bilan["arrete"] = str(exc)[:300]
        finally:
            shutil.rmtree(dossier, ignore_errors=True)

    file: queue.Queue[tuple[int, Paquet, dict[str, Any], list[dict[str, Any]], Path] | None] = queue.Queue(maxsize=1)
    panne: list[BaseException] = []

    def emballeur() -> None:
        try:
            for pret in a_emballer():
                file.put(pret)
        except BaseException as exc:  # noqa: BLE001 — remonte telle quelle dans le fil qui appelle, comme avant
            panne.append(exc)
        finally:
            file.put(None)

    fil = threading.Thread(target=emballeur, name="emballe-pendant-l-envoi", daemon=True)
    fil.start()
    try:
        while (pret := file.get()) is not None:
            if bilan["arrete"]:
                shutil.rmtree(pret[4], ignore_errors=True)
                continue
            envoyer_un(*pret)
    except BaseException:
        bilan["arrete"] = bilan["arrete"] or "envoi interrompu"
        raise
    finally:
        while fil.is_alive() or not file.empty():    # un paquet emballé d'avance ne reste jamais sur le disque
            try:
                pret = file.get(timeout=0.2)
            except queue.Empty:
                continue
            if pret is not None:
                shutil.rmtree(pret[4], ignore_errors=True)
        fil.join()
    if panne:
        raise panne[0]
    return bilan


def envoyer_par_lots(gh: Any, root: Path, lots: Iterator[tuple[str, list[Paquet]]], dossier_tmp: Path, *,
                     faire: bool = True, dire: Any = None, pause_s: float = 0.0,
                     horloge: Any = time.monotonic) -> dict[str, Any]:
    """Envoie lot après lot (le coffre, puis les ticks une place à la fois) ; un lot n'est listé qu'une fois le
    précédent fini, sa liste est oubliée ensuite. L'index en ligne d'une famille est republié au premier lot qui a
    inscrit quelque chose (envoyé OU déjà reçu par GitHub), puis au plus toutes les ``PUBLIER_INDEX_TOUTES_S``, et
    toujours à la fin s'il reste des inscriptions non publiées, même après un arrêt. Un refus de rythme arrête tout,
    sans lister les lots suivants.

    20/12/2026 : avant, l'index était republié après CHAQUE lot. Pour les ticks (index de 3,1 Go, 18 places) :
    compression, double relecture, envoi et une version archivée en ligne, 18 fois par passage (~18 x 12 Go traités)."""
    total: dict[str, Any] = {"paquets": 0, "deja": 0, "a_envoyer": 0, "envoyes": 0, "repris": 0, "octets": 0,
                             "problemes": [], "arrete": None}
    publies: list[bool] = []
    en_attente: set[Path] = set()
    derniere: dict[Path, float] = {}
    for nom, paquets in lots:
        if dire:
            dire(f"{nom} : {len(paquets)} paquets, {sum(x.octets for x in paquets) / 1e9:.1f} Go")
        b = mettre_en_ligne(gh, root, paquets, dossier_tmp, faire=faire, dire=dire, pause_s=pause_s)
        for cle in ("paquets", "deja", "a_envoyer", "envoyes", "repris", "octets"):
            total[cle] += b[cle]
        total["problemes"] += b["problemes"]
        if faire and (b["envoyes"] or b["repris"]):
            en_attente |= {CEL.index_de_tag(x.tag) for x in paquets}
            maintenant = horloge()
            for idx in sorted(en_attente):
                if idx not in derniere or maintenant - derniere[idx] >= PUBLIER_INDEX_TOUTES_S:
                    publies.append(publier_index(gh, root, idx))
                    derniere[idx] = maintenant
                    en_attente.discard(idx)
        if b["arrete"]:
            total["arrete"] = b["arrete"]
            break
    for idx in sorted(en_attente):                  # ce qui est inscrit mais pas encore publié part toujours
        publies.append(publier_index(gh, root, idx))
    if publies:
        total["index_publie"] = all(publies)
    return total


def _index_a_publier(chemin: Path, dossier: Path) -> Path | None:
    """L'index lui-même, ou au-delà de ``INDEX_EN_LIGNE_MAX_OCTETS`` sa copie zstd dans ``dossier``, relue identique ;
    None si la relecture diffère ou si la pièce reste trop grosse pour GitHub."""
    if chemin.stat().st_size <= INDEX_EN_LIGNE_MAX_OCTETS:
        a_publier = chemin
    else:
        from compression import zstd

        a_publier = dossier / f"{chemin.name}.zst"
        with chemin.open("rb") as source, zstd.open(a_publier, "wb", level=NIVEAU_ZSTD_INDEX) as cible:
            shutil.copyfileobj(source, cible, 1 << 20)
        relu = hashlib.sha256()
        with zstd.open(a_publier, "rb") as flux:
            for bloc in iter(lambda: flux.read(1 << 20), b""):
                relu.update(bloc)
        if relu.hexdigest() != _sha256_fichier(chemin):
            return None
    return a_publier if a_publier.stat().st_size <= GITHUB_PIECE_MAX_OCTETS else None


def publier_index(gh: Any, root: Path, index: Path = INDEX) -> bool:
    """Publie l'index (compressé s'il est trop gros pour GitHub : ``_index_a_publier``), sans rien supprimer en ligne."""
    with tempfile.TemporaryDirectory() as dossier:
        a_publier = _index_a_publier(Path(root) / index, Path(dossier))
        return a_publier is not None and _publier_piece_d_index(gh, a_publier)


def _publier_piece_d_index(gh: Any, chemin: Path) -> bool:
    """Publie l'index vérifié en conservant la version précédente sur GitHub.

    GitHub refuse l'envoi d'un nom existant. La nouvelle version est donc envoyée
    sous un nom temporaire et vérifiée avant de renommer les assets. Aucun asset
    n'est supprimé. Une interruption peut laisser le nom canonique absent ; un
    nouvel appel peut alors publier l'index, l'ancienne version restant archivée.
    """
    if gh.pieces(INDEX_TAG) is None:
        gh.creer_release(INDEX_TAG, INDEX_TAG, "Index de runtime/donnees_en_ligne : quel fichier est dans quelle pièce, "
                         "avec son sha256. PAPER / lecture seule.")
    attendu = "sha256:" + _sha256_fichier(chemin)
    pieces = gh.pieces(INDEX_TAG) or {}
    ancienne = pieces.get(chemin.name)
    if ancienne and ancienne.get("digest") == attendu:
        return True
    if not ancienne:
        gh.envoyer(INDEX_TAG, chemin)
        return ((gh.pieces(INDEX_TAG) or {}).get(chemin.name) or {}).get("digest") == attendu
    if not ancienne.get("digest") or not ancienne.get("id"):
        return False
    nom_prepare = f"{chemin.name}.pending-{attendu.removeprefix('sha256:')}"
    prepare = pieces.get(nom_prepare)
    if prepare is None:
        with tempfile.TemporaryDirectory() as temporaire:
            copie = Path(temporaire) / nom_prepare
            shutil.copyfile(chemin, copie)
            if "sha256:" + _sha256_fichier(copie) != attendu:
                return False
            gh.envoyer(INDEX_TAG, copie)
        prepare = (gh.pieces(INDEX_TAG) or {}).get(nom_prepare)
    if not prepare or prepare.get("digest") != attendu or not prepare.get("id"):
        return False
    # Relire avant la rotation évite de renommer une version publiée entre-temps.
    actuelle = (gh.pieces(INDEX_TAG) or {}).get(chemin.name)
    if actuelle != ancienne:
        return bool(actuelle and actuelle.get("digest") == attendu)
    archive = f"{chemin.name}.archive-{int(ancienne['id'])}"
    gh.renommer_piece(ancienne["id"], archive)
    try:
        gh.renommer_piece(prepare["id"], chemin.name)
    except Exception:
        # Ne jamais écraser une publication concurrente lors d'une restauration.
        apres = gh.pieces(INDEX_TAG) or {}
        if chemin.name not in apres and (apres.get(archive) or {}).get("id") == ancienne["id"]:
            gh.renommer_piece(ancienne["id"], chemin.name)
        raise
    return ((gh.pieces(INDEX_TAG) or {}).get(chemin.name) or {}).get("digest") == attendu


def _telecharger_tar(gh: Any, tag: str, piece: str, morceaux: list[dict[str, Any]], sha_piece: str,
                     chemin: Path) -> None:
    """Retélécharge une pièce (ses morceaux recollés) dans ``chemin`` ; ``PieceRefusee`` si elle diffère."""
    CEL.telecharger_piece_entiere(gh.telecharger_piece, tag, piece, morceaux, sha_piece, chemin)


def restaurer(gh: Any, root: Path, chemins: list[str], dossier_tmp: Path, index: Path = INDEX) -> list[str]:
    """Remet sur le disque, depuis GitHub, chaque fichier demandé qui n'y est plus : la pièce doit avoir l'empreinte
    inscrite à l'index, chaque fichier aussi, sinon ``PieceRefusee``. Un fichier inconnu de l'index lève ``KeyError``.
    Rend la liste des fichiers remis. Même chemin que le lecteur du labo (``coffre_en_ligne.ramener``)."""
    inscrits = lire_index(root, index)
    chemins = [str(rel).replace("\\", "/") for rel in chemins]
    for rel in chemins:
        inscrits[rel]                                        # KeyError : inconnu de l'index
    bilan = CEL.ramener(root, chemins, telecharger=gh.telecharger_piece, dossier_tmp=dossier_tmp, freres=False,
                        noter=False, index=index)
    if bilan["refuses"]:
        raise PieceRefusee(bilan["refuses"][0]["raison"])
    return bilan["rendus"]


def cle_de_piece(tag: str, piece: str) -> tuple[str, str, str]:
    """(source, groupe, jour) d'une pièce : (« coffre », famille, jour) ou (« ticks », « place/canal », jour).
    Une suite de release (« x.suite2 ») a le groupe de sa release d'origine."""
    tag = tag_de_base(tag)
    morceaux = piece.split("__")
    jour = morceaux[1] if len(morceaux) > 2 else ""
    if tag.startswith("coffre-local-"):
        return ("coffre", tag[len("coffre-local-"):], jour)
    if tag.startswith("ticks-locaux-"):
        return ("ticks", f"{tag[len('ticks-locaux-'):]}/{morceaux[0]}", jour)
    if tag.startswith(CEL.PREFIXE_TIERS):
        return ("tiers", f"{tag[len(CEL.PREFIXE_TIERS):].rsplit('-', 1)[0]}/{morceaux[0]}", jour)
    if tag.startswith(CEL.PREFIXE_DOSSIERS):
        return ("dossiers", f"{MOIS_DU_TAG.sub('', tag[len(CEL.PREFIXE_DOSSIERS):])}/{morceaux[0]}", jour)
    return ("autre", tag, jour)


def _ajouter_ligne(root: Path, rel: Path, ligne: dict[str, Any]) -> None:
    cible = Path(root) / rel
    cible.parent.mkdir(parents=True, exist_ok=True)
    with open(cible, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(ligne, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


class _PiecesEnMemoire(dict):
    """(tag, pièce) -> ses fichiers, lus avec TOUT l'index en mémoire (``lire_index``) : petits index seulement."""

    def morceaux(self, cle: tuple[str, str]) -> list[dict[str, Any]]:
        return self[cle]["morceaux"]


def _pieces_lues_en_entier(root: Path, index: Path = INDEX) -> _PiecesEnMemoire:
    """(tag, pièce) -> ses fichiers (chacun rangé dans SA dernière pièce inscrite), empreinte et morceaux."""
    pieces = _PiecesEnMemoire()
    for rel, e in lire_index(root, index).items():
        p = pieces.setdefault((e["tag"], e["piece"]), {"sha256_piece": e["sha256_piece"], "morceaux": e["morceaux"],
                                                        "fichiers": []})
        p["fichiers"].append({"chemin": rel, "sha256": e["sha256"], "octets": e["octets"]})
    return pieces


# --------------------------------------------------------------------- tâche AF (Grok ; faite par Claude le 17/12/2026)
# La vérification d'échantillon et le retrait passaient par ``lire_index`` : TOUT l'index en mémoire. Pour
# EN_LIGNE_TICKS.ndjson (2,3 Go, 9,3 M fichiers le 17/12/2026), plus de 10 Go au pic : de quoi faire tomber les
# collecteurs. Ils lisent maintenant l'index EN FLUX (``_PiecesEnFlux``) : mêmes pièces, mêmes fichiers dans le même
# ordre, même empreinte de vérification (une vérification notée avant reste valable). Un index d'au plus
# ``LECTURE_ENTIERE_MAX_OCTETS`` qui surprend la lecture en flux (séparateur que ``splitlines`` couperait autrement,
# ligne invalide…) repasse par ``lire_index`` : mêmes réponses, mêmes erreurs qu'avant. Plus gros : refusé, rien ne part.
LECTURE_ENTIERE_MAX_OCTETS = 256 << 20


class IndexModifie(ValueError):
    """Une ligne de l'index n'est plus celle de la première lecture : rien ne part sur une lecture périmée."""


class _Surprise(Exception):
    """Ligne que la lecture en flux ne sait pas rendre exactement comme ``lire_index``."""

    def __init__(self, motif: str, origine: BaseException | None = None) -> None:
        super().__init__(motif)
        self.motif, self.origine = motif, origine


@dataclass(frozen=True)
class _LigneLue:
    debut: int
    longueur: int
    empreinte: bytes
    tag: Any
    piece: Any
    sha256_piece: Any
    morceaux: list[dict[str, Any]] | None
    fichiers: int


class _PiecesEnFlux:
    """(tag, pièce) -> {"sha256_piece", "morceaux", "fichiers"} exactement comme ``_pieces_lues_en_entier``
    (``lire_index`` puis regroupement), sans jamais garder l'index entier en mémoire.

    Une lecture en flux note, pour chaque apparition d'un fichier, 16 octets d'empreinte de son chemin. numpy en déduit
    la DERNIÈRE inscription de chaque fichier (celle qui compte : la dernière inscrite gagne) et sa PREMIÈRE apparition
    (l'ordre des fichiers de ``lire_index``, et le fichier qui donne l'empreinte et les morceaux d'une pièce inscrite
    deux fois). Une pièce relit ensuite ses seules lignes, à leur position ; chaque ligne relue doit être, octet pour
    octet, celle de la première lecture (``IndexModifie`` sinon). Mémoire : ≈ 9 octets par fichier inscrit, plus la
    ligne la plus longue (≈ 0,5 Go au pic de la première lecture pour 9,3 M fichiers, au lieu de plus de 10 Go)."""

    def __init__(self, chemin: Path) -> None:
        self._chemin = chemin
        self._lignes: list[_LigneLue] = []
        self._lignes_de: dict[tuple[Any, Any], list[int]] = {}
        self._representant: dict[tuple[Any, Any], int] = {}
        self._depart = self._est_dernier = self._premier = None
        self._lire()

    def _lire(self) -> None:
        from array import array

        import numpy as np

        hauts, bas = array("Q"), array("Q")
        try:
            source = open(self._chemin, "rb")  # noqa: SIM115 - fermé par le with ci-dessous
        except OSError:                                       # comme ``lignes_index`` : index absent = vide
            return
        with source:
            position = 0
            for brut in source:
                debut, position = position, position + len(brut)
                try:
                    texte = CEL._ligne_texte(brut)
                except UnicodeDecodeError as exc:
                    raise _Surprise("octets qui ne sont pas de l'UTF-8", exc) from exc
                if texte is None:
                    raise _Surprise("une ligne contient un séparateur que splitlines couperait autrement")
                if not texte.strip():
                    continue
                try:
                    ligne = json.loads(texte)
                    if not isinstance(ligne, dict) or not all(k in ligne for k in ("tag", "piece", "sha256_piece",
                                                                                   "fichiers")):
                        raise ValueError("entrée d'index incomplète")
                    if not isinstance(ligne["fichiers"], list):
                        raise ValueError("liste de fichiers d'index invalide")
                    for f in ligne["fichiers"]:
                        if not isinstance(f, dict) or not all(k in f for k in ("chemin", "sha256", "octets")):
                            raise ValueError("fichier d'index incomplet")
                        if not isinstance(f["chemin"], str):
                            raise _Surprise("chemin qui n'est pas du texte")
                        d = hashlib.blake2b(f["chemin"].encode("utf-8", "surrogatepass"), digest_size=16).digest()
                        hauts.append(int.from_bytes(d[:8], "little"))
                        bas.append(int.from_bytes(d[8:], "little"))
                    morceaux = CEL.morceaux_de(ligne) if ligne["fichiers"] else None
                    cle = (ligne["tag"], ligne["piece"])
                    hash(cle)
                except _Surprise:
                    raise
                except Exception as exc:  # noqa: BLE001 — même erreur qu'avant, par lire_index ou telle quelle
                    raise _Surprise(f"ligne invalide ({type(exc).__name__})", exc) from exc
                self._lignes.append(_LigneLue(debut, len(brut), hashlib.blake2b(brut, digest_size=16).digest(),
                                              ligne["tag"], ligne["piece"], ligne["sha256_piece"], morceaux,
                                              len(ligne["fichiers"])))
        n = len(hauts)
        nb = np.fromiter((x.fichiers for x in self._lignes), dtype=np.int64, count=len(self._lignes))
        self._depart = np.zeros(len(self._lignes) + 1, dtype=np.int64)
        np.cumsum(nb, out=self._depart[1:])
        if n == 0:
            return
        hi = np.frombuffer(hauts, dtype=np.uint64)
        lo = np.frombuffer(bas, dtype=np.uint64)
        ordre = np.lexsort((np.arange(n, dtype=np.int64), lo, hi))  # par chemin, puis par ordre d'apparition
        hs, ls = hi[ordre], lo[ordre]
        nouveau = np.ones(n, dtype=bool)
        nouveau[1:] = (hs[1:] != hs[:-1]) | (ls[1:] != ls[:-1])
        del hs, ls, hi, lo, hauts, bas
        debuts = np.flatnonzero(nouveau)
        fins = np.append(debuts[1:], n) - 1
        del nouveau
        self._est_dernier = np.zeros(n, dtype=bool)
        self._est_dernier[ordre[fins]] = True                 # la dernière inscription d'un fichier est celle qui compte
        self._premier = np.empty(n, dtype=np.int64)            # sa première apparition : l'ordre de lire_index
        self._premier[ordre] = np.repeat(ordre[debuts], fins - debuts + 1)
        del ordre, debuts, fins
        ligne_de = np.repeat(np.arange(len(self._lignes), dtype=np.int64), nb)
        restants = np.flatnonzero(self._est_dernier)
        par_ligne = np.bincount(ligne_de[restants], minlength=len(self._lignes))
        plus_tot = np.full(len(self._lignes), np.iinfo(np.int64).max, dtype=np.int64)
        np.minimum.at(plus_tot, ligne_de[restants], self._premier[restants])
        del ligne_de, restants
        for k, x in enumerate(self._lignes):
            if not par_ligne[k]:
                continue
            cle = (x.tag, x.piece)
            self._lignes_de.setdefault(cle, []).append(k)
            r = self._representant.get(cle)
            if r is None or plus_tot[k] < plus_tot[r]:
                self._representant[cle] = k                   # le fichier apparu le premier donne empreinte et morceaux

    def __iter__(self) -> Iterator[tuple[Any, Any]]:
        return iter(self._lignes_de)

    def __len__(self) -> int:
        return len(self._lignes_de)

    def __contains__(self, cle: object) -> bool:
        return cle in self._lignes_de

    def morceaux(self, cle: tuple[Any, Any]) -> list[dict[str, Any]]:
        return [dict(m) for m in self._lignes[self._representant[cle]].morceaux or []]

    def __getitem__(self, cle: tuple[Any, Any]) -> dict[str, Any]:
        lignes = self._lignes_de[cle]
        fichiers: list[tuple[int, dict[str, Any]]] = []
        try:
            source = open(self._chemin, "rb")  # noqa: SIM115 - fermé par le with ci-dessous
        except OSError as exc:
            raise IndexModifie(f"{self._chemin.name} illisible depuis la première lecture : {exc}") from exc
        with source:
            for k in lignes:
                x = self._lignes[k]
                source.seek(x.debut)
                brut = source.read(x.longueur)
                if len(brut) != x.longueur or hashlib.blake2b(brut, digest_size=16).digest() != x.empreinte:
                    raise IndexModifie(f"{self._chemin.name} : la ligne de {x.tag}/{x.piece} a été modifiée depuis la "
                                       "première lecture")
                s = int(self._depart[k])
                for p, f in enumerate(json.loads(CEL._ligne_texte(brut))["fichiers"]):
                    if self._est_dernier[s + p]:
                        fichiers.append((int(self._premier[s + p]),
                                         {"chemin": f["chemin"], "sha256": f["sha256"], "octets": f["octets"]}))
        fichiers.sort(key=lambda x: x[0])
        r = self._lignes[self._representant[cle]]
        return {"sha256_piece": r.sha256_piece, "morceaux": self.morceaux(cle), "fichiers": [f for _, f in fichiers]}


def _pieces_de_l_index(root: Path, index: Path = INDEX) -> _PiecesEnFlux | _PiecesEnMemoire:
    """(tag, pièce) -> ses fichiers (chacun rangé dans SA dernière pièce inscrite), empreinte et morceaux.

    Lecture en flux (tâche AF) ; un petit index qui la surprend est relu en entier, comme avant ; un gros, refusé."""
    chemin = Path(root) / index
    try:
        return _PiecesEnFlux(chemin)
    except _Surprise as surprise:
        try:
            taille = chemin.stat().st_size
        except OSError:
            taille = 0
        if taille <= LECTURE_ENTIERE_MAX_OCTETS:
            return _pieces_lues_en_entier(root, index)
        if surprise.origine is not None:
            raise surprise.origine from None
        raise ValueError(f"{Path(index).name} : {surprise.motif} ; à {taille / 1e9:.1f} Go, il n'est jamais relu en "
                         "entier en mémoire : rien ne part") from None


def _empreinte_pieces(pieces: Any) -> str:
    """Lie une vérification à la correspondance exacte fichiers/pièces de cet index. Une pièce à la fois."""
    h = hashlib.sha256()
    for tag, nom in sorted(pieces):
        piece = pieces[(tag, nom)]
        contenu = [tag, nom, piece["sha256_piece"], piece["morceaux"],
                   sorted(piece["fichiers"], key=lambda f: f["chemin"])]
        h.update(json.dumps(contenu, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def _verifier_piece(gh: Any, tag: str, nom: str, piece: dict[str, Any], dossier_tmp: Path) -> None:
    """Relit une pièce entière et vérifie chaque fichier annoncé par l'index."""
    dossier_tmp.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dossier_tmp) as temporaire:
        chemin = Path(temporaire) / "piece.tar"
        _telecharger_tar(gh, tag, nom, piece["morceaux"], piece["sha256_piece"], chemin)
        attendus = {f["chemin"]: f for f in piece["fichiers"]}
        with tarfile.open(chemin) as tar:
            for membre in tar:
                f = attendus.pop(membre.name, None)
                if f is None:
                    continue
                source = tar.extractfile(membre) if membre.isfile() else None
                if source is None or membre.size != f["octets"]:
                    raise PieceRefusee(f"{f['chemin']} absent ou de taille différente dans la pièce")
                h = hashlib.sha256()
                with source:
                    for bloc in iter(functools.partial(source.read, 1 << 20), b""):
                        h.update(bloc)
                if h.hexdigest() != f["sha256"]:
                    raise PieceRefusee(f"{f['chemin']} différent de son empreinte inscrite")
        if attendus:
            raise PieceRefusee(f"{len(attendus)} fichier(s) introuvable(s) dans la pièce")


def _morceaux_de_la_piece(pieces: Any, cle: tuple[str, str]) -> list[Any]:
    """Les morceaux d'une pièce, sans relire ses fichiers quand la lecture est en flux (tâche AF). Une simple table
    ``(tag, pièce) -> pièce`` (l'ancien format, que des tests injectent encore) les donne aussi, comme avant AF."""
    morceaux = getattr(pieces, "morceaux", None)
    return morceaux(cle) if callable(morceaux) else pieces[cle]["morceaux"]


def verifier_echantillon(gh: Any, root: Path, dossier_tmp: Path, *, part: float = PART_ECHANTILLON_MIN,
                         graine: int | None = None, index: Path = INDEX) -> dict[str, Any]:
    """Retélécharge ENTIÈRES des pièces tirées au hasard (au moins ``part`` d'entre elles, et une pièce en morceaux
    s'il y en a), relit chaque fichier contre son empreinte, et note le résultat dans ``VERIFICATIONS``."""
    import math
    import random

    root, dossier_tmp = Path(root), Path(dossier_tmp)
    dossier_tmp.mkdir(parents=True, exist_ok=True)
    pieces = _pieces_de_l_index(root, index)
    cles = sorted(pieces)
    n = min(len(cles), max(1, math.ceil(part * len(cles)))) if cles else 0
    tirage = random.Random(graine)
    choix = tirage.sample(cles, n)
    en_morceaux = [k for k in cles if len(_morceaux_de_la_piece(pieces, k)) > 1 and k not in choix]
    if en_morceaux and not any(len(_morceaux_de_la_piece(pieces, k)) > 1 for k in choix):
        choix.append(tirage.choice(en_morceaux))
    ecarts: list[dict[str, str]] = []
    for tag, piece in choix:
        try:
            _verifier_piece(gh, tag, piece, pieces[(tag, piece)], dossier_tmp)
        except Exception as exc:  # noqa: BLE001 — l'écart est noté, il bloque tout retrait
            ecarts.append({"piece": f"{tag}/{piece}", "raison": str(exc)[:300]})
    ligne = {"le": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "index": Path(index).name,
             "graine": graine, "part": part, "index_empreinte": _empreinte_pieces(pieces),
             "total_pieces": len(cles), "pieces": [f"{t}/{p}" for t, p in choix], "ecarts": ecarts}
    _ajouter_ligne(root, VERIFICATIONS, ligne)
    return {"verifiees": len(choix), "ecarts": ecarts, "total_pieces": len(cles)}


def derniere_verification(root: Path, index: Path = INDEX) -> dict[str, Any] | None:
    try:
        lignes = (Path(root) / VERIFICATIONS).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    du_meme = [v for v in (json.loads(x) for x in lignes if x.strip()) if v.get("index", INDEX.name) == Path(index).name]
    return du_meme[-1] if du_meme else None


#: 20/12/2026 : reçus de la copie public → privé (``copier_public_vers_prive.RECUS``) : une pièce publique copiée sous
#: le même nom, à la même empreinte, dans une release du dépôt privé.
COPIES_AU_PRIVE = Path("runtime") / "donnees_en_ligne" / "COPIE_PUBLIC_PRIVE.ndjson"


def _copies_au_prive(root: Path) -> dict[tuple[str, str], tuple[str, str]]:
    """(release publique, pièce) -> (release privée, empreinte) d'après les reçus de la copie ; illisible : rien."""
    copies: dict[tuple[str, str], tuple[str, str]] = {}
    try:
        lignes = (Path(root) / COPIES_AU_PRIVE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return copies
    for brut in lignes:
        try:
            x = json.loads(brut)
        except ValueError:
            continue
        if (isinstance(x, dict) and x.get("mode") == "meme"
                and all(isinstance(x.get(k), str) for k in ("src", "nom", "dst", "digest"))
                and CEL.depot_du_tag(x["dst"]) == CEL.DEPOT_PRIVE):
            copies[(x["src"], x["nom"])] = (x["dst"], x["digest"])
    return copies


def retirer(gh: Any, root: Path, *, faire: bool, garder: Any, index: Path = INDEX,
            dossier_tmp: Path | None = None, prive_seulement: bool = False) -> dict[str, Any]:
    """Retire du disque les fichiers en ligne À L'IDENTIQUE dont ``garder(source, groupe, jour)`` est faux.
    Conditions : échantillon lié à cet index, empreinte distante inchangée, puis relecture de chaque pièce dont on
    retire des fichiers. Chaque fichier doit être présent dans la pièce à son empreinte et identique sur le disque.
    La preuve (``RETIRES``) est écrite AVANT chaque retrait.
    20/12/2026 — ``prive_seulement`` (nos ticks) : une pièce dont l'index dit le dépôt public ne part que si un reçu de
    copie la place au dépôt privé, morceau par morceau à la même empreinte, que GitHub l'y montre ainsi, et la relecture
    se fait depuis le privé ; sinon elle reste sur le PC (le public ne doit jamais être la seule copie)."""
    import math

    root = Path(root)
    copies: dict[tuple[str, str], tuple[str, str]] | None = None
    bilan: dict[str, Any] = {"plan": [], "retires": 0, "octets": 0, "gardes": [], "arrete": None}
    pieces = _pieces_de_l_index(root, index)
    v = derniere_verification(root, index)
    minimum = max(1, math.ceil(PART_ECHANTILLON_MIN * len(pieces)))
    selection = v.get("pieces") if v else None
    connues = {f"{tag}/{nom}" for tag, nom in pieces}
    try:
        sans_preuve = (not v or v.get("ecarts") != [] or v.get("total_pieces") != len(pieces)
                       or v.get("index_empreinte") != _empreinte_pieces(pieces)
                       or not isinstance(selection, list) or not all(isinstance(x, str) for x in selection)
                       or len(set(selection)) < minimum or len(set(selection)) != len(selection)
                       or not set(selection).issubset(connues))
    except IndexModifie as exc:
        bilan["arrete"] = f"index modifié pendant la lecture ({exc}) : rien ne part"[:300]
        return bilan
    if sans_preuve:
        bilan["arrete"] = (f"pas d'échantillon retéléchargé sans écart sur au moins {minimum} pièce(s) : "
                           "preuve absente, périmée ou étrangère à l'index ; rien ne part "
                           "(lancer --verifier-echantillon)")
        return bilan
    distants: dict[str, dict[str, dict]] = {}
    for tag, piece in sorted(pieces):                   # une pièce à la fois (tâche AF)
        if garder(*cle_de_piece(tag, piece)):
            continue
        try:
            p = pieces[(tag, piece)]
        except IndexModifie as exc:
            bilan["arrete"] = f"index modifié pendant le retrait ({exc}) : rien d'autre ne part"[:300]
            break
        bilan["gardes"] += [{"chemin": f["chemin"], "motif": "mesure du labo, pas une donnée brute : reste sur le PC"}
                            for f in p["fichiers"] if not donnee_brute(f["chemin"])]
        presents = [f for f in p["fichiers"] if donnee_brute(f["chemin"]) and (root / f["chemin"]).is_file()]
        bilan["gardes"] += [{"chemin": f["chemin"], "motif": "fichier vivant d'un collecteur (en cours, manifeste du "
                                                             "flux ou .tmp) : reste sur le PC"}
                            for f in presents if not morceau_fini_ou_hors_ticks(f["chemin"])]
        presents = [f for f in presents if morceau_fini_ou_hors_ticks(f["chemin"])]
        bilan["gardes"] += [{"chemin": f["chemin"], "motif": "fichier de suivi d'une source (manifeste, index, journal) :"
                                                             " sa copie en ligne n'est qu'une sauvegarde, il reste sur le PC"}
                            for f in presents if suivi_des_tiers(f["chemin"])]
        presents = [f for f in presents if not suivi_des_tiers(f["chemin"])]
        if not presents:
            continue
        lecture = tag
        if prive_seulement and CEL.depot_du_tag(tag) != CEL.DEPOT_PRIVE:
            if copies is None:
                copies = _copies_au_prive(root)
            recus = [copies.get((tag, m["nom"])) for m in p["morceaux"]]
            if (not recus or any(r is None or r[1] != "sha256:" + m["sha256"] for r, m in zip(recus, p["morceaux"], strict=True))
                    or len({r[0] for r in recus if r is not None}) != 1):
                bilan["gardes"] += [{"chemin": f["chemin"], "motif": "pièce seulement au dépôt public, pas encore copiée "
                                                                     "au dépôt privé : reste sur le PC"} for f in presents]
                continue
            lecture = recus[0][0]
        if lecture not in distants:
            distants[lecture] = gh.pieces(lecture) or {}
        if not all((distants[lecture].get(m["nom"]) or {}).get("digest") == "sha256:" + m["sha256"]
                   for m in p["morceaux"]):
            bilan["gardes"] += [{"chemin": f["chemin"], "motif": "pièce absente ou différente sur GitHub"} for f in presents]
            continue
        if faire:
            try:
                # L'échantillon ne prouve pas qu'un fichier particulier figure dans cette pièce.
                _verifier_piece(gh, lecture, piece, p, Path(dossier_tmp) if dossier_tmp is not None
                                else root / "runtime" / "donnees_en_ligne" / "tmp")
            except Exception as exc:  # noqa: BLE001 — aucun fichier de cette pièce ne doit partir
                bilan["gardes"] += [{"chemin": f["chemin"], "motif": f"pièce non vérifiée : {exc}"[:300]}
                                    for f in presents]
                continue
        for f in presents:
            try:
                chemin = CEL._chemin_fragment(root, f["chemin"])
                st = chemin.stat()
            except (OSError, PieceRefusee) as exc:
                bilan["gardes"].append({"chemin": f["chemin"], "motif": f"chemin indisponible : {exc}"[:300]})
                continue
            if st.st_nlink > 1:
                bilan["gardes"].append({"chemin": f["chemin"], "motif": "lié ailleurs : le retirer ne libérerait rien"})
                continue
            if st.st_size != f["octets"] or _sha256_fichier(chemin) != f["sha256"]:
                bilan["gardes"].append({"chemin": f["chemin"], "motif": "différent de ce qui est en ligne"})
                continue
            bilan["plan"].append({"chemin": f["chemin"], "octets": st.st_size, "tag": tag, "piece": piece})
            if not faire:
                continue
            _ajouter_ligne(root, RETIRES, {"chemin": f["chemin"], "sha256": f["sha256"], "octets": f["octets"],
                                           "tag": tag, "piece": piece,
                                           **({"lu_au": lecture} if lecture != tag else {}),
                                           "retire_le": dt.datetime.now().astimezone().isoformat(timespec="seconds")})
            with contextlib.suppress(OSError):          # un fichier en lecture seule part aussi
                os.chmod(chemin, stat.S_IWRITE | stat.S_IREAD)
            try:
                chemin.unlink()
            except OSError as exc:                      # Windows : un lecteur le tient ouvert -> il reste, c'est dit
                _ajouter_ligne(root, RETIRES, {"chemin": f["chemin"], "sha256": f["sha256"], "retrait_echoue":
                                               f"{type(exc).__name__}: {exc}"[:300],
                                               "le": dt.datetime.now().astimezone().isoformat(timespec="seconds")})
                bilan["gardes"].append({"chemin": f["chemin"], "motif": "ouvert par un lecteur : réessayé au prochain "
                                                                        "passage"})
                continue
            bilan["retires"] += 1
            bilan["octets"] += st.st_size
    return bilan


def ramener(gh: Any, root: Path, cles: list[tuple[str, str, str]], dossier_tmp: Path) -> list[str]:
    """Pour le labo : remet sur le disque tous les fichiers des (source, groupe, jour) demandés qui n'y sont plus."""
    voulues = set(map(tuple, cles))
    rendus: list[str] = []
    for source, index in (("coffre", INDEX), ("ticks", INDEX_TICKS)):
        if not any(c[0] == source for c in voulues):
            continue
        chemins = [rel for rel, e in lire_index(root, index).items() if cle_de_piece(e["tag"], e["piece"]) in voulues]
        rendus += restaurer(gh, root, chemins, dossier_tmp, index)
    return rendus


def main(argv: list[str] | None = None) -> int:
    import collectes_cloud_vers_releases as CC

    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--faire", action="store_true")
    p.add_argument("--seulement", choices=("coffre", "ticks", "tiers", "dossiers"),
                   help="tiers : données des TIERS, vers le dépôt PRIVÉ seulement (jamais avec les autres)")
    p.add_argument("--familles", help="familles du coffre, séparées par des virgules (défaut : toutes)")
    p.add_argument("--pause", type=float, default=30.0, help="secondes au moins entre deux débuts d'envoi")
    p.add_argument("--verifier-echantillon", action="store_true", help="retélécharger et relire 1 %% des pièces")
    p.add_argument("--part", type=float, default=PART_ECHANTILLON_MIN)
    p.add_argument("--retirer", action="store_true", help="retirer du disque ce qui est en ligne (plan sans --faire)")
    p.add_argument("--garder-familles", default=",".join(FAMILLES_GARDEES))
    p.add_argument("--ramener", nargs="+", metavar="SOURCE:GROUPE:JOUR",
                   help="ex. coffre:bbo:2026-11-18 ou ticks:okx_public_ws/bbo:2026-11-18")
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--tmp", default=str(RACINE / "runtime" / "donnees_en_ligne" / "tmp"))
    a = p.parse_args(argv)
    root = Path(a.racine)
    index = {"ticks": INDEX_TICKS, "tiers": INDEX_TIERS, "dossiers": INDEX_DOSSIERS}.get(a.seulement or "", INDEX)

    def github() -> Any:
        # 18/12/2026 : écrit au dépôt PRIVÉ seulement ; lit chaque pièce dans le dépôt que dit son nom de release
        return client_github(a.seulement, fabrique=CC.GitHubParGh, journal=root / CREATIONS_GITHUB)
    if a.verifier_echantillon:
        v = verifier_echantillon(github(), root, Path(a.tmp), part=a.part, index=index)
        print(f"Échantillon : {v['verifiees']} pièces sur {v['total_pieces']} retéléchargées entières et relues ; "
              f"écarts : {len(v['ecarts'])}", flush=True)
        for e in v["ecarts"]:
            print(f"  ÉCART : {e['piece']} : {e['raison']}", flush=True)
        return 1 if v["ecarts"] else 0
    if a.ramener:
        cles = [tuple(x.split(":", 2)) for x in a.ramener]
        rendus = ramener(github(), root, cles, Path(a.tmp))
        print(f"{len(rendus)} fichiers remis sur le disque, chacun identique à son empreinte.", flush=True)
        return 0
    if a.retirer:
        gardees = {x for x in a.garder_familles.split(",") if x}
        b = retirer(github(), root, faire=a.faire,
                    garder=lambda source, groupe, jour: source == "coffre" and groupe in gardees,
                    index=index, dossier_tmp=Path(a.tmp), prive_seulement=a.seulement == "ticks")
        if b["arrete"]:
            print(f"RIEN NE PART : {b['arrete']}", flush=True)
            return 1
        total = sum(x["octets"] for x in b["plan"])
        print(f"{len(b['plan'])} fichiers en ligne à l'identique ({total / 1e9:.1f} Go) "
              f"{'retirés du disque, preuve dans ' + str(RETIRES) if a.faire else 'pourraient quitter le disque (PLAN SEUL)'} ; "
              f"gardés : {len(b['gardes'])}", flush=True)
        for g in b["gardes"][:20]:
            print(f"  GARDÉ : {g['chemin']} : {g['motif']}", flush=True)
        return 0
    familles = set(a.familles.split(",")) if a.familles else None

    def lots() -> Iterator[tuple[str, list[Paquet]]]:
        if a.seulement == "tiers":
            for groupe in sources_des_tiers(root):         # une source à la fois : mémoire bornée
                yield f"tiers {groupe}", paquets_des_tiers(root, sources=[groupe])
            return
        if a.seulement == "dossiers":                       # 20/12/2026 : un groupe à la fois
            for groupe in sources_des_dossiers(root):
                yield f"dossiers {groupe}", paquets_des_dossiers(root, sources=[groupe])
            return
        if a.seulement != "ticks":
            yield "coffre", [x for x in paquets_du_coffre(root)
                             if familles is None or x.tag[len("coffre-local-"):] in familles]
        if a.seulement != "coffre":
            for place in places_des_ticks(root):          # une place à la fois : mémoire bornée (15/12/2026)
                yield f"ticks {place}", paquets_des_ticks(root, places=[place])

    bilan = envoyer_par_lots(github(), root, lots(), Path(a.tmp), faire=a.faire,
                             dire=lambda s: print(s, flush=True), pause_s=a.pause)
    print(json.dumps(bilan, ensure_ascii=False, indent=1)[:4000], flush=True)
    return 1 if bilan["problemes"] or bilan["arrete"] or bilan.get("index_publie") is False else 0


if __name__ == "__main__":
    sys.exit(main())
