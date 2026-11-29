"""[CABLAGE replay] DRIVER de replay massif + découpe IS / OOS / segment historique récent. On rejoue un flux d'événements
ordonné dans le temps à travers MegaCablage et on le découpe en segments temporels :
  - IS (in-sample)   : la partie ancienne, pour observer le comportement ;
  - OOS (out-of-sample) : la partie suivante, JAMAIS utilisée pour régler quoi que ce soit ;
  - FORWARD          : nom historique conservé pour compatibilité; tranche historique la plus récente,
                       qui ne constitue pas un forward observé en direct.
Chaque segment est rejoué sur un pipeline NEUF et on compare les ROI. Honnêteté dure : ce driver ne FABRIQUE
aucun résultat — un run sur données synthétiques est labellisé `SYNTHETIC_REPLAY_ONLY`, et les logs enregistrés
restent `HISTORICAL_REPLAY_ONLY`, jamais une preuve forward ou une promotion. Le replay massif se lance via
`python -m hl_observer.mega_cablage
--from-logs <dir>` ou `driver_depuis_logs(<dir>)`. Un ROI n'est jamais promis. 0 réseau, 0 ordre réel.
"""
from __future__ import annotations

from typing import Any

from hl_observer.contrat_paper import MAX_GROSS_EXPOSURE_USD, PAPER_EQUITY_USD
from hl_observer.mega_cablage.feed_adapter import evenements_depuis_bundles
from hl_observer.mega_cablage.pipeline import MegaCablage
from hl_observer.mega_cablage.runner import _EquityMap, charger_bundles_logs

UNMEASURABLE = "UNMEASURABLE"


def separer_temporel(evenements: list[dict[str, Any]], *, fractions: tuple[float, ...] = (0.6, 0.2, 0.2),
                     labels: tuple[str, ...] = ("IS", "OOS", "FORWARD")) -> dict[str, list]:
    """Trie par ts_ms puis découpe par fractions de COMPTE (déterministe). Le reste va au dernier segment."""
    ordered = sorted(evenements, key=lambda e: e.get("ts_ms") or 0)
    n = len(ordered)
    segments: dict[str, list] = {}
    start = 0
    for frac, lab in zip(fractions, labels):
        end = start + int(round(frac * n))
        segments[lab] = ordered[start:end]
        start = end
    if start < n and labels:
        segments[labels[-1]] = segments.get(labels[-1], []) + ordered[start:]
    for lab in labels:
        segments.setdefault(lab, [])
    return segments


def episodes_indivisibles(evenements: list[dict[str, Any]], *, gap_ms: int = 3_600_000) -> list[list]:
    """Regroupe les événements en ÉPISODES INDIVISIBLES (item 14) — l'unité qui ne doit JAMAIS être coupée
    entre IS/OOS/FORWARD : un `episode_id`/`metaorder_id` explicite quand il existe, sinon un run temporel de
    même (vault, coin, direction) sans trou > `gap_ms`. Les événements d'autres vaults/coins intercalés ne coupent
    pas ce run. Un flip de direction, un métaordre/TWAP,
    un épisode Lead-Lag ou cross-venue complet forme donc UN épisode. Rend la liste d'épisodes (chacun trié
    par ts)."""
    if isinstance(gap_ms, bool) or not isinstance(gap_ms, int) or gap_ms < 0:
        raise ValueError("gap_ms doit être un entier non négatif")

    indexed = list(enumerate(evenements))

    def _timestamp(item: tuple[int, dict[str, Any]]) -> int | None:
        ts = item[1].get("ts_ms")
        return ts if type(ts) is int and ts > 0 else None

    def _ordre(item: tuple[int, dict[str, Any]]) -> tuple[int, int, int]:
        ts = _timestamp(item)
        return (0, ts, item[0]) if ts is not None else (1, 0, item[0])

    explicit: dict[tuple[Any, ...], list[tuple[int, dict[str, Any]]]] = {}
    implicit: dict[tuple[str, str], list[tuple[tuple[int, dict[str, Any]], bool]]] = {}
    singles: list[list[tuple[int, dict[str, Any]]]] = []
    for item in indexed:
        event = item[1]
        raw_id = next((event.get(name) for name in ("episode_id", "metaorder_id", "episode")
                       if event.get(name) is not None and event.get(name) != ""), None)
        if isinstance(raw_id, (str, int)) and not isinstance(raw_id, bool):
            key = ("id", str(event.get("vault") or ""), str(event.get("coin") or "").upper(),
                   type(raw_id).__name__, raw_id)
            explicit.setdefault(key, []).append(item)
            vault, coin = event.get("vault"), event.get("coin")
            if isinstance(vault, str) and vault.strip() and isinstance(coin, str) and coin.strip():
                implicit.setdefault((vault, coin.upper()), []).append((item, True))
            continue

        vault, coin = event.get("vault"), event.get("coin")
        if not isinstance(vault, str) or not vault.strip() or not isinstance(coin, str) or not coin.strip():
            singles.append([item])
            continue
        implicit.setdefault((vault, coin.upper()), []).append((item, False))

    episodes: list[list[tuple[int, dict[str, Any]]]] = []
    episodes.extend(sorted(group, key=_ordre) for group in explicit.values())
    episodes.extend(singles)
    for rows in implicit.values():
        ordered = sorted(rows, key=lambda row: _ordre(row[0]))
        current: list[tuple[int, dict[str, Any]]] = []
        previous_ts: int | None = None
        previous_sign: int | None = None
        for item, is_explicit in ordered:
            if is_explicit:
                if current:
                    episodes.append(current)
                    current = []
                previous_ts = previous_sign = None
                continue
            event = item[1]
            ts = _timestamp(item)
            raw_sign = event.get("signe")
            sign = (1 if raw_sign > 0 else -1) if (
                isinstance(raw_sign, (int, float)) and not isinstance(raw_sign, bool) and raw_sign != 0
            ) else None
            if ts is None or sign is None:
                if current:
                    episodes.append(current)
                    current = []
                episodes.append([item])
                previous_ts = previous_sign = None
                continue
            split = bool(current) and (
                previous_ts is None or previous_sign != sign or ts - previous_ts > gap_ms
            )
            if split:
                episodes.append(current)
                current = []
            current.append(item)
            previous_ts, previous_sign = ts, sign
        if current:
            episodes.append(current)

    episodes.sort(key=lambda group: min(_ordre(item) for item in group))
    return [[event for _, event in group] for group in episodes]


def separer_par_episodes(evenements: list[dict[str, Any]], *, fractions: tuple[float, ...] = (0.6, 0.2, 0.2),
                         labels: tuple[str, ...] = ("IS", "OOS", "FORWARD"),
                         gap_ms: int = 3_600_000) -> dict[str, list]:
    """Découpe IS/OOS/FORWARD par ÉPISODES INDIVISIBLES (item 14) : aucun épisode ne traverse deux segments.
    Les épisodes sont ordonnés par ts de début et affectés ENTIERS aux segments pour approcher les fractions
    par compte d'événements. Un run interrompu (position à cheval) est donc impossible par construction."""
    eps = episodes_indivisibles(evenements, gap_ms=gap_ms)
    n = sum(len(e) for e in eps)
    segments: dict[str, list] = {lab: [] for lab in labels}
    if n == 0:
        return segments
    cibles: list[float] = []
    acc = 0.0
    for frac in fractions:
        acc += frac
        cibles.append(acc * n)
    seg_idx = 0
    compte = 0
    for ep in eps:
        segments[labels[seg_idx]].extend(ep)          # l'épisode ENTIER va au segment courant
        compte += len(ep)
        while seg_idx < len(labels) - 1 and compte >= cibles[seg_idx]:
            seg_idx += 1
    return segments


def rejouer_segment(evenements: list[dict[str, Any]], *, notre_equity: float = PAPER_EQUITY_USD,
                    notional_max: float = MAX_GROSS_EXPOSURE_USD, fee_bps: float = 4.5,
                    leader_equity_defaut: float | None = None) -> dict[str, Any]:
    """Rejoue un segment sur un pipeline NEUF. Rend {ticks, events, equity, roi, realized, fees, reconcilie,
    fills, rejets}. ROI = (equity − equity_depart)/equity_depart."""
    pipe = MegaCablage(notre_equity=notre_equity, notional_max=notional_max, fee_bps=fee_bps)
    if evenements:
        pipe.traiter_replay(list(evenements),
                            leader_equity_par_vault=_EquityMap({}, leader_equity_defaut))
    r = pipe.resume()
    pnl = r["pnl"]
    n_fills = sum(1 for t in pipe.trace for f in t["fills"] if f.get("execute"))
    n_rejets = sum(len(t["rejets"]) for t in pipe.trace)
    open_positions = len(pipe.executeur.ledger.positions)
    economic_blockers = set(pnl.get("economic_blockers", ()))
    if n_fills == 0:
        economic_blockers.add("NO_EXECUTED_FILLS")
    if open_positions:
        economic_blockers.add("OPEN_POSITIONS_REMAIN")
    economic_sample_complete = bool(
        pnl.get("economic_pnl_eligible") and n_fills > 0 and open_positions == 0
    )
    economic_status = (
        "UNMEASURABLE" if pnl.get("economic_status") == "UNMEASURABLE" else "MORE_DATA"
    )
    roi = round((pnl["equity"] - notre_equity) / notre_equity, 8) if notre_equity > 0 else UNMEASURABLE
    return {"ticks": r["ticks"], "events": len(evenements), "equity": pnl["equity"], "roi": roi,
            "realized": pnl["realized"], "fees": pnl["fees"], "reconcilie": bool(pnl["reconcilie"]),
            "fills": n_fills, "rejets": n_rejets, "open_positions": open_positions,
            "economic_status": economic_status,
            "economic_pnl_eligible": economic_sample_complete,
            "economic_blockers": sorted(economic_blockers)}


def rejouer_is_oos_forward(evenements: list[dict[str, Any]], *, fractions: tuple[float, ...] = (0.6, 0.2, 0.2),
                           source: str = "INCONNU", notre_equity: float = PAPER_EQUITY_USD,
                           notional_max: float = MAX_GROSS_EXPOSURE_USD, fee_bps: float = 4.5,
                           leader_equity_defaut: float | None = None) -> dict[str, Any]:
    """Découpe IS/OOS/segment historique récent et rejoue chaque segment isolément.

    Le champ historique `FORWARD` reste pour compatibilité, mais un segment constitué d'événements passés ne
    prouve jamais un forward en direct ni l'admissibilité d'une promotion.
    """
    segs = separer_par_episodes(evenements, fractions=fractions)
    kw = {"notre_equity": notre_equity, "notional_max": notional_max, "fee_bps": fee_bps,
          "leader_equity_defaut": leader_equity_defaut}
    rapports = {lab: rejouer_segment(evs, **kw) for lab, evs in segs.items()}

    def _roi(lab: str) -> Any:
        return rapports.get(lab, {}).get("roi")

    oos, fwd = _roi("OOS"), _roi("FORWARD")
    economic_status = (
        "UNMEASURABLE"
        if any(rapports[lab]["economic_status"] == "UNMEASURABLE" for lab in ("OOS", "FORWARD"))
        else "MORE_DATA"
    )
    historical_segments_non_negative = all(
        isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
        for value in (oos, fwd)
    )
    note = "SYNTHETIC_REPLAY_ONLY" if str(source).upper().startswith("SYNTH") else "HISTORICAL_REPLAY_ONLY"
    return {"source": source, "segments": rapports,
            "verdict": {"is_roi": _roi("IS"), "oos_roi": oos, "forward_roi": fwd,
                        "oos_forward_tiennent": False,
                        "historical_segments_non_negative": historical_segments_non_negative,
                        "economic_status": economic_status,
                        "forward_semantics": "HISTORICAL_SEGMENT_NOT_LIVE_FORWARD",
                        "forward_observed_live": False,
                        "promotion_allowed": False,
                        "note": note},
            "reconcilie_partout": all(r["reconcilie"] for r in rapports.values())}


def driver_depuis_logs(chemin: Any, *, source: str = "REEL_LOGS", **kwargs: Any) -> dict[str, Any]:
    """Charge les logs JSONL → bundles → feed_adapter (même chemin que le runner) → segments historiques.

    Logs absents/vides → segments vides + note honnête (aucun résultat fabriqué).
    """
    evenements = evenements_depuis_bundles(charger_bundles_logs(chemin))
    resultat = rejouer_is_oos_forward(evenements, source=source, **kwargs)
    if not evenements:
        resultat["verdict"]["note"] = "AUCUN_EVENEMENT_DANS_LOGS"
    return resultat


__all__ = ["separer_temporel", "rejouer_segment", "rejouer_is_oos_forward", "driver_depuis_logs",
           "UNMEASURABLE"]
