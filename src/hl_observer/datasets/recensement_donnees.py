"""Recensement des données parcourues et déclaration des magasins hors parcours.

Demande de l'opérateur (23/11/2026) : « le certificateur n'oublie aucune donnée dans l'ensemble du dossier du
projet », avec un scan rapide. Ce module ne réutilise PAS la découverte du certificateur (``collecter_fichiers``) :
une couverture mesurée par l'outil qu'elle juge serait de 100 % par construction.

Méthode :
1. Une table de ZONES, apprise de l'inventaire réel du 23/11 (9,2 M fichiers, 87 241 dossiers) : chaque dossier de
   données y a sa règle. Les MAGASINS auto-vérifiés (ticks, SAFE, coffre, recovery…) et l'ENVIRONNEMENT (venv,
   Python embarqué) ne sont pas parcourus fichier par fichier : leurs manifestes sont des preuves distinctes. Le
   balayage passe ainsi de ~9 M à ~0,15 M fichiers.
2. Tout fichier de données hors de ces arbres reçoit un verdict :
   ``SCELLE`` (le coffre en détient tout), ``EN_COURS`` (ruban vivant, la fin attend le passage suivant),
   ``A_SCELLER`` (zone de collecte, famille connue, rien au coffre), ``EXTERNE_VALIDE`` / ``EXTERNE_NON_MANIFESTE``,
   ``PAR_CONCEPTION`` (dérivé, rapport, quarantaine, journal… avec son motif) ou ``INCONNU``.
3. Le pourcentage ne concerne que les fichiers parcourus. Une couverture globale de 100 % exige en plus une preuve
   d'exhaustivité de chaque magasin ; la simple présence d'un manifeste ne constitue pas cette preuve.
Lecture seule : ce module n'écrit que son rapport. Les ``A_SCELLER`` sont rendus au certificateur, qui les scelle.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import tempfile
import time
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from hl_observer.datasets.coffre_certifie import detecter_famille, motif_non_certifie, sniffer_famille
from hl_observer.ops.echec_silencieux import noter as _noter_echec

EXTENSIONS_DONNEES = (".jsonl", ".jsonl.gz", ".ndjson", ".csv", ".csv.gz", ".parquet", ".lz4", ".zst", ".npz",
                      ".feather", ".arrow", ".sqlite", ".db")
RAPPORT = Path("runtime") / "coffre_certifie" / "COUVERTURE_PROJET.json"
ETAT_COFFRE = Path("runtime") / "coffre_certifie" / "SOURCES_TRAITEES.json"
INDEX_COFFRE = Path("runtime") / "coffre_certifie" / "LOCAL_INDEX.json"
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
)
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


def _statuts_recus_magasins(root: Path) -> dict[str, str]:
    """Lit les reçus existants sans transformer un inventaire en preuve physique globale."""
    chemin = root / "runtime/coffre_certifie/COFFRE_INDEX.json"
    try:
        if chemin.is_symlink():
            return {}
        index = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {}
    if not isinstance(index, dict) or not isinstance(index.get("tiers"), dict):
        return {}
    tiers = index["tiers"]
    safe = tiers.get("SAFE_CLOUD") if isinstance(tiers.get("SAFE_CLOUD"), dict) else {}
    alinasync = safe.get("alinasync") if isinstance(safe.get("alinasync"), dict) else {}
    catalogue = root / "catalog/DATA_INDEX.json"
    try:
        if catalogue.is_symlink():
            raise OSError("catalogue externe au projet")
        sha_actif = hashlib.sha256(catalogue.read_bytes()).hexdigest()
    except OSError:
        sha_actif = None
    catalogue_courant = (
        sha_actif is not None
        and safe.get("catalog_sha256") == sha_actif
        and safe.get("catalogue_statut") == "PARTITIONS_VERIFIEES"
    )
    catalogue_statut = "RACINE_CATALOGUE_LIEE_SELON_RECU" if catalogue_courant else "CATALOGUE_NON_PROUVE_COURANT"
    statuts = {"catalog": catalogue_statut, "datasets": catalogue_statut}
    for magasin, cle in (("runtime/recovery", "restauration"),
                         ("runtime/research_lab/copy_vault_safe", "decompression")):
        recu = alinasync.get(cle)
        statuts[magasin] = str(recu.get("statut") or "RECU_INCONNU") if isinstance(recu, dict) else "RECU_ABSENT"
    ticks = tiers.get("MARKET_TICKS_STORE")
    if isinstance(ticks, dict):
        if ticks.get("anomalies"):
            statuts["runtime/data/market_ticks"] = "ANOMALIES_DANS_LE_RECU"
        elif ticks.get("complet") is True:
            statuts["runtime/data/market_ticks"] = "VERIFIE_SELON_RECU"
        else:
            statuts["runtime/data/market_ticks"] = "VERIFICATION_PARTIELLE"
    statuts["runtime/coffre_certifie/local"] = (
        "INDEX_PRESENT_SANS_EXHAUSTIVITE"
        if isinstance(tiers.get("LOCAL"), dict) and (root / INDEX_COFFRE).is_file()
        and not (root / INDEX_COFFRE).is_symlink() else "RECU_ABSENT"
    )
    return statuts
#: verdicts qui empêchent les 100 %
BLOQUANTS = ("INCONNU", "A_SCELLER", "A_PROUVER", "EN_COURS", "EXTERNE_NON_MANIFESTE")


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
    return any(n.endswith(e) for e in EXTENSIONS_DONNEES)


def _cle(rel: str) -> str:
    return rel.replace("\\", "/").lower()


def _tronc(nom: str) -> str:
    import re
    base = nom[:-3] if nom.endswith(".gz") else nom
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


def _sha256_fichier(chemin: Path) -> str:
    h = hashlib.sha256()
    with chemin.open("rb") as f:
        for bloc in iter(lambda: f.read(4 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def _sha256_contenu_gzip(chemin: Path) -> str:
    """Même identité logique que le registre du certificateur : JSONL décompressé."""
    h = hashlib.sha256()
    with gzip.open(chemin, "rb") as flux:
        for bloc in iter(lambda: flux.read(4 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def verdict_scellement(chemin: Path, rel: str, taille: int, coffre: Coffre, *, verifier_sha: bool) -> tuple[str, str]:
    """(verdict, détail) d'un ruban de collecte au regard de l'état du certificateur."""
    e = coffre.par_cle.get(_cle(rel))
    nom = chemin.name
    if nom.endswith(".gz"):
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
                except (OSError, EOFError, ValueError, zlib.error):
                    pass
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
            except OSError:
                pass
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
    if ruban and ruban.replace(".gz", "").replace(".jsonl", "") + ".jsonl.gz" not in shards_au_coffre:
        return verdict, f"prouvé ; ses {p.get('absentes_versees')} ligne(s) absente(s) attendent leur scellement"
    return "SCELLE_SELON_PREUVE", (f"prouvé par identité au passage : {p.get('presentes')} ligne(s) déjà au coffre"
                                  + (f", {p.get('absentes_versees')} absente(s) versée(s)" if ruban else ""))


def _sniffer(chemin: Path) -> tuple[str, str] | None:
    try:
        ouvrir = gzip.open if chemin.name.endswith(".gz") else open
        with ouvrir(chemin, "rt", encoding="utf-8", errors="replace") as f:
            for ligne in f:
                if ligne.strip():
                    return sniffer_famille(json.loads(ligne))
    except (OSError, ValueError, EOFError):
        return None
    return None


def _manifeste_externe(root: Path, dossier: str) -> dict[str, Any]:
    try:
        return json.loads((root / dossier / "MANIFESTE.json").read_text(encoding="utf-8")).get("fichiers", {})
    except (OSError, ValueError, AttributeError):
        return {}


def recenser(root: Path, *, verifier_sha: bool = False, max_listes: int = 200) -> dict[str, Any]:
    """Parcourt le projet et rend la couverture. Ne modifie rien."""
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
    listes: dict[str, list[dict[str, Any]]] = {"INCONNU": [], "A_SCELLER": [], "A_PROUVER": [],
                                               "EXTERNE_NON_MANIFESTE": []}
    a_sceller: list[dict[str, Any]] = []
    a_prouver_gz: list[dict[str, Any]] = []
    non_parcourus: dict[str, str] = {}
    erreurs_parcours: list[dict[str, str]] = []
    erreurs_parcours_count = 0
    fichiers_vus = dossiers_vus = 0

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
        if verdict == "A_PROUVER" and famille and rel.endswith(".gz"):
            # le certificateur sait prouver une archive .gz lui-même (identités du coffre préchargées sur sa période)
            a_prouver_gz.append({"fichier": rel, "famille": famille[0], "source": famille[1]})

    pile = [""]
    while pile:
        rel_d = pile.pop()
        dossiers_vus += 1
        with ParcoursDossier(root / rel_d if rel_d else root, rel_d) as it:
            for e in it:
                rel = f"{rel_d}/{e.name}" if rel_d else e.name
                try:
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
                    if not e.is_file(follow_symlinks=False) or not est_donnee(e.name):
                        continue
                    fichiers_vus += 1
                    taille = e.stat().st_size
                except OSError as exc:
                    noter_erreur_parcours(rel, "inspecter_entree", exc)
                    continue
                z = zone_de(rel)
                nom_zone = z.motif if z else "(aucune règle)"
                if z is None:
                    noter("INCONNU", rel, taille, nom_zone, "dossier sans règle de recensement")
                elif z.genre == "EXTERNE":
                    sous = rel[len(z.motif) + 1:]
                    m = manifestes.get(z.motif, {}).get(sous)
                    if m:
                        noter("EXTERNE_VALIDE" if m.get("statut") == "EXTERNAL_VALIDATED" else "PAR_CONCEPTION",
                              rel, taille, nom_zone, str(m.get("statut")))
                    else:
                        noter("EXTERNE_NON_MANIFESTE", rel, taille, nom_zone, "fichier absent du manifeste")
                elif taille == 0:
                    noter("VIDE", rel, taille, nom_zone, "fichier vide : rien à certifier")
                elif z.genre == "COLLECTE" and e.name in OPERATIONNELS:
                    noter("PAR_CONCEPTION", rel, taille, nom_zone, f"OPERATIONNEL : {OPERATIONNELS[e.name]}")
                elif z.genre == "COLLECTE":
                    motif = motif_non_certifie(e.name)
                    fam = detecter_famille(e.name) or (None if motif else _sniffer(Path(e.path)))
                    if fam is None:
                        noter("PAR_CONCEPTION" if motif else "INCONNU", rel, taille, nom_zone,
                              motif or "zone de collecte, famille non reconnue (ni par le nom, ni par le contenu)")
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
    parcours_complet = erreurs_parcours_count == 0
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
    return {
        "schema": "hypersmart.recensement_donnees.v2", "genere_ms": int(time.time() * 1000),
        "duree_s": round(time.time() - t0, 1), "dossiers_parcourus": dossiers_vus, "fichiers_de_donnees": n,
        "complet": parcours_complet,
        "couverture_pct": couverture_parcours,
        "perimetre_couverture_pct": "fichiers parcourus hors magasins et environnements",
        "cent_pour_cent_parcours": parcours_certifie,
        "cent_pour_cent": parcours_certifie and not magasins and preuves_non_relues == 0,
        "couverture_globale_pct": couverture_parcours if not magasins and preuves_non_relues == 0 else None,
        "preuves_non_relues": preuves_non_relues,
        "magasins_non_verifies": magasins,
        "erreurs_parcours": {"count": erreurs_parcours_count, "samples": erreurs_parcours},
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
