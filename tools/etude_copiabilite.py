"""Étude de copiabilité Copy-Vault sur le coffre LOCAL certifié (PAPER / READ-ONLY, hors ligne).

Répond à : « que reste-t-il au copieur après observation et coûts ? » (voir
``hl_observer.backtesting.copy_vault_copiability``). Lit uniquement les shards du coffre LOCAL
dont le SHA-256 correspond à ``LOCAL_INDEX.json`` (sinon le shard est écarté et signalé).

Sorties :
* ``runtime/reports/copy_vault_quant_lab/copiabilite/<run>/resultat.json`` + ``RAPPORT.md`` ;
* ``.../copiabilite/EXPERIENCES.ndjson`` : registre chaîné (SHA du précédent) de toutes les
  expériences, résultats négatifs compris — jamais réécrit ;
* ``runtime/data/copy_vault_besoins_collecte.json`` : besoins transmis aux collecteurs.

Les résultats sont EXPLORATOIRES (tier LOCAL) : ni preuve économique, ni promotion de champion.
Aucun accès réseau, aucune collecte, aucun ordre.
"""
from __future__ import annotations

import argparse
import functools
import gzip
import hashlib
import inspect
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from hl_observer.datasets.flux_compresse import ouvrir_lecture

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from hl_observer.backtesting import coffre_tranches as TRANCHES  # noqa: E402
from hl_observer.backtesting import copy_vault_copiability as cop  # noqa: E402
from hl_observer.backtesting import copy_vault_event_study as evenements  # noqa: E402
from hl_observer.backtesting import copy_vault_leader_model as leader_model  # noqa: E402
from hl_observer.backtesting import copy_vault_order_intent as intentions  # noqa: E402
from hl_observer.backtesting import copy_vault_persistence as persistence  # noqa: E402
from hl_observer.backtesting import copy_vault_replication_paper as replication  # noqa: E402
from hl_observer.backtesting import copy_vault_research_planner as planificateur  # noqa: E402
from hl_observer.backtesting import copy_vault_roles_familles as ROLES  # noqa: E402
from hl_observer.backtesting import overfit_selection as OS  # noqa: E402
from hl_observer.backtesting import portage_couvert as portage  # noqa: E402
from hl_observer.collection.vault_portfolio_history import fusionner_points  # noqa: E402

PARSER_VERSION = "fills-v1"
PARSER_CACHE_SCHEMA = "copy-vault-fills-parser.v2"
REPORT_DIR = Path("runtime/reports/copy_vault_quant_lab/copiabilite")
NEEDS_PATH = Path("runtime/data/copy_vault_besoins_collecte.json")
CACHE_DIR = Path("runtime/research_lab/data/copiabilite_cache")  # sous « data/ » : ignoré par Git
CADENCE_BY_ARCHETYPE = {
    "DIRECTIONAL_SLOW": "PRIORITAIRE", "SWING": "STANDARD", "HFT": "ARCHIVE", "INSUFFICIENT": "DECOUVERTE",
}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


@functools.lru_cache(maxsize=16)
def _code_fingerprint(version: str, functions: tuple[Any, ...]) -> str:
    """Version de cache dérivée des fonctions productrices et du runtime numérique."""
    payload = {"version": version, "functions": [inspect.getsource(function) for function in functions],
               "python": list(sys.version_info[:2]), "numpy": np.__version__}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _cache_numpy_valide(path: Path, schema: str, fingerprint: str) -> bool:
    recu = _json_load(path.with_suffix(".json"), None)
    if not isinstance(recu, dict) or recu.get("schema") != schema or recu.get("fingerprint") != fingerprint:
        return False
    try:
        return recu.get("sha256") == _sha256_file(path)
    except OSError:
        return False


def _json_load(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _ecrire_cache_numpy(path: Path, schema: str, fingerprint: str, *, compresse: bool = False,
                        **arrays: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.stem}.{os.getpid()}.{threading.get_ident()}.tmp.npz")
    try:
        writer = np.savez_compressed if compresse else np.savez
        writer(tmp, **arrays)
        os.replace(tmp, path)
        _atomic_write_json(path.with_suffix(".json"), {"schema": schema, "fingerprint": fingerprint,
                                                        "sha256": _sha256_file(path)})
    finally:
        tmp.unlink(missing_ok=True)


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.2 * (attempt + 1))
    finally:
        tmp.unlink(missing_ok=True)


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, np.ndarray):
        return [_jsonable(v) for v in value.tolist()]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        return number if np.isfinite(number) else None
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


def select_shards(
    root: Path, wanted: dict[str, str] | None = None, *,
    coins: list[str] | None = None, debut_ms: int | None = None, fin_ms: int | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Shards du coffre LOCAL utilisables : présents ET de SHA-256 identique à l'index.

    ``wanted`` : famille -> fragment de nom exigé (vide = tous les shards de la famille).

    16/11/2026 — SÉLECTION BORNÉE (chantier 10). ``coins``/``debut_ms``/``fin_ms`` restreignent la
    lecture aux shards qui CROISENT réellement la fenêtre et les coins demandés, en déléguant la
    règle à ``coffre_tranches.selectionner`` — une seule règle de sélection dans tout le dépôt.
    Mesure : ``funding_history`` pèse 3 285 943 lignes ; BTC+ETH sur 30 jours en retient 6 shards
    sur 54. Le gain n'est pas que la mémoire : chaque shard écarté est un SHA-256 de moins à
    recalculer ici.

    Un shard **sans bornes de temps** (les 171 ``position`` et 192 ``trades_marche`` scellés avant
    le correctif d'horloge) est **gardé**, jamais écarté : on ne peut pas prouver qu'il est hors
    fenêtre, et l'exclure rétrécirait le corpus en silence. Il est signalé dans le diagnostic.
    """

    index_path = root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    coffre_root = (root / "runtime" / "coffre_certifie" / "local" / "shards").resolve()
    wanted = wanted or {"fills_forward": "vault_fills", "allmids": "", "book_l2": "", "asset_ctx": "",
                        "bbo": "", "micro_bbo": ""}
    selected: dict[str, list[dict[str, Any]]] = {family: [] for family in wanted}
    excluded: list[dict[str, Any]] = []
    # Pre-filtre borne : on ne garde que les shards qui croisent la fenetre et les coins. La regle
    # vit dans `coffre_tranches` pour ne pas exister en double dans le depot.
    retenus_bornes: dict[str, set[str]] = {}
    if coins or debut_ms is not None or fin_ms is not None:
        from hl_observer.backtesting import coffre_tranches as _TR

        tous = index.get("shards", [])
        for family in wanted:
            tri = _TR.selectionner(tous, famille=family, coins=coins,
                                   debut_ms=debut_ms, fin_ms=fin_ms)
            # Les « sans bornes » sont GARDES : on ne peut pas prouver qu'ils sont hors fenetre.
            retenus_bornes[family] = {str(x.get("shard")) for x in tri["retenus"]} | {
                str(x.get("shard")) for x in tri["sans_bornes"]}
            if tri["sans_bornes"]:
                excluded.append({
                    "shard": f"<{family}>", "reason": "gardes_sans_bornes_de_temps",
                    "n": len(tri["sans_bornes"]),
                    "note": "scelles avant le correctif d'horloge du 16/11 : non datables, donc non ecartables",
                })
            if tri["ecartes_temps"] or tri["ecartes_coin"]:
                excluded.append({
                    "shard": f"<{family}>", "reason": "hors_fenetre_ou_hors_coins",
                    "ecartes_temps": tri["ecartes_temps"], "ecartes_coin": tri["ecartes_coin"],
                })
    a_verifier: list[tuple[str, dict[str, Any], Path]] = []
    for entry in index.get("shards", []):
        family = entry.get("famille")
        if family not in wanted or wanted[family] not in str(entry.get("shard")):
            continue
        if family in retenus_bornes and str(entry.get("shard")) not in retenus_bornes[family]:
            continue
        path = root / str(entry["shard"])
        if not path.resolve().is_relative_to(coffre_root) or path.is_symlink():
            excluded.append({"shard": entry["shard"], "reason": "chemin_hors_coffre_local"})
            continue
        if not path.is_file():
            excluded.append({"shard": entry["shard"], "reason": "fichier_absent"})
            continue
        a_verifier.append((family, entry, path))
    # 24/11/2026 : le SHA-256 de chaque shard reste vérifié À L'OCTET, mais en parallèle (hashlib libère le GIL) :
    # ~75 s par étude en série pour ~12 Go, refaits par chacune des 8 études.
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=8) as pool:
        empreintes = list(pool.map(lambda item: _sha256_file(item[2]), a_verifier))
    for (family, entry, path), actual in zip(a_verifier, empreintes):
        if actual != entry.get("sha256"):
            excluded.append({"shard": entry["shard"], "reason": "sha256_different_de_l_index"})
            continue
        selected[family].append({"path": str(path), "sha256": actual, "shard": entry["shard"]})
    for family in selected:
        selected[family].sort(key=lambda item: item["shard"])
    return selected, excluded


def _parse_fills_shard(job: tuple[str, str, str]) -> tuple[str, int, dict[str, int]]:
    """Analyse un shard de fills (processus fils) ; résultat mis en cache par SHA du shard."""

    path, sha, cache_dir, lag = job
    suffix = "" if lag is None else f"-lag{int(lag)}"
    fingerprint = _fills_parser_fingerprint(PARSER_VERSION, np.__version__, pd.__version__,
                                            tuple(sys.version_info[:2]))
    cache = Path(cache_dir) / f"{PARSER_VERSION}-{fingerprint[:16]}{suffix}-{sha}.pkl"
    meta = cache.with_suffix(".json")
    if cache.is_file() and meta.is_file():
        try:
            info = json.loads(meta.read_text(encoding="utf-8"))
            if (info.get("schema") == PARSER_CACHE_SCHEMA and info.get("fingerprint") == fingerprint
                    and info.get("sha256") == _sha256_file(cache)):
                return str(cache), int(info["rows"]), dict(info["rejects"])
        except (OSError, ValueError, KeyError, TypeError):
            pass                                         # cache dérivé incomplet : reparsing depuis le shard vérifié
    rows: list[tuple[Any, ...]] = []
    rejects: dict[str, int] = {}
    interned: dict[str, str] = {}
    with ouvrir_lecture(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            try:
                record, reason = cop.parse_fill_row(json.loads(line), assumed_lag_ms=lag)
            except ValueError:
                record, reason = None, "json_invalide"
            if record is None:
                rejects[str(reason)] = rejects.get(str(reason), 0) + 1
                continue
            rows.append(tuple(interned.setdefault(v, v) if isinstance(v, str) else v for v in record))
    frame = pd.DataFrame(rows, columns=list(cop.FILL_COLUMNS))
    for name in ("vault", "coin", "dir"):
        frame[name] = frame[name].astype("category")
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_name(f".{cache.name}.{os.getpid()}.tmp")
    frame.to_pickle(tmp)
    os.replace(tmp, cache)
    _atomic_write_json(meta, {"schema": PARSER_CACHE_SCHEMA, "fingerprint": fingerprint,
                              "sha256": _sha256_file(cache), "rows": len(frame), "rejects": rejects})
    return str(cache), len(frame), rejects


@functools.lru_cache(maxsize=4)
def _fills_parser_fingerprint(version: str, numpy_version: str, pandas_version: str,
                              python_version: tuple[int, int]) -> str:
    """Identité cache stable, incluant l'implémentation active du parseur de lignes."""
    parse_module = sys.modules[cop.parse_fill_row.__module__]
    payload = {"version": version, "schema": PARSER_CACHE_SCHEMA, "parser_source": inspect.getsource(_parse_fills_shard),
               "row_parser_sha256": _sha256_file(Path(parse_module.__file__)), "fill_columns": list(cop.FILL_COLUMNS),
               "python": python_version, "numpy": numpy_version, "pandas": pandas_version}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


class MemoireInsuffisante(RuntimeError):
    """30/11/2026 : l'etude s'arrete PROPREMENT avant d'affamer les collecteurs (« ouvertures » chargeait 44,6 M de
    fills et depassait la memoire de la machine). Rien n'est ecrit : les rapports ne s'ecrivent qu'a la fin."""


def _garde_memoire(etape: str) -> None:
    """Leve ``MemoireInsuffisante`` si la machine a moins de ``ALINA_RESERVE_MEMOIRE_GO`` Go libres (1,2 par defaut)."""
    try:
        import psutil

        libre = psutil.virtual_memory().available / 1e9
    except Exception:  # noqa: BLE001 -- sans mesure, on ne coupe pas
        return
    reserve = float(os.environ.get("ALINA_RESERVE_MEMOIRE_GO", "1.2"))
    if libre < reserve:
        raise MemoireInsuffisante(f"{etape} : {libre:.1f} Go libres < reserve {reserve:.1f} Go ; etude arretee proprement, "
                                  "les collecteurs passent avant (rien n'a ete ecrit)")


def load_fills(
    shards: list[dict[str, Any]], cache_dir: Path, workers: int, *, assumed_lag_ms: int | None = None
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Charge les fills des shards. ``assumed_lag_ms`` : uniquement pour l'étude rétrospective."""
    jobs = [(item["path"], item["sha256"], str(cache_dir), assumed_lag_ms) for item in shards]
    rejects: dict[str, int] = {}
    frames = []
    with ProcessPoolExecutor(max_workers=max(1, workers)) as pool:
        for cache, _rows, shard_rejects in pool.map(_parse_fills_shard, jobs):
            frame = pd.read_pickle(cache)
            for name in ("vault", "coin", "dir"):
                frame[name] = frame[name].astype(str)
            frames.append(frame)
            for reason, count in shard_rejects.items():
                rejects[reason] = rejects.get(reason, 0) + count
            _garde_memoire("chargement des fills")
    if not frames:
        return pd.DataFrame(columns=list(cop.FILL_COLUMNS)), rejects
    return pd.concat(frames, ignore_index=True), rejects


def executeur_parallele(workers: int):
    """Exécution parallèle fournie au moteur de calcul (qui reste pur, sans processus) : ``None`` = en ligne.

    24/11/2026 : ``attribute_pnl`` occupait 398 s sur 408 de l'étude de base. Ses coins sont indépendants ; le
    moteur additionne ensuite les contributions dans l'ordre d'origine, d'où un résultat identique au bit."""
    if workers <= 1:
        return None

    def executer(initialiseur, args, fonction, taches):
        # au plus 2 taches par processus EN VOL : pool.map aurait serialise toutes les taches d'avance (memoire)
        from collections import deque

        resultats, en_vol = [], deque()
        with ProcessPoolExecutor(max_workers=workers, initializer=initialiseur, initargs=args) as pool:
            for tache in taches:
                en_vol.append(pool.submit(fonction, tache))
                if len(en_vol) >= 2 * workers:
                    resultats.append(en_vol.popleft().result())
            while en_vol:
                resultats.append(en_vol.popleft().result())
        return resultats

    return executer


PANEL_CACHE_VERSION = "panneau-mids-v1"
PANEL_CACHE_SCHEMA = "copy-vault-mid-panel.v2"
SPREAD_CACHE_VERSION = "demi-spreads-v1"
SPREAD_CACHE_SCHEMA = "copy-vault-half-spreads.v2"


def load_mid_panel(shards: list[dict[str, Any]], stale_ms: int, cache_dir: Path | None = None) -> cop.PricePanel:
    """Panneau de mids. Avec ``cache_dir`` : le panneau d'un ENSEMBLE de shards donné (leurs SHA-256, dans l'ordre)
    est gardé sur disque ; les études lancées à la suite le relisent au lieu de le reconstruire (4 min 33 mesurées
    le 24/11/2026 pour 393 shards). Un seul panneau est gardé : le fichier est remplacé, jamais accumulé."""
    cache = cle = None
    fingerprint = hashlib.sha256((_code_fingerprint(PANEL_CACHE_VERSION, (_construire_panneau, cop.build_mid_panel))
                                   + _mids_cache_fingerprint()).encode("utf-8")).hexdigest()
    if cache_dir is not None and all(item.get("sha256") for item in shards):
        cle = hashlib.sha256(("|".join(item["sha256"] for item in shards)
                              + f"|{stale_ms}|{PANEL_CACHE_VERSION}|{fingerprint}").encode("utf-8")).hexdigest()
        cache = Path(cache_dir) / "panneau_mids.npz"
        try:
            if not _cache_numpy_valide(cache, PANEL_CACHE_SCHEMA, fingerprint):
                raise ValueError("cache mids sans reçu intégral valide")
            with np.load(cache, allow_pickle=False) as z:
                if str(z["cle"]) == cle:
                    return cop.PricePanel(ts=z["ts"], px=z["px"], coins=tuple(str(c) for c in z["coins"]),
                                          provenance=str(z["provenance"]), stale_ms=int(z["stale_ms"]))
        except (OSError, KeyError, ValueError):
            pass
    panel = None
    if cache is not None:
        panel = _construire_panneau_par_shard(shards, stale_ms, Path(cache_dir))
    if panel is None:
        panel = _construire_panneau(shards, stale_ms)
    if cache is not None:
        try:
            _ecrire_cache_numpy(cache, PANEL_CACHE_SCHEMA, fingerprint, cle=np.array(cle), ts=panel.ts, px=panel.px,
                                coins=np.array(panel.coins, dtype=str), provenance=np.array(panel.provenance),
                                stale_ms=np.array(panel.stale_ms))
        except OSError:
            pass                                       # un cache qui ne s'écrit pas ne change aucun résultat
    return panel


def _construire_panneau(shards: list[dict[str, Any]], stale_ms: int) -> cop.PricePanel:
    def snapshots():
        for item in shards:
            with ouvrir_lecture(item["path"], "rt", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    mids = row.get("mids")
                    if isinstance(mids, dict):
                        # '#...' (marchés de résultat) et '@...' (spot) sont hors périmètre perp
                        yield row.get("ts_ms"), {k: v for k, v in mids.items() if not k.startswith(("#", "@"))}

    return cop.build_mid_panel(snapshots(), stale_ms=stale_ms)


MIDS_CACHE_VERSION = "mids-par-shard-v1"
MIDS_CACHE_SCHEMA = "copy-vault-mid-shard.v2"
#: Processus qui lisent les shards ``allmids`` absents du cache (0 ou 1 = dans le processus courant).
MIDS_OUVRIERS = 4


@functools.lru_cache(maxsize=1)
def _mids_cache_fingerprint() -> str:
    module_build = sys.modules[cop.build_mid_panel.__module__]
    return _code_fingerprint(MIDS_CACHE_VERSION, (_mids_d_un_shard, _construire_panneau_par_shard,
                                                   cop.build_mid_panel)) + _sha256_file(Path(module_build.__file__))


def _mids_d_un_shard(job: tuple[str, str, str]) -> str:
    """Processus fils : met en cache (une fois par SHA-256) les instantanes ``allMids`` d'UN shard.

    Garde, dans l'ordre de lecture, la PREMIERE ligne de chaque horodatage valide (``type(ts) is int and ts > 0``,
    la regle de ``build_mid_panel``), ses coins dans l'ordre du dictionnaire (hors '#' et '@') et leur prix converti
    par ``_to_float`` (NaN s'il n'est pas strictement positif : la case reste vide, comme a l'origine).
    ``exact = False`` (instant hors int64, nom de coin finissant par NUL) : le panneau est alors construit a l'ancienne.
    """
    from hl_observer.backtesting.copy_vault_copiability_entrees import _to_float

    path, sha, cache_dir = job
    fingerprint = _mids_cache_fingerprint()
    cache = Path(cache_dir) / "mids" / f"{MIDS_CACHE_VERSION}-{fingerprint[:16]}-{sha}.npz"
    if cache.is_file() and _cache_numpy_valide(cache, MIDS_CACHE_SCHEMA, fingerprint):
        return str(cache)
    vus: set[int] = set()
    instants: list[int] = []
    longueurs: list[int] = []
    cles: list[int] = []
    valeurs: list[float] = []
    vocab: dict[str, int] = {}
    exact = True
    nan = float("nan")
    with ouvrir_lecture(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            mids = row.get("mids")
            if not isinstance(mids, dict):
                continue
            ts = row.get("ts_ms")
            if not (type(ts) is int and ts > 0) or ts in vus:
                continue
            if ts >= 2 ** 63:
                exact = False
                break
            vus.add(ts)
            n = 0
            for coin, value in mids.items():
                if coin.startswith(("#", "@")):
                    continue
                if coin.endswith(chr(0)):
                    exact = False
                cles.append(vocab.setdefault(coin, len(vocab)))
                price = _to_float(value)
                valeurs.append(price if price > 0 else nan)
                n += 1
            instants.append(ts)
            longueurs.append(n)
    if exact:
        arrays = {"exact": np.array(True), "ts": np.array(instants, dtype=np.int64),
                  "longueurs": np.array(longueurs, dtype=np.int64), "cles": np.array(cles, dtype=np.int64),
                  "valeurs": np.array(valeurs, dtype=np.float64), "vocab": np.array(list(vocab), dtype=str)}
    else:
        arrays = {"exact": np.array(False)}
    _ecrire_cache_numpy(cache, MIDS_CACHE_SCHEMA, fingerprint, **arrays)
    return str(cache)


def _construire_panneau_par_shard(shards: list[dict[str, Any]], stale_ms: int, cache_dir: Path,
                                  workers: int | None = None) -> cop.PricePanel | None:
    """Le panneau de ``_construire_panneau``, assemble depuis le cache de chaque shard ; ``None`` = a l'ancienne.

    25/11/2026 -- 188 s mesurees a chaque nouveau shard ``allmids`` : tout le panneau etait relu en JSON. Ici seuls
    les shards absents du cache sont lus. L'assemblage suit ``build_mid_panel`` a la lettre : premier horodatage lu
    (dans l'ordre des shards) garde, lignes triees par instant, colonnes dans l'ordre de premiere apparition en
    parcourant les lignes triees puis leurs coins, cases vides = NaN.
    """
    if not shards or not all(item.get("sha256") and item.get("path") for item in shards):
        return None
    workers = MIDS_OUVRIERS if workers is None else int(workers)
    fingerprint = _mids_cache_fingerprint()
    jobs = [(str(item["path"]), str(item["sha256"]), str(cache_dir)) for item in shards]
    fichiers = [Path(cache_dir) / "mids" / f"{MIDS_CACHE_VERSION}-{fingerprint[:16]}-{job[1]}.npz" for job in jobs]
    manquants = [job for job, f in zip(jobs, fichiers)
                 if not _cache_numpy_valide(f, MIDS_CACHE_SCHEMA, fingerprint)]
    if manquants:
        if workers > 1 and len(manquants) > 1:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                list(pool.map(_mids_d_un_shard, manquants, chunksize=1))
        else:
            for job in manquants:
                _mids_d_un_shard(job)
    blocs_ts = []
    for f in fichiers:
        with np.load(f, allow_pickle=False) as z:
            if not bool(z["exact"]):
                return None
            blocs_ts.append(z["ts"])
    tous = np.concatenate(blocs_ts)
    instants, premiers = np.unique(tous, return_index=True)       # trie ; premiere occurrence dans l'ordre lu
    rang = np.full(len(tous), -1, dtype=np.int64)
    rang[premiers] = np.arange(len(instants), dtype=np.int64)
    bornes = np.cumsum([0] + [len(b) for b in blocs_ts])
    pas_de_ligne = np.int64(2 ** 20)
    infini = np.iinfo(np.int64).max

    def entrees(numero: int):
        with np.load(fichiers[numero], allow_pickle=False) as z:
            longueurs, cles, valeurs, vocab = z["longueurs"], z["cles"], z["valeurs"], z["vocab"].tolist()
        rangs = np.repeat(rang[bornes[numero]:bornes[numero + 1]], longueurs)
        debuts = np.repeat(np.cumsum(longueurs) - longueurs, longueurs)
        positions = np.arange(len(cles), dtype=np.int64) - debuts
        garde = rangs >= 0
        return rangs[garde], positions[garde], cles[garde], valeurs[garde], vocab

    premiere: dict[str, int] = {}
    for numero in range(len(fichiers)):
        rangs, positions, cles, _valeurs, vocab = entrees(numero)
        if not len(cles):
            continue
        if int(positions.max()) >= int(pas_de_ligne):
            return None
        mini = np.full(len(vocab), infini, dtype=np.int64)
        np.minimum.at(mini, cles, rangs * pas_de_ligne + positions)
        for j, code in enumerate(mini.tolist()):
            if code != infini:
                nom = vocab[j]
                premiere[nom] = code if nom not in premiere else min(premiere[nom], code)
    coins = sorted(premiere, key=premiere.__getitem__)          # deux coins ne partagent jamais une case
    colonne = {nom: i for i, nom in enumerate(coins)}
    px = np.full((len(instants), len(coins)), np.nan, dtype=np.float64)
    for numero in range(len(fichiers)):
        rangs, _positions, cles, valeurs, vocab = entrees(numero)
        if len(cles):
            locales = np.array([colonne.get(nom, -1) for nom in vocab], dtype=np.int64)
            px[rangs, locales[cles]] = valeurs
    return cop.PricePanel(ts=instants.astype(np.int64), px=px, coins=tuple(coins),
                          provenance="HYPERLIQUID_ALLMIDS_OBSERVED", stale_ms=stale_ms)


def _spreads_observes(path: str, sample_every: int) -> dict[str, list[float]]:
    """Demi-spreads (bps) échantillonnés d'UN shard, par coin, dans l'ordre des lignes."""
    observed: dict[str, list[float]] = {}
    with ouvrir_lecture(path, "rt", encoding="utf-8") as handle:
        for i, line in enumerate(handle):
            if i % sample_every or '"bid"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("venue") not in (None, "HL"):
                continue
            bid, ask = row.get("bid"), row.get("ask")
            if isinstance(bid, (int, float)) and isinstance(ask, (int, float)) and ask > bid > 0:
                observed.setdefault(str(row.get("coin")), []).append((ask - bid) / (ask + bid) * 1e4)
    return observed


def _spreads_d_un_shard(job: tuple[str, str, str, int]) -> str:
    """Processus fils : écrit (une fois par SHA-256 de shard) les demi-spreads échantillonnés du shard."""
    path, sha, cache_dir, sample_every = job
    fingerprint = _code_fingerprint(f"{SPREAD_CACHE_VERSION}:sample_every={sample_every}",
                                    (_spreads_observes, _spreads_d_un_shard))
    cache = Path(cache_dir) / "demi_spreads" / f"{SPREAD_CACHE_VERSION}-{fingerprint[:16]}-s{sample_every}-{sha}.npz"
    if cache.is_file() and _cache_numpy_valide(cache, SPREAD_CACHE_SCHEMA, fingerprint):
        return str(cache)
    observed = _spreads_observes(path, sample_every)
    coins = sorted(observed)
    valeurs = [np.asarray(observed[c], dtype=np.float64) for c in coins]
    _ecrire_cache_numpy(cache, SPREAD_CACHE_SCHEMA, fingerprint, coins=np.array(coins, dtype=str),
                        longueurs=np.array([len(v) for v in valeurs], dtype=np.int64),
                        valeurs=np.concatenate(valeurs) if valeurs else np.zeros(0, dtype=np.float64))
    return str(cache)


def load_half_spreads(shards: list[dict[str, Any]], *, sample_every: int = 5, min_obs: int = 50,
                      cache_dir: Path | None = None, workers: int = 4) -> dict[str, float]:
    """Demi-spread médian (bps) par coin depuis les hauts de carnet Hyperliquid observés.

    Sources acceptées (toutes portent ``bid`` / ``ask``) : carnets L2, cotations BBO, BBO dense
    de la microstructure. Les lignes d'une autre venue ou sans cotation sont ignorées.

    24/11/2026 -- CACHE PAR SHARD. Chaque étude relisait les ~11 Go de carnets (bbo, micro_bbo, book_l2) : ~15 min,
    refaites par 7 des 8 études. Avec ``cache_dir``, les valeurs échantillonnées de chaque shard (immuable) sont
    gardées sous son SHA-256 ; seuls les shards nouveaux sont lus. La médiane porte sur EXACTEMENT les mêmes valeurs
    (mêmes lignes, même formule, float64) : le résultat est identique à la lecture directe."""

    par_coin: dict[str, list[np.ndarray]] = {}
    if cache_dir is not None and all(item.get("sha256") for item in shards):
        jobs = [(item["path"], item["sha256"], str(cache_dir), int(sample_every)) for item in shards]
        dossier = Path(cache_dir) / "demi_spreads"
        fingerprint = _code_fingerprint(f"{SPREAD_CACHE_VERSION}:sample_every={int(sample_every)}",
                                        (_spreads_observes, _spreads_d_un_shard))
        fichiers = [str(dossier / f"{SPREAD_CACHE_VERSION}-{fingerprint[:16]}-s{int(sample_every)}-{job[1]}.npz")
                    for job in jobs]
        manquants = [job for job, f in zip(jobs, fichiers)
                     if not _cache_numpy_valide(Path(f), SPREAD_CACHE_SCHEMA, fingerprint)]
        if manquants:                                  # seuls les shards jamais lus coûtent une lecture
            if workers > 1 and len(manquants) > 1:
                with ProcessPoolExecutor(max_workers=workers) as pool:
                    list(pool.map(_spreads_d_un_shard, manquants, chunksize=4))
            else:
                for job in manquants:
                    _spreads_d_un_shard(job)
        for fichier in fichiers:
            with np.load(fichier, allow_pickle=False) as z:
                valeurs = z["valeurs"]                 # lu UNE fois (chaque z[...] relit le tableau dans l'archive)
                debut = 0
                for coin, n in zip(z["coins"].tolist(), z["longueurs"].tolist()):
                    par_coin.setdefault(str(coin), []).append(valeurs[debut:debut + n])
                    debut += n
    else:
        for item in shards:
            for coin, v in _spreads_observes(item["path"], sample_every).items():
                par_coin.setdefault(coin, []).append(np.asarray(v, dtype=np.float64))
    resultat = {}
    for coin, morceaux in sorted(par_coin.items()):
        valeurs = np.concatenate(morceaux) if len(morceaux) > 1 else morceaux[0]
        if len(valeurs) >= min_obs:
            resultat[coin] = float(np.median(valeurs))
    return resultat


def funding_shards(shards: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Funding observé en direct (``asset_ctx``) et funding horaire publié (``funding_history``)."""
    return [*shards.get("asset_ctx", []), *shards.get("funding_history", [])]


FUNDING_CACHE_VERSION = "funding-v1"
FUNDING_CACHE_SCHEMA = "copy-vault-funding-shard.v2"


def _lire_funding(path: str):
    """``(coin, ts_ms, taux)`` d'UN shard, dans l'ordre des lignes (lecture directe)."""
    with ouvrir_lecture(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("funding") is not None:
                yield str(row.get("coin") or ""), row.get("ts_ms"), row.get("funding")


def _funding_d_un_shard(job: tuple[str, str, str]) -> str:
    """Processus fils : met en cache (une fois par SHA-256) les observations de funding d'un shard. Un shard dont une
    ligne n'a pas exactement les types (``int`` pour l'instant, ``float`` pour le taux) est marqué « à relire »."""
    path, sha, cache_dir = job
    fingerprint = _code_fingerprint(FUNDING_CACHE_VERSION, (_lire_funding, _funding_d_un_shard))
    cache = Path(cache_dir) / "funding" / f"{FUNDING_CACHE_VERSION}-{fingerprint[:16]}-{sha}.npz"
    if cache.is_file() and _cache_numpy_valide(cache, FUNDING_CACHE_SCHEMA, fingerprint):
        return str(cache)
    lignes = list(_lire_funding(path))
    # int64 tient l'instant ; numpy rogne les NUL finaux d'une chaine : ces cas rares restent en lecture directe.
    exact = all(type(t) is int and -(2 ** 63) <= t < 2 ** 63 and type(f) is float and not c.endswith("\x00")
                for c, t, f in lignes)
    if exact:
        arrays = {"exact": np.array(True), "coins": np.array([c for c, _t, _f in lignes], dtype=str),
                  "ts": np.array([t for _c, t, _f in lignes], dtype=np.int64),
                  "taux": np.array([f for _c, _t, f in lignes], dtype=np.float64)}
    else:
        arrays = {"exact": np.array(False)}
    _ecrire_cache_numpy(cache, FUNDING_CACHE_SCHEMA, fingerprint, **arrays)
    return str(cache)


def load_funding(shards: list[dict[str, Any]], cache_dir: Path | None = None, workers: int = 4):
    """``(coin, ts_ms, taux horaire)`` depuis le coffre : contexte d'actif observé ou historique publié.

    25/11/2026 -- CACHE PAR SHARD. 102 s mesurées (12,5 M lignes JSON) refaites par 4 études. Avec ``cache_dir``, les
    observations de chaque shard (immuable) sont gardées sous son SHA-256 et restituées à l'IDENTIQUE : mêmes tuples,
    mêmes types (``str``, ``int``, ``float``), même ordre ; un shard à autres types est relu directement."""
    if cache_dir is None or not all(item.get("sha256") for item in shards):
        for item in shards:
            yield from _lire_funding(item["path"])
        return
    jobs = [(item["path"], item["sha256"], str(cache_dir)) for item in shards]
    dossier = Path(cache_dir) / "funding"
    fingerprint = _code_fingerprint(FUNDING_CACHE_VERSION, (_lire_funding, _funding_d_un_shard))
    fichiers = [str(dossier / f"{FUNDING_CACHE_VERSION}-{fingerprint[:16]}-{job[1]}.npz") for job in jobs]
    manquants = [job for job, f in zip(jobs, fichiers)
                 if not _cache_numpy_valide(Path(f), FUNDING_CACHE_SCHEMA, fingerprint)]
    if manquants:
        if workers > 1 and len(manquants) > 1:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                list(pool.map(_funding_d_un_shard, manquants, chunksize=4))
        else:
            for job in manquants:
                _funding_d_un_shard(job)
    for item, fichier in zip(shards, fichiers):
        with np.load(fichier, allow_pickle=False) as z:
            if not bool(z["exact"]):
                coins = None
            else:
                coins, ts, taux = z["coins"].tolist(), z["ts"].tolist(), z["taux"].tolist()
        if coins is None:
            yield from _lire_funding(item["path"])
        else:
            yield from zip(coins, ts, taux)


def spread_shards(shards: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    return [*shards.get("book_l2", []), *shards.get("bbo", []), *shards.get("micro_bbo", [])]


def donnees_consommees(shards: dict[str, list[dict[str, Any]]], roles: dict[str, str]) -> dict[str, Any]:
    """Traçabilité : quelles familles certifiées cette étude a réellement lues, et pour quoi faire."""
    return {famille: {"shards": len(shards.get(famille, [])), "role": role}
            for famille, role in roles.items() if shards.get(famille)}


def _git_head(root: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def experiment_identity(root: Path, shards: dict[str, list[dict[str, Any]]], config: cop.CopiabilityConfig, price: str) -> dict[str, Any]:
    material = [(family, item["sha256"]) for family in sorted(shards) for item in shards[family]]
    corpus = hashlib.sha256(json.dumps(material, separators=(",", ":")).encode()).hexdigest()
    sources = {
        "copy_vault_copiability.py": _sha256_file(Path(cop.__file__)),
        "etude_copiabilite.py": _sha256_file(Path(__file__)),
    }
    config_sha = hashlib.sha256(json.dumps(config.as_dict(), sort_keys=True).encode()).hexdigest()
    return {
        "code_head": _git_head(root),
        "source_sha256": sources,
        "corpus_sha256": corpus,
        "corpus_tier": "LOCAL",
        "corpus_shards": {family: len(items) for family, items in shards.items()},
        "config_sha256": config_sha,
        "price_source": price,
        "experiment_id": hashlib.sha256(
            json.dumps([sources, corpus, config_sha, price], sort_keys=True).encode()
        ).hexdigest()[:24],
    }


def inclure_sources_dans_identite(identity: dict[str, Any], sources: dict[str, str]) -> dict[str, Any]:
    """Étend l'identité de calcul avec les moteurs spécialisés qui produisent l'expérience."""
    source_sha256 = dict(identity.get("source_sha256") or {})
    for chemin, digest in sources.items():
        if (not isinstance(chemin, str) or not chemin or not isinstance(digest, str)
                or len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest.lower())):
            raise ValueError(f"empreinte source invalide : {chemin!r}")
        source_sha256[chemin] = digest.lower()
    updated = {**identity, "source_sha256": source_sha256}
    material = [source_sha256, updated["corpus_sha256"], updated["config_sha256"], updated["price_source"]]
    updated["experiment_id"] = hashlib.sha256(
        json.dumps(material, sort_keys=True).encode("utf-8")
    ).hexdigest()[:24]
    return updated


def append_ledger(path: Path, record: dict[str, Any]) -> str:
    """Ajoute une ligne au registre chaîné ; n'écrase ni ne réordonne jamais l'existant."""

    path.parent.mkdir(parents=True, exist_ok=True)
    previous = "0" * 64
    if path.is_file():
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if lines:
            previous = json.loads(lines[-1])["record_sha256"]
    body = {**record, "previous_record_sha256": previous}
    body["record_sha256"] = hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(body, sort_keys=True, ensure_ascii=False) + "\n")
    return body["record_sha256"]


def filtrer_observations_entre_bornes(frame: pd.DataFrame, masque: pd.Series) -> pd.DataFrame:
    """Évite la copie si toutes les lignes sont admissibles; les timestamps inconnus sont exclus."""
    masque_sans_inconnu = masque.fillna(False)
    if not bool(masque.isna().any()) and bool(masque_sans_inconnu.all()):
        return frame
    return frame.loc[masque_sans_inconnu]


def verify_ledger(path: Path) -> dict[str, Any]:
    """Revérifie la chaîne : toute ligne modifiée ou retirée casse l'enchaînement."""

    if not path.is_file():
        return {"status": "EMPTY", "records": 0}
    previous = "0" * 64
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        claimed = record.pop("record_sha256", None)
        expected = hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        if claimed != expected or record.get("previous_record_sha256") != previous:
            return {"status": "BROKEN", "records": count, "broken_at": count + 1}
        previous = claimed
        count += 1
    return {"status": "VERIFIED", "records": count, "head": previous}


def collection_plan(report: dict[str, Any], identity: dict[str, Any]) -> dict[str, Any]:
    """Besoins et classes de cadence pour les collecteurs (faits mesurés, aucune donnée future)."""

    members: dict[str, list[str]] = {}
    for address, representative in report["sybil_units"].items():
        members.setdefault(representative, []).append(address)
    leaders = [
        {
            "unit": row["unit"], "addresses": sorted(members.get(row["unit"], [row["unit"]])),
            "archetype": row["archetype"], "cadence": CADENCE_BY_ARCHETYPE[row["archetype"]],
            "turnover_per_exposure_per_day": row["turnover_per_exposure_per_day"],
            "mean_exposure_usd": row["mean_exposure_usd"],
        }
        for row in report["classification"]
    ]
    return {
        "schema_version": "hypersmart.copy_vault_collection_needs.v1",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "experiment_id": identity["experiment_id"],
        "corpus_sha256": identity["corpus_sha256"],
        "evidence_tier": cop.EVIDENCE_TIER_LOCAL,
        "policy": (
            "Les classes orientent le BUDGET de collecte, jamais l'appartenance à l'univers : aucune "
            "adresse n'est retirée (pas de biais de survie). Une classe peut changer à chaque étude."
        ),
        "needs": report["collection_needs"],
        "leaders": leaders,
        "paper_read_only": True,
        "real_execution": False,
    }


def render_report(report: dict[str, Any], identity: dict[str, Any], rejects: dict[str, int], excluded: list[Any]) -> str:
    def num(value: Any, digits: int = 2) -> str:
        return "n/d" if value is None else f"{value:,.{digits}f}"

    lag, inputs, mirror = report["observation_lag"], report["inputs"], report["mirror_episodes"]
    lines = [
        "# Étude de copiabilité Copy-Vault", "",
        f"- Expérience `{identity['experiment_id']}` · HEAD `{identity['code_head']}` · corpus LOCAL `{identity['corpus_sha256'][:16]}`",
        f"- Statut des preuves : **{cop.EVIDENCE_TIER_LOCAL}** — exploratoire, aucune rentabilité prouvée.",
        f"- Entrées : {inputs['fills']:,} fills uniques · {inputs['leaders']} adresses = {inputs['units']} opérateurs · {inputs['coins']} coins · "
        f"prix `{inputs['price_provenance']}` sur {num(inputs['price_market_hours'], 1)} h.",
        f"- Retard d'observation : médiane {num(lag.get('median_s'), 0)} s · p95 {num(lag.get('p95_s'), 0)} s.",
        f"- Lignes écartées (comptées, jamais silencieuses) : {json.dumps(rejects, ensure_ascii=False, sort_keys=True)}",
    ]
    if excluded:
        lines.append(f"- Shards écartés pour intégrité : {len(excluded)}")
    lines += ["", "## Verdicts", ""]
    for verdict in report["verdicts"]:
        lines.append(f"- `{verdict['hypothesis']}` → **{verdict['status']}** — {verdict.get('reason')}")
    segments = (report["decay"].get("segments") or {})
    if segments:
        horizons = report["config"]["horizons_s"]
        lines += ["", "## Dérive du prix dans le sens du leader (bps, moyenne entre opérateurs)", "",
                  "| Segment | opérateurs | perdu avant observation | " + " | ".join(f"obs+{h}s" for h in horizons) + " |",
                  "|---|---|---|" + "---|" * len(horizons)]
        for name in ("TAKER_OPEN", "TAKER_CLOSE", "MAKER_OPEN", "MAKER_CLOSE"):
            seg = segments.get(name)
            if not seg:
                continue
            cells = [num(seg["metrics"][f"from_observation_{h}s"]["mean"]) for h in horizons]
            lines.append(f"| {name} | {seg['units']} | {num(seg['metrics']['pre_observation_bps']['mean'])} | " + " | ".join(cells) + " |")
    if mirror.get("status") == "MEASURED":
        copied = mirror["copied"]
        lines += ["", "## Copie miroir des épisodes", "",
                  f"- {mirror['episodes']:,} épisodes ; {num((mirror['closed_before_observation_share'] or 0) * 100, 1)} % des épisodes clos l'étaient déjà quand l'ouverture est devenue observable.",
                  f"- Copiés et mesurables : {copied['episodes']:,} · brut {num(copied['gross_bps'])} bps · coûts {num(copied['cost_bps'])} bps · **net {num(copied['net_bps'])} bps** · réussite {num((copied['hit_rate'] or 0) * 100, 1)} %.",
                  f"- Statuts : {json.dumps(mirror['status_counts'], ensure_ascii=False)}"]
    universe = report["universe_attribution"]
    if universe:
        lines += ["", "## D'où vient le PnL des leaders (USD, fenêtre mesurée)", "",
                  f"- Exécution (capture de spread, non copiable) : {num(universe['execution_usd'], 0)}",
                  f"- Inventaire, information parfaite : {num(universe['inventory_true_usd'], 0)}"]
        for k in report["config"]["rebalance_minutes"]:
            lines.append(
                f"- Réplication causale, rééquilibrage {k} min : inventaire {num(universe[f'inventory_k{k}_usd'], 0)} · "
                f"coût {num(universe[f'cost_k{k}_usd'], 0)} · net {num(universe[f'net_k{k}_usd'], 0)}"
            )
        k_max = max(report["config"]["rebalance_minutes"])
        lines.append(f"- Funding de la position répliquée ({k_max} min) : {num(universe.get(f'funding_k{k_max}_usd'), 0)} USD ; "
                     f"taux inconnu sur {num(universe.get(f'funding_unmeasured_k{k_max}_usd_hours'), 0)} USD·heures (non compté).")
        lines.append("- Une fenêtre courte mesure surtout l'exposition au marché : ces montants ne sont pas un rendement attendu.")
    counts: dict[str, int] = {}
    for row in report["classification"]:
        counts[row["archetype"]] = counts.get(row["archetype"], 0) + 1
    lines += ["", "## Opérateurs par archétype", "", f"- {json.dumps(counts, ensure_ascii=False, sort_keys=True)}",
              "", "## Besoins transmis aux collecteurs", ""]
    for need in report["collection_needs"]:
        lines.append(f"- **{need['need']}** — {need['impact']} → {need['action']}")
    lines += ["", "PAPER / READ-ONLY : aucune collecte réseau, aucun ordre. Les verdicts TRAIN/LOCAL ne promeuvent aucun champion.", ""]
    return "\n".join(lines)


def run(root: Path, *, price: str, workers: int, config: cop.CopiabilityConfig, write: bool = True) -> dict[str, Any]:
    started = time.time()
    shards, excluded = select_shards(root)
    identity = experiment_identity(root, shards, config, price)
    print(f"[copiabilite] shards vérifiés : {identity['corpus_shards']} · écartés : {len(excluded)}", flush=True)
    raw, rejects = load_fills(shards["fills_forward"], root / CACHE_DIR, workers)
    print(f"[copiabilite] {len(raw):,} lignes de fills lues en {time.time() - started:.0f} s", flush=True)
    half_spreads = load_half_spreads(spread_shards(shards), cache_dir=root / CACHE_DIR)
    aliases: dict[str, str] = {}
    if price == "mids":
        panel = load_mid_panel(shards["allmids"], config.stale_price_ms, cache_dir=root / CACHE_DIR)
        panel, aliases = cop.alias_legacy_symbols(panel, raw["coin"].unique())
        if len(panel.ts):
            dans = (raw["time"] >= int(panel.ts[0])) & (raw["time"] <= int(panel.ts[-1]))
            raw = filtrer_observations_entre_bornes(raw, dans)
        fills, prepared_rejects = cop.prepare_fills(raw, config)
    else:
        fills, prepared_rejects = cop.prepare_fills(raw, config)
        panel = cop.build_print_panel(fills)
    del raw
    for reason, count in prepared_rejects.items():
        rejects[reason] = rejects.get(reason, 0) + count
    print(f"[copiabilite] {len(fills):,} fills retenus · panel {panel.px.shape} · {len(half_spreads)} demi-spreads", flush=True)
    funding = cop.build_funding_rates(load_funding(funding_shards(shards), cache_dir=root / CACHE_DIR), panel)
    report = _jsonable(cop.run_copiability_study(fills, panel, half_spreads, config, funding_rates=funding,
                                                 parallele=executeur_parallele(workers)))
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    result = {
        "run_id": run_id, "identity": identity, "rejects": dict(sorted(rejects.items())),
        "integrity_excluded_shards": excluded, "elapsed_seconds": round(time.time() - started, 1),
        "price_symbol_aliases": aliases,
        "donnees_consommees": donnees_consommees(shards, {
            "fills_forward": "fills des leaders (relevés REST et WebSocket) : signal étudié",
            "allmids": "prix de référence observés",
            "book_l2": "coût de spread", "bbo": "coût de spread (cotations)", "micro_bbo": "coût de spread (BBO dense)",
            "asset_ctx": "funding de la position répliquée"}),
        "evidence_tier": cop.EVIDENCE_TIER_LOCAL, "report": report,
    }
    if write:
        out_dir = root / REPORT_DIR / run_id
        _atomic_write_json(out_dir / "resultat.json", result)
        (out_dir / "RAPPORT.md").write_text(render_report(report, identity, result["rejects"], excluded), encoding="utf-8")
        ledger = {
            "run_id": run_id, **identity, "evidence_tier": cop.EVIDENCE_TIER_LOCAL,
            "hypotheses_tested": report["hypotheses_tested"],
            "verdicts": [{"hypothesis": v["hypothesis"], "status": v["status"], "reason": v.get("reason")} for v in report["verdicts"]],
            "config": report["config"], "inputs": {k: v for k, v in report["inputs"].items() if k != "sybil_clusters"},
            "result_path": str((REPORT_DIR / run_id / "resultat.json").as_posix()),
            "paper_read_only": True, "real_execution": False, "economically_proven": False,
        }
        result["ledger_record_sha256"] = append_ledger(root / REPORT_DIR / "EXPERIENCES.ndjson", ledger)
        _atomic_write_json(root / NEEDS_PATH, collection_plan(report, identity))
        print(f"[copiabilite] rapport : {out_dir / 'RAPPORT.md'}", flush=True)
    return result


CANDLES_PATHS = {"5m": Path("runtime/history/candles_5m.jsonl"), "1h": Path("runtime/history/candles_1h.jsonl")}
CANDLE_INTERVALS_MS = {"5m": 300_000, "1h": 3_600_000}
CANDLES_PATH = CANDLES_PATHS["5m"]
CANDLE_INTERVAL_MS = CANDLE_INTERVALS_MS["5m"]
EVIDENCE_TIER_RETROSPECTIVE = "LOCAL_RETROSPECTIVE_RECONSTRUCTED"


def bougies(root: Path, shards: dict[str, list[dict[str, Any]]], intervalle: str = "5m"):
    """Bougies d'un intervalle (5 min ou 1 h) : celles du coffre (certifiées) si elles y sont, sinon le
    fichier brut — signalé.

    Renvoie ``(itérable, provenance)`` ; ``(None, ...)`` si aucune source n'existe."""
    certifiees = [item for item in shards.get("candle") or [] if f"candles_{intervalle}" in item["shard"]]
    if certifiees:
        def lire():
            for item in certifiees:
                with ouvrir_lecture(item["path"], "rt", encoding="utf-8") as handle:
                    for line in handle:
                        try:
                            row = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(row, dict) and row.get("interval") == intervalle:
                            yield str(row.get("coin") or ""), row.get("open_ts_ms"), row.get("close")
        empreinte = hashlib.sha256("".join(sorted(i["sha256"] for i in certifiees)).encode()).hexdigest()
        return lire(), {"origine": "COFFRE_CERTIFIE", "shards": len(certifiees), "sha256": empreinte}
    chemin = root / CANDLES_PATHS[intervalle]
    if not chemin.is_file():
        return None, {"origine": "ABSENT", "sha256": None}
    return load_candles(chemin), {"origine": "FICHIER_BRUT_NON_CERTIFIE",
                                  "chemin": CANDLES_PATHS[intervalle].as_posix(), "sha256": _sha256_file(chemin)}


def load_candles(path: Path):
    """Bougies ``(coin, ouverture_ms, clôture)`` ; toute ligne illisible est ignorée (jamais devinée)."""

    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield str(row.get("coin") or ""), row.get("t_ms"), row.get("c")


def render_retrospective_report(report: dict[str, Any], identity: dict[str, Any], rejects: dict[str, int],
                                *, titre: str | None = None, statut: str | None = None,
                                entrees: str | None = None) -> str:
    def num(value: Any, digits: int = 2) -> str:
        return "n/d" if value is None else f"{value:,.{digits}f}"

    inputs, scale = report["inputs"], report["economic_scale"]
    k = max(report["config"]["rebalance_minutes"])
    if entrees is None:
        entrees = (f"{inputs['fills']:,} fills de backfill · {inputs['leaders']} vaults · {inputs['coins']} coins · "
                   f"prix `{inputs['price_provenance']}` sur {num(inputs['price_market_hours'], 0)} h · "
                   f"retard d'observation SUPPOSÉ {report['assumed_observation_lag_ms'] / 1000:.0f} s.")
    lines = [
        titre or "# Réplication lente d'inventaire — étude RÉTROSPECTIVE", "",
        f"- Expérience `{identity['experiment_id']}` · HEAD `{identity['code_head']}` · corpus `{identity['corpus_sha256'][:16]}`",
        statut or f"- Statut des preuves : **{EVIDENCE_TIER_RETROSPECTIVE}** — historique reconstruit, jamais une preuve.",
        f"- Entrées : {entrees}",
        f"- Lignes écartées : {json.dumps(rejects, ensure_ascii=False, sort_keys=True)}",
        "", "## Limites à garder en tête", "",
    ]
    lines += [f"- {caveat}" for caveat in report["caveats"]]
    universe = report["universe_attribution"]
    if universe:
        lines += ["", f"## PnL d'inventaire répliqué, rééquilibrage {k} min (USD, somme des vaults)", "",
                  f"- Inventaire : {num(universe[f'inventory_k{k}_usd'], 0)} = part statique (pari directionnel moyen) "
                  f"{num(universe[f'static_k{k}_usd'], 0)} + part timing {num(universe[f'timing_k{k}_usd'], 0)}",
                  f"- Coût de rotation : {num(universe[f'cost_k{k}_usd'], 0)} · rotation non chiffrable (spread inconnu) : "
                  f"{num(universe[f'unmeasured_turnover_k{k}_usd'], 0)} USD",
                  f"- Funding de la position répliquée : {num(universe.get(f'funding_k{k}_usd'), 0)} USD "
                  f"(taux inconnu sur {num(universe.get(f'funding_unmeasured_k{k}_usd_hours'), 0)} USD·heures d'exposition : "
                  "non compté, jamais supposé nul)",
                  f"- **Net : {num(universe[f'net_k{k}_usd'], 0)}**"]
    for title, key in (("net (inventaire - coûts)", "persistence_net"), ("timing seul (net - part statique)", "persistence_timing")):
        p = report[key]
        stat = p.get("unit_daily_return_bps") or {}
        lines += ["", f"## Persistance — {title}", "",
                  f"- Verdict : **{p.get('status')}** — {p.get('reason')}",
                  f"- {p.get('eligible_units')} vault(s) éligible(s) · {p.get('usable_days')} jour(s) exploitable(s) · "
                  f"{p.get('walk_forward_days')} jour(s) en marche avant",
                  f"- Rendement journalier moyen par vault : {num(stat.get('mean'))} bps (médiane {num(stat.get('median'))}, "
                  f"IC 95 % {stat.get('ci95')}, {num((stat.get('share_positive') or 0) * 100, 0)} % de vaults positifs)",
                  f"- Marche avant (sélection sur le passé, mesure le jour suivant) : {num(p.get('walk_forward_mean_bps_per_day'))} bps/jour"
                  + (f", t = {num(p.get('walk_forward_t'))}" if p.get("walk_forward_t") is not None else ""),
                  f"- Corrélation de rang 1re moitié / 2e moitié : {num(p.get('split_half_rank_correlation'))}"]
    for title, key in (("net", "unit_tests_net"), ("timing seul", "unit_tests_timing")):
        tests = report[key]
        lines += ["", f"## Test par vault — {title}", "",
                  f"- {tests.get('units_tested', 0)} vault(s) testé(s) (≥ {tests.get('min_days')} jours) · "
                  f"{tests.get('units_positive_mean', 0)} à moyenne positive · "
                  f"**{tests.get('units_significant_after_bonferroni', 0)} significatif(s) après Bonferroni**"]
        if tests.get("units"):
            lines += ["", "| Vault | jours | bps/jour | t | seuil Bonferroni | jours positifs |", "|---|---|---|---|---|---|"]
            for row in tests["units"][:12]:
                lines.append(f"| `{row['unit'][:12]}…` | {row['days']} | {num(row['mean_bps_per_day'])} | {num(row['t'])} | "
                             f"{num(row['critical_t_bonferroni'])} | {num(row['share_positive_days'] * 100, 0)} % |")
    lines += ["", "## Ordre de grandeur pour notre capital", "",
              f"- Capital {num(scale['capital_usd'], 0)} USD sans levier : 10 bps/jour d'exposition = {num(scale['usd_per_day_per_10_bps'])} USD/jour.",
              f"- Au rendement moyen mesuré ci-dessus : {num(scale['implied_usd_per_day_at_mean'])} USD/jour (constat rétrospectif, pas une prévision).",
              "", "PAPER / READ-ONLY : aucune collecte réseau, aucun ordre. Un résultat rétrospectif ne promeut aucun champion.", ""]
    return "\n".join(lines)


def run_retrospective(root: Path, *, lag_s: float, workers: int, write: bool = True,
                      intervalle: str = "5m") -> dict[str, Any]:
    """Persistance de la réplication lente sur fills de backfill + bougies (historique reconstruit).

    ``intervalle`` : ``5m`` (17 jours, exécution fine) ou ``1h`` (208 jours, douze fois plus d'histoire)."""

    started = time.time()
    lag_ms = int(lag_s * 1000)
    pas_ms = CANDLE_INTERVALS_MS[intervalle]
    config = cop.CopiabilityConfig(rebalance_minutes=(60, 240))
    shards, excluded = select_shards(root, {"fills_backfill": "", "book_l2": "", "bbo": "", "micro_bbo": "",
                                            "asset_ctx": "", "funding_history": "", "candle": f"candles_{intervalle}"})
    identity = experiment_identity(root, shards, config, f"candles_{intervalle}|lag={lag_ms}")
    candles, identity["candles_source"] = bougies(root, shards, intervalle)
    if candles is None:
        return {"status": "UNMEASURABLE", "reason": f"bougies absentes : {CANDLES_PATHS[intervalle].as_posix()}",
                "identity": identity}
    identity["candles_sha256"] = identity["candles_source"]["sha256"]
    identity["corpus_tier"] = EVIDENCE_TIER_RETROSPECTIVE
    identity["experiment_id"] = hashlib.sha256(
        (identity["experiment_id"] + identity["candles_sha256"]).encode()
    ).hexdigest()[:24]
    raw, rejects = load_fills(shards["fills_backfill"], root / CACHE_DIR, workers, assumed_lag_ms=lag_ms)
    panel = cop.build_candle_panel(candles, interval_ms=pas_ms)
    if len(panel.ts):
        raw = raw[(raw["time"] >= int(panel.ts[0]) - pas_ms) & (raw["time"] <= int(panel.ts[-1]))]
    fills, prepared_rejects = cop.prepare_fills(raw, config)
    for reason, count in prepared_rejects.items():
        rejects[reason] = rejects.get(reason, 0) + count
    half_spreads = load_half_spreads(spread_shards(shards), cache_dir=root / CACHE_DIR)
    funding = cop.build_funding_rates(load_funding(funding_shards(shards), cache_dir=root / CACHE_DIR), panel)
    print(f"[retrospectif] {len(fills):,} fills · {fills['vault'].nunique() if len(fills) else 0} vaults · "
          f"panel {panel.px.shape} · {len(half_spreads)} demi-spreads", flush=True)
    report = _jsonable(cop.run_retrospective_study(fills, panel, half_spreads, config, assumed_lag_ms=lag_ms,
                                                   funding_rates=funding, parallele=executeur_parallele(workers)))
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + "-retro"
    result = {
        "run_id": run_id, "identity": identity, "rejects": dict(sorted(rejects.items())),
        "integrity_excluded_shards": excluded, "elapsed_seconds": round(time.time() - started, 1),
        "evidence_tier": EVIDENCE_TIER_RETROSPECTIVE, "report": report,
    }
    if write:
        out_dir = root / REPORT_DIR / run_id
        _atomic_write_json(out_dir / "resultat.json", result)
        (out_dir / "RAPPORT.md").write_text(render_retrospective_report(report, identity, result["rejects"]), encoding="utf-8")
        ledger = {
            "run_id": run_id, **identity, "evidence_tier": EVIDENCE_TIER_RETROSPECTIVE,
            "hypotheses_tested": report["hypotheses_tested"],
            "verdicts": [{"hypothesis": v["hypothesis"], "status": v["status"], "reason": v.get("reason")} for v in report["verdicts"]],
            "config": report["config"], "inputs": report["inputs"],
            "assumed_observation_lag_ms": lag_ms, "caveats": report["caveats"],
            "result_path": str((REPORT_DIR / run_id / "resultat.json").as_posix()),
            "paper_read_only": True, "real_execution": False, "economically_proven": False,
        }
        result["ledger_record_sha256"] = append_ledger(root / REPORT_DIR / "EXPERIENCES.ndjson", ledger)
        print(f"[retrospectif] rapport : {out_dir / 'RAPPORT.md'}", flush=True)
    return result


EVIDENCE_TIER_POSITIONS = "LOCAL_OBSERVED_POSITIONS_EXPLORATORY"


def load_snapshots(shards: list[dict[str, Any]]):
    """Instantanés de portefeuille certifiés (famille ``snapshot`` du coffre LOCAL)."""

    for item in shards:
        with ouvrir_lecture(item["path"], "rt", encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    yield row


def load_positions(shards: list[dict[str, Any]]) -> dict[str, Any]:
    """Couverture de la famille ``position`` : positions PAR COIN observées en WebSocket.

    16/11/2026 — CETTE FAMILLE N'ÉTAIT LUE PAR PERSONNE. 175 shards, 878 508 lignes, 179 coins,
    contre 300 262 lignes de ``snapshot`` (portefeuille entier). C'est une seconde source,
    indépendante et plus fine, de ce que l'étude de réplication mesure justement : l'inventaire
    des opérateurs lents — la seule hypothèse que `docs/LOIS_MESUREES.md` n'ait pas réfutée.

    **Elle n'est PAS fusionnée** dans le calcul de PnL, et c'est délibéré : un instantané de
    portefeuille entier et un flux de positions par coin n'ont pas la même sémantique ; les
    mélanger sans preuve fabriquerait des transitions fantômes. On publie sa COUVERTURE mesurée,
    pour que la comparaison avec les transitions issues des instantanés se fasse sur des chiffres.
    """
    vaults: set[str] = set()
    coins: set[str] = set()
    lignes = 0
    sans_horloge = 0
    tmin = tmax = None
    for item in shards or ():
        try:
            with ouvrir_lecture(item["path"], "rt", encoding="utf-8") as handle:
                for brut in handle:
                    try:
                        row = json.loads(brut)
                    except ValueError:
                        continue
                    if not isinstance(row, dict):
                        continue
                    instant = row.get("received_at_ms")
                    if type(instant) is not int:
                        sans_horloge += 1
                        continue
                    lignes += 1
                    if row.get("vault"):
                        vaults.add(str(row["vault"]))
                    if row.get("coin"):
                        coins.add(str(row["coin"]))
                    tmin = instant if tmin is None else min(tmin, instant)
                    tmax = instant if tmax is None else max(tmax, instant)
        except (OSError, EOFError, gzip.BadGzipFile):
            continue
    return {
        "famille": "position", "shards_lus": len(shards or ()), "lignes": lignes,
        "lignes_sans_horloge": sans_horloge,
        "vaults": len(vaults), "coins": len(coins),
        "ts_min_ms": tmin, "ts_max_ms": tmax,
        "jours_couverts": round((tmax - tmin) / 86_400_000.0, 2) if (tmin and tmax) else 0.0,
        "role": "DIAGNOSTIC_OBSERVE", "fusion_pnl": False,
        "pourquoi_pas_fusionnee": (
            "semantiques differentes (instantane de portefeuille entier vs flux par coin) : une "
            "fusion non prouvee fabriquerait des transitions fantomes"),
    }


def run_positions(root: Path, *, price: str, write: bool = True) -> dict[str, Any]:
    """Réplication lente des PORTEFEUILLES OBSERVÉS des vaults (instantanés certifiés du coffre)."""

    started = time.time()
    config = cop.CopiabilityConfig(rebalance_minutes=(60, 240))
    shards, excluded = select_shards(root, {"snapshot": "", "book_l2": "", "allmids": "", "bbo": "",
                                            "micro_bbo": "", "asset_ctx": "", "funding_history": "", "candle": "candles_5m",
                                            "position": ""})
    if not shards["snapshot"]:
        return {"status": "UNMEASURABLE", "reason": "aucun instantané de vault au coffre : lancez le Certificateur"}
    identity = experiment_identity(root, {k: shards[k] for k in ("snapshot", "book_l2")}, config, f"positions|{price}")
    # portefeuille ENTIER de chaque compte : dex principal et dex HIP-3 réunis quand ils sont suivis ensemble
    complets, rejets_fusion = replication.instantanes_complets(load_snapshots(shards["snapshot"]))
    events, seen, rejects = cop.position_events_from_snapshots(complets)
    for reason, count in rejets_fusion.items():
        rejects[reason] = rejects.get(reason, 0) + count
    panel, tier_prix, refus = _panneau_de_prix(root, shards, price=price,
                                               stale_ms=config.stale_price_ms, identity=identity)
    if refus is not None:
        return refus
    if price == "mids":
        panel, _ = cop.alias_legacy_symbols(panel, events["coin"].unique())
    identity["corpus_tier"] = EVIDENCE_TIER_POSITIONS
    half_spreads = load_half_spreads(spread_shards(shards), cache_dir=root / CACHE_DIR)
    funding = cop.build_funding_rates(load_funding(funding_shards(shards), cache_dir=root / CACHE_DIR), panel)
    print(f"[positions] {len(events):,} changements de position · {len(seen)} vaults · "
          f"{sum(len(v) for v in seen.values()):,} instantanés · panel {panel.px.shape}", flush=True)
    report = _jsonable(cop.run_position_replication_study(events, seen, panel, half_spreads, config,
                                                          funding_rates=funding, parallele=executeur_parallele(4)))
    couverture_positions = load_positions(shards.get("position") or [])
    print(f"[positions] famille `position` observee : {couverture_positions['lignes']:,} lignes · "
          f"{couverture_positions['vaults']} vaults · {couverture_positions['coins']} coins · "
          f"{couverture_positions['jours_couverts']} jours (diagnostic mesure, non fusionne)", flush=True)
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + "-positions"
    result = {
        "run_id": run_id, "identity": identity, "rejects": dict(sorted(rejects.items())),
        "couverture_famille_position": couverture_positions,
        "integrity_excluded_shards": excluded, "elapsed_seconds": round(time.time() - started, 1),
        "evidence_tier": EVIDENCE_TIER_POSITIONS, "price_tier": tier_prix, "report": report,
    }
    if write:
        out_dir = root / REPORT_DIR / run_id
        _atomic_write_json(out_dir / "resultat.json", result)
        inputs = report["inputs"]
        texte = render_retrospective_report(
            report, identity, result["rejects"],
            titre="# Réplication lente — PORTEFEUILLES OBSERVÉS des vaults",
            statut=f"- Statut des preuves : **{EVIDENCE_TIER_POSITIONS}** — positions observées, {tier_prix} ; exploratoire.",
            entrees=(f"{inputs['snapshots']:,} instantanés · {inputs['leaders']} vaults · {inputs['coins']} coins · "
                     f"{inputs['position_changes']:,} changements de position "
                     f"({(inputs['position_changes_priced_share'] or 0) * 100:.0f} % sur un coin avec prix) · "
                     f"prix `{inputs['price_provenance']}` sur {inputs['price_market_hours']:.0f} h."),
        )
        (out_dir / "RAPPORT.md").write_text(texte, encoding="utf-8")
        ledger = {
            "run_id": run_id, **identity, "evidence_tier": EVIDENCE_TIER_POSITIONS, "price_tier": tier_prix,
            "hypotheses_tested": report["hypotheses_tested"],
            "verdicts": [{"hypothesis": v["hypothesis"], "status": v["status"], "reason": v.get("reason")} for v in report["verdicts"]],
            "config": report["config"], "inputs": report["inputs"], "caveats": report["caveats"],
            "result_path": str((REPORT_DIR / run_id / "resultat.json").as_posix()),
            "paper_read_only": True, "real_execution": False, "economically_proven": False,
        }
        result["ledger_record_sha256"] = append_ledger(root / REPORT_DIR / "EXPERIENCES.ndjson", ledger)
        print(f"[positions] rapport : {out_dir / 'RAPPORT.md'}", flush=True)
    return result


EVIDENCE_TIER_REPLICATION = (
    f"LOCAL_OBSERVED_PORTFOLIOS_PAPER_{replication.ReplicationConfig().capital_usd:g}_EXPLORATORY"
)
EVIDENCE_TIER_EVENEMENTS = "LOCAL_EVENT_STUDY_RETROSPECTIVE_PRICES_EXPLORATORY"


def run_ouvertures(root: Path, *, lag_s: float, workers: int, write: bool = True) -> dict[str, Any]:
    """Les ouvertures AGRESSIVES des leaders gardent-elles une valeur après observation ? (étude d'événements)

    Fills observés (instant d'observation RÉEL) et fills reconstruits (instant supposé) ; prix = bougies
    5 min (17 jours, analyse primaire) et 1 h (208 jours). Le verdict ne lit que les décisions OBSERVÉES
    EN DIRECT (délai réel d'au plus 5 minutes) : les autres sont reconstruites et flatteuses."""

    started = time.time()
    lag_ms = int(lag_s * 1000)
    config = evenements.EventStudyConfig()
    shards, excluded = select_shards(root, {"fills_forward": "vault_fills", "fills_backfill": "", "book_l2": "",
                                            "bbo": "", "micro_bbo": "", "candle": "candles_"})
    identity = experiment_identity(root, {k: shards[k] for k in ("fills_forward", "fills_backfill", "candle")},
                                   cop.CopiabilityConfig(), f"ouvertures|lag={lag_ms}")
    identity["source_sha256"]["copy_vault_event_study.py"] = _sha256_file(Path(evenements.__file__))
    identity["corpus_tier"] = EVIDENCE_TIER_EVENEMENTS
    panels: dict[str, tuple[Any, int]] = {}
    identity["candles_source"] = {}
    for intervalle in ("5m", "1h"):
        candles, provenance = bougies(root, shards, intervalle)
        identity["candles_source"][intervalle] = provenance
        if candles is not None:
            panel = cop.build_candle_panel(candles, interval_ms=CANDLE_INTERVALS_MS[intervalle])
            if len(panel.ts) > 1:
                panels[f"bougies_{intervalle}"] = (panel, CANDLE_INTERVALS_MS[intervalle])
    if not panels:
        return {"status": "UNMEASURABLE", "reason": "aucune bougie au coffre ni en fichier : lancez le collecteur "
                                                    "backfill-candles-vaults puis le Certificateur", "identity": identity}
    debut_prix = min(int(panel.ts[0]) for panel, _ in panels.values())
    fin_prix = max(int(panel.ts[-1]) for panel, _ in panels.values())
    rejects: dict[str, int] = {}
    prepares = []
    for famille, retard in (("fills_forward", None), ("fills_backfill", lag_ms)):
        raw, rejets_famille = load_fills(shards[famille], root / CACHE_DIR, workers, assumed_lag_ms=retard)
        dans = (raw["time"] >= debut_prix) & (raw["time"] <= fin_prix)
        raw = filtrer_observations_entre_bornes(raw, dans)
        _garde_memoire(f"ouvertures, {famille} charges")
        prepare, rejets_preparation = cop.prepare_fills(raw, cop.CopiabilityConfig())
        del raw
        prepares.append(prepare)
        _garde_memoire(f"ouvertures, {famille} prepares")
        for reason, count in (*rejets_famille.items(), *rejets_preparation.items()):
            rejects[reason] = rejects.get(reason, 0) + count
    # observé en direct (délai réel <= 5 min) ou reconstruit (instant d'observation supposé : fill + retard)
    fills = evenements.assembler_fills(prepares[0], prepares[1], assumed_lag_ms=lag_ms)
    del prepares
    units = cop.detect_sybil_clusters(fills, cop.CopiabilityConfig())
    half_spreads = load_half_spreads(spread_shards(shards), cache_dir=root / CACHE_DIR)
    print(f"[ouvertures] {len(fills):,} fills · {fills['vault'].nunique()} leaders · "
          f"{int(fills['post'].sum()):,} observés en direct · prix : {', '.join(panels)} · "
          f"{len(half_spreads)} demi-écarts", flush=True)
    report = _jsonable(evenements.run_event_study(fills, units, panels, half_spreads, config))
    report["inputs"]["leaders"] = int(fills["vault"].nunique())
    report["inputs"]["assumed_observation_lag_ms_reconstruits"] = lag_ms
    report["inputs"]["heures_de_prix"] = {nom: panel.market_hours() for nom, (panel, _) in panels.items()}
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + "-ouvertures"
    result = {"run_id": run_id, "identity": identity, "rejects": dict(sorted(rejects.items())),
              "integrity_excluded_shards": excluded, "elapsed_seconds": round(time.time() - started, 1),
              "evidence_tier": EVIDENCE_TIER_EVENEMENTS, "report": report,
              "donnees_consommees": donnees_consommees(shards, {
                  "fills_forward": "décisions observées (instant d'observation réel)",
                  "fills_backfill": "décisions d'avant le suivi (instant d'observation supposé)",
                  "candle": "prix d'entrée, de sortie et témoins (bougies 5 min et 1 h)",
                  "book_l2": "demi-écart", "bbo": "demi-écart", "micro_bbo": "demi-écart"})}
    if write:
        out_dir = root / REPORT_DIR / run_id
        _atomic_write_json(out_dir / "resultat.json", result)
        (out_dir / "RAPPORT.md").write_text(render_ouvertures_report(report, identity), encoding="utf-8")
        ledger = {"run_id": run_id, **identity, "evidence_tier": EVIDENCE_TIER_EVENEMENTS,
                  "hypotheses_tested": report["hypotheses_tested"], "verdicts": report["verdicts"],
                  "config": report["config"], "inputs": report["inputs"], "primary": report["primary"],
                  "compte_paper": report["compte_paper"], "caveats": report["caveats"],
                  "selection": report["selection"],
                  "result_path": str((REPORT_DIR / run_id / "resultat.json").as_posix()),
                  "paper_read_only": True, "real_execution": False, "economically_proven": False}
        result["ledger_record_sha256"] = append_ledger(root / REPORT_DIR / "EXPERIENCES.ndjson", ledger)
        print(f"[ouvertures] rapport : {out_dir / 'RAPPORT.md'}", flush=True)
    return result


EVIDENCE_TIER_ORDRES = "LOCAL_OBSERVED_LEADER_ORDERS_EXPLORATORY"
BESOIN_ORDRES = {
    "donnee": "ordres en attente des leaders (entrées limites, prises de profit, stops)",
    "pourquoi": "copier un fill, c'est arriver après ; un ordre en attente annonce l'entrée ou la sortie AVANT "
                "son exécution, au même prix, avec des frais maker au lieu de taker",
    "source": "WebSocket officiel `openOrders` (public, sans signature) ; REST `frontendOpenOrders`",
    "collecteur": "tools/collecter_contexte_lane.py (lanes cloud contexte) -> runtime/data/copy_vault_orders_lane.jsonl",
    "cadence": "sur changement, au plus un carnet par 30 s et par compte ; battement toutes les 5 min",
    "horodatages": "ts_ms = instant de RÉCEPTION du carnet ; chaque ordre garde son instant de dépôt",
    "certification": "famille leader_orders : un instantané est un tout (un ordre illisible l'invalide)",
    "mesure_de_valeur": "part du notionnel exécuté visible >= 60 s à l'avance, puis rejeu d'ordres jumeaux",
    "echantillon_requis": "au moins 5 jours, 200 fills et 5 leaders pendant le suivi des carnets",
}


def run_ordres(root: Path, *, workers: int, write: bool = True) -> dict[str, Any]:
    """Quelle part des exécutions des leaders était visible à l'avance dans leurs ordres en attente ?"""

    started = time.time()
    config = intentions.OrderIntentConfig()
    shards, excluded = select_shards(root, {"leader_orders": "", "fills_forward": "vault_fills", "book_l2": "",
                                            "bbo": "", "micro_bbo": "", "candle": "candles_"})
    identity = experiment_identity(root, {k: shards[k] for k in ("leader_orders", "fills_forward")},
                                   cop.CopiabilityConfig(), "ordres")
    identity["source_sha256"]["copy_vault_order_intent.py"] = _sha256_file(Path(intentions.__file__))
    identity["corpus_tier"] = EVIDENCE_TIER_ORDRES
    carnets = list(load_snapshots(shards["leader_orders"]))
    fills = pd.DataFrame(columns=list(cop.FILL_COLUMNS) + ["notional", "is_open"])
    rejects: dict[str, int] = {}
    panel, half_spreads = None, {}
    if carnets:
        debut = min(int(c["ts_ms"]) for c in carnets)
        raw, rejects = load_fills(shards["fills_forward"], root / CACHE_DIR, workers)
        raw = raw[raw["time"] >= debut - 60_000]
        fills, prepared_rejects = cop.prepare_fills(raw, cop.CopiabilityConfig())
        for reason, count in prepared_rejects.items():
            rejects[reason] = rejects.get(reason, 0) + count
        candles, identity["candles_source"] = bougies(root, shards, "5m")
        if candles is not None:
            panel = cop.build_candle_panel(candles, interval_ms=CANDLE_INTERVALS_MS["5m"])
            half_spreads = load_half_spreads(spread_shards(shards), cache_dir=root / CACHE_DIR)
    report = _jsonable(intentions.run_order_intent_study(carnets, fills, config, panel=panel,
                                                         half_spread_bps=half_spreads))
    report["collection_need"] = BESOIN_ORDRES
    print(f"[ordres] {len(carnets):,} carnets · {report['inputs'].get('leaders_suivis', 0)} leaders suivis · "
          f"{report['inputs'].get('fills_pendant_le_suivi', 0):,} fills pendant le suivi", flush=True)
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + "-ordres"
    result = {"run_id": run_id, "identity": identity, "rejects": dict(sorted(rejects.items())),
              "integrity_excluded_shards": excluded, "elapsed_seconds": round(time.time() - started, 1),
              "evidence_tier": EVIDENCE_TIER_ORDRES, "report": report,
              "donnees_consommees": donnees_consommees(shards, {
                  "leader_orders": "ordres en attente des leaders (intentions)",
                  "fills_forward": "exécutions observées, rapprochées des ordres par identifiant",
                  "candle": "prix pour la borne haute d'un ordre jumeau",
                  "book_l2": "demi-écart", "bbo": "demi-écart", "micro_bbo": "demi-écart"})}
    if write:
        out_dir = root / REPORT_DIR / run_id
        _atomic_write_json(out_dir / "resultat.json", result)
        (out_dir / "RAPPORT.md").write_text(render_ordres_report(report, identity), encoding="utf-8")
        ledger = {"run_id": run_id, **identity, "evidence_tier": EVIDENCE_TIER_ORDRES, "hypotheses_tested": 1,
                  "verdicts": report["verdicts"], "config": report["config"], "inputs": report["inputs"],
                  "anticipability": {k: v for k, v in (report.get("anticipability") or {}).items() if k != "par_leader"},
                  "caveats": report["caveats"], "collection_need": BESOIN_ORDRES,
                  "result_path": str((REPORT_DIR / run_id / "resultat.json").as_posix()),
                  "paper_read_only": True, "real_execution": False, "economically_proven": False}
        result["ledger_record_sha256"] = append_ledger(root / REPORT_DIR / "EXPERIENCES.ndjson", ledger)
        print(f"[ordres] rapport : {out_dir / 'RAPPORT.md'}", flush=True)
    return result


def render_ordres_report(report: dict[str, Any], identity: dict[str, Any]) -> str:
    def pct(value: Any) -> str:
        return "n/d" if value is None else f"{float(value) * 100:.0f} %"

    def num(value: Any, digits: int = 2) -> str:
        return "n/d" if value is None else f"{float(value):+.{digits}f}"

    entrees, mesures = report["inputs"], report.get("anticipability") or {}
    lignes = [
        "# Intentions des leaders — ordres en attente observés", "",
        f"- Statut des preuves : **{EVIDENCE_TIER_ORDRES}** — exploratoire.",
        f"- Expérience `{identity['experiment_id']}` · corpus `{identity['corpus_sha256'][:16]}` · "
        f"code `{(identity.get('code_head') or 'inconnu')[:12]}`.",
        f"- Entrées : {entrees.get('carnets', 0):,} carnets d'ordres · {entrees.get('leaders_suivis', 0)} leaders suivis "
        f"(dont {entrees.get('leaders_au_carnet_resume', 0)} au carnet résumé, écartés) · "
        f"{entrees.get('ordres_distincts', 0):,} ordres distincts · {entrees.get('fills_pendant_le_suivi', 0):,} fills "
        f"pendant le suivi · {entrees.get('jours', 0)} jour(s).", "",
        "## Ce qui était visible à l'avance", "",
        f"- Notionnel exécuté dont l'ordre avait été vu : {pct(mesures.get('part_notionnel_ordre_vu'))}.",
        f"- Notionnel exécuté ANTICIPABLE (ordre vu au moins {report['config']['min_lead_ms'] // 1000} s avant) : "
        f"{pct(mesures.get('part_notionnel_anticipable'))} — fills passifs {pct(mesures.get('part_notionnel_passif_anticipable'))}, "
        f"fills agressifs {pct(mesures.get('part_notionnel_agressif_anticipable'))}.",
        f"- Avance médiane : {num(mesures.get('avance_mediane_s'), 0)} s.",
    ]
    valeur = report.get("twin_order_upper_bound") or {}
    if valeur:
        lignes += ["", "## Borne haute de la valeur d'un ordre jumeau (entrées anticipables)", ""]
        for horizon in report["config"]["horizons_h"]:
            net = valeur.get(f"net_{horizon}h") or {}
            brut = valeur.get(f"brut_{horizon}h") or {}
            intervalle = net.get("intervalle_bps")
            lignes.append(f"- {horizon} h : brut {num(brut.get('moyenne_bps'))} bps · net {num(net.get('moyenne_bps'))} bps "
                          + (f"[{num(intervalle[0])} ; {num(intervalle[1])}] " if intervalle else "")
                          + f"· {net.get('jours', 0)} jour(s).")
    rejeu = report.get("twin_order_replay") or {}
    if rejeu.get("ordres_d_entree"):
        lignes += ["", "## Rejeu prudent d'un ordre jumeau (exécuté seulement si le prix traverse le niveau)", "",
                   f"- {rejeu['ordres_d_entree']} ordres d'entrée observés · {rejeu['jumeaux_executes']} jumeaux exécutés "
                   f"(taux {pct(rejeu.get('taux_d_execution'))}) · {rejeu.get('sans_prix', 0)} sans prix."]
        for horizon in report["config"]["horizons_h"]:
            net = rejeu.get(f"net_{horizon}h") or {}
            brut = rejeu.get(f"brut_{horizon}h") or {}
            intervalle = net.get("intervalle_bps")
            if net:
                lignes.append(f"- {horizon} h après l'exécution : brut {num(brut.get('moyenne_bps'))} bps · net "
                              f"{num(net.get('moyenne_bps'))} bps "
                              + (f"[{num(intervalle[0])} ; {num(intervalle[1])}] " if intervalle else "")
                              + f"· {net.get('jours', 0)} jour(s).")
    lignes += ["", "## Verdict", ""]
    lignes += [f"- `{v['hypothesis']}` : **{v['status']}** — {v['reason']}" for v in report["verdicts"]]
    lignes += ["", "## Besoin de collecte associé", ""]
    lignes += [f"- {cle} : {valeur_}" for cle, valeur_ in report["collection_need"].items()]
    lignes += ["", "## Limites", ""] + [f"- {texte}" for texte in report["caveats"]]
    lignes += ["", "Aucune rentabilité n'est prouvée par ce rapport.", ""]
    return "\n".join(lignes)


def render_ouvertures_report(report: dict[str, Any], identity: dict[str, Any]) -> str:
    def num(value: Any, digits: int = 2) -> str:
        return "n/d" if value is None else f"{float(value):+.{digits}f}"

    def bornes(intervalle: Any) -> str:
        return "" if not intervalle else f"[{num(intervalle[0])} ; {num(intervalle[1])}]"

    entrees, primaire, capital, config = report["inputs"], report["primary"], report["compte_paper"], report["config"]
    lignes = [
        "# Ouvertures agressives des leaders — étude d'événements", "",
        f"- Statut des preuves : **{EVIDENCE_TIER_EVENEMENTS}** — exploratoire.",
        f"- Expérience `{identity['experiment_id']}` · corpus `{identity['corpus_sha256'][:16]}` · "
        f"code `{(identity.get('code_head') or 'inconnu')[:12]}`.",
        f"- Entrées : {entrees['fills']:,} fills · {entrees['leaders']} leaders · {entrees['decisions']:,} décisions "
        f"(dont {entrees['decisions_observees_en_direct']:,} observées en direct) · prix : "
        + ", ".join(f"{nom} ({heures:,.0f} h)" for nom, heures in entrees["heures_de_prix"].items()) + ".",
        f"- Règles : une décision = fills du même leader, coin, sens et type à moins de "
        f"{config['cluster_gap_ms'] // 60000} min, au moins {config['min_event_usd']:,.0f} USD · entrée à la première "
        f"clôture publiée après observation + {config['reaction_ms'] // 1000} s · coût = 2 × (frais taker "
        f"{config['taker_fee_bps']} bps + demi-écart mesuré).",
        f"- {report['hypotheses_tested']} cellules essayées ; intervalles élargis en conséquence "
        f"(niveau {report['confidence_after_multiplicity']:.4f}).", "",
        "## Analyse primaire (déclarée avant la mesure)", "",
        "Ouvertures agressives, horizon 4 h, bougies 5 min, décisions OBSERVÉES EN DIRECT (délai réel ≤ 5 min).", "",
        f"- {primaire.get('evenements', 0)} décisions · {primaire.get('leaders', 0)} leaders · "
        f"{primaire.get('jours', 0)} jours.",
    ]
    for nom, titre in (("brut", "Brut"), ("net", "Net de frais et d'écart"), ("timing", "Excès sur les témoins")):
        bloc = primaire.get(nom) or {}
        lignes.append(f"- {titre} : {num(bloc.get('moyenne_bps'))} bps par décision {bornes(bloc.get('intervalle_bps'))} · "
                      f"jours positifs {num((bloc.get('part_jours_positifs') or 0) * 100, 0)} % · "
                      f"médiane {num(bloc.get('mediane_par_evenement_bps'))} bps.")
    if capital.get("status") == "OK":
        lignes.append(f"- Compte PAPER de {capital['capital_usd']:.0f} USD ({capital['lignes']} lignes de "
                      f"{capital['taille_ligne_usd']:.0f} USD) : espérance {num(capital['esperance_usd_par_jour'], 3)} "
                      f"USD/jour ({capital['trades_par_jour']:.1f} trades/jour × net moyen de toutes les décisions "
                      f"{num(capital['net_moyen_toutes_decisions_bps'])} bps) · parcours réalisé sur {capital['trades']} "
                      f"trades : {num(capital['net_usd_par_jour'], 3)} USD/jour, repli maximal "
                      f"{num(capital['repli_max_usd'], 2)} USD · {capital['refus_sans_place']} décisions sans place libre.")
    else:
        lignes.append(f"- Compte PAPER de {capital.get('capital_usd', replication.ReplicationConfig().capital_usd):.0f} "
                      f"USD : non mesurable — {capital.get('reason')}.")
    regle = report["selection"]["regle"]
    lignes += ["", "## Sélection des leaders en marche avant", "",
               f"Un leader n'est suivi qu'après {regle['historique_minimal']} décisions dénouées, et seulement si leur "
               "net moyen (ramené vers zéro) est positif. La note ne lit jamais une issue future.", "",
               "| prix | population | retenues : décisions · leaders · jours | net retenues (bps) | net éligibles (bps) | "
               "net écartées (bps) | retenues − éligibles (bps) | espérance PAPER (USD/j) |",
               "|---|---|---|---:|---:|---:|---:|---:|"]
    for c in report["selection"]["cellules"]:
        retenus, eligibles, ecartes = c["retenus"], c["eligibles"], c["ecartes"]
        ecart, capital_choix = c["ecart_retenus_moins_eligibles"], c["compte_paper"]
        lignes.append(
            f"| {c['prix']}{' *' if c['primaire'] else ''} | "
            f"{'en direct' if c['periode'] == evenements.PERIODES[0] else 'reconstruite (flatteuse)'} | "
            f"{retenus['evenements']} · {retenus['leaders']} · {retenus['jours']} | "
            f"{num(retenus['net']['moyenne_bps'])} {bornes(retenus['net']['intervalle_bps'])} | "
            f"{num(eligibles['net']['moyenne_bps'])} | {num(ecartes['net']['moyenne_bps'])} | "
            f"{num(ecart['moyenne_bps'])} {bornes(ecart['intervalle_bps'])} | "
            f"{num(capital_choix.get('esperance_usd_par_jour'), 3)} |")
    lignes += ["", "## Verdict", ""]
    lignes += [f"- `{v['hypothesis']}` : **{v['status']}** — {v['reason']}" for v in report["verdicts"]]
    lignes += ["", "## Toutes les cellules", "",
               "| prix | type | horizon | période | décisions | leaders | jours | brut (bps) | net (bps) | excès témoins (bps) |",
               "|---|---|---:|---|---:|---:|---:|---:|---:|---:|"]
    for c in report["cells"]:
        net, timing = c.get("net") or {}, c.get("timing") or {}
        lignes.append(
            f"| {c['prix']} | {c['segment']}{' *' if c['primaire'] else ''} | {c['horizon_h']} h | "
            f"{'en direct' if c['periode'] == evenements.PERIODES[0] else 'reconstruite (flatteuse)'} | {c['evenements']} | "
            f"{c['leaders']} | {c['jours']} | {num((c.get('brut') or {}).get('moyenne_bps'))} | "
            f"{num(net.get('moyenne_bps'))} {bornes(net.get('intervalle_bps'))} | "
            f"{num(timing.get('moyenne_bps'))} {bornes(timing.get('intervalle_bps'))} |")
    lignes += ["", "`*` analyse primaire.", "", "## Limites", ""] + [f"- {texte}" for texte in report["caveats"]]
    lignes += ["", "Aucune rentabilité n'est prouvée par ce rapport.", ""]
    return "\n".join(lignes)


#: Nombre minimal de points du panneau de prix OBSERVÉ en dessous duquel on refuse de mesurer.
#: Mesure du 17/11 sur le coffre : le panneau observé (`allMids`) rend **112 729 points sur
#: 408 coins**, péremption 120 s. Le panneau de bougies 5 min a une péremption de 360 s. Demander
#: 1 000 points garde une marge large tout en refusant un panneau vide.
MIN_POINTS_PANNEAU_OBSERVE = 1_000


def _panneau_de_prix(root: Path, shards: dict[str, list[dict[str, Any]]], *, price: str,
                     stale_ms: int, identity: dict[str, Any]) -> tuple[Any, str, dict | None]:
    """Le panneau de prix demandé — et un REFUS explicite plutôt qu'un repli muet.

    17/11/2026 — DÉFAUT CORRIGÉ. Le choix de la source s'écrivait :

        price="mids" if "--prix" in (argv or sys.argv) and args.prix == "mids" else "bougies"

    Autrement dit, les prix OBSERVÉS n'étaient utilisés que si l'opérateur tapait explicitement
    `--prix mids`. En omettant l'option — pourtant documentée comme le DÉFAUT — l'étude retombait
    **en silence** sur des bougies 5 min récupérées après coup : péremption 360 s au lieu de 120 s,
    et provenance rétrospective au lieu d'observée, alors que 112 729 points observés étaient
    disponibles au coffre. Le défaut annoncé mentait, et il mentait vers la source de MOINDRE
    provenance — l'inverse de fail-closed.

    Désormais : la source demandée est la source utilisée. Si la source observée est trop pauvre,
    on rend UNMEASURABLE en NOMMANT le repli explicite, au lieu de le prendre soi-même.
    """
    if price == "mids":
        panel = load_mid_panel(shards["allmids"], stale_ms, cache_dir=root / CACHE_DIR)
        if int(len(panel.ts)) < MIN_POINTS_PANNEAU_OBSERVE:
            return None, "", {
                "status": "UNMEASURABLE",
                "reason": (f"panneau de prix OBSERVÉ trop pauvre : {len(panel.ts)} points pour "
                           f"{MIN_POINTS_PANNEAU_OBSERVE} requis. Aucun repli automatique : la "
                           f"source rétrospective change la provenance ET la péremption "
                           f"(360 s contre 120 s). Pour l'utiliser, demandez-la : `--prix prints`."),
                "points_observes": int(len(panel.ts)),
            }
        return panel, "prix observés en temps réel (allMids)", None
    candles, identity["candles_source"] = bougies(root, shards)
    if candles is None:
        return None, "", {"status": "UNMEASURABLE",
                          "reason": f"bougies absentes : {CANDLES_PATH.as_posix()}"}
    return (cop.build_candle_panel(candles, interval_ms=CANDLE_INTERVAL_MS),
            "prix reconstruits (bougies 5 min récupérées après coup)", None)


#: PLACEBOS DE LA RÉPLICATION — le correctif d'essais multiples qui manquait.
#:
#: 17/11/2026 — LE CHIFFRE LE PLUS DANGEREUX DU RAPPORT. Le tableau par leader classait 105 comptes
#: par net/jour et affichait **+18,85 USD/jour sur 350 USD** en tête, soit +539 bps/jour. Aucun
#: correctif d'essais multiples n'était appliqué : prendre le meilleur de 105 comptes sur 4 jours
#: produit un maximum élevé même sans aucune compétence. Un lecteur — ou une politique gelée à
#: partir de ce tableau — aurait pris du bruit de sélection pour un edge.
#:
#: LE NULL CHOISI : le portefeuille EXACT du leader, confronté au chemin de prix d'un AUTRE jour.
#: Coins, tailles, notionnels, rotation, ordre minimal, frais : tous identiques. Seul l'alignement
#: entre les décisions du leader et les prix réalisés est détruit. Si le meilleur de 105 sous
#: placebo atteint le même sommet, le sommet réel ne dit rien.
#:
#: Le verdict est rendu par `overfit_selection.borne_du_hasard`, déjà écrite et déjà déboguée
#: (elle compare `max_reel > p95` quel que soit le SIGNE — un seuil écrasé à zéro rendait autrefois
#: « bruit » mécanique sur des données perdantes).
PLACEBO_DECALAGES_H: tuple[int, ...] = (-72, -48, -24, 24, 48, 72)


def _portefeuille_decale(portefeuille: list, decalage_ms: int) -> list:
    """Le même portefeuille, aux mêmes tailles, daté d'un autre jour."""
    return [(int(t) + int(decalage_ms), valeur, tailles) for (t, valeur, tailles) in portefeuille]


def borne_du_hasard_replication(portefeuilles: Mapping[str, list], panel: Any,
                                half_spreads: Mapping[str, float], config: Any, *,
                                funding: Mapping[str, Any], min_snapshots: int,
                                max_reel: float, n_scenarios: int,
                                marge_usd: float = 0.0,
                                decalages_h: tuple[int, ...] = PLACEBO_DECALAGES_H) -> dict[str, Any]:
    """Le meilleur leader dépasse-t-il le meilleur leader SOUS PLACEBO ?

    Rend le verdict de `borne_du_hasard` plus le détail de chaque scénario, pour qu'on puisse voir
    combien de leaders et combien de journées chaque placebo a réellement mesurés. Un placebo qui
    mesure moins de journées que le réel est DIT, jamais lissé.
    """
    maxima: list[float] = []
    scenarios: list[dict[str, Any]] = []
    for heures in decalages_h:
        decalage = int(heures) * 3_600_000
        nets: list[float] = []
        jours: set[int] = set()
        for portefeuille in portefeuilles.values():
            if len(portefeuille) < min_snapshots:
                continue
            resultat = replication.run_replication(
                _portefeuille_decale(portefeuille, decalage), panel, half_spreads, config,
                funding_rates=funding)
            net = resultat.get("net_usd_per_day")
            if isinstance(net, (int, float)) and not isinstance(net, bool) and resultat.get("complete_days"):
                nets.append(float(net))
                jours.update(int(j) for j in (resultat.get("days_utc") or ()))
        if not nets:
            scenarios.append({"decalage_h": int(heures), "leaders": 0, "jours": 0,
                              "raison": "aucun leader mesurable sous ce decalage"})
            continue
        ordonnes = sorted(nets)
        maxima.append(ordonnes[-1])
        scenarios.append({
            "decalage_h": int(heures), "leaders": len(nets), "jours": len(jours),
            "max_usd_par_jour": round(ordonnes[-1], 4),
            "median_usd_par_jour": round(ordonnes[len(ordonnes) // 2], 4),
            "min_usd_par_jour": round(ordonnes[0], 4),
        })
    borne = OS.borne_du_hasard(max_reel=float(max_reel), maxima_permutes=maxima,
                               n_scenarios=int(n_scenarios), marge_usd=float(marge_usd))
    return {
        "null": ("portefeuille EXACT du leader confronte au chemin de prix d'un autre jour "
                 "(coins, tailles, notionnels, rotation et frais identiques)"),
        "decalages_h": list(decalages_h),
        "scenarios": scenarios,
        # MARGE ADDITIVE, ET POURQUOI ELLE N'EST PAS ZERO. Depasser le p95 du hasard de 0,50 USD/jour
        # sur une fenetre de 4 jours n'est pas une preuve : c'est en dessous du bruit de mesure de
        # l'ensemble. La marge est donc la DEMI-LARGEUR de l'intervalle a 95 % du net moyen, mesuree
        # sur les memes donnees — pas un seuil choisi a la main.
        "marge_usd": round(float(marge_usd), 4),
        "marge_origine": "demi-largeur de l'intervalle 95 % du net moyen de l'ensemble",
        "verdict": borne.as_dict(),
    }


#: Processus de lecture de la capacite (0 ou 1 = l'ancienne lecture en flux, un seul processus).
CAPACITE_OUVRIERS = 4
#: Au-dela, un instant n'est plus garanti exact en int64 (ni sa minute dans la cle) : shard relu en flux.
_BORNE_INSTANT = 2 ** 53


def _capacite_d_un_shard(job: tuple[str, str, Any, str]) -> dict[str, Any]:
    """Processus fils : UN shard de ``trades_marche``, lu ligne par ligne comme ``TRANCHES.flux``.

    Rend, pour chaque ligne que le flux laisserait passer hors fenetre, son instant de fenetre, et pour
    chaque ligne mesurable (``ROLES.trade_mesurable``, la regle de ``capacite_par_coin``) son coin, son
    instant et son notionnel. La fenetre est appliquee par le parent. ``repli`` = relire ce shard en flux.
    """
    racine_txt, rel, attendu, famille = job
    racine = Path(racine_txt).resolve()
    chemin = (racine / rel).resolve()
    try:
        chemin.relative_to(racine)
    except ValueError:
        return {"refus": "HORS_COFFRE"}
    if not chemin.is_file():
        return {"refus": "ABSENT_DU_DISQUE"}
    if not isinstance(attendu, str) or len(attendu) != 64:
        return {"refus": "SHA_ABSENT"}
    if TRANCHES._sha256(chemin) != attendu:
        return {"refus": "SHA_DIVERGENT"}
    fenetre: list[int] = []
    mesurable: list[bool] = []
    coins: list[int] = []
    instants: list[int] = []
    notionnels: list[float] = []
    vocab: dict[str, int] = {}
    sans_horloge = 0
    interrompu = False
    ouvrir = ouvrir_lecture   # gzip, zstd ou clair, reconnus à leurs premiers octets (même lecture que gzip.open / open)
    try:
        with ouvrir(chemin, "rt", encoding="utf-8") as fh:
            for brut in fh:
                if not brut.strip():
                    continue
                try:
                    ligne = json.loads(brut)
                except ValueError:
                    continue
                if not isinstance(ligne, dict):
                    continue
                instant_fenetre = TRANCHES.instant_de(ligne, famille)
                if instant_fenetre is None:
                    sans_horloge += 1
                    continue
                if not -_BORNE_INSTANT <= instant_fenetre <= _BORNE_INSTANT:
                    return {"repli": True}
                trade = ROLES.trade_mesurable(ligne)
                fenetre.append(instant_fenetre)
                mesurable.append(trade is not None)
                if trade is not None:
                    coin, instant, notionnel = trade
                    if not -_BORNE_INSTANT <= instant <= _BORNE_INSTANT:
                        return {"repli": True}
                    coins.append(vocab.setdefault(coin, len(vocab)))
                    instants.append(instant)
                    notionnels.append(notionnel)
    except (OSError, EOFError, gzip.BadGzipFile):
        interrompu = True
    return {"fenetre": np.array(fenetre, dtype=np.int64), "mesurable": np.array(mesurable, dtype=bool),
            "coins": np.array(coins, dtype=np.int64), "instants": np.array(instants, dtype=np.int64),
            "notionnels": np.array(notionnels, dtype=np.float64), "vocab": list(vocab), "interrompu": interrompu,
            "sans_horloge": sans_horloge}


def _capacite_en_parallele(root: Path, shards: list[dict[str, Any]], *, famille: str, debut_ms: int, fin_ms: int,
                           compteurs: dict[str, Any], ouvriers: int) -> dict[str, Any]:
    """Meme sortie que ``ROLES.capacite_par_coin(TRANCHES.flux(...))``, au bit pres.

    25/11/2026 -- 475 s mesurees sur 2,45 Go de trades, lus par UN processus. Les shards sont lus par
    ``ouvriers`` processus mais CONSOMMES DANS L'ORDRE du flux : memes refus au meme rang, memes lignes
    lues, et chaque notionnel est ajoute a la somme de sa minute dans le meme ordre qu'avant (``np.add.at``
    est sequentiel et part de la valeur deja accumulee), donc les memes flottants. Les coins entrent dans
    le dictionnaire dans l'ordre de leur premiere apparition (il departage les ex aequo du classement).
    """
    from collections import deque

    c = compteurs
    c.setdefault("shards_lus", 0)
    c.setdefault("shards_refuses", [])
    c.setdefault("lignes_sans_horloge", 0)
    c.setdefault("lignes_hors_coin", 0)
    c.setdefault("lignes_hors_fenetre", 0)
    par_coin: dict[str, dict[int, float]] = {}
    etat = {"lues": 0, "ignorees": 0, "debut": None, "fin": None}
    decalage = 2 ** 39
    masque = 2 ** 40 - 1

    def consommer(entree: dict[str, Any], r: dict[str, Any]) -> None:
        rel = str(entree.get("shard") or "")
        if "refus" in r:
            c["shards_refuses"].append({"shard": rel, "motif": r["refus"]})
            return
        if r.get("repli"):
            for trade in TRANCHES.flux(root, [entree], famille=famille, debut_ms=debut_ms, fin_ms=fin_ms,
                                       compteurs=c):
                etat["lues"] += 1
                mesure = ROLES.trade_mesurable(trade)
                if mesure is None:
                    etat["ignorees"] += 1
                    continue
                coin, instant, notionnel = mesure
                minutes = par_coin.setdefault(coin, {})
                cle = instant // ROLES.MINUTE_MS
                minutes[cle] = minutes.get(cle, 0.0) + notionnel
                etat["debut"] = instant if etat["debut"] is None else min(etat["debut"], instant)
                etat["fin"] = instant if etat["fin"] is None else max(etat["fin"], instant)
            return
        c["shards_lus"] += 1
        dans = (r["fenetre"] >= int(debut_ms)) & (r["fenetre"] <= int(fin_ms))
        n_dans = int(dans.sum())
        c["lignes_sans_horloge"] += r["sans_horloge"]
        c["lignes_hors_fenetre"] += len(r["fenetre"]) - n_dans
        garde = dans[r["mesurable"]]
        n_mesures = int(garde.sum())
        etat["lues"] += n_dans
        etat["ignorees"] += n_dans - n_mesures
        if n_mesures:
            coins, instants, valeurs = r["coins"][garde], r["instants"][garde], r["notionnels"][garde]
            vocab = r["vocab"]
            uniques, premiers = np.unique(coins, return_index=True)
            for rang in np.argsort(premiers, kind="stable").tolist():
                par_coin.setdefault(vocab[int(uniques[rang])], {})
            cles = coins * (masque + 1) + (instants // ROLES.MINUTE_MS + decalage)
            cles_uniques, inverse = np.unique(cles, return_inverse=True)
            noms = [vocab[k] for k in (cles_uniques >> 40).tolist()]
            minutes_k = ((cles_uniques & masque) - decalage).tolist()
            sommes = np.array([par_coin[nom].get(m, 0.0) for nom, m in zip(noms, minutes_k)], dtype=np.float64)
            np.add.at(sommes, inverse, valeurs)
            for nom, m, v in zip(noms, minutes_k, sommes.tolist()):
                par_coin[nom][m] = v
            bas, haut = int(instants.min()), int(instants.max())
            etat["debut"] = bas if etat["debut"] is None else min(etat["debut"], bas)
            etat["fin"] = haut if etat["fin"] is None else max(etat["fin"], haut)
        if r["interrompu"]:
            c["shards_refuses"].append({"shard": rel, "motif": "LECTURE_INTERROMPUE"})

    racine = str(Path(root))
    with ProcessPoolExecutor(max_workers=ouvriers) as pool:
        en_vol: deque = deque()
        for entree in shards:
            job = (racine, str(entree.get("shard") or ""), entree.get("sha256"), famille)
            en_vol.append((entree, pool.submit(_capacite_d_un_shard, job)))
            if len(en_vol) >= 2 * ouvriers:
                premier, futur = en_vol.popleft()
                consommer(premier, futur.result())
        while en_vol:
            premier, futur = en_vol.popleft()
            consommer(premier, futur.result())
    return ROLES.capacite_depuis_minutes(par_coin, lues=etat["lues"], ignorees=etat["ignorees"],
                                         debut=etat["debut"], fin=etat["fin"])


def capacite_de_la_fenetre(root: Path, *, debut_ms: int, fin_ms: int,
                           ouvriers: int | None = None) -> dict[str, Any]:
    """Capacité du marché par coin sur la fenêtre de l'étude, lue en flux depuis le coffre.

    Rend la sortie de ``capacite_par_coin`` plus ce que la lecture a coûté et refusé. Un shard
    refusé reste visible : une capacité mesurée sur un corpus amoindri serait trop optimiste.
    """
    index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json")
                       .read_text(encoding="utf-8"))
    shards = [x for x in index.get("shards") or [] if isinstance(x, dict)]
    selection = TRANCHES.selectionner(shards, famille="trades_marche",
                                      debut_ms=debut_ms, fin_ms=fin_ms)
    compteurs: dict[str, Any] = {}
    ouvriers = CAPACITE_OUVRIERS if ouvriers is None else int(ouvriers)
    if ouvriers > 1 and len(selection["retenus"]) > 1:
        capacite = _capacite_en_parallele(root, list(selection["retenus"]), famille="trades_marche",
                                          debut_ms=debut_ms, fin_ms=fin_ms, compteurs=compteurs,
                                          ouvriers=ouvriers)
    else:
        capacite = ROLES.capacite_par_coin(
            TRANCHES.flux(root, selection["retenus"], famille="trades_marche",
                          debut_ms=debut_ms, fin_ms=fin_ms, compteurs=compteurs))
    capacite["lecture_du_coffre"] = {
        "shards_retenus": len(selection["retenus"]),
        "shards_lus": compteurs.get("shards_lus", 0),
        "shards_refuses": compteurs.get("shards_refuses", []),
        "fenetre_ms": [int(debut_ms), int(fin_ms)],
    }
    return capacite


def resumer_la_capacite(par_leader: Mapping[str, Mapping[str, Any]],
                        capacite: Mapping[str, Any]) -> dict[str, Any]:
    """Part du volume répliqué qui tombe sur des coins étroits ou de capacité inconnue.

    Agrégé sur le VOLUME (somme des notionnels traités), pas en moyenne de leaders : un leader qui
    ne traite presque rien ne doit pas peser autant qu'un leader qui tourne tout son capital.
    """
    total: dict[str, float] = {}
    for resultat in par_leader.values():
        for coin, volume in (resultat["full"].get("volume_usd_par_coin") or {}).items():
            total[coin] = total.get(coin, 0.0) + float(volume)
    exposition = ROLES.exposition_a_la_capacite(total, capacite)
    # Le seuil de 1 x est INDULGENT : un ordre egal a une minute mediane entiere de marche reste
    # lourd. On publie donc aussi des seuils plus stricts, et le volume par coin lui-meme, pour
    # qu'un autre seuil puisse etre recalcule sans rejouer l'etude (45 minutes).
    par_seuil = {
        f"moins_de_{int(seuil)}x": ROLES.exposition_a_la_capacite(
            total, capacite, seuil_etroit=seuil)["part_volume_coins_etroits"]
        for seuil in (1.0, 10.0, 100.0)}
    return {
        **exposition,
        "part_du_volume_par_seuil": par_seuil,
        "volume_usd_par_coin": {c: round(v, 2) for c, v in sorted(total.items())},
        "coins_traites": len(total),
        "capacite_multiple_median": capacite.get("multiple_median"),
        "capacite_coins_mesures": capacite.get("coins"),
        "lecture_du_coffre": capacite.get("lecture_du_coffre"),
        "portee": ("le cout simule = frais taker + demi-ecart, sans impact ; sur la part "
                   "etroite ou inconnue du volume, le net est optimiste d'un montant non chiffre"),
    }


def run_replication_paper(root: Path, *, price: str, write: bool = True, min_snapshots: int = 50,
                          placebos: bool = True) -> dict[str, Any]:
    """Un compte PAPER au capital canonique qui tient le portefeuille observé d'un leader : frais, écart, funding,
    ordre minimal de 10 USD, délai — et ce que chaque friction coûte."""

    started = time.time()
    config = replication.ReplicationConfig()
    shards, excluded = select_shards(root, {"snapshot": "", "book_l2": "", "allmids": "", "bbo": "",
                                            "micro_bbo": "", "asset_ctx": "", "funding_history": "", "candle": "candles_5m",
                                            "position": ""})
    if not shards["snapshot"]:
        return {"status": "UNMEASURABLE", "reason": "aucun instantané de portefeuille au coffre : lancez le Certificateur"}
    identity = experiment_identity(root, {k: shards[k] for k in ("snapshot", "book_l2")}, config,
                                   f"replication_paper_{config.capital_usd:g}|{price}")
    identity = inclure_sources_dans_identite(
        identity, {"copy_vault_replication_paper.py": _sha256_file(Path(replication.__file__))})
    identity["corpus_tier"] = EVIDENCE_TIER_REPLICATION
    portefeuilles, rejets = replication.portefeuilles_depuis_instantanes(load_snapshots(shards["snapshot"]))
    panel, tier_prix, refus = _panneau_de_prix(root, shards, price=price, stale_ms=120_000,
                                               identity=identity)
    if refus is not None:
        return refus
    half_spreads = load_half_spreads(spread_shards(shards), cache_dir=root / CACHE_DIR)
    funding = cop.build_funding_rates(load_funding(funding_shards(shards), cache_dir=root / CACHE_DIR), panel)
    par_leader: dict[str, Any] = {}
    for compte, portefeuille in portefeuilles.items():
        if len(portefeuille) < min_snapshots:
            continue
        par_leader[compte] = replication.decomposer_les_pertes(portefeuille, panel, half_spreads, config,
                                                               funding_rates=funding)
    synthese = _jsonable(replication.synthese_replication(par_leader, config))
    # 17/11 — CAPACITE : mesuree sur la fenetre du panneau de prix, puis confrontee au volume
    # reellement traite par la replication. Un net lu sans cette part serait lu a tort.
    capacite_resume = None
    if par_leader and len(panel.ts) > 1:
        capacite = capacite_de_la_fenetre(root, debut_ms=int(panel.ts[0]), fin_ms=int(panel.ts[-1]))
        capacite_resume = _jsonable(resumer_la_capacite(par_leader, capacite))
        print(f"[replication-paper] capacite : {capacite_resume['part_volume_coins_etroits']} du volume "
              f"sur des coins etroits, {capacite_resume['part_volume_capacite_inconnue']} sur des "
              f"coins de capacite inconnue", flush=True)
    nets_reels = [r["full"].get("net_usd_per_day") for r in par_leader.values()
                  if isinstance(r["full"].get("net_usd_per_day"), (int, float))
                  and not isinstance(r["full"].get("net_usd_per_day"), bool)]
    selection = None
    if placebos and nets_reels:
        print(f"[replication-paper] placebos : {len(PLACEBO_DECALAGES_H)} decalages x "
              f"{len(par_leader)} leaders — correctif d'essais multiples", flush=True)
        intervalle = synthese.get("interval_95")
        marge = 0.0
        if isinstance(intervalle, (list, tuple)) and len(intervalle) == 2:
            try:
                bas, haut = float(intervalle[0]), float(intervalle[1])
                if bas == bas and haut == haut:          # ni NaN ni None
                    marge = abs(haut - bas) / 2.0
            except (TypeError, ValueError):
                marge = 0.0
        selection = borne_du_hasard_replication(
            {c: p for c, p in portefeuilles.items() if len(p) >= min_snapshots},
            panel, half_spreads, config, funding=funding, min_snapshots=min_snapshots,
            max_reel=max(nets_reels), n_scenarios=len(nets_reels), marge_usd=marge)
        v = selection["verdict"]
        print(f"[replication-paper] meilleur REEL {v['max_reel']:+.3f} USD/j vs "
              f"p95 du hasard {v['max_hasard_p95']:+.3f} -> {v['verdict']}", flush=True)
    print(f"[replication-paper {config.capital_usd:.0f} USD] {len(portefeuilles)} comptes · {len(par_leader)} simulés · "
          f"{synthese['leader_days']} journées-leader sur {synthese['distinct_days']} jour(s) · {tier_prix}", flush=True)
    lignes_leaders = sorted(
        ({"compte": compte, **{k: r["full"].get(k) for k in (
            "complete_days", "net_usd_per_day", "net_total_usd", "orders", "orders_refused_by_venue_minimum",
            "turnover_per_day", "mean_gross_exposure", "funding_coverage", "steps_target_unknown", "steps")},
          "untradable": len(r["full"].get("untradable_coins") or {}),
          "cost_usd_per_day": r["cost_usd_per_day"]} for compte, r in par_leader.items()),
        key=lambda ligne: (ligne["net_usd_per_day"] is None, -(ligne["net_usd_per_day"] or 0.0)))
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + f"-replication-paper-{config.capital_usd:g}"
    report = {"config": config.as_dict(), "summary": synthese, "leaders": _jsonable(lignes_leaders),
              "selection_vs_hasard": _jsonable(selection),
              "capacite": capacite_resume,
              "inputs": {"comptes": len(portefeuilles), "comptes_simules": len(par_leader), "rejets": rejets,
                         "coins_avec_ecart": len(half_spreads), "coins_avec_funding": len(funding),
                         "prix": tier_prix, "panel_points": int(len(panel.ts))},
              "verdicts": [{"hypothesis": synthese["hypothesis"], "status": synthese["status"],
                            "reason": synthese["reason"]}],
              "caveats": [
                  "Le meilleur leader du tableau est le MAXIMUM de dizaines de comptes sur peu de jours : "
                  "il ne vaut que comparé au maximum sous placebo (`selection_vs_hasard`), jamais seul.",
                  "Chaque leader est répliqué SEUL avec tout le capital ; une combinaison de leaders diviserait "
                  "les lignes et heurterait plus souvent l'ordre minimal.",
                  "Portefeuille entier = dex principal + dex HIP-3 quand ils sont observés ensemble ; avant le suivi "
                  "multi-dex, seul le dex principal est connu.",
                  "L'arrondi de lot n'est pas modélisé ; la fermeture complète d'une ligne est supposée toujours permise.",
                  "Tier LOCAL, exploratoire : aucune rentabilité n'est prouvée par une simulation.",
              ], "paper_read_only": True, "real_execution": False, "economically_proven": False}
    result = {"run_id": run_id, "identity": identity, "integrity_excluded_shards": excluded,
              "elapsed_seconds": round(time.time() - started, 1), "evidence_tier": EVIDENCE_TIER_REPLICATION,
              "report": report}
    if write:
        out_dir = root / REPORT_DIR / run_id
        _atomic_write_json(out_dir / "resultat.json", result)
        (out_dir / "RAPPORT.md").write_text(render_replication_report(report, identity), encoding="utf-8")
        ledger = {"run_id": run_id, **identity, "evidence_tier": EVIDENCE_TIER_REPLICATION, "hypotheses_tested": 1,
                  "verdicts": report["verdicts"], "config": report["config"], "inputs": report["inputs"],
                  "summary": report["summary"], "caveats": report["caveats"],
                  "result_path": str((REPORT_DIR / run_id / "resultat.json").as_posix()),
                  "paper_read_only": True, "real_execution": False, "economically_proven": False}
        result["ledger_record_sha256"] = append_ledger(root / REPORT_DIR / "EXPERIENCES.ndjson", ledger)
        print(f"[replication-paper] rapport : {out_dir / 'RAPPORT.md'}", flush=True)
    return result


# Ancien nom conservé comme alias Python ; les nouveaux résultats portent le capital réel du contrat.
run_replication_350 = run_replication_paper


def render_replication_report(report: dict[str, Any], identity: dict[str, Any]) -> str:
    def num(value: Any, digits: int = 3) -> str:
        return "n/d" if value is None else f"{float(value):+.{digits}f}"

    s, entrees, config = report["summary"], report["inputs"], report["config"]
    intervalle = s.get("interval_95")
    lignes = [
        f"# Réplication PAPER de portefeuille — compte de {config['capital_usd']:.0f} USD, contraintes réelles", "",
        f"- Statut des preuves : **{EVIDENCE_TIER_REPLICATION}** — exploratoire.",
        f"- Expérience `{identity['experiment_id']}` · corpus `{identity['corpus_sha256'][:16]}` · "
        f"code `{(identity.get('code_head') or 'inconnu')[:12]}`.",
        f"- Entrées : {entrees['comptes']} comptes observés · {entrees['comptes_simules']} simulés · {entrees['prix']} · "
        f"{entrees['coins_avec_ecart']} coins avec écart mesuré · {entrees['coins_avec_funding']} avec funding.",
        f"- Règles : capital {config['capital_usd']:.0f} USD sans levier · réalignement toutes les "
        f"{config['rebalance_ms'] // 60000} min · délai {config['reaction_ms'] // 1000} s · ordre minimal "
        f"{config['min_order_usd']:.0f} USD · frais taker {config['taker_fee_bps']} bps.", "",
        "## Résultat d'ensemble", "",
        f"- Journées mesurées : {s['leader_days']} journées-leader sur {s['distinct_days']} jour(s) distinct(s), "
        f"{s['leaders_measured']} leader(s).",
        f"- Net moyen : {num(s.get('net_usd_per_day'))} USD/jour"
        + (f" [{num(intervalle[0])} ; {num(intervalle[1])}]" if intervalle else "")
        + f" → {num(s.get('net_bps_per_day_on_capital'), 1)} bps/jour du capital · "
          f"jours positifs : {num((s.get('share_positive_days') or 0) * 100, 0)} %.",
        f"- Couverture du funding : {num((s.get('funding_coverage') or 0) * 100, 0)} %.",
        "- Ce que coûte chaque friction (USD/jour, moyenne des leaders) : "
        + " · ".join(f"{nom} {num(valeur)}" for nom, valeur in (s.get("mean_cost_usd_per_day") or {}).items()) + ".",
        "", "## Verdict", "",
    ]
    lignes += [f"- `{v['hypothesis']}` : **{v['status']}** — {v['reason']}" for v in report["verdicts"]]
    capacite = report.get("capacite")
    if capacite:
        def pct(valeur: Any) -> str:
            return "n/d" if valeur is None else f"{float(valeur) * 100:.1f} %"
        lignes += [
            "", "## Capacité : sur quelle part du volume le coût simulé est-il optimiste ?", "",
            f"- Volume répliqué total : {num(capacite['volume_total_usd'], 0)} USD sur "
            f"{capacite['coins_traites']} coins ; capacité du marché mesurée sur "
            f"{capacite.get('capacite_coins_mesures')} coins (multiple médian "
            f"{capacite.get('capacite_multiple_median')} fois l'ordre).",
            f"- Sur des coins **étroits** (une minute médiane de marché échange moins que "
            f"l'ordre) : **{pct(capacite['part_volume_coins_etroits'])}** du volume.",
            f"- Sur des coins de capacité **inconnue** (aucun trade de marché observé) : "
            f"**{pct(capacite['part_volume_capacite_inconnue'])}** — non mesuré, donc non supposé "
            f"suffisant.",
            f"- Sur des coins de capacité mesurée suffisante : "
            f"{pct(capacite['part_volume_capacite_mesuree_suffisante'])}.",
            "- Le seuil de 1 × est indulgent. Part du volume sur des coins où une minute médiane "
            "échange moins de : "
            + " · ".join(f"{nom.replace('moins_de_', '').replace('x', ' ×')} l'ordre → {pct(part)}"
                         for nom, part in (capacite.get("part_du_volume_par_seuil") or {}).items())
            + ".",
            f"- Portée : {capacite['portee']}.",
        ]
    # Le correctif d'essais multiples se lit AVANT le tableau par leader : le maximum de dizaines
    # de comptes sur peu de jours est élevé même sans compétence, et c'est ce maximum que l'oeil
    # retient. Le mettre après serait l'enterrer.
    selection = report.get("selection_vs_hasard")
    if selection:
        v = selection["verdict"]
        lignes += [
            "", "## Essais multiples : le meilleur leader vaut-il mieux que le hasard ?", "",
            f"- Null : {selection['null']}.",
            f"- Meilleur leader RÉEL : **{num(v['max_reel'])} USD/jour**, choisi parmi "
            f"{v['n_scenarios']} comptes.",
            f"- Meilleur leader SOUS PLACEBO : moyenne {num(v['max_hasard_moyen'])} · "
            f"p95 **{num(v['max_hasard_p95'])}** USD/jour sur {v['n_permutations']} scénario(s) "
            f"({', '.join(str(h) + ' h' for h in selection['decalages_h'])}).",
            f"- Écart au p95 du hasard : **{num(v['ecart_vs_p95'])} USD/jour**, à comparer à la "
            f"marge de bruit de {num(selection.get('marge_usd'))} USD/jour "
            f"({selection.get('marge_origine')}) → verdict **{v['verdict']}**.", "",
            "| décalage | leaders | jours | max USD/j | médiane | min |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for sc in selection["scenarios"]:
            if sc.get("leaders"):
                lignes.append(
                    f"| {sc['decalage_h']:+d} h | {sc['leaders']} | {sc['jours']} | "
                    f"{num(sc['max_usd_par_jour'])} | {num(sc['median_usd_par_jour'])} | "
                    f"{num(sc['min_usd_par_jour'])} |")
            else:
                lignes.append(f"| {sc['decalage_h']:+d} h | 0 | 0 | — | — | {sc.get('raison', '')} |")
    lignes += ["", "## Par leader (trié par net/jour)", "",
               "| compte | jours | net USD/j | ordres | refus ordre min. | rotation/j | exposition | coins non négociables |",
               "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for ligne in report["leaders"][:40]:
        lignes.append(
            f"| `{ligne['compte'][:10]}…` | {ligne['complete_days']} | {num(ligne['net_usd_per_day'])} | {ligne['orders']} | "
            f"{ligne['orders_refused_by_venue_minimum']} | {num(ligne['turnover_per_day'], 2)} | "
            f"{num(ligne['mean_gross_exposure'], 2)} | {ligne['untradable']} |")
    lignes += ["", "## Limites", ""] + [f"- {texte}" for texte in report["caveats"]]
    lignes += ["", "Aucune rentabilité n'est prouvée par ce rapport.", ""]
    return "\n".join(lignes)


def render_persistence_report(report: dict[str, Any], identity: dict[str, Any]) -> str:
    def num(value: Any, digits: int = 2) -> str:
        return "n/d" if value is None else f"{float(value):+.{digits}f}"

    def bornes(value: Any, digits: int = 2) -> str:
        return "n/d" if not value else f"[{float(value[0]):+.{digits}f} ; {float(value[1]):+.{digits}f}]"

    primaire, lent, entrees = report["primary"], report["slow_leaders_segment"], report["inputs"]
    lignes = [
        "# Persistance de la compétence des vaults — courbes valeur / PnL publiées",
        "",
        f"- Statut des preuves : **{persistence.EVIDENCE_TIER}** — historique relu après coup, exploratoire.",
        f"- Expérience `{identity['experiment_id']}` · corpus `{identity['corpus_sha256'][:16]}` · "
        f"code `{(identity.get('code_head') or 'inconnu')[:12]}`.",
        f"- Entrées : {entrees.get('vaults_avec_courbe', 0)} vaults avec courbe · "
        f"{entrees.get('vaults_rotation_connue', 0)} avec rotation connue "
        f"(médiane {num(entrees.get('rotation_mediane_par_jour'))} fois le capital par jour).",
        f"- {report['hypotheses_tested']} configurations essayées ; intervalles élargis en conséquence "
        f"(niveau {report['confidence_after_multiplicity']:.4f}).",
        "",
        "## Analyse primaire (déclarée avant la mesure)",
        "",
        f"- Dates mesurables : {primaire.get('dates', 0)} · vaults par date (médiane) : "
        f"{primaire.get('vaults_median_par_date', 'n/d')} · attrition moyenne : {num(primaire.get('attrition_moyenne'))}.",
        f"- Dates où la note ne départage personne : {primaire.get('dates_note_degeneree', 'n/d')} · "
        f"dates sans corrélation calculable : {primaire.get('dates_ic_indefini', 'n/d')}.",
        f"- Corrélation de rang note → rendement suivant : {num(primaire.get('ic_moyen'), 3)} "
        f"{bornes(primaire.get('ic_intervalle'), 3)}.",
        f"- Meilleur quantile moins « copier tout le monde » : {num(primaire.get('exces_tete_bps_jour'))} bps/jour "
        f"{bornes(primaire.get('exces_tete_intervalle_bps_jour'))} · placebo p = {num(primaire.get('p_placebo_exces_tete'), 3)}.",
        f"- Meilleur quantile, net de la borne haute du coût de réplication : "
        f"{num(primaire.get('tete_nette_bps_jour'))} bps/jour {bornes(primaire.get('tete_nette_intervalle_bps_jour'))} "
        f"→ {num(primaire.get('tete_nette_usd_jour_sur_capital'), 3)} USD/jour sur {report['config']['capital_usd']:.0f} USD sans levier.",
        f"- Références : copier tous les vaults {num(primaire.get('univers_bps_jour'))} bps/jour · ne pas trader 0.",
        "",
        "## Leaders lents seulement (rotation faible, les seuls réplicables lentement)",
        "",
        f"- {lent.get('vaults', 0)} vaults · {lent.get('dates', 0)} dates · IC {num(lent.get('ic_moyen'), 3)} "
        f"{bornes(lent.get('ic_intervalle'), 3)} · net {num(lent.get('tete_nette_bps_jour'))} bps/jour "
        f"{bornes(lent.get('tete_nette_intervalle_bps_jour'))}.",
        "",
        "## Verdict",
        "",
    ]
    lignes += [f"- `{v['hypothesis']}` : **{v['status']}** — {v['reason']}" for v in report["verdicts"]]
    modele = report.get("leader_model") or {}
    resume = modele.get("summary") or {}
    lignes += [
        "", "## Modèle de sélection appris en marche avant", "",
        f"- {modele.get('vaults', 0)} vaults · {resume.get('dates', 0)} dates notées hors apprentissage · "
        f"vaults par date (médiane) : {resume.get('vaults_median_par_date', 'n/d')}.",
        f"- Corrélation de rang note → rendement suivant : {num(resume.get('ic_moyen'), 3)} "
        f"{bornes(resume.get('ic_intervalle'), 3)}.",
        f"- Meilleur quantile moins « copier tout le monde » : {num(resume.get('exces_tete_bps_jour'))} bps/jour "
        f"{bornes(resume.get('exces_tete_intervalle_bps_jour'))} · placebo p = {num(resume.get('p_placebo_exces_tete'), 3)}.",
        f"- Net de la borne haute du coût de réplication : {num(resume.get('tete_nette_bps_jour'))} bps/jour "
        f"{bornes(resume.get('tete_nette_intervalle_bps_jour'))}.",
        "- Effet appris de chaque caractéristique (signe positif = plus élevé, meilleur rendement ensuite ; "
        "entre parenthèses, part des dates où le signe est le même) :",
    ]
    stabilite = modele.get("stabilite_du_signe") or {}
    lignes += [f"  - `{nom}` : {num(valeur, 3)} ({(stabilite.get(nom) or 0) * 100:.0f} %)"
               for nom, valeur in (modele.get("coefficients_moyens") or {}).items()]
    lignes += ["", "## Limites", ""] + [f"- {texte}" for texte in report["caveats"]]
    lignes += ["", "## Toutes les configurations", "",
               "| période (j) | formation | note | dates | IC | excès tête (bps/j) | net (bps/j) | placebo p |",
               "|---:|---:|---|---:|---:|---:|---:|---:|"]
    for c in report["configurations"]:
        lignes.append(
            f"| {c['period_days']} | {c['formation_periods']} | {c['score']}{' *' if c['primaire'] else ''} | "
            f"{c.get('dates', 0)} | {num(c.get('ic_moyen'), 3)} | {num(c.get('exces_tete_bps_jour'))} | "
            f"{num(c.get('tete_nette_bps_jour'))} | {num(c.get('p_placebo_exces_tete'), 3)} |")
    lignes += ["", "`*` analyse primaire. Aucune rentabilité n'est prouvée par ce rapport.", ""]
    return "\n".join(lignes)


def run_portage(root: Path, *, write: bool = True) -> dict[str, Any]:
    """Portage couvert sur funding (hypothese ``funding_hedged_carry_majors``, regle figee dans portage_couvert.py)."""
    started = time.time()
    config = portage.PortageConfig()
    shards, excluded = select_shards(root, {"funding_history": ""})
    if not shards["funding_history"]:
        return {"status": "UNMEASURABLE",
                "reason": "aucun historique de funding au coffre : collecte funding_history puis le Certificateur"}
    identity = experiment_identity(root, shards, config, "portage|funding_history")
    identity["source_sha256"]["portage_couvert.py"] = _sha256_file(Path(portage.__file__))
    identity["corpus_tier"] = portage.EVIDENCE_TIER
    report = _jsonable(portage.etudier(load_funding(shards["funding_history"], cache_dir=root / CACHE_DIR), config))
    p = report["primary"]
    print(f"[portage] {report['inputs']['coins']} coins ({report['inputs']['coins_couvrables_vus']} couvrables), "
          f"{p.get('mois', 0)} mois ; net {p.get('net_moyen_bps_mois_notionnel')} bps/mois du notionnel, "
          f"~{p.get('net_par_an_pct_du_capital')} %/an du capital ; dernier choix {p.get('dernier_choix')}", flush=True)
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + "-portage"
    result = {
        "run_id": run_id, "identity": identity, "integrity_excluded_shards": excluded,
        "elapsed_seconds": round(time.time() - started, 1), "evidence_tier": portage.EVIDENCE_TIER,
        "donnees_consommees": donnees_consommees(shards, {
            "funding_history": "taux de funding horaires publies : ce que paie un short perp couvert"}),
        "report": report,
    }
    if write:
        out_dir = root / REPORT_DIR / run_id
        _atomic_write_json(out_dir / "resultat.json", result)
        (out_dir / "RAPPORT.md").write_text(render_portage_report(report, identity), encoding="utf-8")
        ledger = {
            "run_id": run_id, **identity, "evidence_tier": portage.EVIDENCE_TIER,
            "hypotheses_tested": report["hypotheses_tested"], "verdicts": report["verdicts"],
            "config": report["config"], "inputs": report["inputs"], "primary": report["primary"],
            "economically_proven": False,
        }
        result["ledger_record_sha256"] = append_ledger(root / REPORT_DIR / "EXPERIENCES.ndjson", ledger)
    return result


def render_portage_report(report: dict[str, Any], identity: dict[str, Any]) -> str:
    p, v = report["primary"], report["verdicts"][0]
    lignes = [
        "# Portage couvert sur funding (short perp Hyperliquid + comptant ailleurs)", "",
        f"- Statut des preuves : **{portage.EVIDENCE_TIER}** -- historique publie relu, exploratoire, PAPER.",
        "- ⚠ **Mesure IN-SAMPLE** : la regle (K, univers de 20 coins) a ete choisie apres avoir vu ces memes mois ; "
        "seuls des mois posterieurs au 26/11/2026 pourront la confirmer. Hors famille CopyVault, jamais promue.",
        f"- Verdict `{v['hypothesis']}` : **{v['status']}** -- {v['reason']}",
        f"- Regle : chaque {report['config']['fenetre_jours']} jours, les {report['config']['k']} coins couvrables au "
        f"funding le plus fort sur la periode PRECEDENTE ; frais {report['config']['frais_rotation_bps']} bps par "
        f"entree ou sortie ; marge {report['config']['marge']:.0%} du notionnel.", "",
        "| mesure | valeur |", "|---|---|",
        f"| periodes mesurees | {p.get('mois')} |",
        f"| net moyen (bps/mois du notionnel) | {p.get('net_moyen_bps_mois_notionnel')} |",
        f"| IC95 (blocs de {report['config']['bloc_mois']} mois) | {p.get('intervalle_bps_mois_notionnel')} |",
        f"| net par an, en % du capital | {p.get('net_par_an_pct_du_capital')} |",
        f"| validation (dernier tiers, bps/mois) | {p.get('validation_moyenne_bps_mois')} |",
        f"| mois negatifs / pire mois (bps) | {p.get('mois_negatifs')} / {p.get('pire_mois_bps')} |",
        f"| 6 derniers mois (bps) | {p.get('six_derniers_mois_bps')} |",
        f"| dernier choix | {', '.join(p.get('dernier_choix') or [])} |", "",
        "## Hypotheses optimistes declarees", "",
        *[f"- {h}" for h in report["hypotheses_declarees"]], "",
        "## Pour information (meme regle, autre K, jamais un verdict)", "",
        *[f"- K = {k} : {r.get('net_moyen_bps_mois_notionnel')} bps/mois, ~{r.get('net_par_an_pct_du_capital')} %/an "
          f"du capital, IC95 {r.get('intervalle_bps_mois_notionnel')}" for k, r in report["par_k_informatif"].items()],
        "", f"Experience `{identity.get('experiment_id')}` · code `{identity.get('code_head')}`.",
    ]
    return "\n".join(lignes) + "\n"


def run_persistance(root: Path, *, write: bool = True) -> dict[str, Any]:
    """Le classement passé d'un vault prédit-il son rendement suivant ? (courbes ``vault_portfolio``)."""

    started = time.time()
    config = persistence.PersistenceConfig()
    shards, excluded = select_shards(root, {"vault_portfolio": ""})
    if not shards["vault_portfolio"]:
        return {"status": "UNMEASURABLE",
                "reason": "aucune courbe de portefeuille au coffre : une passe des collecteurs (collecter_vaults) "
                          "puis le Certificateur suffisent, l'historique publié par vaultDetails est rattrapé d'un coup"}
    identity = experiment_identity(root, shards, config, "persistance|vault_portfolio")
    identity["source_sha256"]["copy_vault_persistence.py"] = _sha256_file(Path(persistence.__file__))
    identity["corpus_tier"] = persistence.EVIDENCE_TIER
    lignes = list(load_snapshots(shards["vault_portfolio"]))
    curves = fusionner_points(lignes)
    rotation = persistence.turnover_per_day(lignes, curves)
    print(f"[persistance] {len(lignes):,} tranches · {len(curves)} vaults · "
          f"{sum(len(c) for c in curves.values()):,} points", flush=True)
    fermes = len({str(ligne.get("vault") or "").lower() for ligne in lignes if ligne.get("is_closed") is True})
    report = _jsonable(persistence.run_persistence_study(curves, turnover_per_day=rotation, config=config,
                                                         closed_vaults=fermes,
                                                         extra_configurations=1))
    # Seconde règle, jugée par la même mesure : un modèle appris en marche avant sur plusieurs
    # caractéristiques du vault (rendement récent, régularité, repli, taille, ancienneté, flux).
    modele = _jsonable(leader_model.run_leader_model_study(curves, turnover_per_day=rotation, persistence=config))
    report["leader_model"] = modele
    report["verdicts"].append(modele["verdict"])
    identity["source_sha256"]["copy_vault_leader_model.py"] = _sha256_file(Path(leader_model.__file__))
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + "-persistance"
    result = {
        "run_id": run_id, "identity": identity, "integrity_excluded_shards": excluded,
        "elapsed_seconds": round(time.time() - started, 1), "evidence_tier": persistence.EVIDENCE_TIER,
        "donnees_consommees": donnees_consommees(shards, {
            "vault_portfolio": "courbes valeur / PnL / volume des vaults : persistance de la compétence"}),
        "report": report,
    }
    if write:
        out_dir = root / REPORT_DIR / run_id
        _atomic_write_json(out_dir / "resultat.json", result)
        (out_dir / "RAPPORT.md").write_text(render_persistence_report(report, identity), encoding="utf-8")
        ledger = {
            "run_id": run_id, **identity, "evidence_tier": persistence.EVIDENCE_TIER,
            "hypotheses_tested": report["hypotheses_tested"],
            "verdicts": [{"hypothesis": v["hypothesis"], "status": v["status"], "reason": v.get("reason")}
                         for v in report["verdicts"]],
            "config": report["config"], "inputs": report["inputs"], "primary": report["primary"],
            "leader_model": {k: report["leader_model"].get(k) for k in (
                "config", "summary", "coefficients_moyens", "stabilite_du_signe", "vaults", "periodes")},
            "baselines": report["baselines"], "caveats": report["caveats"],
            "result_path": str((REPORT_DIR / run_id / "resultat.json").as_posix()),
            "paper_read_only": True, "real_execution": False, "economically_proven": False,
        }
        result["ledger_record_sha256"] = append_ledger(root / REPORT_DIR / "EXPERIENCES.ndjson", ledger)
        print(f"[persistance] rapport : {out_dir / 'RAPPORT.md'}", flush=True)
    return result


def run_plan(root: Path, *, write: bool = True) -> dict[str, Any]:
    """Plan de recherche tiré du registre des expériences (dernier enregistrement de chaque hypothèse)."""

    registre = root / REPORT_DIR / "EXPERIENCES.ndjson"
    etat = verify_ledger(registre)
    if etat["status"] != "VERIFIED":
        # un plan tiré d'un registre vide ou altéré orienterait le travail sur des résultats non garantis
        return {"status": "REGISTRE_VIDE" if etat["status"] == "EMPTY" else "REGISTRE_NON_VERIFIE", "registre": etat}
    enregistrements = [json.loads(ligne) for ligne in registre.read_text(encoding="utf-8").splitlines() if ligne.strip()]
    plan = _jsonable(planificateur.build_plan(enregistrements))
    plan["status"] = "OK"
    plan["registre"] = {"enregistrements": len(enregistrements), "sha256": _sha256_file(registre)}
    if write:
        _atomic_write_json(root / REPORT_DIR / "PLAN_DE_RECHERCHE.json", plan)
        (root / REPORT_DIR / "PLAN_DE_RECHERCHE.md").write_text(planificateur.render_plan(plan), encoding="utf-8")
    return plan


def _sortie_utf8() -> None:
    """Affichage robuste : jamais de plantage sur une console ou un journal non UTF-8."""
    for flux in (sys.stdout, sys.stderr):
        try:  # noqa: SIM105 -- idiome du depot ; contextlib ici couterait un import par outil
            flux.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except MemoireInsuffisante as exc:
        print(f"[MEMOIRE] {exc}", flush=True)
        return 3


def _main(argv: list[str] | None = None) -> int:
    _sortie_utf8()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--retrospectif", action="store_true",
                        help="réplication lente sur fills de backfill + bougies (historique reconstruit, non causal)")
    parser.add_argument("--positions", action="store_true",
                        help="réplication lente des portefeuilles OBSERVÉS des vaults (instantanés du coffre) ; "
                             "prix : bougies 5 min, ou allMids observés avec --prix mids")
    parser.add_argument("--replication-paper", "--replication-350", action="store_true", dest="replication_paper",
                        help="réplication PAPER au capital canonique (actuellement 100 USD) ; "
                             "--replication-350 reste un alias historique")
    parser.add_argument("--ouvertures", action="store_true",
                        help="étude d'événements : les ouvertures agressives des leaders gardent-elles une valeur "
                             "après observation ? (fills observés et de backfill, bougies 5 min et 1 h)")
    parser.add_argument("--plan", action="store_true",
                        help="plan de recherche : classe les hypothèses du registre par valeur attendue et par "
                             "jours de données encore nécessaires")
    parser.add_argument("--ordres", action="store_true",
                        help="ordres en attente des leaders : quelle part de leurs exécutions était visible à "
                             "l'avance, et que valait un ordre jumeau ? (famille leader_orders)")
    parser.add_argument("--bougies", choices=tuple(CANDLE_INTERVALS_MS), default="5m",
                        help="avec --retrospectif : 5m (17 jours) ou 1h (208 jours d'histoire)")
    parser.add_argument("--portage", action="store_true",
                        help="portage couvert sur funding (short perp + comptant), PAPER, exploratoire")
    parser.add_argument("--persistance", action="store_true",
                        help="le classement passé d'un vault prédit-il son rendement suivant ? "
                             "(courbes valeur / PnL publiées par vaultDetails, famille vault_portfolio)")
    parser.add_argument("--retard-s", type=float, default=120.0,
                        help="avec --retrospectif : retard d'observation SUPPOSÉ après chaque fill (s)")
    parser.add_argument("--prix", choices=("mids", "prints"), default="mids",
                        help="mids = allMids observés (dex principal) ; prints = prix des transactions (repli, tous coins)")
    parser.add_argument("--workers", type=int, default=min(8, max(1, (os.cpu_count() or 2) // 2)))
    parser.add_argument("--sans-placebo", action="store_true",
                        help="saute le correctif d'essais multiples (plus rapide, moins honnête)")
    parser.add_argument("--verifier-registre", action="store_true", help="revérifie la chaîne du registre et sort")
    parser.add_argument("--sans-ecriture", action="store_true", help="calcule sans écrire rapport, registre ni besoins")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if args.verifier_registre:
        status = verify_ledger(root / REPORT_DIR / "EXPERIENCES.ndjson")
        print(json.dumps(status, ensure_ascii=False))
        return 0 if status["status"] in {"VERIFIED", "EMPTY"} else 3
    if not (root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").is_file():
        print("[NO_GO] coffre LOCAL absent : lancez d'abord « Certificateur Coffre Fort.cmd ».")
        return 2
    if args.replication_paper:
        result = run_replication_paper(root, price=args.prix, write=not args.sans_ecriture,
                                       placebos=not args.sans_placebo)
        if "report" not in result:
            print(f"[{result['status']}] {result['reason']}")
            return 2
        for verdict in result["report"]["verdicts"]:
            print(f"[verdict réplication {result['report']['config']['capital_usd']:.0f} USD] "
                  f"{verdict['hypothesis']}: {verdict['status']} — {verdict.get('reason')}")
        print("[FIN] simulation PAPER exploratoire ; aucune rentabilité n'est prouvée.")
        return 0
    if args.plan:
        plan = run_plan(root, write=not args.sans_ecriture)
        if plan["status"] != "OK":
            print(f"[plan] {plan['status']} : aucun plan n'est tiré de ce registre.")
            return 3 if plan["status"] == "REGISTRE_NON_VERIFIE" else 0
        for rang, h in enumerate(plan["hypotheses"], 1):
            print(f"[plan] {rang}. {h['hypothesis']} : {h['status']} — {h['action']}")
        print(f"[plan] priorité actuelle : {plan['prochaine_action'] or 'la collecte (aucune valeur attendue positive)'}")
        if not args.sans_ecriture:
            print(f"[plan] écrit : {root / REPORT_DIR / 'PLAN_DE_RECHERCHE.md'}")
        return 0
    if args.ordres:
        result = run_ordres(root, workers=args.workers, write=not args.sans_ecriture)
        for verdict in result["report"]["verdicts"]:
            print(f"[verdict ordres en attente] {verdict['hypothesis']}: {verdict['status']} — {verdict.get('reason')}")
        print("[FIN] étude exploratoire des intentions ; aucune rentabilité n'est prouvée.")
        return 0
    if args.ouvertures:
        result = run_ouvertures(root, lag_s=args.retard_s, workers=args.workers, write=not args.sans_ecriture)
        if "report" not in result:
            print(f"[{result['status']}] {result['reason']}")
            return 2
        for verdict in result["report"]["verdicts"]:
            print(f"[verdict ouvertures agressives] {verdict['hypothesis']}: {verdict['status']} — {verdict.get('reason')}")
        print("[FIN] étude d'événements exploratoire ; aucune rentabilité n'est prouvée.")
        return 0
    if args.portage:
        result = run_portage(root, write=not args.sans_ecriture)
        if "report" not in result:
            # Etude HORS famille CopyVault : sans historique de funding (coffre neuf, cloud), elle ne mesure rien
            # mais ne doit JAMAIS interrompre les etapes CopyVault qui la suivent dans le lanceur du labo.
            print(f"[{result['status']}] {result['reason']} (etape ignoree, le labo continue)")
            return 0
        for verdict in result["report"]["verdicts"]:
            print(f"[verdict portage] {verdict['hypothesis']}: {verdict['status']} — {verdict.get('reason')}")
        print("[FIN] portage couvert (historique publie, exploratoire, PAPER) ; aucune rentabilite n'est prouvee.")
        return 0
    if args.persistance:
        result = run_persistance(root, write=not args.sans_ecriture)
        if "report" not in result:
            print(f"[{result['status']}] {result['reason']}")
            return 2
        for verdict in result["report"]["verdicts"]:
            print(f"[verdict persistance] {verdict['hypothesis']}: {verdict['status']} — {verdict.get('reason')}")
        print("[FIN] étude de persistance (historique relu, exploratoire) ; aucune rentabilité n'est prouvée.")
        return 0
    if args.positions:
        result = run_positions(root, price=args.prix,
                               write=not args.sans_ecriture)
        if "report" not in result:
            print(f"[{result['status']}] {result['reason']}")
            return 2
        for verdict in result["report"]["verdicts"]:
            print(f"[verdict positions] {verdict['hypothesis']}: {verdict['status']} — {verdict.get('reason')}")
        print("[FIN] étude sur portefeuilles observés (exploratoire) ; aucune rentabilité n'est prouvée.")
        return 0
    if args.retrospectif:
        result = run_retrospective(root, lag_s=args.retard_s, workers=args.workers, write=not args.sans_ecriture,
                                   intervalle=args.bougies)
        if "report" not in result:
            print(f"[{result['status']}] {result['reason']}")
            return 2
        for verdict in result["report"]["verdicts"]:
            print(f"[verdict rétrospectif] {verdict['hypothesis']}: {verdict['status']} — {verdict.get('reason')}")
        print("[FIN] étude rétrospective (historique reconstruit) ; aucune rentabilité n'est prouvée.")
        return 0
    result = run(root, price=args.prix, workers=args.workers, config=cop.CopiabilityConfig(), write=not args.sans_ecriture)
    for verdict in result["report"]["verdicts"]:
        print(f"[verdict] {verdict['hypothesis']}: {verdict['status']} — {verdict.get('reason')}")
    print("[FIN] étude exploratoire (tier LOCAL) ; aucune rentabilité n'est prouvée.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
