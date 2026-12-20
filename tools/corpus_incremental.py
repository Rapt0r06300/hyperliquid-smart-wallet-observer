"""INGESTION INCRÉMENTALE RÉELLE DU CORPUS (Flo 26/07, PT-2).

Architecture :
  - CYCLE 1 : catalogue COMPLET -> corpus historique IMMUABLE, indexé sur disque (historique/episodes.jsonl +
    manifest.json). C'est la seule fois où l'on parse tout.
  - CYCLES SUIVANTS : on NE recatalogue PAS. On lit le corpus historique depuis l'index (historical_context),
    on normalise UNIQUEMENT les new_events en NOUVEAUX SEGMENTS, et on ne rejoue que les affected_windows
    (coins réellement touchés) + les nouveaux segments.
Des COMPTEURS prouvent que le cycle 2 ne relit pas et ne rejoue pas les événements du cycle 1 :
`n_sources_parsees_ce_cycle`, `from_cache`, `n_hist_total`, `n_hist_rejoues`, `n_new_segments`. 0 réseau, 0 ordre.
"""
from __future__ import annotations

import hashlib
import json
import math
import numbers
import os
import time
from collections.abc import Mapping
from pathlib import Path

HORIZONS_DEFAUT = (250, 1000, 5000, 30000)


def _publier_progression(callback, *, courant: int, total: int | None, detail: str, unite: str) -> None:
    if callback is None:
        return
    try:
        callback(courant=courant, total=total, detail=detail, unite=unite)
    except TypeError:
        callback(courant, total, detail)


def _dir(rundir: Path) -> Path:
    d = Path(rundir) / "historique"
    d.mkdir(parents=True, exist_ok=True)
    return d


def historique_present(rundir: Path) -> bool:
    return (_dir(rundir) / "manifest.json").exists()


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    try:
        return max(minimum, int(float(os.environ.get(name, default))))
    except (TypeError, ValueError):
        return max(minimum, int(default))


def _ecrire_json_atomique(path: Path, payload: dict | list) -> None:
    """Écrit sans partager un nom .tmp fixe entre plusieurs processus."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _ecrire_jsonl_atomique(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(temporary, path)


def _episode_valid(row: object) -> bool:
    if not isinstance(row, dict):
        return False
    coin = row.get("coin")
    ts_ms = row.get("ts_ms")
    bid = row.get("bid")
    ask = row.get("ask")
    if not isinstance(coin, str) or not coin.strip() or any(ord(char) < 32 for char in coin):
        return False
    if isinstance(ts_ms, bool) or not isinstance(ts_ms, numbers.Real):
        return False
    if any(isinstance(value, bool) or not isinstance(value, numbers.Real) for value in (bid, ask)):
        return False
    try:
        timestamp = float(ts_ms)
        bid_value, ask_value = float(bid), float(ask)
    except (TypeError, ValueError, OverflowError):
        return False
    if not math.isfinite(timestamp) or timestamp < 0 or not timestamp.is_integer():
        return False
    return math.isfinite(bid_value) and math.isfinite(ask_value) and 0 < bid_value <= ask_value


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validated_source_plan(path: Path, *, expected_count: int | None = None) -> list[str]:
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ValueError("HISTORICAL_MANIFEST_SOURCE_PLAN_INVALID") from exc
    if not isinstance(plan, list) or any(not isinstance(item, str) or not item for item in plan):
        raise ValueError("HISTORICAL_MANIFEST_SOURCE_PLAN_INVALID")
    if len(set(plan)) != len(plan):
        raise ValueError("HISTORICAL_MANIFEST_SOURCE_PLAN_DUPLICATE")
    if expected_count is not None and len(plan) != expected_count:
        raise ValueError("HISTORICAL_MANIFEST_SOURCE_PLAN_COUNT_MISMATCH")
    return plan


def _fusionner_accounting(previous: dict, current: dict) -> dict:
    cumulative_keys = (
        "n_batch_detected",
        "n_catalogued",
        "n_parsed",
        "n_unusable",
        "n_excluded",
        "n_pending",
        "errors",
        "octets",
        "events",
    )
    merged = dict(previous or {})
    for key in cumulative_keys:
        merged[key] = int(previous.get(key, 0) or 0) + int(current.get(key, 0) or 0)
    # Tâche R : les comptes EN_LIGNE ne se cumulent pas (le catalogue ne les pose qu'au lot final) ; ils sont repris
    # tels quels depuis le lot COURANT. Absents du lot courant : rien ne change (sortie identique à l'octet).
    for key in ("n_en_ligne", "octets_en_ligne", "en_ligne_ticks"):
        if key in current:
            merged[key] = current[key]
    merged["n_total_detected"] = int(
        current.get("n_total_detected", previous.get("n_total_detected", 0)) or 0
    )
    processed = int(merged.get("n_batch_detected", 0) or 0)
    merged["completeness_ratio"] = (
        round(int(merged.get("n_parsed", 0) or 0) / processed, 4)
        if processed
        else 0.0
    )
    return merged


def preparer_historique(
    root: Path,
    rundir: Path,
    *,
    cataloguer,
    construire,
    progress_callback=None,
    stop_event=None,
    coins_to_serve: set[str] | None = None,
) -> dict:
    """Construit l'historique par lots bornés, persistants et reprenables.

    Chaque source découverte reste dans un plan figé jusqu'à son traitement.
    Le travail ne se met jamais en pause, mais un cycle ne lit qu'une enveloppe
    bornée de sources et d'octets. Après le bootstrap, les cycles réutilisent un
    index complet par son compte et son SHA-256, puis ne charge que les marchés
    demandés pour le replay. Le dernier lot n'est jamais présenté comme s'il
    représentait tout le corpus.
    """
    d = _dir(rundir)
    idx = d / "episodes.jsonl"
    man = d / "manifest.json"
    working_path = d / "working_set.jsonl"
    source_plan_path = d / "source_plan.json"
    manifest: dict = {}
    if man.exists():
        try:
            loaded_manifest = json.loads(man.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise ValueError("HISTORICAL_MANIFEST_INVALID") from exc
        if not isinstance(loaded_manifest, dict):
            raise ValueError("HISTORICAL_MANIFEST_INVALID")
        manifest = loaded_manifest
        complete_value = manifest.get("bootstrap_complete", False)
        if not isinstance(complete_value, bool):
            raise ValueError("HISTORICAL_MANIFEST_COMPLETION_INVALID")
        for key in ("n_sources", "n_sources_processed", "next_source_offset", "n_sources_deferred", "n_episodes"):
            value = manifest.get(key, 0)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"HISTORICAL_MANIFEST_{key.upper()}_INVALID")
        if manifest.get("bootstrap_complete") is True:
            if not idx.is_file():
                raise ValueError("HISTORICAL_CACHE_INDEX_MISSING")
            total_sources = manifest["n_sources"]
            processed = manifest["n_sources_processed"]
            if processed != total_sources or manifest["next_source_offset"] != processed or manifest["n_sources_deferred"] != 0:
                raise ValueError("HISTORICAL_MANIFEST_COMPLETION_INCONSISTENT")
            _validated_source_plan(source_plan_path, expected_count=total_sources)
            expected_sha = manifest.get("episodes_sha256")
            if expected_sha is not None and (
                not isinstance(expected_sha, str)
                or len(expected_sha) != 64
                or any(char not in "0123456789abcdef" for char in expected_sha)
            ):
                raise ValueError("HISTORICAL_CACHE_IDENTITY_INVALID")
            verification: dict = {}
            try:
                corpus = _charger_episodes(
                    idx,
                    total_attendu=manifest["n_episodes"],
                    expected_count=manifest["n_episodes"],
                    expected_sha256=expected_sha,
                    coins_to_serve=coins_to_serve,
                    verification=verification,
                    progress_callback=progress_callback,
                    stop_event=stop_event,
                )
            except InterruptedError:
                return {
                    "corpus": [],
                    "manifest": manifest,
                    "from_cache": True,
                    "n_sources_parsees_ce_cycle": 0,
                    "bootstrap_complete": False,
                    "interrompu": True,
                    "replay_scope": {"complete": False, "reason": "CACHE_READ_INTERRUPTED"},
                }
            if expected_sha is None:
                # Legacy manifests receive a content identity only after every row and count
                # has been checked. The immutable episode file is never rewritten.
                manifest = {**manifest, "episodes_sha256": verification["sha256"]}
                _ecrire_json_atomique(man, manifest)
            requested = sorted(coins_to_serve) if coins_to_serve is not None else None
            replay_scope = {
                "kind": "MARKET_FILTERED_INDEX" if requested is not None else "FULL_INDEX",
                "complete": True,
                "requested_coins": requested,
                "n_index_episodes": verification["n_records"],
                "n_served_episodes": len(corpus),
                "n_out_of_scope_episodes": verification["n_records"] - len(corpus),
                "index_sha256": verification["sha256"],
                "index_path": "historique/episodes.jsonl",
            }
            return {
                "corpus": corpus,
                "manifest": manifest,
                "from_cache": True,
                "n_sources_parsees_ce_cycle": 0,
                "bootstrap_complete": True,
                "bootstrap_progress_pct": 100.0,
                "n_sources_deferred": 0,
                "replay_scope": replay_scope,
            }

    if not man.exists() and idx.exists():
        raise ValueError("HISTORICAL_CACHE_MANIFEST_MISSING")

    if source_plan_path.exists():
        source_plan = _validated_source_plan(
            source_plan_path,
            expected_count=manifest.get("n_sources") if manifest else None,
        )
    else:
        source_plan = None
    if manifest and not manifest.get("bootstrap_complete", False):
        expected_existing = manifest["n_episodes"]
        if idx.exists():
            _charger_episodes(idx, expected_count=expected_existing, stop_event=stop_event)
        elif expected_existing:
            raise ValueError("HISTORICAL_CACHE_INDEX_MISSING")

    max_sources = _env_int("HYPERSMART_RECHERCHE_MAX_SOURCES_PER_BOOTSTRAP", _env_int("HYPERSMART_18H_MAX_SOURCES_PER_BOOTSTRAP", 256))
    max_batch_bytes = (
        _env_int("HYPERSMART_RECHERCHE_MAX_BOOTSTRAP_MEGABYTES", _env_int("HYPERSMART_18H_MAX_BOOTSTRAP_MEGABYTES", 512)) * 1024 * 1024
    )
    source_offset = manifest.get("next_source_offset", 0)

    try:
        cat = cataloguer(
            root,
            rundir,
            source_offset=source_offset,
            max_sources=max_sources,
            max_batch_bytes=max_batch_bytes,
            source_paths=source_plan,
            progress_callback=progress_callback,
            stop_event=stop_event,
        )
    except TypeError:
        cat = cataloguer(root, rundir)
    if source_plan is None:
        source_plan = [str(item) for item in cat.get("source_plan", [])]
        _ecrire_json_atomique(source_plan_path, source_plan)

    sources = cat.get("sources", [])
    try:
        cons = construire(
            sources,
            root=root,
            max_par_source=None,
            progress_callback=progress_callback,
            stop_event=stop_event,
        )
    except TypeError:
        cons = construire(sources, root=root)
    corpus = cons.get("episodes", []) if isinstance(cons, Mapping) else None
    if not isinstance(corpus, list) or any(not _episode_valid(row) for row in corpus):
        raise ValueError("HISTORICAL_BATCH_EPISODE_SCHEMA_INVALID")

    if stop_event is not None and stop_event.is_set():
        # Ne pas avancer le curseur après une lecture partielle. Le lot sera
        # repris à l'identique au cycle suivant : aucune source n'est perdue.
        return {
            "corpus": [],
            "manifest": {**manifest, "interrompu": True, "bootstrap_complete": False},
            "from_cache": False,
            "n_sources_parsees_ce_cycle": 0,
            "bootstrap_complete": False,
            "bootstrap_progress_pct": manifest.get("bootstrap_progress_pct", 0.0),
            "n_sources_deferred": manifest.get("n_sources_deferred"),
        }

    idx.parent.mkdir(parents=True, exist_ok=True)
    with idx.open("a", encoding="utf-8") as stream:
        for episode in corpus:
            stream.write(json.dumps(episode, ensure_ascii=False) + "\n")
    # Un lot peut ne contenir que des fichiers sans épisode BBO exploitable.
    # Dans ce cas on conserve le dernier working set non vide : le bootstrap
    # continue au prochain cycle sans retomber sur un corpus vide ou artificiel.
    if corpus or not working_path.exists():
        _ecrire_jsonl_atomique(working_path, corpus)
    working_set = corpus
    if not working_set and working_path.exists():
        working_set = _charger_episodes(
            working_path,
            total_attendu=manifest.get("working_set_episodes"),
            progress_callback=progress_callback,
            stop_event=stop_event,
        )

    accounting = cat.get("accounting") if isinstance(cat.get("accounting"), Mapping) else {}
    raw_total_sources = accounting.get("n_total_detected", len(source_plan))
    if isinstance(raw_total_sources, bool) or not isinstance(raw_total_sources, int) or raw_total_sources < 0:
        raise ValueError("HISTORICAL_SOURCE_COUNT_INVALID")
    total_sources = raw_total_sources or len(source_plan)
    raw_next_offset = cat.get("next_source_offset", source_offset + len(sources))
    if isinstance(raw_next_offset, bool) or not isinstance(raw_next_offset, int) or raw_next_offset < 0:
        raise ValueError("HISTORICAL_SOURCE_OFFSET_INVALID")
    next_offset = raw_next_offset
    raw_complete = cat.get("bootstrap_complete")
    if raw_complete is not None and not isinstance(raw_complete, bool):
        raise ValueError("HISTORICAL_SOURCE_COMPLETION_INVALID")
    complete = raw_complete if raw_complete is not None else next_offset >= total_sources
    if complete and next_offset != total_sources:
        raise ValueError("HISTORICAL_SOURCE_COMPLETION_INCONSISTENT")
    cumulative_accounting = _fusionner_accounting(
        manifest.get("accounting", {}),
        accounting,
    )
    new_manifest = {
        "n_sources": total_sources,
        "n_sources_processed": next_offset,
        "n_sources_deferred": max(0, total_sources - next_offset),
        "next_source_offset": next_offset,
        "n_episodes": int(manifest.get("n_episodes", 0) or 0) + len(corpus),
        "working_set_episodes": len(working_set),
        "last_batch_sources": [s.get("chemin") for s in sources],
        "accounting": cumulative_accounting,
        "bootstrap_complete": complete,
        "bootstrap_progress_pct": (
            round(100.0 * next_offset / total_sources, 3)
            if total_sources
            else 100.0
        ),
        "immuable": complete,
        "interrompu": False,
    }
    if complete and idx.is_file():
        new_manifest["episodes_sha256"] = _sha256_file(idx)
    _ecrire_json_atomique(man, new_manifest)
    _ecrire_json_atomique(
        d / "source_manifest.json",
        {
            "source_plan_path": str(source_plan_path),
            "n_sources": total_sources,
            "n_sources_processed": next_offset,
        },
    )
    return {
        "corpus": working_set,
        "manifest": new_manifest,
        "from_cache": False,
        "n_sources_parsees_ce_cycle": len(sources),
        "bootstrap_complete": complete,
        "bootstrap_progress_pct": new_manifest["bootstrap_progress_pct"],
        "n_sources_deferred": new_manifest["n_sources_deferred"],
        "replay_scope": {
            "kind": "BOOTSTRAP_BATCH",
            "complete": False,
            "n_index_episodes": new_manifest["n_episodes"],
            "n_served_episodes": len(working_set),
            "n_out_of_scope_episodes": max(0, new_manifest["n_episodes"] - len(working_set)),
            "reason": "BOOTSTRAP_NOT_COMPLETE" if not complete else "BOOTSTRAP_COMPLETE_RELOAD_REQUIRED",
        },
    }


def _charger_episodes(
    idx: Path,
    *,
    total_attendu: int | None = None,
    expected_count: int | None = None,
    expected_sha256: str | None = None,
    coins_to_serve: set[str] | None = None,
    verification: dict | None = None,
    progress_callback=None,
    stop_event=None,
) -> list:
    out = []
    dernier_affichage = 0.0
    records = 0
    digest = hashlib.sha256()
    with Path(idx).open("rb") as flux:
        for numero, raw_line in enumerate(flux, 1):
            if stop_event is not None and stop_event.is_set():
                raise InterruptedError("HISTORICAL_CACHE_READ_INTERRUPTED")
            digest.update(raw_line)
            if raw_line.strip():
                try:
                    row = json.loads(raw_line.decode("utf-8"))
                except (UnicodeDecodeError, ValueError) as exc:
                    raise ValueError(f"HISTORICAL_CACHE_ROW_INVALID:{numero}") from exc
                if not _episode_valid(row):
                    raise ValueError(f"HISTORICAL_CACHE_SCHEMA_INVALID:{numero}")
                records += 1
                if coins_to_serve is None or row["coin"] in coins_to_serve:
                    out.append(row)
            maintenant = time.monotonic()
            if maintenant - dernier_affichage >= 0.5:
                _publier_progression(
                    progress_callback,
                    courant=numero,
                    total=total_attendu,
                    detail=f"chargement de l'index historique : {numero} ligne(s)",
                    unite="episodes",
                )
                dernier_affichage = maintenant
    if expected_count is not None and records != expected_count:
        raise ValueError("HISTORICAL_CACHE_COUNT_MISMATCH")
    file_sha256 = digest.hexdigest()
    if expected_sha256 is not None and file_sha256 != expected_sha256:
        raise ValueError("HISTORICAL_CACHE_SHA256_MISMATCH")
    if verification is not None:
        verification.update({"n_records": records, "sha256": file_sha256})
    _publier_progression(
        progress_callback,
        courant=records,
        total=total_attendu if total_attendu is not None else records,
        detail=f"index historique validé : {records} épisodes, {len(out)} servis",
        unite="episodes",
    )
    return out


def _filtrer_historique(corpus_hist, coins: set[str], *, progress_callback=None, stop_event=None) -> list:
    hist_actifs = []
    total = len(corpus_hist)
    dernier_affichage = 0.0
    for numero, episode in enumerate(corpus_hist, 1):
        if stop_event is not None and stop_event.is_set():
            break
        if not coins or episode.get("coin") in coins:
            hist_actifs.append(episode)
        maintenant = time.monotonic()
        if maintenant - dernier_affichage >= 0.5:
            _publier_progression(
                progress_callback,
                courant=numero,
                total=total,
                detail=(
                    f"sélection des fenêtres actives : {numero}/{total} épisodes, "
                    f"{len(hist_actifs)} retenus"
                ),
                unite="episodes",
            )
            dernier_affichage = maintenant
    return hist_actifs


def _event_timestamp(event: Mapping, keys: tuple[str, ...]) -> tuple[int | None, str | None, str | None]:
    for key in keys:
        if key not in event or event[key] is None:
            continue
        value = event[key]
        if isinstance(value, bool) or not isinstance(value, numbers.Real):
            return None, "TIMESTAMP_INVALID", key
        try:
            numeric = float(value)
        except (TypeError, ValueError, OverflowError):
            return None, "TIMESTAMP_INVALID", key
        if not math.isfinite(numeric) or numeric < 0 or not numeric.is_integer():
            return None, "TIMESTAMP_INVALID", key
        return int(numeric), None, key
    return None, None, None


def _event_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return numeric if math.isfinite(numeric) else None


def segments_incrementaux(new_events, *, horizons=HORIZONS_DEFAUT, diagnostics: dict | None = None) -> list:
    """Normalise UNIQUEMENT les new_events en épisodes-segments (les nouveaux). Un BBO brut (coin/bid/ask/ts)
    devient un épisode ; on ne fabrique aucun forward_mid (données réelles seulement) -> ces segments seront
    UNMEASURABLE tant que le forward n'est pas connu, ce qui est honnête."""
    state = diagnostics if diagnostics is not None else {}
    exclusions: list[dict] = []
    candidates: dict[tuple, tuple[str, dict, int]] = {}
    conflicts: set[tuple] = set()
    duplicate_count = 0
    conflict_count = 0

    def exclude(index: int, reason: str) -> None:
        exclusions.append({"index": index, "reason": reason})

    def canonical(value: object) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)

    for index, event in enumerate(new_events or []):
        if not isinstance(event, Mapping):
            exclude(index, "EVENT_NOT_OBJECT")
            continue
        raw_coin = event.get("coin") if event.get("coin") is not None else event.get("symbol")
        if not isinstance(raw_coin, str) or not raw_coin.strip() or any(ord(char) < 32 for char in raw_coin):
            exclude(index, "MARKET_ID_INVALID")
            continue
        coin = raw_coin.strip()
        exchange_ts, exchange_error, _ = _event_timestamp(
            event, ("exchange_ts_ms", "exchange_ts", "ts_ex")
        )
        event_ts, event_error, _ = _event_timestamp(event, ("ts_ms", "ts"))
        received_ts, received_error, _ = _event_timestamp(
            event, ("received_at_ms", "recv_ts_ms", "recv_ts", "ts_wall_ms", "collecte_ts")
        )
        if exchange_error or event_error or received_error:
            exclude(index, "TIMESTAMP_INVALID")
            continue
        if exchange_ts is not None and event_ts is not None and exchange_ts != event_ts:
            exclude(index, "EVENT_TIMESTAMP_CONFLICT")
            continue
        observed_ts = exchange_ts if exchange_ts is not None else event_ts
        timestamp_basis = (
            "EXCHANGE_AND_RECEIPT"
            if exchange_ts is not None and received_ts is not None
            else "EVENT_AND_RECEIPT"
            if event_ts is not None and received_ts is not None
            else "RECEIPT_ONLY"
            if observed_ts is None and received_ts is not None
            else "TS_ONLY_UNVERIFIED"
        )
        if observed_ts is None and received_ts is None:
            exclude(index, "TIMESTAMP_MISSING")
            continue
        if received_ts is None:
            if exchange_ts is not None:
                exclude(index, "RECEIPT_TIMESTAMP_MISSING")
                continue
            # Legacy ts_ms/ts-only rows are available only at their single recorded
            # instant; label the weaker clock explicitly so they cannot masquerade
            # as a separately observed exchange/receipt pair.
            received_ts = observed_ts
        if observed_ts is None:
            observed_ts = received_ts
        if received_ts is not None and observed_ts is not None and received_ts < observed_ts:
            exclude(index, "RECEIPT_BEFORE_EVENT")
            continue
        timestamp = observed_ts
        assert timestamp is not None and received_ts is not None
        bid, ask = _event_number(event.get("bid")), _event_number(event.get("ask"))
        if bid is None or ask is None or bid <= 0 or ask <= 0:
            exclude(index, "BID_ASK_INVALID")
            continue
        if bid > ask:
            exclude(index, "QUOTE_CROSSED")
            continue
        raw_fwd = event.get("fwd_mid", {})
        if raw_fwd is None:
            raw_fwd = {}
        if not isinstance(raw_fwd, Mapping):
            exclude(index, "FWD_MID_INVALID")
            continue
        fwd_mid: dict[str, float] = {}
        invalid_fwd = False
        for horizon, price in raw_fwd.items():
            parsed_horizon = (
                float(int(horizon))
                if isinstance(horizon, str) and horizon.isascii() and horizon.isdecimal()
                else _event_number(horizon)
            )
            parsed_price = _event_number(price)
            if parsed_horizon is None or parsed_horizon <= 0 or not parsed_horizon.is_integer() or parsed_price is None or parsed_price <= 0:
                invalid_fwd = True
                break
            fwd_mid[str(int(parsed_horizon))] = parsed_price
        if invalid_fwd:
            exclude(index, "FWD_MID_INVALID")
            continue
        segment = {
            "coin": coin,
            "regime": event.get("regime", "live"),
            "ts_ms": timestamp,
            "exchange_ts_ms": exchange_ts,
            "event_ts_ms": event_ts,
            "received_at_ms": received_ts,
            "available_at_ms": received_ts,
            "timestamp_basis": timestamp_basis,
            "bid": bid,
            "ask": ask,
            "fwd_mid": fwd_mid,
            "_segment": "NEW",
        }
        identity = (
            coin,
            timestamp,
            str(event.get("venue") or ""),
            str(event.get("event_id") or event.get("tid") or ""),
        )
        fingerprint = canonical(segment)
        existing = candidates.get(identity)
        if identity in conflicts:
            conflict_count += 1
            exclude(index, "EVENT_IDENTITY_CONFLICT")
        elif existing is None:
            candidates[identity] = (fingerprint, segment, index)
        elif existing[0] == fingerprint:
            duplicate_count += 1
            exclude(index, "DUPLICATE_EXACT")
        else:
            conflicts.add(identity)
            candidates.pop(identity, None)
            conflict_count += 2
            exclude(existing[2], "EVENT_IDENTITY_CONFLICT")
            exclude(index, "EVENT_IDENTITY_CONFLICT")

    segments = [value[1] for key, value in candidates.items() if key not in conflicts]
    state.clear()
    state.update({
        "n_input": len(new_events or []),
        "n_valid_unique": len(segments),
        "n_duplicate": duplicate_count,
        "n_conflict": conflict_count,
        "n_excluded": len(exclusions),
        "exclusions": exclusions,
    })
    return segments


def fenetre_active(
    corpus_hist,
    new_segments,
    affected_windows,
    *,
    progress_callback=None,
    stop_event=None,
) -> dict:
    """Working set = sous-ensemble du corpus historique pour les COINS impactés + les nouveaux segments. On ne
    rejoue PAS tout l'historique. Rend {working, n_hist_total, n_hist_rejoues, n_new_segments, coins}."""
    coins = set((affected_windows or {}).get("coins") or [])
    for s in new_segments:
        coins.add(s["coin"])
    hist_actifs = _filtrer_historique(
        corpus_hist,
        coins,
        progress_callback=progress_callback,
        stop_event=stop_event,
    )
    working = hist_actifs + list(new_segments)
    return {"working": working, "n_hist_total": len(corpus_hist), "n_hist_rejoues": len(hist_actifs),
            "n_new_segments": len(new_segments), "coins": sorted(coins)}


__all__ = ["historique_present", "preparer_historique", "segments_incrementaux", "fenetre_active", "HORIZONS_DEFAUT"]
