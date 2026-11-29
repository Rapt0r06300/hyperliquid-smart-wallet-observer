r"""Socle commun de la chasse a l'alpha (mission 2) : fenetres figees, chargement, registre.

TOUT ESSAI PASSE PAR ICI, pour trois raisons :

1. **Les fenetres sont figees dans le code**, pas dans la tete du chercheur. Une etude ne peut pas
   « deborder » sur la validation ou l'OOS par un filtre de date oublie : `charger()` exige le
   nom du segment et refuse `oos_final` tant que `--ouvrir-oos-final` n'est pas donne en clair.
2. **Chaque essai est compte.** `enregistrer()` ajoute une ligne au registre chaine (meme
   mecanisme que l'etude de copiabilite : `append_ledger`, SHA du precedent). Le nombre total
   d'essais sert a corriger la significativite ; un essai non enregistre est un essai cache.
3. **Une seule source pour les couts.** Les frais viennent de `research.cost_model`, pas d'une
   constante recopiee.

Segments (figes le 22/11/2026, AVANT tout resultat) :

    exploration   26/04/2026 -> 31/08/2026   on y cherche
    validation    01/09/2026 -> 25/10/2026   consultee UNE fois par hypothese figee
    execution     26/10/2026 -> 12/11/2026   prix d'execution au BBO observe
    oos_final     13/11/2026 -> ...          VERROUILLE

⚠️ Biais de survie : l'univers est celui des « leaders lents » retenus en novembre 2026. Tout
resultat qui suit leur DIRECTION est flatte sur le passe ; seules les differences conditionnelles
et les effets de structure de marche s'y mesurent proprement.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import pathlib
import sys
import time
from typing import Any

RACINE = pathlib.Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

CACHE = RACINE / "runtime" / "research_lab" / "data" / "goal2_cache"
REGISTRE = RACINE / "runtime" / "reports" / "copy_vault_quant_lab" / "goal2" / "ESSAIS.ndjson"
HEURE_MS = 3_600_000
JOUR_MS = 86_400_000
CACHE_MANIFEST_SCHEMA = "alina.goal2.cache.v2"
_CACHE_CODE_FILES = (
    pathlib.Path(__file__),
    pathlib.Path(__file__).with_name("goal2_construire_cache.py"),
    RACINE / "src" / "hl_observer" / "research" / "cost_model.py",
)


def _sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with pathlib.Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def cache_code_sha256() -> str:
    """Identite du producteur, du lecteur et du modele de couts des tables Goal2."""
    digest = hashlib.sha256()
    for path in _CACHE_CODE_FILES:
        digest.update(path.name.encode("utf-8"))
        digest.update(_sha256_file(path).encode("ascii"))
    return digest.hexdigest()


def source_index_sha256(root: pathlib.Path = RACINE) -> str:
    index = pathlib.Path(root) / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"
    return _sha256_file(index)


def cache_manifest_header(root: pathlib.Path = RACINE) -> dict[str, Any]:
    """Entete de provenance. Ces caches sont locaux/exploratoires, jamais une preuve SAFE."""
    import pandas as pd
    import pyarrow

    return {
        "schema": CACHE_MANIFEST_SCHEMA,
        "data_tier": "LOCAL_CERTIFIED_EXPLORATORY",
        "economic_proof_allowed": False,
        "source_index_sha256": source_index_sha256(root),
        "code_sha256": cache_code_sha256(),
        "runtime": {"python": list(sys.version_info[:3]), "pandas": pd.__version__,
                    "pyarrow": pyarrow.__version__},
    }


def cache_table_entry(path: pathlib.Path, *, source_shards: list[dict[str, str]],
                      parameters: dict[str, Any] | None = None) -> dict[str, Any]:
    sources = sorted(source_shards, key=lambda item: item["shard"])
    source_identity = hashlib.sha256(json.dumps(
        sources, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return {
        "file": pathlib.Path(path).name,
        "sha256": _sha256_file(path),
        "source_shards": sources,
        "source_shards_sha256": source_identity,
        "parameters": parameters or {},
    }


def write_cache_manifest(cache_dir: pathlib.Path, manifest: dict[str, Any]) -> None:
    """Ecrit le manifeste atomiquement, avec vidage disque avant publication."""
    cache_dir = pathlib.Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / "MANIFESTE.json"
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(manifest, stream, ensure_ascii=False, sort_keys=True, indent=1)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, target)


def valider_cache_table(table: str, *, cache_dir: pathlib.Path | None = None,
                        root: pathlib.Path | None = None) -> pathlib.Path:
    """Refuse les caches absents, périmés, altérés ou non reliés à l'index local courant."""
    if not table or pathlib.Path(table).name != table or table in {".", ".."}:
        raise ValueError(f"nom de table Goal2 invalide: {table!r}")
    cache_dir = pathlib.Path(cache_dir or CACHE)
    root = pathlib.Path(root or RACINE)
    target = cache_dir / f"{table}.parquet"
    manifest_path = cache_dir / "MANIFESTE.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entry = manifest["tables"][table]
        expected_header = cache_manifest_header(root)
        if any(manifest.get(key) != value for key, value in expected_header.items()):
            raise ValueError("identité de provenance ou de code périmée")
        if (manifest.get("data_tier") != "LOCAL_CERTIFIED_EXPLORATORY"
                or manifest.get("economic_proof_allowed") is not False):
            raise ValueError("niveau de preuve Goal2 non admissible")
        if entry.get("file") != target.name or entry.get("sha256") != _sha256_file(target):
            raise ValueError("empreinte du parquet absente ou différente")
        sources = entry.get("source_shards")
        if not isinstance(sources, list) or any(
            not isinstance(item, dict) or not item.get("shard") or not item.get("sha256")
            for item in sources
        ):
            raise ValueError("provenance des shards absente")
        if not isinstance(entry.get("parameters"), dict):
            raise ValueError("paramètres de construction absents")
        index_path = root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"
        index_bytes = index_path.read_bytes()
        if hashlib.sha256(index_bytes).hexdigest() != expected_header["source_index_sha256"]:
            raise ValueError("LOCAL_INDEX a changé pendant la validation du cache")
        indexed = {str(item.get("shard")): str(item.get("sha256"))
                   for item in json.loads(index_bytes).get("shards", [])}
        if any(indexed.get(item["shard"]) != item["sha256"] for item in sources):
            raise ValueError("un shard source n'est plus référencé par LOCAL_INDEX")
        source_identity = hashlib.sha256(json.dumps(
            sorted(sources, key=lambda item: item["shard"]), sort_keys=True,
            separators=(",", ":")).encode("utf-8")).hexdigest()
        if entry.get("source_shards_sha256") != source_identity:
            raise ValueError("empreinte des sources différente")
    except (OSError, json.JSONDecodeError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"MANIFESTE Goal2 invalide pour {table}: {exc}") from exc
    return target


def _ms(annee: int, mois: int, jour: int) -> int:
    return int(dt.datetime(annee, mois, jour, tzinfo=dt.UTC).timestamp() * 1000)


#: Bornes [debut, fin[ en millisecondes UTC. Ne JAMAIS les modifier apres un resultat.
SEGMENTS: dict[str, tuple[int, int]] = {
    "exploration": (_ms(2026, 4, 26), _ms(2026, 9, 1)),
    "validation": (_ms(2026, 9, 1), _ms(2026, 10, 26)),
    "execution": (_ms(2026, 10, 26), _ms(2026, 11, 13)),
    "oos_final": (_ms(2026, 11, 13), _ms(2027, 1, 1)),
    # Deux moities du segment d'execution, figees le 22/11 AVANT toute lecture (essai L2-fin) :
    # A pour chercher un horizon a la minute, B pour le confirmer une seule fois.
    "execution_a": (_ms(2026, 10, 26), _ms(2026, 11, 4)),
    "execution_b": (_ms(2026, 11, 4), _ms(2026, 11, 13)),
}
SEGMENTS_OUVERTS = ("exploration", "validation", "execution", "execution_a", "execution_b")


def bornes(segment: str, *, ouvrir_oos_final: bool = False) -> tuple[int, int]:
    if segment not in SEGMENTS:
        raise ValueError(f"segment inconnu : {segment!r} ; attendus : {sorted(SEGMENTS)}")
    if segment == "oos_final" and not ouvrir_oos_final:
        raise PermissionError(
            "OOS_FINAL_VERROUILLE : ce segment ne s'ouvre qu'une fois, pour une regle deja figee, "
            "et sur demande explicite (`ouvrir_oos_final=True`).")
    return SEGMENTS[segment]


def frais_aller_retour_bps() -> float:
    """Frais taker aller-retour Hyperliquid, lus a la source unique du depot."""
    from hl_observer.research.cost_model import fees_roundtrip_taker_bps

    return float(fees_roundtrip_taker_bps("hyperliquid"))


def charger(table: str, segment: str, *, marge_avant_ms: int = 0, marge_apres_ms: int = 0,
            ouvrir_oos_final: bool = False):
    """Une table du cache, bornee au segment. Les marges servent aux PRIX seulement.

    `marge_apres_ms` existe parce qu'un rendement futur a besoin de bougies posterieures au
    signal ; elle ne doit jamais servir a lire des SIGNAUX hors segment. Elle est en outre
    rabotee pour ne jamais mordre sur l'OOS final.
    """
    import pandas as pd

    debut, fin = bornes(segment, ouvrir_oos_final=ouvrir_oos_final)
    colonne = "t_ms" if table.startswith("candles") else "ts_ms"
    haut = fin + marge_apres_ms
    if not ouvrir_oos_final:
        haut = min(haut, SEGMENTS["oos_final"][0])
    cache_path = valider_cache_table(table)
    try:
        df = pd.read_parquet(cache_path)
    except Exception as exc:
        raise ValueError(f"cache Goal2 corrompu: {cache_path.name}: {exc}") from exc
    if colonne not in df.columns:
        raise ValueError(f"cache Goal2 {table!r} sans colonne temporelle {colonne!r}")
    return df[(df[colonne] >= debut - marge_avant_ms) & (df[colonne] < haut)].reset_index(drop=True)


def enregistrer(essai: dict[str, Any]) -> str:
    """Ajoute l'essai au registre chaine. Rend le SHA de la ligne."""
    from etude_copiabilite import append_ledger

    corps = {"schema": "alina.goal2.essai.v1", "enregistre_ms": int(time.time() * 1000), **essai}
    for clef in ("hypothese", "segment", "statut"):
        if clef not in corps:
            raise ValueError(f"essai sans `{clef}` : un essai se nomme, se situe et se conclut")
    return append_ledger(REGISTRE, corps)


def nombre_d_essais() -> int:
    if not REGISTRE.is_file():
        return 0
    return sum(1 for ligne in REGISTRE.read_text(encoding="utf-8").splitlines() if ligne.strip())


def ic_bootstrap_par_blocs(valeurs, blocs, *, tirages: int = 2000, graine: int = 20261122,
                           niveau: float = 0.95) -> tuple[float, float, float]:
    """(moyenne, borne basse, borne haute) par bootstrap de BLOCS entiers.

    Des evenements du meme jour ne sont pas independants (meme marche, memes leaders). Tirer les
    lignes une a une fabriquerait des intervalles trop etroits ; on tire donc les blocs (jours).
    """
    import numpy as np

    valeurs = np.asarray(valeurs, dtype=float)
    blocs = np.asarray(blocs)
    garde = np.isfinite(valeurs)
    valeurs, blocs = valeurs[garde], blocs[garde]
    if valeurs.size == 0:
        return float("nan"), float("nan"), float("nan")
    uniques, inverse = np.unique(blocs, return_inverse=True)
    sommes = np.bincount(inverse, weights=valeurs, minlength=uniques.size)
    comptes = np.bincount(inverse, minlength=uniques.size).astype(float)
    rng = np.random.default_rng(graine)
    tires = rng.integers(0, uniques.size, size=(tirages, uniques.size))
    moyennes = sommes[tires].sum(axis=1) / np.maximum(1.0, comptes[tires].sum(axis=1))
    bas, haut = np.quantile(moyennes, [(1 - niveau) / 2, 1 - (1 - niveau) / 2])
    return float(valeurs.mean()), float(bas), float(haut)
