"""LA SOURCE DES MARKS — pourquoi 97,6 % des fills n'avaient pas de prix (21/07).

LE DIAGNOSTIC
-------------
La whitelist copy était vide : 12 leaders évalués, 0 qualifiés, aucun n'atteignant les 30
mesures exigées. On a longtemps cru que la porte était trop stricte. Elle ne l'était pas — elle
n'avait **rien à juger**.

    fills bruts observés      7 184
    fills avec un markout       173   ->  **2,4 %**

Instrumentation de la jointure : **88,4 % des fills se perdaient sur « pas de mark »**. Puis
la mesure qui a tout expliqué :

    marks (lus par le pipeline) : de −319,1 h à **−10,9 h**   ← s'arrêtent il y a 11 h
    fills                        : de  −11,8 h à   −0,2 h    ← commencent il y a 11,8 h
                                                  1 h de recouvrement

Ce n'était ni la fenêtre, ni la densité : sur les coins que les leaders tradent, les marks
tombent toutes les **2 secondes** (BTC, HYPE, ETH). Le pipeline lisait `_merged/marks.jsonl`,
figé à 10:06, pendant que les shards bruts `marks.*.jsonl` continuaient d'être écrits jusqu'à
20:38. **La collecte vivait ; c'est la consolidation qui n'avait pas tourné depuis 11 heures.**

CE QUE CE MODULE CORRIGE
------------------------
1. **Il lit les shards FRAIS en plus du consolidé.** Dépendre d'une consolidation qui peut ne
   pas avoir tourné, c'est faire reposer une mesure sur une tâche de ménage.
2. **Il prend le mark le plus proche dans le temps, avant OU après.** L'ancienne règle ne
   regardait qu'après le fill (`ts <= t <= ts+300`) : un mark 30 s AVANT était rejeté, un mark
   290 s APRÈS était accepté. Une asymétrie qui n'a aucune justification — le meilleur estimé
   du mid à l'instant du fill est le mark le plus PROCHE, des deux côtés.
3. **Il retourne l'écart temporel** de chaque appariement, pour qu'un mark trop lointain reste
   contestable au lieu d'être noyé dans la moyenne.
4. **Il CRIE quand les fenêtres ne se recouvrent pas.** C'est ce qui manquait le plus : ce bug
   a survécu 11 heures parce que le pipeline produisait 173 lignes au lieu de 7 000 **sans
   rien dire**. Un pipeline qui perd 97 % de sa matière doit le déclarer.

PAPER only : dater un prix n'est pas passer un ordre.
"""
from __future__ import annotations

import bisect
import json
import math
from pathlib import Path
from typing import Any

from hl_observer.instrument_identity import preserve_native_instrument_symbol

#: au-delà, le mark n'est plus « le prix au moment du fill ». Choisi égal à la fenêtre
#: historique (300 s) pour que le correctif n'assouplisse RIEN : il corrige l'asymétrie
#: (avant OU après) sans élargir la tolérance.
TOLERANCE_FILL_S = 300.0
#: fenêtre autour de l'instant `fill + horizon` pour le prix forward.
TOLERANCE_FORWARD_S = 900.0
#: en deçà, le recouvrement marks/fills est considéré comme ROMPU et signalé.
RECOUVREMENT_MIN_FRAC = 0.5


def _f(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    x = float(v)
    return x if math.isfinite(x) else None


def _charger_allmids_tape(
    chemin: Path,
    *,
    coins: set[str],
    min_ts_s: float | None,
    max_ts_s: float | None,
) -> dict[str, list[tuple[float, float]]]:
    """Lit le ruban ``allMids`` sans materialiser ses gros snapshots en memoire.

    Un snapshot contient plusieurs centaines de marches. Seuls les coins demandes et la
    fenetre utile aux fills sont conserves ; le JSON brut est libere a chaque ligne.
    """

    points: dict[str, list[tuple[float, float]]] = {coin: [] for coin in coins}
    if not chemin.exists() or not coins:
        return points
    try:
        with chemin.open(encoding="utf-8", errors="ignore") as flux:
            for ligne in flux:
                try:
                    row = json.loads(ligne)
                    ts_ms = _f(row.get("ts_ms"))
                    ts_s = ts_ms / 1000.0 if ts_ms is not None else _f(row.get("ts"))
                    mids = row.get("mids")
                except (AttributeError, TypeError, ValueError, json.JSONDecodeError):
                    continue
                if ts_s is None or not isinstance(mids, dict):
                    continue
                if min_ts_s is not None and ts_s < min_ts_s:
                    continue
                if max_ts_s is not None and ts_s > max_ts_s:
                    continue
                for coin in coins:
                    prix = _f(mids.get(coin))
                    if prix is None:
                        # anciens rubans : symboles écrits en majuscules (kPEPE -> KPEPE)
                        prix = _f(mids.get(coin.upper()))
                    if prix is not None and math.isfinite(prix) and prix > 0:
                        points[coin].append((ts_s, prix))
    except OSError:
        return points
    return points


def charger_marks(
    root: str | Path,
    *,
    coins: set[str] | None = None,
    min_ts_s: float | None = None,
    max_ts_s: float | None = None,
) -> dict[str, list[tuple[float, float]]]:
    """Les marks du consolidé **ET** des shards plus récents, dédupliqués et triés.

    Le consolidé peut avoir des heures de retard (mesuré : 11 h). Les shards, eux, sont écrits
    en continu. On lit les deux : c'est la seule façon de ne pas faire dépendre une mesure
    d'une tâche de ménage qui a pu ne pas tourner.
    """
    from hl_observer.backtesting.ab_flag_replay import load_jsonl, marks_by_coin
    from hl_observer.backtesting.recherche_scenario import repertoire_replay_consolide

    racine = Path(root)
    coins_cibles = {
        preserve_native_instrument_symbol(coin)
        for coin in (coins or set())
        if preserve_native_instrument_symbol(coin)
    }
    base = racine / "runtime" / "replay"
    rows: list[dict] = []
    consolide = repertoire_replay_consolide(racine) / "marks.jsonl"
    if consolide.exists():
        rows.extend(load_jsonl(str(consolide)))
    # les shards du jour : `marks.<pid>.jsonl` à la RACINE de runtime/replay
    for shard in sorted(base.glob("marks.*.jsonl")):
        try:
            rows.extend(load_jsonl(str(shard)))
        except OSError:
            continue
    par_coin = marks_by_coin(rows)
    if coins_cibles:
        par_coin = {coin: par_coin.get(coin, []) for coin in coins_cibles}
    if min_ts_s is not None or max_ts_s is not None:
        par_coin = {
            coin: [
                (ts, prix)
                for ts, prix in points
                if (min_ts_s is None or ts >= min_ts_s)
                and (max_ts_s is None or ts <= max_ts_s)
            ]
            for coin, points in par_coin.items()
        }

    # Le collecteur actif ecrit ce ruban independamment du replay consolide. Il est volumineux
    # (snapshots multi-coins), donc on ne le lit que lorsqu'un appelant fournit les coins et la
    # fenetre exacts dont il a besoin.
    tape = _charger_allmids_tape(
        racine / "runtime" / "data" / "hl_allmids_tape.jsonl",
        coins=coins_cibles,
        min_ts_s=min_ts_s,
        max_ts_s=max_ts_s,
    )
    for coin, points in tape.items():
        par_coin.setdefault(coin, []).extend(points)
    return {c: sorted(set(pts)) for c, pts in par_coin.items() if pts}


def _mark_detail_le_plus_proche(
    points: list[tuple[float, float]], cible: float, tolerance_s: float
) -> tuple[float, float, float] | None:
    """(timestamp, mid, décalage signé mark-cible) du mark proche, diagnostique seulement."""
    target, tolerance = _f(cible), _f(tolerance_s)
    if target is None or tolerance is None or tolerance < 0:
        return None
    valid: list[tuple[float, float]] = []
    for point in points:
        if not isinstance(point, (tuple, list)) or len(point) != 2:
            continue
        ts, mid = _f(point[0]), _f(point[1])
        if ts is not None and mid is not None and mid > 0:
            valid.append((ts, mid))
    if not valid:
        return None
    if any(valid[index][0] > valid[index + 1][0] for index in range(len(valid) - 1)):
        return None
    ts = [t for t, _ in valid]
    return _mark_detail_indexe(valid, ts, target, tolerance)


def _mark_detail_indexe(
    points: list[tuple[float, float]], timestamps: list[float], cible: float, tolerance_s: float
) -> tuple[float, float, float] | None:
    i = bisect.bisect_left(timestamps, cible)
    best: tuple[float, float, float] | None = None
    for j in (i - 1, i):
        if 0 <= j < len(points):
            mark_ts, mid = points[j]
            offset = mark_ts - cible
            if abs(offset) <= tolerance_s and (best is None or abs(offset) < abs(best[2])):
                best = (mark_ts, mid, offset)
    return best


def mark_le_plus_proche(points: list[tuple[float, float]], cible: float,
                        tolerance_s: float) -> tuple[float, float] | None:
    """`(mid, écart_s)` du mark diagnostique le plus proche, avant ou après, ou None.

    L'ancienne règle ne regardait qu'après : un mark 30 s AVANT le fill était rejeté quand un
    mark 290 s APRÈS était retenu. Rien ne justifie cette asymétrie — et elle coûtait la
    moitié des appariements possibles.
    """
    detail = _mark_detail_le_plus_proche(points, cible, tolerance_s)
    return (detail[1], abs(detail[2])) if detail is not None else None


def diagnostic_recouvrement(
    marks: dict[str, list[tuple[float, float]]],
    fills_ts: list[float] | None = None,
    *,
    fills_par_coin: dict[str, list[float]] | None = None,
    horizon_s: float = 0.0,
    max_gap_s: float = TOLERANCE_FILL_S,
) -> dict[str, Any]:
    """Diagnostique la couverture par instrument, sur les instants d'entrée et d'horizon.

    Sans identité instrument des fills, un agrégat global ne peut certifier la couverture.
    Les gaps de marks dans la fenêtre sollicitée invalident aussi la continuité, même si les
    premiers et derniers points encadrent tous les fills.
    """
    if not isinstance(fills_par_coin, dict) or not fills_par_coin:
        return {
            "rompu": True,
            "motif": "identité instrument des fills absente : couverture par coin non démontrable",
            "coverage_scope": "UNMEASURABLE_GLOBAL_ONLY",
            "fills_n": len([t for t in (fills_ts or []) if _f(t) is not None]),
            "marks_n": sum(len(points) for points in marks.values()),
            "per_coin": {},
        }
    horizon, max_gap = _f(horizon_s), _f(max_gap_s)
    if horizon is None or horizon < 0 or max_gap is None or max_gap <= 0:
        return {"rompu": True, "motif": "horizon ou tolérance de gap invalide",
                "coverage_scope": "UNMEASURABLE", "per_coin": {}}

    per_coin: dict[str, dict[str, Any]] = {}
    required = covered = 0
    for coin, raw_fills in sorted(fills_par_coin.items()):
        raw_points = marks.get(coin, [])
        points = raw_points if isinstance(raw_points, list) else []
        valid_points = [
            (ts, mid) for point in points
            if isinstance(point, (tuple, list)) and len(point) == 2
            and (ts := _f(point[0])) is not None
            and (mid := _f(point[1])) is not None and mid > 0
        ]
        if any(valid_points[i][0] > valid_points[i + 1][0]
               for i in range(len(valid_points) - 1)):
            per_coin[coin] = {"rompu": True, "motif": "marks non triés", "fills_n": 0}
            continue
        point_timestamps = [ts for ts, _ in valid_points]
        fill_times = [t for t in (_f(value) for value in raw_fills) if t is not None]
        if not fill_times or not valid_points:
            per_coin[coin] = {
                "rompu": True,
                "motif": "fills du coin ou marks du même coin absents",
                "fills_n": len(fill_times), "marks_n": len(valid_points),
                "entry_covered": 0, "forward_covered": 0 if horizon else None,
                "coverage_fraction": 0.0,
            }
            required += len(fill_times) * (2 if horizon > 0 else 1)
            continue

        starts = [min(fill_times), max(fill_times) + horizon]
        window_start, window_end = starts[0], starts[1]
        relevant_gaps = [
            valid_points[i + 1][0] - valid_points[i][0]
            for i in range(len(valid_points) - 1)
            if valid_points[i + 1][0] > window_start and valid_points[i][0] < window_end
            and valid_points[i + 1][0] - valid_points[i][0] > max_gap
        ]
        entry_covered = sum(
            _mark_detail_indexe(valid_points, point_timestamps, ts, TOLERANCE_FILL_S) is not None
            for ts in fill_times
        )
        forward_covered = sum(
            _mark_detail_indexe(
                valid_points, point_timestamps, ts + horizon, TOLERANCE_FORWARD_S
            ) is not None
            for ts in fill_times
        ) if horizon > 0 else None
        coin_required = len(fill_times) * (2 if horizon > 0 else 1)
        coin_covered = entry_covered + (forward_covered or 0)
        required += coin_required
        covered += coin_covered
        fraction = coin_covered / coin_required if coin_required else 0.0
        end_lag = max(fill_times) - valid_points[-1][0]
        entry_incomplete = entry_covered != len(fill_times)
        forward_incomplete = horizon > 0 and forward_covered != len(fill_times)
        coin_broken = entry_incomplete or forward_incomplete or bool(relevant_gaps)
        per_coin[coin] = {
            "rompu": coin_broken,
            "fills_n": len(fill_times),
            "marks_n": len(valid_points),
            "entry_covered": entry_covered,
            "forward_covered": forward_covered,
            "coverage_fraction": round(fraction, 4),
            "internal_gap_count": len(relevant_gaps),
            "largest_internal_gap_s": max(relevant_gaps) if relevant_gaps else 0.0,
            "marks_finissent_avant_dernier_fill_h": round(end_lag / 3600.0, 3),
            "motif": (
                "gap interne supérieur à %.3f s" % max_gap if relevant_gaps
                else "mark d'entrée absent pour un ou plusieurs fills" if entry_incomplete
                else "mark d'horizon absent pour un ou plusieurs fills" if forward_incomplete
                else ""
            ),
        }
    mapped_fills = sum(item.get("fills_n", 0) for item in per_coin.values())
    expected_fills = (
        len([t for t in (fills_ts or []) if _f(t) is not None])
        if fills_ts is not None else mapped_fills
    )
    fills_without_coin = max(0, expected_fills - mapped_fills)
    required += fills_without_coin * (2 if horizon > 0 else 1)
    fraction = covered / required if required else 0.0
    broken_coins = [coin for coin, value in per_coin.items() if value.get("rompu")]
    if fills_without_coin:
        broken_coins.append("UNKNOWN_COIN")
    return {
        "rompu": bool(broken_coins) or not per_coin,
        "coverage_scope": "PER_INSTRUMENT_AND_HORIZON",
        "recouvrement_frac": round(fraction, 4),
        "fills_n": expected_fills,
        "fills_without_coin_identity": fills_without_coin,
        "marks_n": sum(item.get("marks_n", 0) for item in per_coin.values()),
        "internal_gap_count": sum(item.get("internal_gap_count", 0) for item in per_coin.values()),
        "coins_rompus": broken_coins,
        "per_coin": per_coin,
        "motif": (
            "couverture insuffisante ou gap interne pour : " + ", ".join(broken_coins)
            if broken_coins else ""
        ),
    }


def apparier(marks: dict[str, list[tuple[float, float]]], *, coin: str, ts: float,
             horizon_s: float, tolerance_fill_s: float = TOLERANCE_FILL_S,
             tolerance_forward_s: float = TOLERANCE_FORWARD_S) -> dict[str, Any] | None:
    """`{mid_at_fill, mid_forward, ecart_fill_s, ecart_forward_s}` ou None.

    None est retourné **avec une cause** via `apparier_avec_cause` ; ici on reste minimal pour
    les appelants qui n'ont besoin que du résultat.
    """
    r = apparier_avec_cause(marks, coin=coin, ts=ts, horizon_s=horizon_s,
                            tolerance_fill_s=tolerance_fill_s,
                            tolerance_forward_s=tolerance_forward_s)
    return r if r.get("ok") else None


def apparier_avec_cause(marks: dict[str, list[tuple[float, float]]], *, coin: str, ts: float,
                        horizon_s: float, tolerance_fill_s: float = TOLERANCE_FILL_S,
                        tolerance_forward_s: float = TOLERANCE_FORWARD_S) -> dict[str, Any]:
    """Comme `apparier`, mais dit TOUJOURS pourquoi ça n'a pas marché.

    Sans cause nommée, on ne peut pas distinguer « ce leader trade un coin exotique » de
    « notre consolidation est en retard » — et c'est précisément la confusion qui a coûté
    11 heures de mesure.
    """
    t = _f(ts)
    if t is None or t <= 0:
        return {"ok": False, "cause": "HORODATAGE_ABSENT"}
    pts = marks.get(preserve_native_instrument_symbol(coin))
    if not pts:
        return {"ok": False, "cause": "COIN_SANS_MARK"}
    a = _mark_detail_le_plus_proche(pts, t, tolerance_fill_s)
    if a is None:
        return {"ok": False, "cause": "PAS_DE_MARK_AU_FILL"}
    b = _mark_detail_le_plus_proche(pts, t + float(horizon_s), tolerance_forward_s)
    if b is None:
        return {"ok": False, "cause": "PAS_DE_MARK_FORWARD"}
    return {
        "ok": True,
        "mid_at_fill": a[1],
        "mid_forward": b[1],
        "ecart_fill_s": round(abs(a[2]), 3),
        "ecart_forward_s": round(abs(b[2]), 3),
        "mark_at_fill_ts_s": a[0],
        "mark_at_fill_offset_s": round(a[2], 6),
        "mark_forward_ts_s": b[0],
        "mark_forward_offset_s": round(b[2], 6),
        "mark_at_fill_causal": a[2] <= 0.0,
        "causal_reference_proven": False,
        "event_identity_available": False,
        "reception_timestamp_available": False,
        "executable_reference": False,
        "scope": "RETROSPECTIVE_DIAGNOSTIC_ONLY",
    }


__all__ = ["TOLERANCE_FILL_S", "TOLERANCE_FORWARD_S", "RECOUVREMENT_MIN_FRAC",
           "charger_marks", "mark_le_plus_proche", "diagnostic_recouvrement",
           "apparier", "apparier_avec_cause"]
