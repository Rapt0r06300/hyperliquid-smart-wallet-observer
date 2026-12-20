"""Recensement du projet, des magasins physiques et de toutes les partitions SAFE.

Demande de l'opérateur (23/11/2026) : « le certificateur n'oublie aucune donnée dans l'ensemble du dossier du
projet », avec un scan rapide. Ce module ne réutilise PAS la découverte du certificateur (``collecter_fichiers``) :
une couverture mesurée par l'outil qu'elle juge serait de 100 % par construction.

Méthode :
1. Une table de ZONES, apprise de l'inventaire réel du 23/11 : chaque dossier de données y a sa règle.
   Les magasins de données sont ensuite parcourus physiquement et leurs fichiers/octets comptés ; le coffre LOCAL
   est rapproché de tous ses shards indexés, et chaque partition du catalogue SAFE est relue et vérifiée en flux.
   Seuls les environnements logiciels (venv, Python embarqué, VCS) restent exclus.
2. Tout fichier de données hors de ces arbres reçoit un verdict :
   ``SCELLE`` (le coffre en détient tout), ``EN_COURS`` (ruban vivant, la fin attend le passage suivant),
   ``A_SCELLER`` (zone de collecte, famille connue, rien au coffre), ``EXTERNE_VALIDE`` / ``EXTERNE_NON_MANIFESTE``,
   ``PAR_CONCEPTION`` (dérivé, rapport, quarantaine, journal… avec son motif) ou ``INCONNU``.
3. Le pourcentage principal concerne les zones classifiées. Une couverture globale de 100 % exige en plus une
   preuve d'exhaustivité et d'intégrité de chaque magasin ; compter ses fichiers ou lire un reçu ne suffit pas.
Lecture seule : ce module n'écrit que son rapport. Les ``A_SCELLER`` sont rendus au certificateur, qui les scelle.
"""
from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from hl_observer.datasets import detection_par_contenu as DC  # 6/12/2026 : les données lues par leur CONTENU
from hl_observer.datasets.alina_unpack_contract import (
    sync_report_matches_alinasync_chain,  # noqa: F401 — API legacy
    unpack_report_contract,  # noqa: F401 — API legacy
)
from hl_observer.datasets.coffre_certifie import (
    detecter_famille,
    motif_non_certifie,
    sniffer_famille,  # noqa: F401 — API legacy
)
from hl_observer.datasets.flux_compresse import SUFFIXES_RUBANS, est_un_ruban_compresse
from hl_observer.datasets.presence_en_ligne import VueEnLigne
from hl_observer.datasets.recensement_alinasync_audit import (
    INDEX_COFFRE,
    _auditer_catalogue_safe,  # noqa: F401 — appelée via ce module par recensement_parallele (5/12/2026)
    _auditer_chaine_alinasync,
    _auditer_index_local,
    _AuditRegistreAlinaSync,  # noqa: F401 — API legacy
    _identite_stat_fichier,
    _manifeste_externe,
    _sha256_contenu_gzip,
    _sha256_fichier,
    _sniffer,
    _statuts_recus_magasins,
    _windows_io_path,
)
from hl_observer.datasets.recensement_parallele import auditer_magasins_et_catalogue
from hl_observer.ops.echec_silencieux import noter as _noter_echec

EXTENSIONS_DONNEES = (
    ".jsonl", ".jsonl.gz", ".ndjson", ".json", ".json.gz", ".csv", ".csv.gz",  # zstd-ok: extensions ; .zst y figure
    ".parquet", ".parquet.gz", ".lz4", ".zst", ".npz", ".npy", ".feather", ".arrow",  # zstd-ok: extensions
    ".sqlite", ".sqlite3", ".db", ".db-wal", ".db-shm", ".tar", ".tar.gz", ".zip",  # zstd-ok: extensions
    ".avro", ".orc", ".msgpack", ".pkl", ".pickle", ".bin",
)
SUFFIXES_CONTROLE = (".idx.json", ".alina.json", ".manifest.json")   # 6/12 : manifestes annexes des shards BBO
NOMS_CONTROLE = {
    "coffre_index.json", "collection_metrics.json", "couverture_projet.json", "data_index.json",
    "data_metrics.json", "data_quality_registry.json", "local_index.json", "manifeste.json",
    "market_ticks_index.json", "preuves_scellement.json", "replay_compatibility.json", "recoupement.json",
    "replay_compatibility_reasons.json", "restore_preflight.json", "restore_report.json",
    "rattrapage_progression.json", "sources_traitees.json", "sync_report.json", "unpack_report.json",
}   # 12/12/2026 : recoupement.json = rapport de tools/recouper_ironflow.py (contre Ironflow) : contrôle, pas donnée
RAPPORT = Path("runtime") / "coffre_certifie" / "COUVERTURE_PROJET.json"
ETAT_COFFRE = Path("runtime") / "coffre_certifie" / "SOURCES_TRAITEES.json"
PREUVES = Path("runtime") / "coffre_certifie" / "PREUVES_SCELLEMENT.json"


@dataclass(frozen=True)
class Zone:
    motif: str          # préfixe de chemin relatif (posix), « * » = un segment quelconque
    genre: str          # COLLECTE | MAGASIN | EXTERNE | DERIVE | QUARANTAINE | JOURNAL | DOC | ENVIRONNEMENT
    pourquoi: str


#: Ordre = priorité (le motif le plus spécifique d'abord). Apprise de l'inventaire du 23/11 ; un dossier absent de
#: cette table qui contient des données sort en INCONNU : c'est ainsi qu'on apprend une règle, jamais en silence.
ZONES: tuple[Zone, ...] = (
    Zone("runtime/data/market_ticks", "MAGASIN", "magasin de ticks auto-manifesté (tools/verifier_store_ticks.py)"),
    Zone("runtime/coffre_certifie/local", "MAGASIN", "le coffre lui-même (shards scellés, SHA-256 à l'index)"),
    Zone("runtime/coffre_certifie/quarantine", "QUARANTAINE", "lignes écartées par le certificateur, avec raison"),
    Zone("runtime/coffre_certifie", "JOURNAL", "journaux et états du certificateur (CERTIF_JOURNAL…)"),
    Zone("runtime/recovery", "MAGASIN", "copies de restauration SAFE (AlinaSync)"),
    Zone("runtime/sauvegardes", "MAGASIN", "sauvegardes du catalogue"),
    Zone("runtime/research_lab/copy_vault_safe", "MAGASIN", "corpus SAFE déballé pour le labo (vérifié au déballage)"),
    Zone("runtime/research_lab/archives", "COLLECTE", "archives de microstructure : preuve individuelle requise"),
    Zone("datasets", "MAGASIN", "jeux SAFE / rejetés / quarantaine du pipeline SAFE"),
    Zone("catalog", "MAGASIN", "catalogue SAFE (campagnes, Git est la source)"),
    Zone("runtime/research_lab/data/goal2_cache", "DERIVE", "caches de recherche calculés depuis le coffre"),
    Zone("runtime/research_lab/data/decouverte_cache", "DERIVE",
         "table des decisions du moteur de decouverte, recalculee depuis le coffre (cle = SHA des shards lus)"),
    Zone("runtime/research_lab/data/copiabilite_cache", "DERIVE",
         "caches du labo (fills, demi-écarts, mids, funding) recalculés depuis le coffre, clés = SHA-256 des shards"),
    Zone("runtime/data/sessions", "DERIVE", "sessions de démonstration portables (fixtures de fumée)"),
    Zone("runtime/history/ironflow", "EXTERNE", "source externe brute, listée et vérifiée dans MANIFESTE.json"),
    Zone("runtime/history/tardis", "EXTERNE", "source externe brute, listée et vérifiée dans MANIFESTE.json"),
    Zone("runtime/history/hydromancer", "EXTERNE", "source externe brute (Reservoir HF), listée dans MANIFESTE.json"),
    Zone("runtime/archive/*", "COLLECTE", "rubans des sessions archivées à l'arrêt des collecteurs"),
    Zone("runtime/data", "COLLECTE", "rubans des collecteurs (vivants)"),
    Zone("runtime/history", "COLLECTE", "rubans des backfills (vivants) et rubans externes de transit"),
    Zone("runtime/research_lab/data", "COLLECTE", "microstructure et caches du labo"),
    Zone("runtime/reports", "DERIVE", "rapports et sorties calculées du labo"),
    Zone("runtime/labo_*", "DERIVE", "espaces de travail du labo (tranches)"),
    Zone("runtime/replay", "DERIVE", "rejeux calculés"),
    Zone("runtime/codex_research", "DERIVE", "recherches calculées"),
    Zone("runtime/research", "DERIVE", "recherches calculées"),
    Zone("runtime/research_lab", "DERIVE", "registres et sorties du labo de recherche"),
    Zone("runtime/roadmap", "DERIVE", "feuille de route et ses sauvegardes"),
    Zone("runtime/models", "DERIVE", "modèles entraînés"),
    Zone("runtime/auto_amelioration", "DERIVE", "apprentissage du moteur : résultats calculés par fill"),
    Zone("runtime/ml", "DERIVE", "apprentissage"),
    Zone("runtime/learning", "DERIVE", "apprentissage"),
    Zone("runtime/cvprobe*", "DERIVE", "sondes ponctuelles"),
    Zone("runtime/logs", "JOURNAL", "journaux"),
    Zone("logs", "JOURNAL", "journaux"),
    Zone("docs", "DOC", "documentation"),
    Zone("config", "DOC", "configuration"),
    Zone("data", "DOC", "données d'exemple versionnées"),
    Zone("tests", "DOC", "jeux de test"),
    Zone("runtime/clean-test-venv", "ENVIRONNEMENT", "environnement Python de test"),
    Zone("tools/python", "ENVIRONNEMENT", "Python embarqué"),
    Zone(".venv", "ENVIRONNEMENT", "environnement Python"),
    Zone("venv", "ENVIRONNEMENT", "environnement Python"),
    Zone(".git", "ENVIRONNEMENT", "dépôt Git"),
    Zone("node_modules", "ENVIRONNEMENT", "dépendances"),
) + tuple(Zone(*z) for z in DC.ZONES_APPRISES)
#: fichiers de FONCTIONNEMENT des collecteurs, posés dans une zone de collecte : des plans, pas des observations
OPERATIONNELS = {
    "poll_cadence_plan.ndjson": "plan de cadence du sondage des leaders (slots_userfills)",
    "userfills_pages.ndjson": "affectation des vaults aux pages du sondage (slots_userfills)",
    # 27/11/2026 : registre APPEND-ONLY des essais du labo (pre-enregistrement + resultat, alimente le N du DSR) ;
    # ecrit par experimental/registre_essais.py, chemin historique dans runtime/data. Ce n'est pas une collecte.
    "registre_essais.jsonl": "registre append-only des essais du labo (N du Deflated Sharpe Ratio)",
}
#: 11/11/2026 12:20:45 (heure de Paris) -- commit 391efb93b1a3 : depuis, `tools/archiver_tapes.py` ne déplace un ruban
#: dans `runtime/archive/session_<horodate locale>` QUE si l'état du coffre connaît exactement son contenu (SHA-256
#: du fichier entier). Une session postérieure est donc scellée PAR CONSTRUCTION, même quand l'état ne garde plus
#: la trace (8 préfixes par chemin). Antérieure et sans trace : « A_PROUVER », jamais rescellée à l'aveugle.
REGLE_ARCHIVEUR_DEPUIS = "20261111_122045"

#: segments élagués où qu'ils soient
ELAGUES = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", "site-packages"}
NON_PARCOURUS = {"MAGASIN", "ENVIRONNEMENT"}
# Ces reçus aident à poursuivre la vérification, mais leur présence ne prouve ni que tous les fichiers du magasin
# figurent au manifeste, ni que leurs octets physiques sont actuellement intègres.
PREUVES_INDICATIVES_MAGASINS = {
    "runtime/data/market_ticks": "runtime/coffre_certifie/MARKET_TICKS_INDEX.json",
    "runtime/coffre_certifie/local": "runtime/coffre_certifie/LOCAL_INDEX.json",
    "runtime/recovery": "runtime/recovery/full/RESTORE_REPORT.json",
    "runtime/research_lab/copy_vault_safe": "runtime/recovery/full/UNPACK_REPORT.json",
    "datasets": "catalog/DATA_INDEX.json",
    "catalog": "catalog/DATA_INDEX.json",
}



def _auditer_magasins_physiques(
    root: Path, magasins: dict[str, dict[str, Any]], *, verifier_sha: bool,
    max_listes: int, progress_callback: Callable[[dict[str, Any]], None] | None,
) -> int:
    """Enumerate every physical file in known data stores and reconcile the LOCAL shard index."""
    erreurs = 0
    dernier_signal = time.monotonic()
    vue_en_ligne = VueEnLigne(root)  # tache H
    for rel, info in magasins.items():
        base = root / rel
        inventaire = {"statut": "PARCOURS_PHYSIQUE_COMPLET", "dossiers": 0, "fichiers": 0,
                      "octets": 0, "fichiers_donnees": 0, "octets_donnees": 0,
                      "liens_symboliques_non_suivis": 0, "exemples_liens_symboliques": [],
                      "erreurs_parcours": 0, "exemples_erreurs": []}
        chemins_local: set[str] = set()
        unpacked_root = root / "runtime/recovery/full/usable/unpacked"
        unpacked_jsonl: set[str] = set()
        unpacked_proofs: set[str] = set()
        unpacked_jsonl_bytes = 0
        unpacked_partials = 0
        unpacked_invalid_proofs = 0
        unpacked_size_mismatches = 0
        unpacked_hash_mismatches = 0
        unpacked_hash_errors = 0
        unpacked_hash_verified = 0
        unpacked_online: set[str] = set()  # tache H
        safe_gzip_shards = 0
        safe_gzip_bytes = 0
        safe_gzip_partials = 0
        if base.is_symlink() or not base.is_dir():
            inventaire.update(statut="MAGASIN_ABSENT_OU_NON_SÛR", erreurs_parcours=1)
            erreurs += 1
        else:
            pile = [base]
            while pile:
                dossier = pile.pop()
                inventaire["dossiers"] += 1
                try:
                    with os.scandir(dossier) as entries:
                        for entry in entries:
                            try:
                                if entry.is_symlink():
                                    inventaire["liens_symboliques_non_suivis"] += 1
                                    if len(inventaire["exemples_liens_symboliques"]) < max_listes:
                                        inventaire["exemples_liens_symboliques"].append(
                                            Path(entry.path).relative_to(root).as_posix())
                                elif entry.is_dir(follow_symlinks=False):
                                    pile.append(Path(entry.path))
                                elif entry.is_file(follow_symlinks=False):
                                    st = entry.stat(follow_symlinks=False)
                                    inventaire["fichiers"] += 1
                                    inventaire["octets"] += st.st_size
                                    if est_donnee(entry.name):
                                        inventaire["fichiers_donnees"] += 1
                                        inventaire["octets_donnees"] += st.st_size
                                    if (rel == "runtime/coffre_certifie/local"
                                            and est_un_ruban_compresse(entry.name.lower())   # 4/12/2026 : gzip ou zstd
                                            and "shards" in Path(entry.path).parts):
                                        chemins_local.add(Path(entry.path).relative_to(root).as_posix())
                                    if rel == "runtime/recovery":
                                        safe_shards_root = root / "runtime/recovery/full/usable/shards"
                                        try:
                                            safe_shard_relative = Path(entry.path).relative_to(
                                                safe_shards_root
                                            ).as_posix()
                                        except ValueError as exc:
                                            _noter_echec("datasets/recensement_donnees.py:relatif_hors_racine_1", exc)   # 30/11 : avalee mais COMPTEE
                                        else:
                                            if safe_shard_relative.lower().endswith(".jsonl.gz"):  # zstd-ok: fragment SAFE d'AlinaSync, jamais converti
                                                safe_gzip_shards += 1
                                                safe_gzip_bytes += st.st_size
                                            elif safe_shard_relative.lower().endswith(".partial"):
                                                safe_gzip_partials += 1
                                        try:
                                            unpack_relative = Path(entry.path).relative_to(unpacked_root).as_posix()
                                        except ValueError as exc:
                                            _noter_echec("datasets/recensement_donnees.py:relatif_hors_racine_2", exc)   # 30/11 : avalee mais COMPTEE
                                        else:
                                            lower_name = unpack_relative.lower()
                                            if lower_name.endswith(".jsonl.alina.json"):
                                                unpacked_proofs.add(unpack_relative[:-len(".alina.json")])
                                                proof_path = Path(entry.path)
                                                try:
                                                    proof_io = _windows_io_path(proof_path)
                                                    proof_before = os.stat(proof_io, follow_symlinks=False)
                                                    proof_bytes = proof_io.read_bytes()
                                                    proof_after = os.stat(proof_io, follow_symlinks=False)
                                                    proof = json.loads(proof_bytes.decode("utf-8"))
                                                    digest_fields_ok = (
                                                        isinstance(proof, dict)
                                                        and proof.get("schema") == "alina.safe_jsonl_proof.v1"
                                                        and all(
                                                            isinstance(proof.get(key), str)
                                                            and re.fullmatch(r"[0-9a-f]{64}", proof[key]) is not None
                                                            for key in ("compressed_sha256", "jsonl_sha256")
                                                        )
                                                        and type(proof.get("jsonl_bytes")) is int
                                                        and proof["jsonl_bytes"] > 0
                                                        and _identite_stat_fichier(proof_before)
                                                            == _identite_stat_fichier(proof_after)
                                                    )
                                                    if not digest_fields_ok:
                                                        unpacked_invalid_proofs += 1
                                                    else:
                                                        paired_jsonl = proof_path.with_name(
                                                            proof_path.name[:-len(".alina.json")]
                                                        )
                                                        paired_io = _windows_io_path(paired_jsonl)
                                                        # tache H : .jsonl retire du disque, en ligne avec le SHA et la taille de sa preuve = en ligne.
                                                        en_ligne = vue_en_ligne.compte(paired_jsonl, sha256=proof["jsonl_sha256"],
                                                                                       octets=proof["jsonl_bytes"])
                                                        paired_stat = None if en_ligne else os.stat(paired_io, follow_symlinks=False)
                                                        if en_ligne:
                                                            unpacked_online.add(unpack_relative[:-len(".alina.json")])
                                                        elif stat.S_ISLNK(paired_stat.st_mode) or not stat.S_ISREG(
                                                            paired_stat.st_mode
                                                        ):
                                                            unpacked_invalid_proofs += 1
                                                        else:
                                                            before = paired_stat
                                                            if before.st_size != proof["jsonl_bytes"]:
                                                                unpacked_size_mismatches += 1
                                                            if verifier_sha:
                                                                try:
                                                                    observed_sha = _sha256_fichier(paired_io)
                                                                    after = os.stat(paired_io, follow_symlinks=False)
                                                                    if _identite_stat_fichier(before) != _identite_stat_fichier(after):
                                                                        unpacked_hash_errors += 1
                                                                    elif observed_sha != proof["jsonl_sha256"]:
                                                                        unpacked_hash_mismatches += 1
                                                                    else:
                                                                        unpacked_hash_verified += 1
                                                                except OSError:
                                                                    unpacked_hash_errors += 1
                                                except (OSError, UnicodeError, ValueError, TypeError):
                                                    unpacked_invalid_proofs += 1
                                            elif lower_name.endswith(".jsonl"):
                                                unpacked_jsonl.add(unpack_relative)
                                                unpacked_jsonl_bytes += st.st_size
                                            elif lower_name.endswith(".partial"):
                                                unpacked_partials += 1
                            except OSError:
                                inventaire["erreurs_parcours"] += 1
                                if len(inventaire["exemples_erreurs"]) < max_listes:
                                    inventaire["exemples_erreurs"].append(
                                        Path(entry.path).relative_to(root).as_posix())
                            if progress_callback is not None and time.monotonic() - dernier_signal >= 1.0:
                                progress_callback({"stage": "PARCOURS_MAGASINS", "magasin": rel,
                                                   "dossiers": inventaire["dossiers"],
                                                   "fichiers": inventaire["fichiers"],
                                                   "chemin": Path(entry.path).relative_to(root).as_posix()})
                                dernier_signal = time.monotonic()
                except OSError:
                    inventaire["erreurs_parcours"] += 1
                    if len(inventaire["exemples_erreurs"]) < max_listes:
                        inventaire["exemples_erreurs"].append(
                            dossier.relative_to(root).as_posix())
                if progress_callback is not None and time.monotonic() - dernier_signal >= 1.0:
                    progress_callback({"stage": "PARCOURS_MAGASINS", "magasin": rel,
                                       "dossiers": inventaire["dossiers"],
                                       "fichiers": inventaire["fichiers"]})
                    dernier_signal = time.monotonic()
            if inventaire["erreurs_parcours"] or inventaire["liens_symboliques_non_suivis"]:
                inventaire["statut"] = "PARCOURS_INCOMPLET_OU_LIENS_NON_SUIVIS"
                erreurs += inventaire["erreurs_parcours"] + inventaire["liens_symboliques_non_suivis"]
        if rel == "runtime/coffre_certifie/local":
            inventaire["réconciliation_local_index"] = _auditer_index_local(
                root, chemins_local, verifier_sha=verifier_sha, max_listes=max_listes)
        if rel == "runtime/recovery":
            inventaire["sorties_alinasync"] = {
                "statut": "PRESENCE_SEULEMENT_CONTENU_NON_REHASHÉ",
                "safe_gzip_fichiers": safe_gzip_shards,
                "safe_gzip_octets": safe_gzip_bytes,
                "safe_gzip_partiels": safe_gzip_partials,
                "jsonl_fichiers": len(unpacked_jsonl),
                "jsonl_octets": unpacked_jsonl_bytes,
                "preuves_fichiers": len(unpacked_proofs),
                "jsonl_sans_preuve": len(unpacked_jsonl - unpacked_proofs),
                "preuves_sans_jsonl": len(unpacked_proofs - unpacked_jsonl - unpacked_online),
                "fichiers_partiels": unpacked_partials,
                "preuves_invalides": unpacked_invalid_proofs,
                "jsonl_octets_incoherents": unpacked_size_mismatches,
                "jsonl_sha_differents": unpacked_hash_mismatches,
                "jsonl_sha_erreurs": unpacked_hash_errors,
                "jsonl_sha_verifies": unpacked_hash_verified,
                "jsonl_sha_rehash_demande": bool(verifier_sha),
                **({"jsonl_en_ligne": len(unpacked_online), **vue_en_ligne.champs_raison()}
                   if vue_en_ligne.active else {}),
            }
            erreurs += (unpacked_invalid_proofs + unpacked_size_mismatches
                        + unpacked_hash_mismatches + unpacked_hash_errors)
        info["inventaire_physique"] = inventaire
    return erreurs
#: verdicts qui empêchent les 100 %
BLOQUANTS = ("INCONNU", "A_SCELLER", "A_PROUVER", "EN_COURS", "EXTERNE_NON_MANIFESTE", DC.DONNEES_HORS_ZONE,
             DC.DONNEES_SANS_FAMILLE)


def _correspond(rel: str, motif: str) -> bool:
    a, b = rel.split("/"), motif.split("/")
    if len(a) < len(b):
        return False
    for x, m in zip(a, b, strict=False):
        if m == "*":
            continue
        if m.endswith("*"):
            if not x.startswith(m[:-1]):
                return False
        elif x != m:
            return False
    return True


def zone_de(rel: str) -> Zone | None:
    for z in ZONES:
        if _correspond(rel, z.motif):
            return z
    return None


def est_donnee(nom: str) -> bool:
    n = nom.lower()
    return not est_fichier_controle(n) and any(n.endswith(e) for e in EXTENSIONS_DONNEES)


def est_fichier_controle(nom: str) -> bool:
    """Recognize sidecars/catalog receipts separately from market-data payloads."""
    n = nom.lower()
    return n in NOMS_CONTROLE or any(n.endswith(suffix) for suffix in SUFFIXES_CONTROLE)


def _cle(rel: str) -> str:
    return rel.replace("\\", "/").lower()


def _tronc(nom: str) -> str:
    import re
    base = nom[:-3] if nom.endswith(".gz") else nom  # zstd-ok: nom d'une SOURCE (ruban de collecte)
    base = base[:-6] if base.endswith(".jsonl") else base
    return re.sub(r"_\d{10,}$", "", base)


class Coffre:
    """Ce que le certificateur dit avoir scellé : clés exactes et préfixes connus par ruban logique."""

    def __init__(self, root: Path) -> None:
        try:
            etat = json.loads((root / ETAT_COFFRE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            etat = {}
        self.par_cle = {_cle(k): v for k, v in etat.items() if isinstance(v, dict)}
        self.prefixes: dict[str, set[tuple[int, str]]] = {}
        for k, v in self.par_cle.items():
            ens = self.prefixes.setdefault(_tronc(PurePosixPath(k).name), set())
            if v.get("prefixe_octets") and v.get("prefixe_sha256"):
                ens.add((int(v["prefixe_octets"]), str(v["prefixe_sha256"])))
            for p in v.get("prefixes_precedents") or []:
                if isinstance(p, list) and len(p) == 2 and p[0] and p[1]:
                    ens.add((int(p[0]), str(p[1])))





def verdict_scellement(chemin: Path, rel: str, taille: int, coffre: Coffre, *, verifier_sha: bool) -> tuple[str, str]:
    """(verdict, détail) d'un ruban de collecte au regard de l'état du certificateur."""
    e = coffre.par_cle.get(_cle(rel))
    nom = chemin.name
    if nom.endswith(".gz"):  # zstd-ok: archive de SOURCE (gzip par blocs), jamais convertie
        idx = chemin.with_name(nom + ".idx.json")
        if idx.is_file():
            try:
                d = json.loads(idx.read_text(encoding="utf-8"))
                empreinte = str(d["sha256_clair"])
                if (int(d["taille_clair"]), empreinte) in coffre.prefixes.get(_tronc(nom), set()) and \
                        int(d["octets_archive"]) == taille:
                    if not verifier_sha:
                        return "SCELLE_SELON_INDEX", "index lié à un préfixe scellé ; contenu actuel non relu"
                    if _sha256_contenu_gzip(chemin) == empreinte:
                        return "SCELLE", "archive compressée : SHA-256 du JSONL vérifié"
                    return "A_PROUVER", "archive modifiée depuis son index"
            except (OSError, EOFError, ValueError, KeyError, zlib.error) as exc:
                _noter_echec("datasets/recensement_donnees.py:coffre_prefix", exc)
        if e and int(e.get("taille", -1)) == taille:
            attendu = e.get("sha256")
            if isinstance(attendu, str) and len(attendu) == 64:
                if not verifier_sha:
                    return "SCELLE_SELON_ETAT", "état du certificateur lié à ce fichier ; contenu actuel non relu"
                try:
                    if _sha256_contenu_gzip(chemin) == attendu:
                        return "SCELLE", "archive scellée : SHA-256 du JSONL vérifié"
                except (OSError, EOFError, ValueError, zlib.error) as exc:
                    _noter_echec("datasets/recensement_donnees.py:archive_illisible", exc)   # 30/11 : avalee mais COMPTEE
            return "A_PROUVER", "taille identique à l'état, SHA-256 du contenu absent ou différent"
        if e:
            return "EN_COURS", "archive modifiée depuis son scellement"
        if coffre.prefixes.get(_tronc(nom)):
            # 23/11/2026 : une ROTATION dont le ruban vivant a été scellé au fil de l'eau. Son contenu est sans doute
            # déjà au coffre, mais l'état n'en garde plus la preuve (8 préfixes par chemin). La sceller en entier
            # créerait des doublons : elle se PROUVE par identité, elle ne se scelle pas à l'aveugle.
            return "A_PROUVER", "rotation d'un ruban scellé au fil de l'eau ; preuve d'état périmée"
        return "A_SCELLER", "archive jamais scellée"
    if e:
        scelle = int(e.get("prefixe_octets") or e.get("taille") or 0)
        if scelle > taille:
            return "A_PROUVER", "ruban raccourci depuis son scellement ; contenu actuel inconnu"
        if scelle == taille:
            attendu = (e.get("prefixe_sha256") if e.get("prefixe_octets") == taille
                       else e.get("sha256") if e.get("taille") == taille else None)
            if not isinstance(attendu, str) or len(attendu) != 64:
                return "A_PROUVER", "empreinte du contenu scellé absente ou invalide"
            if not verifier_sha:
                return "SCELLE_SELON_ETAT", "état lié au ruban ; contenu actuel non relu"
            try:
                if _sha256_fichier(chemin) == attendu:
                    return "SCELLE", "SHA-256 du ruban courant vérifié"
            except OSError as exc:
                _noter_echec("datasets/recensement_donnees.py:ruban_illisible", exc)   # 30/11 : avalee mais COMPTEE
            return "A_PROUVER", "contenu courant absent, illisible ou différent de l'état"
        return "EN_COURS", f"{taille - scelle:,} octets attendent le prochain passage"
    connus = {n for n, _ in coffre.prefixes.get(_tronc(nom), set())}
    if taille in connus:
        if not verifier_sha:
            return "SCELLE_SELON_ETAT", "longueur d'un préfixe scellé ; empreinte non relue"
        sha = _sha256_fichier(chemin)
        if (taille, sha) in coffre.prefixes.get(_tronc(nom), set()):
            return "SCELLE", "contenu identique à un préfixe scellé (ruban déplacé)"
    return "A_SCELLER", "aucune trace au coffre"


def _verdict_de_la_preuve(preuves: dict, shards_au_coffre: set[str], rel: str, entree_os: Any,
                          verdict: str, detail: str) -> tuple[str, str]:
    """Un « à prouver » devient SCELLE si ``tools/prouver_scellement.py`` l'a prouvé par identité, sur CE contenu
    (taille et date inchangées), et que ses lignes absentes, s'il y en avait, sont au coffre."""
    p = preuves.get(rel)
    if not isinstance(p, dict):
        return verdict, detail
    try:
        st = entree_os.stat()
    except OSError:
        return verdict, detail
    if p.get("taille") != st.st_size or p.get("mtime_ns") != st.st_mtime_ns:
        return verdict, "preuve périmée : le fichier a changé depuis"
    ruban = p.get("ruban_des_absentes")
    if ruban and not any(ruban.replace(".gz", "").replace(".jsonl", "") + s in shards_au_coffre for s in SUFFIXES_RUBANS):  # zstd-ok: tronc de la SOURCE ; fragment gzip ou zstd
        return verdict, f"prouvé ; ses {p.get('absentes_versees')} ligne(s) absente(s) attendent leur scellement"
    return "SCELLE_SELON_PREUVE", (f"prouvé par identité au passage : {p.get('presentes')} ligne(s) déjà au coffre"
                                  + (f", {p.get('absentes_versees')} absente(s) versée(s)" if ruban else ""))





def recenser(root: Path, *, verifier_sha: bool = False, max_listes: int = 200, travailleurs: int = 0,
             progress_callback: Callable[[dict[str, Any]], None] | None = None,
             audit_des_magasins: bool = True) -> dict[str, Any]:
    """Parcourt le projet et rend la couverture. Ne modifie rien (travailleurs >= 2 : magasins en parallele)."""
    root = Path(root).resolve()
    t0 = time.time()
    coffre = Coffre(root)
    manifestes = {z.motif: _manifeste_externe(root, z.motif) for z in ZONES if z.genre == "EXTERNE"}
    try:
        preuves = json.loads((root / PREUVES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        preuves = {}
    try:
        index = json.loads((root / INDEX_COFFRE).read_text(encoding="utf-8"))
        shards_au_coffre = {PurePosixPath(str(s.get("shard"))).name.split("__", 1)[-1]
                            for s in index.get("shards", []) if isinstance(s, dict)}
    except (OSError, ValueError, AttributeError):
        shards_au_coffre = set()
    totaux: dict[str, list[int]] = {}
    zones_vues: dict[str, dict[str, Any]] = {}
    listes: dict[str, list[dict[str, Any]]] = {"INCONNU": [], "A_SCELLER": [], "A_PROUVER": [], "EXTERNE_NON_MANIFESTE": [],
                                               DC.DONNEES_HORS_ZONE: [], DC.DONNEES_SANS_FAMILLE: []}
    a_sceller: list[dict[str, Any]] = []
    a_prouver_gz: list[dict[str, Any]] = []
    non_parcourus: dict[str, str] = {}
    erreurs_parcours: list[dict[str, str]] = []
    erreurs_parcours_count = 0
    liens_symboliques_non_suivis = 0
    echantillons_liens_symboliques: list[str] = []
    fichiers_de_controle = 0
    octets_de_controle = 0
    echantillons_de_controle: list[str] = []
    fichiers_vus = dossiers_vus = entrees_vues = 0
    dernier_signal_projet = time.monotonic()
    if progress_callback is not None:
        progress_callback({"stage": "PARCOURS_PROJET", "dossiers_vus": 0, "entrees_vues": 0,
                           "fichiers_de_donnees": 0, "fichiers_de_controle": 0, "chemin": "."})

    def noter_erreur_parcours(rel: str, operation: str, exc: OSError) -> None:
        nonlocal erreurs_parcours_count
        erreurs_parcours_count += 1
        if len(erreurs_parcours) < max_listes:
            erreurs_parcours.append({
                "path": rel or ".",
                "operation": operation,
                "error": type(exc).__name__,
            })

    class ParcoursDossier:
        """Stream one directory and convert I/O failures into an incomplete scan."""

        def __init__(self, path: Path, rel: str):
            self.path = path
            self.rel = rel
            self.it = None

        def __enter__(self):
            try:
                self.it = os.scandir(self.path)
            except OSError as exc:
                noter_erreur_parcours(self.rel, "ouvrir_dossier", exc)
            return self

        def __iter__(self):
            return self

        def __next__(self):
            if self.it is None:
                raise StopIteration
            try:
                return next(self.it)
            except StopIteration:
                raise
            except OSError as exc:
                noter_erreur_parcours(self.rel, "iterer_dossier", exc)
                try:
                    self.it.close()
                except OSError as fermeture:
                    noter_erreur_parcours(self.rel, "fermer_dossier", fermeture)
                self.it = None
                raise StopIteration from exc

        def __exit__(self, *_):
            if self.it is not None:
                try:
                    self.it.close()
                except OSError as exc:
                    noter_erreur_parcours(self.rel, "fermer_dossier", exc)
                self.it = None
            return False

    def noter(verdict: str, rel: str, taille: int, zone: str, detail: str, famille: str | None = None) -> None:
        t = totaux.setdefault(verdict, [0, 0])
        t[0] += 1
        t[1] += taille
        zv = zones_vues.setdefault(zone, {"fichiers": 0, "octets": 0, "verdicts": {}})
        zv["fichiers"] += 1
        zv["octets"] += taille
        zv["verdicts"][verdict] = zv["verdicts"].get(verdict, 0) + 1
        if verdict in listes and len(listes[verdict]) < max_listes:
            listes[verdict].append({"fichier": rel, "octets": taille, "detail": detail, "famille": famille})
        if verdict == "A_SCELLER" and famille:
            a_sceller.append({"fichier": rel, "famille": famille[0], "source": famille[1]})
        if verdict == "A_PROUVER" and famille and rel.endswith(".gz"):  # zstd-ok: archive de SOURCE
            # le certificateur sait prouver une archive .gz lui-même (identités du coffre préchargées sur sa période)
            a_prouver_gz.append({"fichier": rel, "famille": famille[0], "source": famille[1]})

    pile = [""]
    while pile:
        rel_d = pile.pop()
        dossiers_vus += 1
        with ParcoursDossier(root / rel_d if rel_d else root, rel_d) as it:
            for e in it:
                entrees_vues += 1
                maintenant = time.monotonic()
                if progress_callback is not None and maintenant - dernier_signal_projet >= 1.0:
                    progress_callback({"stage": "PARCOURS_PROJET", "dossiers_vus": dossiers_vus,
                                       "entrees_vues": entrees_vues,
                                       "fichiers_de_donnees": fichiers_vus,
                                       "fichiers_de_controle": fichiers_de_controle,
                                       "liens_symboliques_non_suivis": liens_symboliques_non_suivis,
                                       "chemin": rel_d or "."})
                    dernier_signal_projet = maintenant
                rel = f"{rel_d}/{e.name}" if rel_d else e.name
                try:
                    if e.is_symlink():
                        liens_symboliques_non_suivis += 1
                        if len(echantillons_liens_symboliques) < max_listes:
                            echantillons_liens_symboliques.append(rel)
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if e.name in ELAGUES:
                            continue
                        z = zone_de(rel)
                        if z is not None and z.genre in NON_PARCOURUS and _correspond(rel, z.motif) and \
                                len(rel.split("/")) == len(z.motif.split("/")):
                            non_parcourus[rel] = f"{z.genre} : {z.pourquoi}"
                            continue
                        pile.append(rel)
                        continue
                    if not e.is_file(follow_symlinks=False):
                        continue
                    taille = e.stat().st_size
                    if est_fichier_controle(e.name):
                        fichiers_de_controle += 1
                        octets_de_controle += taille
                        if len(echantillons_de_controle) < max_listes:
                            echantillons_de_controle.append(rel)
                        continue
                    if not est_donnee(e.name):
                        continue
                    fichiers_vus += 1
                except OSError as exc:
                    noter_erreur_parcours(rel, "inspecter_entree", exc)
                    continue
                z = zone_de(rel)
                nom_zone = z.motif if z else "(aucune règle)"
                if taille == 0 and (z is None or z.genre != "EXTERNE"):   # 12/12/2026 : même hors règle
                    noter("VIDE", rel, taille, nom_zone, "fichier vide : rien à certifier")
                elif z is None:                    # 6/12/2026 : lu par son CONTENU (detection_par_contenu)
                    v, d, f = DC.classer(Path(e.path))
                    noter(v, rel, taille, nom_zone, f"dossier sans règle ; {d}", f)
                elif z.genre == "EXTERNE":
                    sous = rel[len(z.motif) + 1:]
                    m = manifestes.get(z.motif, {}).get(sous)
                    if m:
                        noter("EXTERNE_VALIDE" if m.get("statut") == "EXTERNAL_VALIDATED" else "PAR_CONCEPTION",
                              rel, taille, nom_zone, str(m.get("statut")))
                    else:
                        noter("EXTERNE_NON_MANIFESTE", rel, taille, nom_zone, "fichier absent du manifeste")
                elif z.genre == "COLLECTE" and e.name in OPERATIONNELS:
                    noter("PAR_CONCEPTION", rel, taille, nom_zone, f"OPERATIONNEL : {OPERATIONNELS[e.name]}")
                elif z.genre == "COLLECTE":
                    motif = motif_non_certifie(e.name)
                    fam = detecter_famille(e.name) or (None if motif else _sniffer(Path(e.path)))
                    if fam is None:                # sans motif : lu par son CONTENU (6/12/2026)
                        v, d, f = ("PAR_CONCEPTION", motif, None) if motif else DC.classer(Path(e.path))
                        noter(v, rel, taille, nom_zone, d, f)
                    else:
                        v, detail = verdict_scellement(Path(e.path), rel, taille, coffre, verifier_sha=verifier_sha)
                        session = rel.split("/")[2] if rel.startswith("runtime/archive/session_") else ""
                        # la garantie de l'archiveur prime sur la règle des rotations : une session archivée (même
                        # compressée) n'est PAS une rotation d'un ruban vivant
                        if v in ("A_SCELLER", "A_PROUVER") and session:
                            if session[len("session_"):] >= REGLE_ARCHIVEUR_DEPUIS:
                                v, detail = "SCELLE_SELON_ARCHIVEUR", (
                                    "garanti à l'archivage par la règle du 11/11/2026 ; contenu actuel non relu")
                            else:
                                v, detail = "A_PROUVER", "session antérieure à la règle de l'archiveur, sans trace d'état"
                        if v == "A_PROUVER":
                            v, detail = _verdict_de_la_preuve(preuves, shards_au_coffre, rel, e, v, detail)
                        noter(v, rel, taille, nom_zone, detail, fam)
                else:
                    noter("PAR_CONCEPTION", rel, taille, nom_zone, f"{z.genre} : {z.pourquoi}")
    bloquants = sum(totaux.get(v, [0])[0] for v in BLOQUANTS)
    n = sum(t[0] for t in totaux.values())
    parcours_complet = erreurs_parcours_count == 0 and liens_symboliques_non_suivis == 0
    couverture_parcours = (
        round(100.0 * (n - bloquants) / n, 4)
        if parcours_complet and n else (0.0 if parcours_complet else None)
    )
    parcours_certifie = parcours_complet and n > 0 and bloquants == 0
    preuves_non_relues = sum(totaux.get(v, [0])[0] for v in (
        "SCELLE_SELON_INDEX", "SCELLE_SELON_ETAT", "SCELLE_SELON_PREUVE", "SCELLE_SELON_ARCHIVEUR"))
    statuts_recus = _statuts_recus_magasins(root) if non_parcourus else {}
    magasins = {}
    for rel in sorted(non_parcourus):
        if not non_parcourus[rel].startswith("MAGASIN :"):
            continue
        preuve = PREUVES_INDICATIVES_MAGASINS.get(rel)
        magasins[rel] = {
            "statut": "EXHAUSTIVITE_NON_PROUVEE",
            "recu_statut": statuts_recus.get(rel, "RECU_ABSENT"),
            "preuve_indicative": preuve,
            "preuve_presente": bool(preuve and not (root / preuve).is_symlink() and (root / preuve).is_file()),
            "motif": non_parcourus[rel],
        }
    erreurs_magasins, catalogue_safe = auditer_magasins_et_catalogue(   # 6/12 : sans audit = « non vérifiés ici »
        root, magasins, verifier_sha=verifier_sha, max_listes=max_listes,
        progress_callback=progress_callback, travailleurs=travailleurs) if audit_des_magasins else (0, {})
    unpacked_physical = (magasins.get("runtime/recovery", {}).get("inventaire_physique", {})
                         .get("sorties_alinasync", {}))
    alinasync = _auditer_chaine_alinasync(root, catalogue_safe, unpacked_physical) if audit_des_magasins else {}
    audits_locaux = (magasins.get("runtime/coffre_certifie/local", {})
                     .get("inventaire_physique", {}).get("réconciliation_local_index", {}))
    integrite_magasins_ok = (
        erreurs_magasins == 0
        and not magasins
        and catalogue_safe.get("statut") == "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES"
        and audits_locaux.get("statut") == "PARITÉ_ET_SHA_VÉRIFIÉS"
    )
    return {
        "schema": "hypersmart.recensement_donnees.v2", "genere_ms": int(time.time() * 1000),
        "duree_s": round(time.time() - t0, 1), "dossiers_parcourus": dossiers_vus,
        "entrees_parcourues": entrees_vues, "fichiers_de_donnees": n,
        "complet": parcours_complet,
        "couverture_pct": couverture_parcours,
        "perimetre_couverture_pct": "fichiers de données; reçus et sidecars comptés séparément",
        "cent_pour_cent_parcours": parcours_certifie,
        "cent_pour_cent": parcours_certifie and integrite_magasins_ok and preuves_non_relues == 0,
        "couverture_globale_pct": (couverture_parcours
                                    if parcours_certifie and integrite_magasins_ok and preuves_non_relues == 0
                                    else None),
        "preuves_non_relues": preuves_non_relues,
        "magasins_non_verifies": magasins,
        "erreurs_audit_magasins": erreurs_magasins,
        "catalogue_safe": catalogue_safe,
        "alinasync": alinasync,
        "erreurs_parcours": {"count": erreurs_parcours_count, "samples": erreurs_parcours},
        "liens_symboliques_non_suivis": liens_symboliques_non_suivis,
        "echantillons_liens_symboliques": echantillons_liens_symboliques,
        "fichiers_de_controle": fichiers_de_controle,
        "octets_de_controle": octets_de_controle,
        "echantillons_de_controle": echantillons_de_controle,
        "totaux": {k: {"fichiers": v[0], "octets": v[1]} for k, v in sorted(totaux.items())},
        "zones": dict(sorted(zones_vues.items(), key=lambda kv: -kv[1]["octets"])),
        "non_parcourus": non_parcourus, "listes": listes, "a_sceller": a_sceller, "a_prouver_gz": a_prouver_gz,
    }


def ecrire_rapport(root: Path, rapport: dict[str, Any]) -> Path:
    chemin = Path(root) / RAPPORT
    chemin.parent.mkdir(parents=True, exist_ok=True)
    # Chaque passe possède son propre temporaire : deux certificateurs ne doivent jamais écrire dans le même .tmp.
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=chemin.parent,
                                         prefix=chemin.name + ".", suffix=".tmp", delete=False) as flux:
            tmp = Path(flux.name)
            json.dump(rapport, flux, ensure_ascii=False, indent=1)
            flux.flush()
            os.fsync(flux.fileno())
        for i in range(8):
            try:
                os.replace(tmp, chemin)
                break
            except PermissionError:
                if i == 7:
                    raise
                time.sleep(0.25 * (i + 1))
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return chemin


__all__ = ["ZONES", "Zone", "zone_de", "est_donnee", "recenser", "ecrire_rapport", "verdict_scellement", "Coffre"]
