"""Vérification PAR RÉFÉRENCE du magasin de ticks natifs (``runtime/data/market_ticks``).

Les collecteurs de venues écrivent un magasin auto-manifesté : par source / canal / instrument,
un ruban actif ``ticks.current.jsonl`` et des shards immuables ``shards/ticks.<...>.jsonl.gz``,
chacun accompagné d'un manifeste (SHA-256, taille, nombre d'événements, bornes temporelles).
Ce magasin pèse des dizaines de Go : le recopier dans le coffre le doublerait sans rien prouver
de plus. Le certificateur le **vérifie en place** — chaque shard relu, son SHA-256 et sa taille
comparés à son manifeste — et le **référence** dans ``MARKET_TICKS_INDEX.json``.

* Incrémental : un shard n'est réutilisé que si son empreinte de changement, son manifeste,
  l'inventaire immuable du collecteur et la génération physique du dossier concordent.
* Borné : ``budget_s`` plafonne chaque passage (la fermeture des collecteurs ne doit pas attendre
  une heure) ; le passage suivant reprend où l'on s'est arrêté. L'index dit toujours honnêtement
  ce qui est vérifié, ce qui reste, et les anomalies.
* Les rubans ``ticks.current.jsonl`` ne sont pas immuables : ils sont recensés « en cours »
  (nombre, taille) et deviennent vérifiables à leur rotation.

Lecture seule vis-à-vis du réseau et des données : rien n'est modifié dans le magasin.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sqlite3
import stat
import sys
import threading
import time
import zlib
from collections import deque
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

try:  # tache H : sans ce module, rien ne compte en ligne (les absences restent des absences)
    from hl_observer.datasets.presence_en_ligne import INDEX_GENERAL, INDEX_TICKS, VueEnLigne
except ImportError:  # pragma: no cover - depend du chemin d'import du lanceur
    VueEnLigne = None
    INDEX_GENERAL = Path("runtime/donnees_en_ligne/EN_LIGNE.ndjson")
    INDEX_TICKS = Path("runtime/donnees_en_ligne/EN_LIGNE_TICKS.ndjson")

RACINE = Path(__file__).resolve().parents[1]
STORE = Path("runtime") / "data" / "market_ticks"
ETAT = Path("runtime") / "coffre_certifie" / "ticks_verifies.sqlite3"
INDEX = Path("runtime") / "coffre_certifie" / "MARKET_TICKS_INDEX.json"
SCHEMA_INDEX = "hypersmart.coffre_certifie.market_ticks_index.v1"

# Deux vérifications peuvent se croiser (Certificateur lancé pendant un passage long). La seconde
# attend la fin de l'écriture en cours ; au-delà, elle renonce PROPREMENT : l'index reste celui du
# passage en cours, rien n'est perdu, et le journal dit la vraie raison.
ATTENTE_VERROU_S = 60.0
_VERROUS_THREADS: dict[str, threading.Lock] = {}
_VERROUS_THREADS_GUARD = threading.Lock()
_SNAPSHOT_BUFFER = threading.local()


class VerificationEnCours(RuntimeError):
    """Une autre vérification du magasin tient la base d'état : ce passage n'a rien modifié."""


OK = "OK"
MANIFESTE_ABSENT = "MANIFESTE_ABSENT"
MANIFESTE_ILLISIBLE = "MANIFESTE_ILLISIBLE"
TAILLE_DIFFERENTE = "TAILLE_DIFFERENTE"
SHA_DIFFERENT = "SHA_DIFFERENT"
METADATA_INVALID = "METADATA_INVALID"
PAYLOAD_INVALID = "PAYLOAD_INVALID"
SHA_CHANGED_DURING_READ = "SHA_CHANGED_DURING_READ"
#: 9/12/2026 — lot SANS manifeste qui est le DÉBUT EXACT du lot suivant (même dossier, rotation suivante), lui-même
#: prouvé : l'écrivain a été coupé entre le lot et son manifeste, puis relancé sur le même fichier en cours. Mesuré :
#: 3 sur 3, aucune donnée perdue. Une COPIE : ni anomalie, ni donnée comptée (ses lignes sont comptées dans le suivant).
#: Aucun manifeste n'est fabriqué ; la preuve dit où est la copie.
COPIE_EN_TETE_DU_SUIVANT = "COPIE_EN_TETE_DU_SUIVANT"
STATUTS_SANS_ANOMALIE = frozenset({OK, COPIE_EN_TETE_DU_SUIVANT})
_SQL_SANS_ANOMALIE = "('OK','COPIE_EN_TETE_DU_SUIVANT')"
_PREDICAT_SQL_ANOMALIES = "present=1 AND COALESCE(statut, '') NOT IN " + _SQL_SANS_ANOMALIE
TICK_RECORD_SCHEMA = "hypersmart.tick.v1"
VALIDATION_MAX_S = 2.0
#: 8/12/2026 — version des règles de vérification d'un morceau (`verifier_shard`, `_sha256_et_stats_ticks`).
#: Un verdict d'invalidité n'est réutilisé que s'il a été rendu avec CES règles : changer une règle = changer cette
#: valeur, et tous les morceaux invalides sont relus. Mesuré : 298 247 morceaux invalides relus à chaque passe.
REGLES_VERIFICATION = "2026-12-09.1"   # .2 : manifeste sous-compté (reprise) ; 09.1 : état désynchronisé à heure nulle
#: 8/12/2026 — marque laissée sur un morceau accepté au schéma de REPRISE PROUVÉ (compte et bornes MESURÉS, manifeste
#: jamais réécrit). Mesuré : 33 553 morceaux refusés, 600 sur 600 de ce schéma, empreinte SHA-256 conforme, lignes de
#: tête présentes dans aucun autre morceau (150 sur 150).
MANIFESTE_SOUS_COMPTE = "manifeste_sous_compte_reprise_fichier_en_cours:compte_et_bornes_mesures"
#: 9/12/2026 — marque laissée sur un morceau dont des lignes « carnet désynchronisé » portaient ``received_ts_ms`` = 0
#: (``envelope_from_snapshot`` datait l'enregistrement avec l'heure du CARNET, remise à 0 par la désynchronisation ;
#: corrigé dans le collecteur). Leur heure est celle du message reçu, écrite DANS la ligne
#: (``raw_payload._alina_transport.receive_wall_ts_ms``) : rattrapée, jamais inventée. Mesuré : 264 687 morceaux refusés
#: (3,08 Go) ; 1 923 tirés au hasard sur 3 plateformes = 1 923 de ce schéma, empreinte SHA-256 conforme.
DESYNC_HEURE_DU_MESSAGE = "etat_desynchronise_sans_heure_de_carnet:heure_du_message_mesuree"
_QUALITES_SANS_CARNET = frozenset({"DESYNC", "UNMEASURABLE"})
#: Verdicts déterministes : même fichier + même manifeste + mêmes règles = même verdict.
VERDICTS_IMMUABLES = frozenset({"PAYLOAD_INVALID", "METADATA_INVALID"})

#: 7/12/2026 (« certification aussi » ultra rapide) : chaque ligne de chaque morceau était validée avec ``json.loads``
#: (étape 3/3 du Certificateur : des heures à 100 % d'un cœur). Le lecteur rapide d'abord, la lecture standard pour ce
#: qu'il refuse : exactement les mêmes lignes acceptées ou refusées. Absent = comportement d'avant.
try:                                   # pragma: no cover - dépend de l'environnement
    import orjson as _orjson
except ImportError:                    # pragma: no cover
    _orjson = None


def _charger_ligne(ligne: bytes) -> Any:
    """Comme ``json.loads`` : même résultat, mêmes refus (``ValueError``), plus vite."""
    if _orjson is not None:
        try:
            return _orjson.loads(ligne)
        except ValueError:
            pass
    return json.loads(ligne)


def _heure_du_message_desync(evenement: dict[str, Any]) -> int | None:
    """L'heure de réception du message qui a déclenché un état « carnet désynchronisé » SANS carnet, ou None.
    Rien d'autre n'est rattrapé : un carnet présent, une autre qualité, un autre canal ou une heure absente = refus."""
    resume = evenement.get("parsed_summary")
    if (evenement.get("channel") != "native_market" or not isinstance(resume, dict)
            or resume.get("quality") not in _QUALITES_SANS_CARNET or resume.get("bids") or resume.get("asks")):
        return None
    brut = evenement.get("raw_payload")
    if isinstance(brut, str):
        try:
            brut = _charger_ligne(brut.encode("utf-8"))
        except ValueError:
            return None
    transport = brut.get("_alina_transport") if isinstance(brut, dict) else None
    heure = transport.get("receive_wall_ts_ms") if isinstance(transport, dict) else None
    return heure if type(heure) is int and heure > 0 else None


def _connexion(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    cnx = sqlite3.connect(path, timeout=ATTENTE_VERROU_S)
    cnx.execute("PRAGMA journal_mode=WAL")
    cnx.execute(
        "CREATE TABLE IF NOT EXISTS shards (chemin TEXT PRIMARY KEY, source TEXT, canal TEXT, "
        "octets INTEGER, mtime_ns INTEGER, sha256 TEXT, evenements INTEGER, premier_ms INTEGER, "
        "dernier_ms INTEGER, statut TEXT, integrite_sha256 TEXT, integrite_taille TEXT, "
        "sha256_actuel TEXT, metadata_issues_json TEXT, present INTEGER NOT NULL DEFAULT 1, "
        "disparu_ms INTEGER, disparu_reason TEXT, empreinte_shard TEXT, empreinte_manifeste TEXT, "
        "sha256_manifeste TEXT)"
    )
    colonnes_shards = {ligne[1] for ligne in cnx.execute("PRAGMA table_info(shards)")}
    for nom, type_sql in (
        ("integrite_sha256", "TEXT"), ("integrite_taille", "TEXT"),
        ("sha256_actuel", "TEXT"), ("metadata_issues_json", "TEXT"),
        ("present", "INTEGER NOT NULL DEFAULT 1"), ("disparu_ms", "INTEGER"),
        ("disparu_reason", "TEXT"), ("empreinte_shard", "TEXT"), ("empreinte_manifeste", "TEXT"),
        ("sha256_manifeste", "TEXT"), ("regles_verification", "TEXT"),
    ):
        if nom not in colonnes_shards:
            cnx.execute(f"ALTER TABLE shards ADD COLUMN {nom} {type_sql}")
    cnx.execute(
        "CREATE TABLE IF NOT EXISTS dossiers (chemin TEXT PRIMARY KEY, manifeste_mtime_ns INTEGER, "
        "manifeste_octets INTEGER, complet INTEGER)"
    )
    # L'inventaire physique a sa propre preuve : une erreur de parcours ne doit jamais
    # être confondue avec un dossier vide ni effacer la dernière preuve réussie.
    cnx.execute(
        "CREATE TABLE IF NOT EXISTS dossiers_scan (chemin TEXT PRIMARY KEY, "
        "derniere_tentative_ms INTEGER NOT NULL, derniere_preuve_ms INTEGER, "
        "erreur_code TEXT, erreur_phase TEXT, erreur_type TEXT, erreur_errno INTEGER, erreurs_json TEXT)"
    )
    # Une génération n'est réutilisable qu'après un parcours physique complet, sans erreur,
    # avec concordance exacte entre manifeste et fichiers observés.
    cnx.execute(
        "CREATE TABLE IF NOT EXISTS generations (chemin TEXT PRIMARY KEY, manifeste_sha256 TEXT NOT NULL, "
        "repertoire_fingerprint TEXT NOT NULL, inventaire_sha256 TEXT NOT NULL, "
        "regles_verification TEXT NOT NULL DEFAULT '', preuve_ms INTEGER NOT NULL)"
    )
    colonnes_generations = {ligne[1] for ligne in cnx.execute("PRAGMA table_info(generations)")}
    if "regles_verification" not in colonnes_generations:
        # Une génération attestée sous d'anciennes règles ne peut pas autoriser le raccourci.
        # La valeur vide invalide ces anciennes lignes sans les supprimer ni réécrire l'historique.
        cnx.execute("ALTER TABLE generations ADD COLUMN regles_verification TEXT NOT NULL DEFAULT ''")
    cnx.execute("CREATE INDEX IF NOT EXISTS shards_flux ON shards (source, canal)")
    index_anomalies = cnx.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND name='shards_anomalies'"
    ).fetchone()
    definition_index_anomalies = (
        "CREATE INDEX shards_anomalies ON shards (chemin) WHERE " + _PREDICAT_SQL_ANOMALIES
    )
    if index_anomalies and " ".join(index_anomalies[0].lower().split()) != " ".join(
        definition_index_anomalies.lower().split()
    ):
        # Migration d'index seulement : le prédicat précédent ne couvrait pas exactement le
        # filtre du bilan et SQLite balayait toute la clé primaire pour afficher les anomalies.
        cnx.execute("DROP INDEX shards_anomalies")
    cnx.execute(definition_index_anomalies.replace("CREATE INDEX ", "CREATE INDEX IF NOT EXISTS ", 1))
    cnx.execute("CREATE INDEX IF NOT EXISTS shards_absents_stock "
                "ON shards (octets) WHERE present=0")
    return cnx


def _ecrire_index(root: Path, resume: dict[str, Any]) -> None:
    index = root / INDEX
    index.parent.mkdir(parents=True, exist_ok=True)
    tmp = index.with_suffix(".json.partial")
    contenu = json.dumps(resume, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    resume["generation_sha256"] = hashlib.sha256(contenu).hexdigest()
    octets = json.dumps(resume, ensure_ascii=False, indent=1).encode("utf-8")
    with tmp.open("wb") as handle:
        handle.write(octets)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, index)


def _marquer_index_verification_en_cours(root: Path, maintenant_ms: int) -> int | None:
    """Retire immédiatement l'ancien feu vert pendant une nouvelle vérification.

    L'index de la passe précédente reste utile comme dernier état connu, mais ne peut pas
    continuer à annoncer une couverture actuelle si le processus s'interrompt au milieu.
    """
    chemin = root / INDEX
    try:
        precedent = json.loads(chemin.read_text(encoding="utf-8"))
    except FileNotFoundError:
        precedent = {
            "schema": SCHEMA_INDEX, "present": True, "mode": "VERIFIE_ET_REFERENCE_EN_PLACE",
            "shards_controles": 0, "shards_verifies": 0, "octets_verifies": 0,
            "octets_controles": 0, "anomalies": 0, "controles_ce_passage": 0,
            "verifies_ce_passage": 0, "anomalies_ce_passage": 0,
            "shards_historique_absents": 0, "octets_historique_absents": 0,
            "rubans_en_cours": 0, "octets_en_cours": 0, "par_flux": [],
            "liste_anomalies": [], "erreurs_inventaire": [],
            "read_only": True, "real_execution": False,
        }
    if not isinstance(precedent, dict) or precedent.get("schema") != SCHEMA_INDEX:
        raise ValueError("l'index ticks existant est invalide ou d'un schéma inconnu; préservé sans écriture")
    precedent.pop("generation_sha256", None)
    derniere_preuve = precedent.get("derniere_preuve_ms")
    if derniere_preuve is None and precedent.get("complet") is True:
        derniere_preuve = precedent.get("genere_ms")
    precedent["derniere_preuve_ms"] = derniere_preuve
    precedent.update({
        "genere_ms": maintenant_ms,
        "etat_scan": "EN_COURS",
        "scan_en_cours": True,
        "dossiers_restants": max(1, precedent.get("dossiers_restants", 0)
                                  if type(precedent.get("dossiers_restants", 0)) is int else 1),
        "dossiers_restants_exact": False,
        "complet": False,
    })
    _ecrire_index(root, precedent)
    return derniere_preuve if type(derniere_preuve) is int else None


@contextmanager
def _verrou_passage(etat_path: Path):
    """Exclusion mutuelle du passage complet, interprocessus et intraprocessus."""
    chemin = str(etat_path.resolve())
    with _VERROUS_THREADS_GUARD:
        verrou_thread = _VERROUS_THREADS.setdefault(chemin, threading.Lock())
    attente = max(0.0, float(ATTENTE_VERROU_S))
    if not verrou_thread.acquire(timeout=attente):
        raise VerificationEnCours("une autre vérification du magasin de ticks est en cours")

    fichier = None
    verrou_os_acquis = False
    try:
        chemin_verrou = etat_path.with_suffix(etat_path.suffix + ".lock")
        chemin_verrou.parent.mkdir(parents=True, exist_ok=True)
        fichier = chemin_verrou.open("a+b")
        fichier.seek(0, os.SEEK_END)
        if fichier.tell() == 0:
            fichier.write(b"\0")
            fichier.flush()
        limite = time.monotonic() + attente
        while not verrou_os_acquis:
            try:
                fichier.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(fichier.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fichier.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                verrou_os_acquis = True
            except OSError as exc:
                if time.monotonic() >= limite:
                    raise VerificationEnCours(
                        "une autre vérification du magasin de ticks est en cours"
                    ) from exc
                time.sleep(min(0.05, max(0.001, limite - time.monotonic())))
        yield
    finally:
        if fichier is not None:
            if verrou_os_acquis:
                try:
                    fichier.seek(0)
                    if os.name == "nt":
                        import msvcrt

                        msvcrt.locking(fichier.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fichier.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            fichier.close()
        verrou_thread.release()


def _absents_en_ligne(root: Path, cnx: sqlite3.Connection) -> dict[str, Any]:
    """Tache H : parmi les shards sortis du disque (present=0, verdict OK), ceux en ligne avec le meme SHA.

    Rien (dict vide, rapport identique a l'ancien) quand aucun index en ligne n'existe.
    """
    if not any((root / i).is_file() for i in (INDEX_GENERAL, INDEX_TICKS)):
        return {}
    if VueEnLigne is None:
        return {"shards_en_ligne": 0, "octets_en_ligne": 0,
                "index_en_ligne_indisponible": "MODULE_PRESENCE_EN_LIGNE_ABSENT"}
    vue = VueEnLigne(root)
    n = o = 0
    for chemin, sha, octets in cnx.execute(
        "SELECT chemin, sha256, octets FROM shards WHERE present=0 AND statut='OK' ORDER BY chemin"
    ):
        if vue.compte(chemin, sha256=sha, octets=octets):
            n += 1
            o += octets
    return {"shards_en_ligne": n, "octets_en_ligne": o, **vue.champs_raison()}


def _resume_store_absent(root: Path) -> dict[str, Any]:
    """Retire un ancien stock absent des compteurs courants tout en gardant son historique."""
    etat_path = root / ETAT
    if not etat_path.is_file():
        return {"present": False}
    cnx = _connexion(etat_path)
    maintenant_ms = int(time.time() * 1000)
    cnx.execute(
        "UPDATE shards SET present=0,disparu_ms=?,disparu_reason='STORE_ROOT_MISSING' WHERE present=1",
        (maintenant_ms,),
    )
    cnx.execute(
        "INSERT INTO dossiers_scan VALUES (?,?,?,NULL,NULL,NULL,NULL,NULL) "
        "ON CONFLICT(chemin) DO UPDATE SET derniere_tentative_ms=excluded.derniere_tentative_ms, "
        "derniere_preuve_ms=excluded.derniere_preuve_ms, erreur_code=NULL, erreur_phase=NULL, "
        "erreur_type=NULL, erreur_errno=NULL, erreurs_json=NULL",
        (STORE.as_posix(), maintenant_ms, maintenant_ms),
    )
    total = cnx.execute(
        "SELECT SUM(present=1), SUM(present=1 AND statut='OK'), "
        "SUM(CASE WHEN present=1 AND statut='OK' THEN octets ELSE 0 END), "
        "SUM(CASE WHEN present=1 THEN octets ELSE 0 END), "
        "SUM(present=1 AND statut NOT IN " + _SQL_SANS_ANOMALIE + "), SUM(present=0), "
        "SUM(CASE WHEN present=0 THEN octets ELSE 0 END) FROM shards"
    ).fetchone()
    en_ligne = _absents_en_ligne(root, cnx)  # tache H
    cnx.commit()
    cnx.close()
    resume = {
        "schema": SCHEMA_INDEX, "present": False, "genere_ms": maintenant_ms,
        "mode": "VERIFIE_ET_REFERENCE_EN_PLACE", "shards_controles": total[0] or 0,
        "shards_verifies": total[1] or 0, "octets_verifies": total[2] or 0,
        "octets_controles": total[3] or 0, "anomalies": total[4] or 0,
        "controles_ce_passage": 0, "verifies_ce_passage": 0, "anomalies_ce_passage": 0,
        "shards_historique_absents": (total[5] or 0) - en_ligne.get("shards_en_ligne", 0),
        "octets_historique_absents": (total[6] or 0) - en_ligne.get("octets_en_ligne", 0),
        **en_ligne,
        "dossiers_restants": 1, "dossiers_restants_exact": True, "complet": False,
        "scan_en_cours": False, "etat_scan": "INCOMPLET", "rubans_en_cours": 0,
        "octets_en_cours": 0, "par_flux": [], "liste_anomalies": [],
        "erreurs_inventaire": [{"chemin": STORE.as_posix(), "phase": "store_stat",
                                 "code": "STORE_ROOT_MISSING", "derniere_preuve_ms": maintenant_ms}],
        "read_only": True, "real_execution": False,
    }
    _ecrire_index(root, resume)
    return resume


class _LecteurHachant:
    """Transmet le flux compressé au décodeur tout en hachant exactement ses octets."""

    def __init__(self, source, digest, mesures: dict[str, Any] | None = None):
        self._source = source
        self._digest = digest
        self._mesures = mesures

    def read(self, taille: int = -1) -> bytes:
        debut = time.perf_counter()
        bloc = self._source.read(taille)
        lecture_s = time.perf_counter() - debut
        debut_sha = time.perf_counter()
        self._digest.update(bloc)
        sha_s = time.perf_counter() - debut_sha
        if self._mesures is not None:
            self._mesures["octets_lus_sha_ce_passage"] += len(bloc)
            self._mesures["lecture_compressee_s"] += lecture_s
            self._mesures["sha256_s"] += sha_s
        return bloc


def _sha256_et_stats_ticks(
    shard: Path, mesures: dict[str, Any] | None = None, *, bornes: tuple[int, int] | None = None,
    compteurs: dict[str, int] | None = None, queue: int | None = None,
) -> tuple[str, int, int | None, int | None]:
    """Valide le JSONL métier et calcule les compteurs lors de l'unique lecture gzip. Avec ``bornes`` (les bornes de
    réception DÉCLARÉES par le manifeste), ``compteurs`` reçoit le nombre de lignes avant, dans et après elles.

    9/12/2026 — avec ``compteurs`` seulement (``verifier_shard``, qui exige ensuite la preuve complète) : une ligne
    « carnet désynchronisé » à heure nulle compte à l'heure de son message (``desync_heure_du_message``) ; avec
    ``queue`` (le compte DÉCLARÉ), ``queue_min``/``queue_max`` = heures BRUTES des ``queue`` dernières lignes."""
    if compteurs is not None:
        compteurs.update(avant_bornes=0, dans_bornes=0, apres_bornes=0, desync_heure_du_message=0)
    derniers: deque[int] | None = (
        deque(maxlen=queue) if compteurs is not None and type(queue) is int and queue > 0 else None)
    digest = hashlib.sha256()
    nombre = 0
    premier: int | None = None
    dernier: int | None = None
    mesures_locales = {
        "octets_lus_sha_ce_passage": 0,
        "lecture_compressee_s": 0.0,
        "sha256_s": 0.0,
    } if mesures is not None else None
    debut_traitement = time.perf_counter()
    try:
        with shard.open("rb") as source:
            lecteur = _LecteurHachant(source, digest, mesures_locales)
            with gzip.GzipFile(fileobj=lecteur, mode="rb") as contenu:  # zstd-ok: magasin des collecteurs (market_ticks), vérifié en place, jamais converti
                for numero, ligne in enumerate(contenu, 1):
                    if not ligne.endswith(b"\n"):
                        raise ValueError(f"ligne JSONL sans terminateur à la ligne {numero}")
                    evenement = _charger_ligne(ligne)
                    if not isinstance(evenement, dict) or evenement.get("schema_version") != TICK_RECORD_SCHEMA:
                        raise ValueError(f"événement ticks invalide à la ligne {numero}")
                    recu = evenement.get("received_ts_ms")
                    brut_recu = recu
                    if type(recu) is int and recu == 0 and compteurs is not None:
                        heure = _heure_du_message_desync(evenement)
                        if heure is not None:
                            compteurs["desync_heure_du_message"] += 1
                            recu = heure
                    if type(recu) is not int or recu <= 0:
                        raise ValueError(f"timestamp received_ts_ms invalide à la ligne {numero}")
                    if derniers is not None:
                        derniers.append(brut_recu)
                    nombre += 1
                    premier = recu if premier is None else min(premier, recu)
                    dernier = recu if dernier is None else max(dernier, recu)
                    if bornes is not None and compteurs is not None:
                        compteurs["avant_bornes" if brut_recu < bornes[0] else
                                  "apres_bornes" if brut_recu > bornes[1] else "dans_bornes"] += 1
            if derniers:
                compteurs["queue_min"], compteurs["queue_max"] = min(derniers), max(derniers)
    finally:
        if mesures is not None:
            total_s = time.perf_counter() - debut_traitement
            mesures["octets_lus_sha_ce_passage"] += mesures_locales["octets_lus_sha_ce_passage"]
            mesures["lecture_compressee_s"] += mesures_locales["lecture_compressee_s"]
            mesures["sha256_s"] += mesures_locales["sha256_s"]
            mesures["decompression_validation_s"] += max(
                0.0, total_s - mesures_locales["lecture_compressee_s"] - mesures_locales["sha256_s"]
            )
    return digest.hexdigest(), nombre, premier, dernier


def _est_reparse(snapshot: os.stat_result) -> bool:
    """Détecte aussi les junctions Windows, qui ne sont pas toujours des liens POSIX."""
    return stat.S_ISLNK(snapshot.st_mode) or bool(
        getattr(snapshot, "st_file_attributes", 0) & 0x400  # FILE_ATTRIBUTE_REPARSE_POINT
    )


def _stat_fichier_regulier_sans_lien(path: Path) -> os.stat_result:
    """Refuse les chemins indirects avant toute lecture de donnée certifiée."""
    snapshot = path.stat(follow_symlinks=False)
    if _est_reparse(snapshot) or not stat.S_ISREG(snapshot.st_mode):
        raise OSError(f"fichier absent, non régulier ou point de réanalyse : {path}")
    return snapshot


def _windows_change_time(path: Path, *, directory: bool) -> int | None:
    """ChangeTime NTFS (100 ns), distinct de CreationTime/mtime sous Windows Python."""
    import ctypes
    from ctypes import wintypes

    api = getattr(_windows_change_time, "_api", None)
    if api is None:
        class FileBasicInfo(ctypes.Structure):
            _fields_ = [
                ("CreationTime", ctypes.c_longlong), ("LastAccessTime", ctypes.c_longlong),
                ("LastWriteTime", ctypes.c_longlong), ("ChangeTime", ctypes.c_longlong),
                ("FileAttributes", wintypes.DWORD),
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.GetFileInformationByHandleEx.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ]
        kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        api = (kernel, FileBasicInfo)
        _windows_change_time._api = api

    kernel, file_basic_info = api
    flags = 0x02000000 if directory else 0  # FILE_FLAG_BACKUP_SEMANTICS
    handle = kernel.CreateFileW(str(path), 0x80, 0x1 | 0x2 | 0x4, None, 3, flags, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return None
    try:
        info = file_basic_info()
        if not kernel.GetFileInformationByHandleEx(handle, 0, ctypes.byref(info), ctypes.sizeof(info)):
            return None
        return int(info.ChangeTime)
    finally:
        kernel.CloseHandle(handle)


def _empreinte_fichier(path: Path, *, directory: bool = False) -> str | None:
    """Identité + génération de changement, sans confondre mtime et immutabilité.

    NTFS expose ChangeTime via FILE_BASIC_INFO (Python st_ctime est la création sous Windows).
    Sur POSIX, ctime_ns joue le rôle de temps de changement. Si l'OS ne peut pas fournir cette
    preuve, le retour None force le rejeu du SHA au lieu d'autoriser un raccourci.
    """
    try:
        snapshot = path.stat(follow_symlinks=False)
        if _est_reparse(snapshot):
            return None
        change_ns = (
            _windows_change_time(path, directory=directory)
            if os.name == "nt" else getattr(snapshot, "st_ctime_ns", None)
        )
    except OSError:
        return None
    if change_ns is None:
        return None
    return json.dumps(
        [snapshot.st_dev, snapshot.st_ino, snapshot.st_size, snapshot.st_mtime_ns, int(change_ns)],
        separators=(",", ":"),
    )


def _snapshot_repertoire_ntfs(
    path: Path,
) -> tuple[dict[str, tuple[bool, bool, str | None, int, int]], str | None, bool] | None:
    """Énumération NTFS en bloc: nom, type, FileId, taille, LastWrite et ChangeTime."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    api = getattr(_snapshot_repertoire_ntfs, "_api", None)
    if api is None:
        class FileIdBothDirInfo(ctypes.Structure):
            _fields_ = [
                ("NextEntryOffset", wintypes.DWORD), ("FileIndex", wintypes.DWORD),
                ("CreationTime", ctypes.c_longlong), ("LastAccessTime", ctypes.c_longlong),
                ("LastWriteTime", ctypes.c_longlong), ("ChangeTime", ctypes.c_longlong),
                ("EndOfFile", ctypes.c_longlong), ("AllocationSize", ctypes.c_longlong),
                ("FileAttributes", wintypes.DWORD), ("FileNameLength", wintypes.DWORD),
                ("EaSize", wintypes.DWORD), ("ShortNameLength", ctypes.c_byte),
                # 10/12/2026 : NON signé, comme st_ino d'os.stat ; signé, un identifiant >= 2**63 différait de 2**64 et
                # le fichier intact passait pour « changé pendant la lecture » à chaque passage
                ("ShortName", wintypes.WCHAR * 12), ("FileId", ctypes.c_ulonglong),
                ("FileName", wintypes.WCHAR * 1),
            ]

        class FileBasicInfo(ctypes.Structure):
            _fields_ = [
                ("CreationTime", ctypes.c_longlong), ("LastAccessTime", ctypes.c_longlong),
                ("LastWriteTime", ctypes.c_longlong), ("ChangeTime", ctypes.c_longlong),
                ("FileAttributes", wintypes.DWORD),
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.GetFileInformationByHandleEx.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ]
        kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        api = (kernel, FileIdBothDirInfo, FileBasicInfo)
        _snapshot_repertoire_ntfs._api = api

    kernel, file_id_dir_info, file_basic_info = api
    try:
        st_dir = path.stat(follow_symlinks=False)
        if _est_reparse(st_dir) or not stat.S_ISDIR(st_dir.st_mode):
            return None
    except OSError:
        return None
    flags = 0x02000000 | 0x00200000  # BACKUP_SEMANTICS | OPEN_REPARSE_POINT
    handle = kernel.CreateFileW(str(path), 0x1, 0x1 | 0x2 | 0x4, None, 3, flags, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return None
    try:
        basic_before = file_basic_info()
        if not kernel.GetFileInformationByHandleEx(
            handle, 0, ctypes.byref(basic_before), ctypes.sizeof(basic_before)
        ):
            return None
        buffer = getattr(_SNAPSHOT_BUFFER, "buffer", None)
        if buffer is None:
            buffer = ctypes.create_string_buffer(1 << 20)  # 1 MiB par thread, réutilisé entre dossiers
            _SNAPSHOT_BUFFER.buffer = buffer
        entries: dict[str, tuple[bool, bool, str | None, int, int]] = {}
        file_id_directory: int | None = None
        information_class = 11  # FileIdBothDirectoryRestartInfo
        while True:
            if not kernel.GetFileInformationByHandleEx(
                handle, information_class, buffer, len(buffer)
            ):
                error = ctypes.get_last_error()
                if error == 18:  # ERROR_NO_MORE_FILES
                    break
                return None  # fallback portable, y compris si un dossier dépasse la borne
            information_class = 10  # FileIdBothDirectoryInfo, page suivante
            offset = 0
            while True:
                item = file_id_dir_info.from_buffer(buffer, offset)
                nom = ctypes.wstring_at(
                    ctypes.addressof(buffer) + offset + file_id_dir_info.FileName.offset,
                    item.FileNameLength // 2,
                )
                attrs = int(item.FileAttributes)
                is_directory = bool(attrs & 0x10)
                is_reparse = bool(attrs & 0x400)
                fingerprint = None if is_directory or is_reparse else json.dumps(
                    [st_dir.st_dev, int(item.FileId), int(item.EndOfFile),
                     (int(item.LastWriteTime) - 116444736000000000) * 100, int(item.ChangeTime)],
                    separators=(",", ":"),
                )
                mtime_ns = (int(item.LastWriteTime) - 116444736000000000) * 100
                if nom == ".":
                    file_id_directory = int(item.FileId)
                elif nom != "..":
                    entries[nom] = (is_directory, is_reparse, fingerprint, int(item.EndOfFile), mtime_ns)
                if item.NextEntryOffset == 0:
                    break
                offset += item.NextEntryOffset
        basic_after = file_basic_info()
        if not kernel.GetFileInformationByHandleEx(
            handle, 0, ctypes.byref(basic_after), ctypes.sizeof(basic_after)
        ):
            return None
        if file_id_directory is None:
            return None
        # 10/12/2026 : PAS la taille du dossier. NTFS la tient en retard (AAOIUSDT/shards : 0 puis 12 845 056 entre deux
        # listages à 1 s d'écart, rien n'écrivant) : « changé pendant le parcours » à chaque passe. Un ajout, un retrait
        # ou un renommage change l'heure d'écriture ET l'heure de changement du dossier ; chaque entrée est en plus
        # comparée une à une (empreinte par fichier).
        mtime_dir = int(st_dir.st_mtime_ns)
        dir_before = json.dumps(
            [st_dir.st_dev, file_id_directory, mtime_dir, int(basic_before.ChangeTime)],
            separators=(",", ":"),
        )
        dir_after = json.dumps(
            [st_dir.st_dev, file_id_directory, mtime_dir, int(basic_after.ChangeTime)],
            separators=(",", ":"),
        )
        return entries, dir_after, dir_before == dir_after
    finally:
        kernel.CloseHandle(handle)


def verifier_shard(
    shard: Path, *, empreinte_shard_pre: str | None = None,
    empreinte_manifeste_pre: str | None = None,
    verifier_stabilite: bool = True,
    mesures: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Statut d'un shard immuable face à son manifeste. Ne lève jamais : tout défaut est un statut."""
    manifeste = shard.with_name(shard.name + ".manifest.json")
    try:
        _stat_fichier_regulier_sans_lien(manifeste)
        manifeste_avant = empreinte_manifeste_pre if empreinte_manifeste_pre is not None else _empreinte_fichier(manifeste)
        contenu_manifeste = manifeste.read_bytes()
        meta = json.loads(contenu_manifeste.decode("utf-8"))
        if not isinstance(meta, dict):
            return MANIFESTE_ILLISIBLE, {}
    except FileNotFoundError:
        copie = _copie_en_tete_du_suivant(shard)
        return (COPIE_EN_TETE_DU_SUIVANT, copie) if copie is not None else (MANIFESTE_ABSENT, {})
    except (OSError, ValueError):
        return MANIFESTE_ILLISIBLE, {"metadata_issues": ["manifest_not_readable_regular_file"]}
    expected_sha = meta.get("sha256")
    sha_format_ok = isinstance(expected_sha, str) and re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha) is not None
    event_count = meta.get("event_count")
    first_ms = meta.get("first_received_ts_ms")
    last_ms = meta.get("last_received_ts_ms")
    expected_bytes = meta.get("bytes")
    issues: list[str] = []
    if meta.get("schema_version") != "alina.tick_shard_manifest.v2":
        issues.append("schema_version_invalid")
    if meta.get("file_name") != shard.name:
        issues.append("file_name_mismatch")
    if not isinstance(meta.get("stream_name"), str) or not meta["stream_name"].strip():
        issues.append("stream_name_missing")
    if type(expected_bytes) is not int or expected_bytes <= 0:
        issues.append("bytes_invalid")
    if type(event_count) is not int or event_count < 0:
        issues.append("event_count_negative" if type(event_count) is int else "event_count_invalid")
    if event_count == 0:
        if first_ms is not None or last_ms is not None:
            issues.append("empty_received_bounds_must_be_null")
    else:
        if type(first_ms) is not int or first_ms <= 0:
            issues.append("first_received_ts_ms_invalid")
        if type(last_ms) is not int or last_ms <= 0:
            issues.append("last_received_ts_ms_invalid")
    if type(first_ms) is int and type(last_ms) is int and first_ms > last_ms:
        issues.append("received_time_inverted")
    if meta.get("read_only") is not True:
        issues.append("read_only_not_true")
    if meta.get("real_execution") is not False:
        issues.append("real_execution_not_false")
    if not sha_format_ok:
        issues.append("sha256_invalid")

    infos: dict[str, Any] = {
        "sha256": expected_sha if isinstance(expected_sha, str) else None,
        "sha256_actuel": None,
        "evenements": event_count if type(event_count) is int else None,
        "premier_ms": first_ms if type(first_ms) is int else None,
        "dernier_ms": last_ms if type(last_ms) is int else None,
        "integrite_sha256": "INCONNU",
        "integrite_taille": "INCONNU",
        "metadata_issues": issues,
        "empreinte_shard": None,
        "empreinte_manifeste": None,
        "sha256_manifeste": hashlib.sha256(contenu_manifeste).hexdigest(),
    }
    try:
        shard_stat = _stat_fichier_regulier_sans_lien(shard)
        taille = shard_stat.st_size
        shard_avant = empreinte_shard_pre or _empreinte_fichier(shard)
        if type(expected_bytes) is int:
            infos["integrite_taille"] = "OK" if expected_bytes == taille else "DIFFERENT"
            if expected_bytes != taille:
                return TAILLE_DIFFERENTE, infos
        compteurs: dict[str, int] = {}
        bornes = (first_ms, last_ms) if type(first_ms) is int and type(last_ms) is int else None
        actual_sha, actual_count, actual_first, actual_last = _sha256_et_stats_ticks(
            shard, mesures, bornes=bornes, compteurs=compteurs,
            queue=event_count if type(event_count) is int else None)
        manifeste_relu = manifeste.read_bytes()
        shard_apres = _empreinte_fichier(shard) if verifier_stabilite else shard_avant
        manifeste_apres = _empreinte_fichier(manifeste) if verifier_stabilite else manifeste_avant
        infos["sha256_actuel"] = actual_sha
        infos["evenements_lus"] = actual_count
        infos["premier_ms_lu"] = actual_first
        infos["dernier_ms_lu"] = actual_last
        infos["empreinte_shard"] = shard_apres if shard_avant == shard_apres else None
        infos["empreinte_manifeste"] = (
            manifeste_apres if manifeste_avant is not None and manifeste_avant == manifeste_apres else None
        )
        if sha_format_ok:
            infos["integrite_sha256"] = "OK" if actual_sha == expected_sha.lower() else "DIFFERENT"
    except (gzip.BadGzipFile, EOFError, UnicodeError, ValueError, zlib.error) as exc:
        infos["metadata_issues"].append(f"payload_invalid:{type(exc).__name__}")
        return PAYLOAD_INVALID, infos
    except OSError:
        return MANIFESTE_ILLISIBLE, infos
    if hashlib.sha256(manifeste_relu).hexdigest() != infos["sha256_manifeste"] or (
        manifeste_avant is not None and manifeste_apres is not None and manifeste_avant != manifeste_apres
    ):
        infos["metadata_issues"].append("manifest_changed_during_read")
        return MANIFESTE_ILLISIBLE, infos
    if shard_avant is not None and shard_apres is not None and shard_avant != shard_apres:
        infos["metadata_issues"].append("shard_changed_during_read")
        return SHA_CHANGED_DURING_READ, infos
    if infos["integrite_taille"] == "DIFFERENT":
        return TAILLE_DIFFERENTE, infos
    if infos["integrite_sha256"] == "DIFFERENT":
        return SHA_DIFFERENT, infos
    if not sha_format_ok:
        return MANIFESTE_ILLISIBLE, infos
    if type(event_count) is int and event_count >= 0 and actual_count != event_count:
        infos["metadata_issues"].append("event_count_mismatch")
    if actual_count == 0:
        if first_ms is not None or last_ms is not None:
            infos["metadata_issues"].append("empty_received_bounds_mismatch")
    elif actual_first != first_ms or actual_last != last_ms:
        infos["metadata_issues"].append("received_bounds_mismatch")
    if compteurs.get("desync_heure_du_message"):
        # 9/12/2026 — états « carnet désynchronisé » à heure nulle (voir ``DESYNC_HEURE_DU_MESSAGE``). Accepté SEULEMENT
        # si le manifeste décrit EXACTEMENT les ``event_count`` dernières lignes (heures brutes, 0 compris) et que rien
        # d'autre ne cloche ; compte et bornes MESURÉS, marque visible. Sinon : refusé, jamais un autre schéma.
        if _desync_prouve(issues, event_count, first_ms, last_ms, actual_count, compteurs):
            marques = [*issues, DESYNC_HEURE_DU_MESSAGE]
            if event_count < actual_count:
                marques.append(MANIFESTE_SOUS_COMPTE)
            infos["metadata_issues"] = marques
            infos["evenements"], infos["premier_ms"], infos["dernier_ms"] = actual_count, actual_first, actual_last
            return OK, infos
        infos["metadata_issues"].append("desync_heure_nulle_non_prouvee")
        return METADATA_INVALID, infos
    if issues and _reprise_prouvee(issues, event_count, first_ms, last_ms, actual_count, actual_first, actual_last,
                                   compteurs):
        # 8/12/2026 — le SEUL schéma accepté malgré un manifeste faux : un écrivain relancé a repris le fichier en
        # cours (corrigé dans `TickDatasetWriter`). Empreinte conforme (vérifiée plus haut), lignes en trop toutes
        # AVANT les bornes déclarées, lignes dans les bornes = compte déclaré : compte et bornes MESURÉS, marque visible.
        infos["metadata_issues"] = [*issues, MANIFESTE_SOUS_COMPTE]
        infos["evenements"], infos["premier_ms"], infos["dernier_ms"] = actual_count, actual_first, actual_last
        return OK, infos
    if issues:
        return METADATA_INVALID, infos
    return OK, infos


def _reprise_prouvee(issues: list[str], declares: Any, premier: Any, dernier: Any, lus: int, premier_lu: int | None,
                     dernier_lu: int | None, compteurs: dict[str, int]) -> bool:
    """Le manifeste ne déclare que les lignes du dernier processus d'écriture : rien d'autre ne cloche, les lignes en
    plus sont toutes AVANT la première réception déclarée, et celles dans les bornes sont exactement le compte déclaré."""
    return (set(issues) <= {"event_count_mismatch", "received_bounds_mismatch"} and "event_count_mismatch" in issues
            and type(declares) is int and declares > 0 and lus > declares
            and type(premier) is int and type(dernier) is int and premier_lu is not None and premier_lu < premier
            and dernier_lu == dernier and compteurs.get("dans_bornes") == declares
            and compteurs.get("apres_bornes") == 0 and compteurs.get("avant_bornes") == lus - declares)


_NOM_DE_LOT = re.compile(r"ticks\.[^.]+\.(\d+)\.jsonl\.gz")  # zstd-ok: magasin des collecteurs (market_ticks), vérifié en place, jamais converti


def _copie_en_tete_du_suivant(shard: Path) -> dict[str, Any] | None:
    """Voir ``COPIE_EN_TETE_DU_SUIVANT``. None dès que la preuve manque : pas de suivant, suivant sans manifeste ou non
    prouvé, contenu qui n'est pas exactement son début, lot vide ou illisible."""
    nom = _NOM_DE_LOT.fullmatch(shard.name)
    if nom is None:
        return None
    rotation = int(nom.group(1))
    try:
        suivants = []
        with os.scandir(shard.parent) as entrees:
            for entree in entrees:
                autre = _NOM_DE_LOT.fullmatch(entree.name)
                if autre is not None and int(autre.group(1)) > rotation:
                    suivants.append((int(autre.group(1)), entree.name))
        if not suivants:
            return None
        suivant = shard.with_name(min(suivants)[1])
        if not suivant.with_name(suivant.name + ".manifest.json").is_file():
            return None
        if verifier_shard(suivant, verifier_stabilite=False)[0] != OK:
            return None
        brut = shard.read_bytes()
        contenu = gzip.decompress(brut)
        if not contenu or not contenu.endswith(b"\n") or not gzip.decompress(suivant.read_bytes()).startswith(contenu):
            return None
    except (OSError, EOFError, gzip.BadGzipFile, zlib.error):
        return None
    return {"evenements": contenu.count(b"\n"), "sha256_actuel": hashlib.sha256(brut).hexdigest(),
            "integrite_sha256": "INCONNU", "integrite_taille": "INCONNU",
            "metadata_issues": [f"manifeste_absent:copie_exacte_en_tete_de:{suivant.name}"]}


_ECARTS_DESYNC = frozenset({"first_received_ts_ms_invalid", "last_received_ts_ms_invalid", "received_bounds_mismatch",
                            "event_count_mismatch"})


def _desync_prouve(issues: list[str], declares: Any, premier: Any, dernier: Any, lus: int,
                   compteurs: dict[str, int]) -> bool:
    """Le manifeste décrit exactement les ``declares`` dernières lignes (heures brutes, 0 compris), rien d'autre ne
    cloche, et un compte déclaré plus petit que les lignes lues est bien signalé (reprise d'un fichier en cours)."""
    return (compteurs.get("desync_heure_du_message", 0) > 0 and set(issues) <= _ECARTS_DESYNC
            and type(declares) is int and 0 < declares <= lus
            and type(premier) is int and type(dernier) is int
            and compteurs.get("queue_min") == premier and compteurs.get("queue_max") == dernier
            and ("event_count_mismatch" in issues) == (declares < lus))


def _relatif(root: Path, path: Path) -> str:
    return Path(path).resolve().relative_to(root).as_posix()


def _dossiers_instrument(
    store: Path, root: Path, scannes: set[str], erreurs: list[dict[str, Any]],
    mesures: dict[str, Any] | None = None,
):
    """Parcourt l'arborescence sans transformer une erreur I/O en inventaire vide."""

    def sous_dossiers(parent: Path, phase: str, *, priorite_hyperliquid: bool = False):
        debut_decouverte = time.perf_counter()
        relatif = _relatif(root, parent)
        try:
            with os.scandir(parent) as iterator:
                entrees = list(iterator)
        except OSError as exc:
            if mesures is not None:
                mesures["decouverte_repertoires_s"] += time.perf_counter() - debut_decouverte
            erreurs.append({
                "chemin": relatif, "phase": phase, "code": "INVENTORY_UNREADABLE",
                "type": type(exc).__name__, "errno": exc.errno,
            })
            return []

        dossiers = []
        erreur_entree = False
        for entree in entrees:
            try:
                snapshot = entree.stat(follow_symlinks=False)
                if _est_reparse(snapshot):
                    erreur_entree = True
                    erreurs.append({
                        "chemin": _relatif(root, Path(entree.path)), "phase": f"{phase}_entry",
                        "code": "INVENTORY_UNREADABLE", "type": "ReparsePointNotFollowed",
                        "errno": None, "dossier_scan": relatif,
                    })
                elif stat.S_ISDIR(snapshot.st_mode):
                    dossiers.append(entree)
            except OSError as exc:
                erreur_entree = True
                erreurs.append({
                    "chemin": _relatif(root, Path(entree.path)), "phase": f"{phase}_entry",
                    "code": "INVENTORY_UNREADABLE", "type": type(exc).__name__, "errno": exc.errno,
                    "dossier_scan": relatif,
                })
        if not erreur_entree:
            scannes.add(relatif)
        if mesures is not None:
            mesures["decouverte_repertoires_s"] += time.perf_counter() - debut_decouverte
        cle = (lambda e: (not e.name.startswith("hyperliquid"), e.name)) if priorite_hyperliquid else (lambda e: e.name)
        return sorted(dossiers, key=cle)

    sources = sous_dossiers(store, "store_scan", priorite_hyperliquid=True)
    for source in sources:
        canaux = sous_dossiers(Path(source.path), "source_scan")
        for canal in canaux:
            instruments = sous_dossiers(Path(canal.path), "channel_scan")
            for instrument in instruments:
                yield source.name, canal.name, Path(instrument.path)


#: Les shards d'UN dossier, lus par l'index. `LIKE 'dossier/shards/%'` ne peut pas s'en servir
#: (LIKE ignore la casse, l'index non) : il relisait toute la table à chaque dossier — 166 ms sur
#: 581 578 lignes, contre 0,03 ms par plage. Les bornes : `/` (0x2F) puis `0` (0x30), son suivant.
REQUETE_SHARDS_DU_DOSSIER = (
    "SELECT chemin, octets, mtime_ns, statut, empreinte_shard, empreinte_manifeste, regles_verification FROM shards "
    "WHERE chemin >= ? AND chemin < ? AND present = 1"
)


def shards_connus(cnx: sqlite3.Connection, relatif: str) -> dict[str, tuple[int, int, str, str | None, str | None]]:
    """Preuves du dossier : anomalies incluses afin de pouvoir les retenter."""
    return {
        ligne[0]: (ligne[1], ligne[2], ligne[3], ligne[4], ligne[5], ligne[6])
        for ligne in cnx.execute(REQUETE_SHARDS_DU_DOSSIER, (relatif + "/shards/", relatif + "/shards0"))
    }


def _liste_shards_manifestee(meta: Any) -> list[str] | None:
    """Liste de noms unique et confinée au dossier, ou None si le manifeste est impropre."""
    if not isinstance(meta, dict):
        return None
    noms = meta.get("immutable_shards")
    if not isinstance(noms, list) or any(
        not isinstance(nom, str) or not nom.endswith(".jsonl.gz") or Path(nom).name != nom  # zstd-ok: magasin des collecteurs (market_ticks), vérifié en place, jamais converti
        or nom in {".", ".."} for nom in noms
    ):
        return None
    return sorted(noms) if len(set(noms)) == len(noms) else None


def verifier_store(root: Path, *, budget_s: float = 45.0, horloge=time.monotonic,
                   progression: Any = None, intervalle_progression_s: float = 1.0) -> dict[str, Any]:
    """Un passage borné de vérification ; renvoie (et écrit) l'état d'ensemble du magasin.

    Lève ``VerificationEnCours`` si une autre vérification tient la base d'état au-delà de
    ``ATTENTE_VERROU_S`` : ce passage n'a alors rien écrit (ni base, ni index)."""
    root = Path(root).resolve()
    store = root / STORE
    # Fast path sans création d'état au premier lancement. Si une base existe, même le
    # rapprochement « magasin absent » doit tenir le verrou global et ne pas publier en
    # concurrence avec un certificateur qui vient de retrouver/créer le magasin.
    try:
        store.lstat()
    except FileNotFoundError:
        if not (root / ETAT).is_file():
            return {"present": False}
    try:
        with _verrou_passage(root / ETAT):
            try:
                store_stat = store.lstat()
            except FileNotFoundError:
                return _resume_store_absent(root)
            if _est_reparse(store_stat) or not stat.S_ISDIR(store_stat.st_mode):
                raise OSError(
                    f"magasin non parcouru : chemin non répertoire ou point de réanalyse ({STORE.as_posix()})"
                )
            return _verifier(root, store, budget_s, horloge, progression, intervalle_progression_s)
    except sqlite3.OperationalError as exc:
        if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
            raise
        raise VerificationEnCours("une autre vérification du magasin de ticks est en cours") from exc


def _verifier(root: Path, store: Path, budget_s: float, horloge, progression: Any = None,
              intervalle_progression_s: float = 1.0) -> dict[str, Any]:
    debut_passage_ms = int(time.time() * 1000)
    debut_passage_perf = time.perf_counter()
    cnx = _connexion(root / ETAT)
    # Obtenir le verrou d'écriture avant de publier le marqueur. Si une autre écriture
    # SQLite empêche ce passage, l'ancien index reste intact.
    try:
        cnx.execute("BEGIN IMMEDIATE")
        cnx.commit()
        derniere_preuve_precedente_ms = _marquer_index_verification_en_cours(root, debut_passage_ms)
    except BaseException:
        cnx.close()
        raise
    debut = horloge()
    derniere_validation = time.monotonic()
    mesures = {
        "decouverte_repertoires_s": 0.0,
        "lecture_compressee_s": 0.0,
        "sha256_s": 0.0,
        "decompression_validation_s": 0.0,
        "octets_lus_sha_ce_passage": 0,
    }
    controles = verifies = anomalies = 0
    dossiers_incomplets: set[str] = set()
    scannes: set[str] = set()
    erreurs_inventaire: list[dict[str, Any]] = []
    en_cours: dict[tuple[str, str], list[int]] = {}
    epuise = False
    dossiers_vus: set[str] = set()
    dossiers_connus = int(cnx.execute("SELECT COUNT(*) FROM dossiers").fetchone()[0] or 0)

    def _avec_avancement(dossiers: Any) -> Any:
        """7/12/2026 (« L'écran est bug je crois ») : après chaque dossier, l'avancement est donné à ``progression``
        (au plus une fois par ``intervalle_progression_s``) ; sans lui, l'écran restait figé des heures."""
        derniere = 0.0
        for faits, element in enumerate(dossiers, 1):
            yield element
            if progression is not None and time.monotonic() - derniere >= intervalle_progression_s:
                derniere = time.monotonic()
                with suppress(Exception):  # le suivi ne doit jamais interrompre la vérification
                    progression({"ticks_dossiers_faits": faits, "ticks_dossiers_connus": dossiers_connus,
                                 "ticks_controles": controles, "ticks_anomalies": anomalies,
                                 "ticks_dossier": element[2].relative_to(store).as_posix()})

    for source, canal, dossier in _avec_avancement(_dossiers_instrument(
        store, root, scannes, erreurs_inventaire, mesures
    )):
        relatif = dossier.relative_to(root).as_posix()
        dossiers_vus.add(relatif)
        courant = dossier / "ticks.current.jsonl"
        courant_lisible = True
        taille_courant = 0
        try:
            courant_stat = courant.stat(follow_symlinks=False)
            if _est_reparse(courant_stat) or not stat.S_ISREG(courant_stat.st_mode):
                raise OSError("current stream is not a regular file")
            taille_courant = courant_stat.st_size
        except FileNotFoundError:
            taille_courant = 0
        except OSError as exc:
            courant_lisible = False
            erreurs_inventaire.append({
                "chemin": courant.relative_to(root).as_posix(), "phase": "current_stat",
                "code": "INVENTORY_UNREADABLE", "type": type(exc).__name__, "errno": exc.errno,
                "dossier_scan": relatif,
            })
        if taille_courant:
            cumul = en_cours.setdefault((source, canal), [0, 0])
            cumul[0] += 1
            cumul[1] += taille_courant

        connu = cnx.execute(
            "SELECT manifeste_mtime_ns, manifeste_octets, complet FROM dossiers WHERE chemin = ?", (relatif,)
        ).fetchone()
        manifest_path = dossier / "ticks.manifest.json"
        manifest_rel = manifest_path.relative_to(root).as_posix()
        manifeste_absent = False
        manifeste_lisible = False
        manifeste_meta: Any = None
        manifeste_sha256: str | None = None
        empreinte = (connu[0], connu[1]) if connu else (0, 0)
        try:
            st_manifest = manifest_path.stat(follow_symlinks=False)
            if _est_reparse(st_manifest) or not stat.S_ISREG(st_manifest.st_mode):
                raise OSError("manifest is not a regular file")
            empreinte = (st_manifest.st_mtime_ns, st_manifest.st_size)
            brut = manifest_path.read_bytes()
            manifeste_sha256 = hashlib.sha256(brut).hexdigest()
            manifeste_meta = json.loads(brut.decode("utf-8"))
            noms_manifestes = _liste_shards_manifestee(manifeste_meta)
            manifeste_lisible = noms_manifestes is not None
            if not manifeste_lisible:
                erreurs_inventaire.append({
                    "chemin": manifest_rel, "phase": "manifest_parse", "code": "SHARD_INVENTORY_INVALID",
                    "type": "InvalidManifest", "errno": None, "dossier_scan": relatif,
                })
        except FileNotFoundError:
            manifeste_absent = True
            noms_manifestes = None
        except (OSError, UnicodeError, ValueError) as exc:
            noms_manifestes = None
            erreurs_inventaire.append({
                "chemin": manifest_rel, "phase": "manifest_read", "code": "INVENTORY_UNREADABLE",
                "type": type(exc).__name__, "errno": getattr(exc, "errno", None), "dossier_scan": relatif,
            })
        # LE BUDGET SE REGARDE AUSSI ICI (22/11/2026). Il n'était consulté qu'en tombant sur un shard
        # NON vérifié : un dossier actif — manifeste réécrit à chaque rotation, rien de neuf — était
        # relisté sans jamais consulter l'horloge. À l'arrêt des collecteurs : 3 min 29 s pour 45 s.
        if not epuise and horloge() - debut > budget_s:
            epuise = True
        if epuise:
            dossiers_incomplets.add(relatif)
            continue
        shards_dir = dossier / "shards"
        shards_dir_rel = shards_dir.relative_to(root).as_posix()
        shards_dir_usable = True
        try:
            shards_dir_stat = shards_dir.stat(follow_symlinks=False)
            if _est_reparse(shards_dir_stat) or not stat.S_ISDIR(shards_dir_stat.st_mode):
                raise OSError("shards path is not a regular directory")
        except OSError as exc:
            shards_dir_usable = False
            erreurs_inventaire.append({
                "chemin": shards_dir_rel, "phase": "shards_stat", "code": "INVENTORY_UNREADABLE",
                "type": type(exc).__name__, "errno": getattr(exc, "errno", None), "dossier_scan": relatif,
            })
        debut_decouverte = time.perf_counter()
        snapshot_ntfs = _snapshot_repertoire_ntfs(shards_dir) if shards_dir_usable else None
        metadonnees_fichiers: dict[str, tuple[bool, bool, str | None, int, int]] = {}
        snapshot_stable = True
        if snapshot_ntfs is not None:
            metadonnees_fichiers, dir_fp_avant, snapshot_stable = snapshot_ntfs
            scannes.add(shards_dir_rel)
            shards_lisibles = snapshot_stable
            if not snapshot_stable:
                erreurs_inventaire.append({
                    "chemin": shards_dir_rel, "phase": "shards_stability",
                    "code": "INVENTORY_CHANGED_DURING_SCAN", "type": "ChangedDuringScan",
                    "errno": None, "dossier_scan": relatif,
                })
        elif shards_dir_usable:
            dir_fp_avant = _empreinte_fichier(shards_dir, directory=True)
        else:
            dir_fp_avant = None
        generation = cnx.execute(
            "SELECT manifeste_sha256,repertoire_fingerprint,inventaire_sha256,regles_verification "
            "FROM generations WHERE chemin = ?",
            (relatif,),
        ).fetchone()
        inventaire_sha256 = (
            hashlib.sha256(json.dumps(noms_manifestes, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
            if noms_manifestes is not None else None
        )
        generation_reutilisable = bool(
            manifeste_lisible and manifeste_sha256 and dir_fp_avant and inventaire_sha256 and generation
            and generation[0] == manifeste_sha256 and generation[1] == dir_fp_avant
            and generation[2] == inventaire_sha256 and generation[3] == REGLES_VERIFICATION
        )
        shards_lisibles = shards_dir_usable and (snapshot_stable if snapshot_ntfs is not None else True)
        shards: list[tuple[str, Path]] = []
        if snapshot_ntfs is not None:
            for nom, (est_dossier, est_reparse, _fingerprint, _size, _mtime_ns) in metadonnees_fichiers.items():
                if nom.endswith(".jsonl.gz"):  # zstd-ok: magasin des collecteurs (market_ticks), vérifié en place, jamais converti
                    if est_dossier or est_reparse:
                        shards_lisibles = False
                        erreurs_inventaire.append({
                            "chemin": (shards_dir / nom).relative_to(root).as_posix(),
                            "phase": "shard_type", "code": "INVENTORY_UNREADABLE",
                            "type": "NotRegularFileOrReparsePoint", "errno": None, "dossier_scan": relatif,
                        })
                        continue
                    shards.append((nom, shards_dir / nom))
        elif shards_dir_usable:
            try:
                with os.scandir(shards_dir) as iterator:
                    entrees = list(iterator)
                for entree in entrees:
                    if not (entree.name.endswith(".jsonl.gz") or entree.name.endswith(".jsonl.gz.manifest.json")):  # zstd-ok: magasin des collecteurs (market_ticks), vérifié en place, jamais converti
                        continue
                    try:
                        st_entree = entree.stat(follow_symlinks=False)
                        est_dossier = stat.S_ISDIR(st_entree.st_mode)
                        est_reparse = _est_reparse(st_entree)
                        fingerprint = None if est_dossier or est_reparse else _empreinte_fichier(Path(entree.path))
                        metadonnees_fichiers[entree.name] = (
                            est_dossier, est_reparse, fingerprint, st_entree.st_size, st_entree.st_mtime_ns
                        )
                        if (
                            entree.name.endswith(".jsonl.gz")  # zstd-ok: magasin des collecteurs (market_ticks), vérifié en place, jamais converti
                            or entree.name.endswith(".jsonl.gz.manifest.json")  # zstd-ok: magasin des collecteurs (market_ticks), vérifié en place, jamais converti
                        ) and (est_reparse or not stat.S_ISREG(st_entree.st_mode)):
                            shards_lisibles = False
                            erreurs_inventaire.append({
                                "chemin": Path(entree.path).relative_to(root).as_posix(), "phase": "shard_type",
                                "code": "INVENTORY_UNREADABLE", "type": "NotRegularFileOrReparsePoint", "errno": None,
                                "dossier_scan": relatif,
                            })
                            continue
                    except OSError as exc:
                        if entree.name.endswith(".jsonl.gz"):  # zstd-ok: magasin des collecteurs (market_ticks), vérifié en place, jamais converti
                            shards_lisibles = False
                        erreurs_inventaire.append({
                            "chemin": Path(entree.path).relative_to(root).as_posix(), "phase": "shard_type",
                            "code": "INVENTORY_UNREADABLE", "type": type(exc).__name__, "errno": exc.errno,
                            "dossier_scan": relatif,
                        })
                        continue
                    if entree.name.endswith(".jsonl.gz"):  # zstd-ok: magasin des collecteurs (market_ticks), vérifié en place, jamais converti
                        shards.append((entree.name, Path(entree.path)))
                shards.sort(key=lambda item: item[0])
                scannes.add(shards_dir_rel)
            except OSError as exc:
                shards_lisibles = False
                erreurs_inventaire.append({
                    "chemin": shards_dir_rel, "phase": "shards_scan", "code": "INVENTORY_UNREADABLE",
                    "type": type(exc).__name__, "errno": exc.errno, "dossier_scan": relatif,
                })
        else:
            shards_lisibles = False
        mesures["decouverte_repertoires_s"] += time.perf_counter() - debut_decouverte
        shards.sort(key=lambda item: item[0])  # ordre canonique stable, y compris via l'énumération NTFS.
        deja = shards_connus(cnx, relatif)
        shards_vus: set[str] = set()
        en_attente_stabilite: list[tuple[str, str, str | None, str | None]] = []
        mutations = False
        enumeration_fiable = shards_lisibles
        manifeste_coherent = manifeste_lisible or manifeste_absent
        if manifeste_lisible and sorted(nom for nom, _ in shards) != noms_manifestes:
            manifeste_coherent = False
            erreurs_inventaire.append({
                "chemin": manifest_rel, "phase": "inventory_compare", "code": "SHARD_INVENTORY_MISMATCH",
                "type": "InventoryMismatch", "errno": None, "dossier_scan": relatif,
            })
        termine = manifeste_coherent and shards_lisibles and courant_lisible
        for nom, chemin_shard in shards:
            cle = f"{relatif}/shards/{nom}"
            metadata_shard = metadonnees_fichiers.get(nom)
            if metadata_shard is None:
                termine = enumeration_fiable = False
                erreurs_inventaire.append({
                    "chemin": chemin_shard.relative_to(root).as_posix(), "phase": "shard_stat",
                    "code": "INVENTORY_UNREADABLE", "type": "MissingDirectoryEntry",
                    "errno": None, "dossier_scan": relatif,
                })
                continue
            est_dossier, est_reparse, shard_fp, taille_shard, mtime_shard = metadata_shard
            if est_dossier or est_reparse:
                termine = enumeration_fiable = False
                erreurs_inventaire.append({
                    "chemin": chemin_shard.relative_to(root).as_posix(), "phase": "shard_type",
                    "code": "INVENTORY_UNREADABLE", "type": "NotRegularFileOrReparsePoint",
                    "errno": None, "dossier_scan": relatif,
                })
                continue
            shards_vus.add(cle)
            preuve = deja.get(cle)
            sidecar_nom = nom + ".manifest.json"
            metadata_sidecar = metadonnees_fichiers.get(sidecar_nom)
            sidecar_fp = metadata_sidecar[2] if metadata_sidecar else None
            if metadata_sidecar is not None and (metadata_sidecar[0] or metadata_sidecar[1]):
                sidecar_fp = None
                termine = enumeration_fiable = False
                erreurs_inventaire.append({
                    "chemin": (shards_dir / sidecar_nom).relative_to(root).as_posix(),
                    "phase": "sidecar_type", "code": "INVENTORY_UNREADABLE",
                    "type": "NotRegularFileOrReparsePoint", "errno": None, "dossier_scan": relatif,
                })
            if (
                preuve and preuve[2] == OK and shard_fp is not None
                and preuve[3] == shard_fp
                and sidecar_fp is not None and preuve[4] == sidecar_fp
                and len(preuve) > 5 and preuve[5] == REGLES_VERIFICATION
            ):
                continue  # Le SHA reste prouvé pour cette génération de fichier et ce sidecar immuables.
            if (
                preuve and preuve[2] in VERDICTS_IMMUABLES and shard_fp is not None
                and preuve[3] == shard_fp
                and sidecar_fp is not None and preuve[4] == sidecar_fp
                and len(preuve) > 5 and preuve[5] == REGLES_VERIFICATION
            ):
                # 8/12/2026 : même fichier, même manifeste, mêmes règles -> même verdict. Il reste en base (compté
                # comme anomalie dans les totaux), il n'est plus relu à chaque passe.
                continue
            if horloge() - debut > budget_s:
                epuise = True
                termine = enumeration_fiable = False
                break
            try:
                statut, infos = verifier_shard(
                    chemin_shard, empreinte_shard_pre=shard_fp, empreinte_manifeste_pre=sidecar_fp,
                    # Chaque checkpoint durable doit être sûr même si le processus s'arrête
                    # avant le snapshot de fin du dossier.
                    verifier_stabilite=True, mesures=mesures,
                )
            except BaseException:
                # 7/12/2026 : validation groupée (VALIDATION_MAX_S) — une coupure (erreur, Ctrl+C) valide d'abord
                # les preuves déjà faites, chacune complète : elles survivent comme avant, la base n'est pas laissée
                # verrouillée par une transaction ouverte.
                cnx.commit()
                raise
            cnx.execute(
                "INSERT OR REPLACE INTO shards "
                "(chemin,source,canal,octets,mtime_ns,sha256,evenements,premier_ms,dernier_ms,statut,"
                "integrite_sha256,integrite_taille,sha256_actuel,metadata_issues_json,present,disparu_ms,"
                "disparu_reason,empreinte_shard,empreinte_manifeste,sha256_manifeste,regles_verification) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,NULL,NULL,?,?,?,?)",
                (cle, source, canal, taille_shard, mtime_shard, infos.get("sha256"), infos.get("evenements"),
                 infos.get("premier_ms"), infos.get("dernier_ms"), statut, infos.get("integrite_sha256"),
                 infos.get("integrite_taille"), infos.get("sha256_actuel"),
                 json.dumps(sorted(set(infos.get("metadata_issues", []))), ensure_ascii=False, separators=(",", ":")),
                 # 8/12/2026 : un verdict d'invalidité n'enregistrait AUCUNE empreinte (impossible de le réutiliser) ;
                 # on garde celles lues avant la vérification — le contrôle de stabilité de fin de dossier les compare.
                 infos.get("empreinte_shard") or (shard_fp if statut in VERDICTS_IMMUABLES else None),
                 infos.get("empreinte_manifeste") or (sidecar_fp if statut in VERDICTS_IMMUABLES else None),
                 infos.get("sha256_manifeste"), REGLES_VERIFICATION),
            )
            mutations = True
            controles += 1
            verifies += statut == OK
            anomalies += statut not in STATUTS_SANS_ANOMALIE
            # Checkpoint fragmentaire : un arrêt au milieu du dossier ne refait pas les
            # SHA déjà prouvés. Le dossier et le périmètre restent incomplets jusqu'à
            # validation de l'inventaire et du snapshot de rotation ci-dessous.
            # 7/12/2026 : au plus toutes les VALIDATION_MAX_S (avant : après CHAQUE morceau, 4 ms mesurées par
            # validation, ~17 min au rattrapage du 7/12). Un arrêt brutal ne perd que ces dernières secondes,
            # refaites au passage suivant ; une preuve n'est jamais enregistrée sans avoir été faite.
            if time.monotonic() - derniere_validation >= VALIDATION_MAX_S:
                cnx.commit()
                derniere_validation = time.monotonic()
            if snapshot_ntfs is not None:
                en_attente_stabilite.append((cle, statut, shard_fp, sidecar_fp))
        if snapshot_ntfs is not None and en_attente_stabilite:
            debut_decouverte = time.perf_counter()
            snapshot_final = _snapshot_repertoire_ntfs(shards_dir)
            mesures["decouverte_repertoires_s"] += time.perf_counter() - debut_decouverte
            if snapshot_final is None or not snapshot_final[2]:
                dir_fp_apres = None
                termine = enumeration_fiable = False
                erreurs_inventaire.append({
                    "chemin": shards_dir_rel, "phase": "shards_post_hash",
                    "code": "INVENTORY_UNREADABLE", "type": "PostHashSnapshotUnavailable",
                    "errno": None, "dossier_scan": relatif,
                })
                entrees_finales: dict[str, tuple[bool, bool, str | None, int, int]] = {}
            else:
                entrees_finales, dir_fp_apres, _ = snapshot_final
                if dir_fp_apres != dir_fp_avant:
                    termine = enumeration_fiable = False
                    erreurs_inventaire.append({
                        "chemin": shards_dir_rel, "phase": "shards_post_hash",
                        "code": "INVENTORY_CHANGED_DURING_SCAN", "type": "ChangedDuringScan",
                        "errno": None, "dossier_scan": relatif,
                    })
            for cle_stable, statut_pre, shard_fp_pre, sidecar_fp_pre in en_attente_stabilite:
                nom_stable = cle_stable.rsplit("/", 1)[-1]
                shard_final = entrees_finales.get(nom_stable)
                sidecar_final = entrees_finales.get(nom_stable + ".manifest.json")
                shard_fp_final = shard_final[2] if shard_final else None
                sidecar_fp_final = sidecar_final[2] if sidecar_final else None
                if shard_fp_final == shard_fp_pre and sidecar_fp_final == sidecar_fp_pre:
                    continue
                issues_row = cnx.execute(
                    "SELECT metadata_issues_json FROM shards WHERE chemin = ?", (cle_stable,)
                ).fetchone()
                issues = json.loads(issues_row[0] or "[]") if issues_row else []
                cause = "shard_changed_during_sha" if shard_fp_final != shard_fp_pre else "manifest_changed_during_sha"
                if cause not in issues:
                    issues.append(cause)
                cnx.execute(
                    "UPDATE shards SET statut=?,integrite_sha256='INCONNU',integrite_taille='INCONNU',"
                    "sha256_actuel=NULL,metadata_issues_json=?,empreinte_shard=?,empreinte_manifeste=? "
                    "WHERE chemin=?",
                    (SHA_CHANGED_DURING_READ, json.dumps(issues, ensure_ascii=False, separators=(",", ":")),
                     shard_fp_final, sidecar_fp_final, cle_stable),
                )
                if statut_pre == OK:
                    verifies -= 1
                    anomalies += 1
                mutations = True
        elif snapshot_ntfs is not None:
            dir_fp_apres = dir_fp_avant if snapshot_stable else None
        if snapshot_ntfs is not None:
            if not en_attente_stabilite:
                dir_fp_apres = dir_fp_avant if snapshot_stable else None
        elif shards_dir_usable:
            dir_fp_apres = _empreinte_fichier(shards_dir, directory=True)
        else:
            dir_fp_apres = None
        if dir_fp_avant is not None and dir_fp_apres is not None and dir_fp_apres != dir_fp_avant:
            termine = enumeration_fiable = False
            erreurs_inventaire.append({
                "chemin": shards_dir_rel, "phase": "shards_stability", "code": "INVENTORY_CHANGED_DURING_SCAN",
                "type": "ChangedDuringScan", "errno": None, "dossier_scan": relatif,
            })
        if enumeration_fiable:
            disparus = set(deja) - shards_vus
            if disparus:
                cnx.executemany(
                    "UPDATE shards SET present=0,disparu_ms=?,disparu_reason='SOURCE_FILE_MISSING' "
                    "WHERE chemin=? AND present=1",
                    ((int(time.time() * 1000), cle) for cle in sorted(disparus)),
                )
                mutations = True
        if termine:
            if not generation_reutilisable:
                cnx.execute("INSERT OR REPLACE INTO dossiers VALUES (?,?,?,1)", (relatif, empreinte[0], empreinte[1]))
                if manifeste_lisible and manifeste_sha256 and inventaire_sha256 and dir_fp_apres:
                    cnx.execute(
                        "INSERT OR REPLACE INTO generations "
                        "(chemin,manifeste_sha256,repertoire_fingerprint,inventaire_sha256,"
                        "regles_verification,preuve_ms) VALUES (?,?,?,?,?,?)",
                        (relatif, manifeste_sha256, dir_fp_apres, inventaire_sha256,
                         REGLES_VERIFICATION, int(time.time() * 1000)),
                    )
                else:
                    cnx.execute("DELETE FROM generations WHERE chemin = ?", (relatif,))
                mutations = True
            scannes.add(relatif)
        else:
            # Une tentative incomplète invalide le raccourci, mais ne détruit pas la
            # dernière empreinte connue qui avait réellement été inventoriée.
            empreinte_sauvee = (connu[0], connu[1]) if connu else empreinte
            cnx.execute("INSERT OR REPLACE INTO dossiers VALUES (?,?,?,0)",
                        (relatif, empreinte_sauvee[0], empreinte_sauvee[1]))
            cnx.execute("DELETE FROM generations WHERE chemin = ?", (relatif,))
            mutations = True
            dossiers_incomplets.add(relatif)
        if mutations:
            cnx.commit()

    # Une disparition de tout un instrument n'est certaine que si les trois niveaux
    # parents ont été énumérés sans erreur et si le budget a permis tous les dossiers.
    parcours_global_complet = not erreurs_inventaire and not epuise
    if parcours_global_complet:
        presentes = cnx.execute("SELECT chemin FROM shards WHERE present=1").fetchall()
        disparus_par_dossier: dict[str, list[str]] = {}
        for (chemin,) in presentes:
            dossier_instrument = chemin.split("/shards/", 1)[0]
            if dossier_instrument not in dossiers_vus:
                disparus_par_dossier.setdefault(dossier_instrument, []).append(chemin)
        for chemins in disparus_par_dossier.values():
            cnx.executemany(
                "UPDATE shards SET present=0,disparu_ms=?,disparu_reason='SOURCE_DIRECTORY_MISSING' "
                "WHERE chemin=? AND present=1",
                ((int(time.time() * 1000), chemin) for chemin in chemins),
            )
        if disparus_par_dossier:
            cnx.commit()

    # État durable de parcours : l'échec conserve la preuve antérieure et sa raison;
    # une nouvelle énumération complète l'efface explicitement.
    maintenant_ms = int(time.time() * 1000)
    erreurs_par_dossier: dict[str, list[dict[str, Any]]] = {}
    for erreur in erreurs_inventaire:
        # Pour une panne de scandir, l'état porte sur le répertoire réellement
        # inaccessible; pour une panne d'un fichier enfant, il porte sur son parent.
        relatif_dossier = (
            erreur["chemin"] if erreur["phase"].endswith("_scan")
            else erreur.get("dossier_scan") or erreur["chemin"]
        )
        erreurs_par_dossier.setdefault(relatif_dossier, []).append(erreur)
        dossiers_incomplets.add(erreur.get("dossier_scan") or erreur["chemin"])
    for relatif in scannes:
        if relatif in erreurs_par_dossier:
            continue
        cnx.execute(
            "INSERT INTO dossiers_scan VALUES (?,?,?,NULL,NULL,NULL,NULL,NULL) "
            "ON CONFLICT(chemin) DO UPDATE SET derniere_tentative_ms=excluded.derniere_tentative_ms, "
            "derniere_preuve_ms=excluded.derniere_preuve_ms, erreur_code=NULL, erreur_phase=NULL, "
            "erreur_type=NULL, erreur_errno=NULL, erreurs_json=NULL",
            (relatif, maintenant_ms, maintenant_ms),
        )
    for relatif, erreurs in erreurs_par_dossier.items():
        erreurs = sorted(erreurs, key=lambda e: (e["phase"], e["chemin"]))
        principale = erreurs[0]
        precedent = cnx.execute(
            "SELECT derniere_preuve_ms FROM dossiers_scan WHERE chemin = ?", (relatif,)
        ).fetchone()
        derniere_preuve = precedent[0] if precedent else None
        cnx.execute(
            "INSERT INTO dossiers_scan VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(chemin) DO UPDATE SET derniere_tentative_ms=excluded.derniere_tentative_ms, "
            "derniere_preuve_ms=excluded.derniere_preuve_ms, erreur_code=excluded.erreur_code, "
            "erreur_phase=excluded.erreur_phase, erreur_type=excluded.erreur_type, "
            "erreur_errno=excluded.erreur_errno, erreurs_json=excluded.erreurs_json",
            (relatif, maintenant_ms, derniere_preuve, principale["code"], principale["phase"],
             principale["type"], principale["errno"],
             json.dumps(erreurs, ensure_ascii=False, sort_keys=True, separators=(",", ":"))),
        )
    cnx.commit()
    par_flux = []
    total_courant = {
        "shards_controles": 0, "shards_verifies": 0, "octets_verifies": 0,
        "octets_controles": 0, "anomalies": 0,
    }
    for ligne in cnx.execute(
        "SELECT source, canal, COUNT(*), SUM(statut = 'OK'), "
        "SUM(CASE WHEN statut = 'OK' THEN octets ELSE 0 END), SUM(octets), "
        "SUM(CASE WHEN statut = 'OK' THEN evenements END), "
        "MIN(CASE WHEN statut = 'OK' THEN premier_ms END), "
        "MAX(CASE WHEN statut = 'OK' THEN dernier_ms END), "
        "SUM(CASE WHEN COALESCE(statut, '') NOT IN " + _SQL_SANS_ANOMALIE + " THEN 1 ELSE 0 END) "
        "FROM shards WHERE present=1 GROUP BY source, canal ORDER BY source, canal"
    ):
        compteurs = {
            "shards_controles": int(ligne[2] or 0), "shards_verifies": int(ligne[3] or 0),
            "octets_verifies": int(ligne[4] or 0), "octets_controles": int(ligne[5] or 0),
            "anomalies": int(ligne[9] or 0),
        }
        for nom, valeur in compteurs.items():
            total_courant[nom] += valeur
        actif = en_cours.pop((ligne[0], ligne[1]), [0, 0])
        par_flux.append({
            "source": ligne[0], "canal": ligne[1], "shards_controles": compteurs["shards_controles"],
            "shards_verifies": compteurs["shards_verifies"], "octets": compteurs["octets_verifies"],
            "octets_controles": compteurs["octets_controles"], "evenements": ligne[6],
            "premier_ms": ligne[7], "dernier_ms": ligne[8], "anomalies": compteurs["anomalies"],
            "rubans_en_cours": actif[0], "octets_en_cours": actif[1],
        })
    for (source, canal), actif in sorted(en_cours.items()):   # flux sans aucun shard immuable
        par_flux.append({"source": source, "canal": canal, "shards_controles": 0, "shards_verifies": 0,
                         "octets": 0, "octets_controles": 0, "evenements": None,
                         "premier_ms": None, "dernier_ms": None, "anomalies": 0,
                         "rubans_en_cours": actif[0], "octets_en_cours": actif[1]})
    liste_anomalies = [
        {
            "shard": ligne[0], "statut": ligne[1], "integrite_sha256": ligne[2],
            "integrite_taille": ligne[3], "sha256_attendu": ligne[4], "sha256_actuel": ligne[5],
            "metadata_issues": json.loads(ligne[6] or "[]"),
        }
        for ligne in cnx.execute(
            "SELECT chemin,statut,integrite_sha256,integrite_taille,sha256,sha256_actuel,metadata_issues_json "
            "FROM shards WHERE " + _PREDICAT_SQL_ANOMALIES + " ORDER BY chemin LIMIT 200"
        )
    ]
    historique = cnx.execute(
        "SELECT COUNT(*), SUM(octets) FROM shards WHERE present=0"
    ).fetchone()
    en_ligne = _absents_en_ligne(root, cnx)  # tache H
    for erreur in erreurs_inventaire:
        relatif_dossier = (
            erreur["chemin"] if erreur["phase"].endswith("_scan")
            else erreur.get("dossier_scan") or erreur["chemin"]
        )
        etat_scan = cnx.execute(
            "SELECT derniere_preuve_ms FROM dossiers_scan WHERE chemin = ?", (relatif_dossier,)
        ).fetchone()
        erreur["derniere_preuve_ms"] = etat_scan[0] if etat_scan else None
    cnx.close()
    restants = len(dossiers_incomplets)
    genere_ms = int(time.time() * 1000)
    resume = {
        "schema": SCHEMA_INDEX, "present": True, "genere_ms": genere_ms,
        "derniere_preuve_ms": genere_ms if restants == 0 else derniere_preuve_precedente_ms,
        "etat_scan": "COMPLET" if restants == 0 else "INCOMPLET",
        "scan_en_cours": False, "dossiers_restants_exact": True,
        "mode": "VERIFIE_ET_REFERENCE_EN_PLACE",
        "shards_controles": total_courant["shards_controles"],
        "shards_verifies": total_courant["shards_verifies"],
        "octets_verifies": total_courant["octets_verifies"],
        "octets_controles": total_courant["octets_controles"],
        "anomalies": total_courant["anomalies"],
        "shards_historique_absents": (historique[0] or 0) - en_ligne.get("shards_en_ligne", 0),
        "octets_historique_absents": (historique[1] or 0) - en_ligne.get("octets_en_ligne", 0),
        **en_ligne,
        "controles_ce_passage": controles, "verifies_ce_passage": verifies, "anomalies_ce_passage": anomalies,
        "dossiers_restants": restants, "complet": restants == 0,
        "rubans_en_cours": sum(f["rubans_en_cours"] for f in par_flux),
        "octets_en_cours": sum(f["octets_en_cours"] for f in par_flux),
        "par_flux": par_flux, "liste_anomalies": liste_anomalies,
        "erreurs_inventaire": sorted(erreurs_inventaire, key=lambda e: (e.get("dossier_scan", e["chemin"]), e["phase"], e["chemin"])),
        "mesures_passage": {**{k: round(v, 6) if isinstance(v, float) else v for k, v in mesures.items()},
                             "duree_passage_s": round(time.perf_counter() - debut_passage_perf, 6)},
        "read_only": True, "real_execution": False,
    }
    _ecrire_index(root, resume)
    return resume


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--budget-s", type=float, default=45.0, help="durée maximale de ce passage (s)")
    p.add_argument("--intervalle-progression-s", type=float, default=30.0,
                   help="au plus une ligne d'avancement par intervalle (s) ; la première tout de suite")
    args = p.parse_args(argv)

    def afficher_avancement(etat: dict[str, Any]) -> None:
        # 10/12/2026 (« aucun écran ne doit bug ») : lancé à la main pour une heure, le passage restait muet jusqu'au bilan
        print(f"[ticks] avancement : {etat['ticks_dossiers_faits']:,} dossier(s) fait(s) "
              f"({etat['ticks_dossiers_connus']:,} connu(s) au passage précédent) · "
              f"{etat['ticks_controles']:,} shard(s) contrôlé(s) · anomalies {etat['ticks_anomalies']} · "
              f"{etat['ticks_dossier']}", flush=True)

    try:
        resume = verifier_store(Path(args.root), budget_s=args.budget_s, progression=afficher_avancement,
                                intervalle_progression_s=args.intervalle_progression_s)
    except VerificationEnCours as exc:
        print(f"[ticks] {exc} : rien n'a été modifié, l'index existant reste valable.")
        return 0
    if not resume.get("present"):
        print("[ticks] aucun magasin de ticks natifs.")
        return 0
    etat = "COMPLET" if resume["complet"] else f"PARTIEL ({resume['dossiers_restants']} dossier(s) restant(s))"
    print(f"[ticks] {resume['shards_verifies']:,}/{resume['shards_controles']:,} shard(s) OK/contrôlé(s) "
          f"({resume['octets_verifies'] / 1e9:.2f} Go OK, {resume['octets_controles'] / 1e9:.2f} Go contrôlés), "
          f"dont {resume['controles_ce_passage']:,} contrôlé(s) à ce passage ; anomalies : {resume['anomalies']} ; état : {etat} ; "
          f"en cours (non immuables) : {resume['rubans_en_cours']} ruban(s), {resume['octets_en_cours'] / 1e9:.2f} Go.")
    return 4 if resume["anomalies"] else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
