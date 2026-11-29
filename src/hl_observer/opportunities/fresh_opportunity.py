from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import partial
from statistics import median
from typing import Any

from hl_observer.copying.realtime_magic_score import (
    RealtimeCopyRiskConfig,
    RealtimeCopyScoreInput,
    score_realtime_copy_candidate,
)
from hl_observer.edge.edge_source import edge_brut  # Q1 : la porte unique de l'edge brut
from hl_observer.simulation.live_filters import copy_candidate_signal_time_ms
from hl_observer.storage.models import PositionDeltaModel, TopWallet
from hl_observer.wallets.delta_utils import copy_delta_action, copy_delta_direction

ENTRY_ACTIONS = {"OPEN_LONG", "OPEN_SHORT", "ADD", "INCREASE"}


def _leader_mid_fallback_max_age_ms() -> float:
    """Age max (ms) sous lequel le PRIX DE REFERENCE DU LEADER est accepte comme mid d'entree
    quand allMids ne couvre pas le coin. 0 = desactive (comportement historique = refus dur
    CURRENT_MID_REQUIRED). Verite-des-donnees : pour un signal tres frais, le prix du leader est
    un vrai prix de transaction recent (~= mid courant) et le cout de degradation de copie
    modelise deja l'ecart leader->nous ; le gate de liquidite filtre encore l'illiquide.
    (Flo 2026-07-10 : debloque les bons signaux frais type LIT +30bps@0.8s rejetes a tort.)"""
    try:
        return max(0.0, float(os.environ.get("HYPERSMART_LEADER_MID_FALLBACK_MAX_AGE_MS", "0") or "0"))
    except (TypeError, ValueError):
        return 0.0


@dataclass(frozen=True, slots=True)
class FreshOpportunity:
    coin: str
    direction: str
    decision: str
    wallet_count: int
    wallets: tuple[str, ...]
    first_seen_ms: int
    last_seen_ms: int
    age_ms: int
    total_notional_usdc: float
    leader_reference_price: float
    current_mid: float | None
    current_mid_source: str
    average_leader_score: float
    expected_edge_bps: float | None
    edge_remaining_bps: float | None
    copy_degradation_bps: float
    opportunity_score: float
    risk_score: float
    simulated_notional_usdt: float
    refusal_reasons: tuple[str, ...]
    warnings: tuple[str, ...] = field(default_factory=tuple)
    research_only_message: str = (
        "Position virtuelle uniquement: aucune execution reelle, aucune garantie, score != signal."
    )


@dataclass(frozen=True, slots=True)
class FreshOpportunityReport:
    opportunities: tuple[FreshOpportunity, ...]
    deltas_seen: int
    entry_deltas_seen: int
    groups_seen: int
    accepted_for_simulation: int
    rejected: int
    rejection_reasons: tuple[tuple[str, int], ...]
    message: str = "research-only fresh opportunity scan; virtual positions only"


def find_fresh_opportunities(
    deltas: list[PositionDeltaModel],
    top_wallets: list[TopWallet],
    *,
    now_timestamp_ms: int,
    current_mids: dict[str, float] | None = None,
    active_window_ms: int = 20_000,
    consensus_window_ms: int = 4_000,
    min_wallets: int = 2,
    max_opportunities: int = 20,
    max_per_coin: int = 3,
    current_open_exposure_usdt: float = 0.0,
    current_open_positions: int = 0,
    max_open_positions: int = 6,
    available_equity_usdt: float | None = None,
    risk_config: RealtimeCopyRiskConfig | None = None,
) -> FreshOpportunityReport:
    """Find same-coin/same-direction fresh clusters suitable for local simulation.

    This does not execute anything. It simply answers: "is there enough fresh
    multi-wallet evidence to *simulate* a virtual entry, after costs and gates?"
    """

    active_window_ms = max(1_000, int(active_window_ms))
    risk_config = risk_config or RealtimeCopyRiskConfig()
    max_signal_age_for_trade_ms = max(1_000, min(active_window_ms, int(risk_config.max_signal_age_ms)))
    consensus_window_ms = max(1_000, min(active_window_ms, int(consensus_window_ms)))
    min_wallets = max(1, int(min_wallets))
    current_mids = {str(k).upper(): float(v) for k, v in (current_mids or {}).items() if _safe_float(v) is not None}
    score_by_wallet = {
        str(row.wallet_address or "").lower(): float(row.score or 0.0)
        for row in top_wallets
        if str(row.wallet_address or "").strip()
    }
    cutoff_ms = now_timestamp_ms - active_window_ms
    entry_rows: list[PositionDeltaModel] = []
    rejection_counts: dict[str, int] = {}

    for row in deltas:
        event_ms = copy_candidate_signal_time_ms(row)
        if event_ms <= 0:
            _count(rejection_counts, "MISSING_TIMESTAMP")
            continue
        if event_ms < cutoff_ms:
            _count(rejection_counts, "STALE_SIGNAL")
            continue
        action = copy_delta_action(row)
        direction = copy_delta_direction(row, action)
        if action not in ENTRY_ACTIONS or direction not in {"LONG", "SHORT"}:
            _count(rejection_counts, "NOT_FRESH_ENTRY")
            continue
        if _leader_price(row) <= 0:
            _count(rejection_counts, "PRICE_INVALID")
            continue
        entry_rows.append(row)

    opportunities: list[FreshOpportunity] = []
    for coin, direction in sorted({_coin_direction(row) for row in entry_rows}):
        rows = sorted(
            [
                row
                for row in entry_rows
                if str(row.coin or "").upper() == coin
                and copy_delta_direction(row, copy_delta_action(row)) == direction
            ],
            key=copy_candidate_signal_time_ms,
        )
        for index, seed in enumerate(rows):
            start_ms = copy_candidate_signal_time_ms(seed)
            cluster_rows = [row for row in rows[index:] if copy_candidate_signal_time_ms(row) <= start_ms + consensus_window_ms]
            wallets = tuple(sorted({str(row.wallet_address or "").lower() for row in cluster_rows if row.wallet_address}))
            if len(wallets) < min_wallets:
                _count(rejection_counts, "CLUSTER_BELOW_MIN_WALLETS")
                continue
            first_seen = min(copy_candidate_signal_time_ms(row) for row in cluster_rows)
            last_seen = max(copy_candidate_signal_time_ms(row) for row in cluster_rows)
            cluster_age_ms = max(0, now_timestamp_ms - last_seen)
            prices = [_leader_price(row) for row in cluster_rows if _leader_price(row) > 0]
            reference_price = float(median(prices)) if prices else 0.0
            mid = current_mids.get(coin)
            mid_source = "allMids" if mid is not None else "leader_reference_fallback"
            score_mid = mid if mid is not None else reference_price
            leader_scores = [score_by_wallet.get(wallet, 50.0) for wallet in wallets]
            average_score = sum(leader_scores) / max(1, len(leader_scores))
            total_notional = sum(abs(float(row.delta_notional_usdc or 0.0)) for row in cluster_rows)
            # Q1 (2026-07-13) -- L'EDGE BRUT NE VIENT PLUS D'UNE FORMULE.
            #
            # Avant, cette ligne appelait `_expected_edge_bps` : `14 + score*0,55 + wallets*9 +
            # notional/25000 + tightness*10`. Huit constantes inventees, jamais mesurees, qui
            # produisaient l'edge BRUT de toute la chaine. Un net calcule sur un brut invente est
            # invente lui aussi -- et le refus « edge insuffisant » ne refusait rien de reel.
            #
            # Desormais : `edge_source.edge_brut` (porte unique). Par defaut il lit la TABLE
            # MESUREE (markouts REELS observes) et REFUSE quand il n'y a pas de donnee.
            # Le mode `formule` reste possible, mais chaque decision est alors ESTAMPILLEE.
            _edge = edge_brut(
                coin=coin,
                direction=direction,
                signal_age_ms=float(cluster_age_ms),
                leader_score=float(average_score),
                consensus_wallets=float(len(wallets)),
                signal_ms=float(now_timestamp_ms),
                strategie="COPY",
                formule_de_secours=partial(
                    _expected_edge_bps,
                    average_leader_score=average_score,
                    wallet_count=len(wallets),
                    total_notional_usdc=total_notional,
                    span_ms=max(0, last_seen - first_seen),
                    consensus_window_ms=consensus_window_ms,
                ),
            )
            if not _edge.utilisable:
                # PAS DE DONNEE -> PAS DE TRADE. C'est le INSUFFICIENT_DATA de CLAUDE.md, applique
                # a la seule chose qui autorise une entree : l'edge.
                _count(rejection_counts, _edge.raison)
                continue
            expected_edge = float(_edge.valeur_bps or 0.0)
            score = score_realtime_copy_candidate(
                RealtimeCopyScoreInput(
                    action_type="OPEN_LONG" if direction == "LONG" else "OPEN_SHORT",
                    direction=direction,
                    coin=coin,  # FIDELITE REPLAY: le coin est requis pour matcher le candidat a ses marks
                    leader_expected_edge_bps=expected_edge,
                    leader_consistency_factor=_leader_consistency_factor(average_score),
                    signal_age_ms=cluster_age_ms,
                    consensus_wallets=len(wallets),
                    liquidity_score=_liquidity_score_from_notional(total_notional, len(wallets)),
                    leader_score=average_score,
                    leader_reference_price=reference_price,
                    current_mid=score_mid,
                    leader_notional_usdt=total_notional / max(1, len(wallets)),
                    current_open_exposure_usdt=current_open_exposure_usdt,
                    current_open_positions=current_open_positions,
                    max_open_positions=max_open_positions,
                    available_equity_usdt=available_equity_usdt,
                    # #594 : le scoreur interroge lui-meme la porte Q1 (une seule table). Sans cet
                    # horodatage, il ne peut pas verifier l'anti-lookahead. Meme valeur qu'ici.
                    signal_ms=float(now_timestamp_ms),
                ),
                config=risk_config,
            )
            warnings = list(score.warnings)
            extra_refusals: list[str] = []
            final_decision = score.decision
            simulated_notional_usdt = score.simulated_notional_usdt
            if mid_source != "allMids":
                warnings.append("CURRENT_MID_FALLBACK_FROM_LEADER_PRICE")
                _fallback_max_age = _leader_mid_fallback_max_age_ms()
                _allow_leader_mid = (
                    _fallback_max_age > 0.0
                    and reference_price > 0
                    and cluster_age_ms <= _fallback_max_age
                )
                if not _allow_leader_mid:
                    extra_refusals.append("CURRENT_MID_REQUIRED_FOR_LOCAL_SIMULATION")
                elif mid is None:
                    # Signal tres frais + prix leader valide : on rend le mid actionnable
                    # (entree au prix leader ; la degradation de copie reste facturee en cout).
                    mid = reference_price
            if cluster_age_ms > max_signal_age_for_trade_ms:
                extra_refusals.append("STALE_SIGNAL")
            refusal_reasons = tuple(dict.fromkeys([*score.refusal_reasons, *extra_refusals]))
            if refusal_reasons:
                final_decision = "REJECT_NO_TRADE"
                simulated_notional_usdt = 0.0
            opportunities.append(
                FreshOpportunity(
                    coin=coin,
                    direction=direction,
                    decision=final_decision,
                    wallet_count=len(wallets),
                    wallets=wallets,
                    first_seen_ms=first_seen,
                    last_seen_ms=last_seen,
                    age_ms=cluster_age_ms,
                    total_notional_usdc=round(total_notional, 6),
                    leader_reference_price=round(reference_price, 8),
                    current_mid=round(mid, 8) if mid is not None else None,
                    current_mid_source=mid_source,
                    average_leader_score=round(average_score, 6),
                    expected_edge_bps=round(expected_edge, 6),
                    edge_remaining_bps=score.edge_remaining_bps,
                    copy_degradation_bps=score.copy_degradation_bps,
                    opportunity_score=score.opportunity_score,
                    risk_score=score.risk_score,
                    simulated_notional_usdt=simulated_notional_usdt,
                    refusal_reasons=refusal_reasons,
                    warnings=tuple(warnings),
                )
            )

    opportunities = _dedupe_and_rank(opportunities, max_per_coin=max_per_coin)[: max(1, int(max_opportunities))]
    for opportunity in opportunities:
        for reason in opportunity.refusal_reasons:
            _count(rejection_counts, reason)
    accepted = sum(1 for item in opportunities if item.decision == "ACCEPT_LOCAL_SIMULATION")
    rejected = sum(1 for item in opportunities if item.decision != "ACCEPT_LOCAL_SIMULATION")
    return FreshOpportunityReport(
        opportunities=tuple(opportunities),
        deltas_seen=len(deltas),
        entry_deltas_seen=len(entry_rows),
        groups_seen=len(opportunities),
        accepted_for_simulation=accepted,
        rejected=rejected,
        rejection_reasons=tuple(sorted(rejection_counts.items(), key=lambda item: item[1], reverse=True)),
    )


def format_fresh_opportunity_report(report: FreshOpportunityReport) -> str:
    lines = [
        "opportunity_report=research_only",
        f"deltas_seen={report.deltas_seen}",
        f"entry_deltas_seen={report.entry_deltas_seen}",
        f"groups_seen={report.groups_seen}",
        f"accepted_for_virtual_simulation={report.accepted_for_simulation}",
        f"rejected={report.rejected}",
        "engine=edge_remaining_bps + freshness + liquidity + copy_degradation",
        "real_orders_created=0",
        "simulation_positions_are_virtual=true",
        "message=Fresh same-coin/same-direction clusters are ranked, then edge/cost/risk gates decide.",
    ]
    if report.opportunities:
        lines.append("opportunities:")
        for item in report.opportunities:
            reasons = ",".join(item.refusal_reasons) if item.refusal_reasons else "none"
            warnings = ",".join(item.warnings) if item.warnings else "none"
            lines.append(
                "- "
                f"{item.coin} {item.direction} decision={item.decision} "
                f"wallets={item.wallet_count} age_ms={item.age_ms} "
                f"edge={_fmt(item.edge_remaining_bps)}bps score={item.opportunity_score:.2f} "
                f"notional_virtual={item.simulated_notional_usdt:.2f} "
                f"degradation={item.copy_degradation_bps:.2f}bps reasons={reasons} warnings={warnings}"
            )
    else:
        lines.append("opportunities: none")
    if report.rejection_reasons:
        lines.append("rejection_reasons:")
        lines.extend(f"- {reason}: {count}" for reason, count in report.rejection_reasons[:20])
    return "\n".join(lines)


def _dedupe_and_rank(opportunities: list[FreshOpportunity], *, max_per_coin: int = 3) -> list[FreshOpportunity]:
    ordered = sorted(
        opportunities,
        key=lambda item: (
            item.decision == "ACCEPT_LOCAL_SIMULATION",
            item.opportunity_score,
            item.wallet_count,
            -item.age_ms,
        ),
        reverse=True,
    )
    seen: set[tuple[str, str, tuple[str, ...]]] = set()
    per_coin: dict[str, int] = {}
    kept: list[FreshOpportunity] = []
    for item in ordered:
        key = (item.coin, item.direction, item.wallets)
        if key in seen:
            continue
        if _is_redundant_overlap(item, kept):
            continue
        coin_count = per_coin.get(item.coin, 0)
        if coin_count >= max(1, int(max_per_coin)):
            continue
        seen.add(key)
        per_coin[item.coin] = coin_count + 1
        kept.append(item)
    return kept


def _is_redundant_overlap(item: FreshOpportunity, kept: list[FreshOpportunity]) -> bool:
    item_wallets = set(item.wallets)
    for existing in kept:
        if existing.coin != item.coin or existing.direction != item.direction:
            continue
        if item.last_seen_ms < existing.first_seen_ms or existing.last_seen_ms < item.first_seen_ms:
            continue
        existing_wallets = set(existing.wallets)
        if item_wallets and item_wallets.issubset(existing_wallets):
            return True
    return False


def _expected_edge_bps(
    *,
    average_leader_score: float,
    wallet_count: int,
    total_notional_usdc: float,
    span_ms: int,
    consensus_window_ms: int,
) -> float:
    tightness = max(0.0, 1.0 - span_ms / max(1, consensus_window_ms))
    score_component = max(0.0, min(30.0, (average_leader_score - 50.0) * 0.55))
    consensus_component = min(28.0, max(0, wallet_count - 1) * 9.0)
    notional_component = min(16.0, total_notional_usdc / 25_000.0)
    tight_component = tightness * 10.0
    return round(14.0 + score_component + consensus_component + notional_component + tight_component, 6)


def _leader_consistency_factor(average_score: float) -> float:
    return round(max(0.55, min(1.18, average_score / 85.0)), 6)


def _liquidity_score_from_notional(total_notional_usdc: float, wallet_count: int) -> float:
    return round(max(0.2, min(1.0, 0.35 + wallet_count * 0.08 + total_notional_usdc / 250_000.0)), 6)


def _coin_direction(row: PositionDeltaModel) -> tuple[str, str]:
    return str(row.coin or "").upper(), str(copy_delta_direction(row, copy_delta_action(row)) or "UNKNOWN")


def _leader_price(row: PositionDeltaModel) -> float:
    return float(row.price or 0.0)


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _count(target: dict[str, int], key: str) -> None:
    target[key] = target.get(key, 0) + 1


def _fmt(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"
