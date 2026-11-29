"""V9 — Pipeline copy-trade paper END-TO-END (colonne vertébrale exécutable).

Chaîne, sur un flux de fills de leaders, toute la logique V9 :
  fill -> porte d'admission (fill_admission) -> gate edge net / liquidité / fraîcheur
       -> OUVERTURE paper (au prix marché RÉEL fourni) ; ou FERMETURE paper + PnL réalisé
  -> equity (réalisé + latent) + ledger de décisions + verdict OFFRE/GATES.

100 % pur et déterministe : aucun réseau, aucune donnée inventée. Les prix marché sont
FOURNIS par l'appelant (réels Hyperliquid) ; si un prix manque -> NO_TRADE (jamais 0 inventé).
read-only / paper-only / execution="forbidden". Ce n'est pas un ordre, pas une promesse de gain.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256

from hl_observer.contrat_paper import MAX_GROSS_EXPOSURE_USD, PAPER_EQUITY_USD, PAPER_LEVERAGE
from hl_observer.instrument_identity import preserve_native_instrument_symbol
from hl_observer.signals.entry_supply_diagnostics import (
    CycleEvent,
    EntrySupplyReport,
    build_entry_supply_report,
)
from hl_observer.signals.fill_admission import (
    KIND_ENTRY,
    KIND_EXIT,
    KIND_SKIP,
    FillAdmission,
    FillAdmissionConfig,
    admit_live_fill,
    fill_identity,
)

ENTRY_ACTIONS = {"OPEN_LONG", "OPEN_SHORT", "ADD", "INCREASE"}


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _finite_float(value: object, *, minimum: float | None = None) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not parsed.is_finite():
        return None
    result = float(parsed)
    if not math.isfinite(result) or (minimum is not None and result < minimum):
        return None
    return result


def _exact_positive_int(value: object) -> int | None:
    parsed = _finite_float(value)
    if parsed is None or parsed <= 0 or not parsed.is_integer():
        return None
    return int(parsed)


@dataclass(frozen=True, slots=True)
class V9PipelineConfig:
    starting_equity_usdt: float = PAPER_EQUITY_USD
    max_position_notional_usdt: float = 50.0
    max_total_exposure_usdt: float = 100.0
    min_entry_notional_usdt: float = 5.0
    min_edge_bps: float = 10.0
    single_wallet_min_edge_bps: float = 15.0
    min_liquidity_score: float = 0.3
    max_signal_age_ms: int = 30_000
    hard_backfill_age_ms: int = 60_000
    fee_bps: float = 2.5
    # Cost inputs are configured estimates (not observed L2 fills); V9 output is exploratory.
    spread_bps: float = 3.0
    slippage_bps: float = 1.5
    single_wallet_penalty_bps: float = 1.0
    default_reduce_fraction: float = 0.5
    min_remaining_notional_usdt: float = 5.0
    allow_add_as_entry: bool = True
    allow_exotic_markets: bool = False
    read_only: bool = True
    execution: str = "forbidden"


@dataclass(slots=True)
class PaperPosition:
    coin: str
    side: str            # LONG | SHORT
    notional_usdt: float
    entry_price: float
    wallet: str
    opened_ts_ms: int


@dataclass(slots=True)
class V9SessionResult:
    starting_equity_usdt: float
    realized_pnl_usdt: float
    unrealized_pnl_usdt: float  # mark-to-market net of estimated costs to liquidate open positions
    equity_usdt: float
    entries_opened: int
    exits_closed: int
    reduces_applied: int
    open_positions: dict[str, PaperPosition]
    decisions: list[dict]
    supply_report: EntrySupplyReport
    read_only: bool = True
    execution: str = "forbidden"


def _position_key(wallet: str, coin: str, side: str) -> str:
    return f"{str(wallet).lower()}|{preserve_native_instrument_symbol(coin)}|{str(side).upper()}"


def _paper_ref(prefix: str, *parts: object) -> str:
    raw = "|".join(str(part) for part in parts)
    return f"{prefix}:" + sha256(raw.encode("utf-8")).hexdigest()[:20]


def _decision(**payload: object) -> dict:
    row = {
        "simulation_only": True,
        "read_only": True,
        "external_action": False,
        "execution": "forbidden",
        "venue_endpoint": None,
        "secret_material_used": False,
    }
    row.update(payload)
    row["evidence_hash"] = "ev:" + sha256(
        json.dumps(row, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:24]
    return row


def _exit_fraction(action: str, fill: dict, cfg: V9PipelineConfig) -> float:
    if action in {"CLOSE_LONG", "CLOSE_SHORT"}:
        return 1.0
    for key in ("reduce_fraction", "close_fraction", "leader_reduce_fraction"):
        if fill.get(key) is not None:
            value = _finite_float(fill[key])
            return _clamp(value, 0.0, 1.0) if value is not None else -1.0
    return _clamp(cfg.default_reduce_fraction, 0.0, 1.0)


def _net_edge_bps(*, leader_edge_bps: float, age_ms: int, consensus_wallets: int, cfg: V9PipelineConfig) -> float:
    freshness = _clamp(1.0 - max(0, age_ms) / max(1, cfg.max_signal_age_ms))
    consensus_factor = _clamp(1.0 + 0.08 * max(0, consensus_wallets - 1), 1.0, 1.25)
    single_wallet_penalty = cfg.single_wallet_penalty_bps if consensus_wallets < 2 else 0.0
    # Both sides pay fees and slippage; the quoted spread is crossed once per round trip.
    costs = 2.0 * cfg.fee_bps + cfg.spread_bps + 2.0 * cfg.slippage_bps + single_wallet_penalty
    return float(leader_edge_bps) * freshness * consensus_factor - costs


def _one_way_execution_cost_bps(cfg: V9PipelineConfig) -> float:
    """Configured per-side fee + half-spread + slippage estimate, in basis points."""
    return cfg.fee_bps + cfg.spread_bps / 2.0 + cfg.slippage_bps


def _signed_pnl_usdt(side: str, notional: float, entry: float, mark: float) -> float:
    if entry <= 0:
        return 0.0
    move = (mark - entry) / entry
    if side.upper() == "SHORT":
        move = -move
    return notional * move


def run_v9_paper_session(
    fills: list[dict],
    *,
    now_ms: int,
    mark_price: dict[str, float] | None = None,
    config: V9PipelineConfig | None = None,
) -> V9SessionResult:
    """Rejoue un flux de fills de leaders en simulation paper end-to-end.

    Chaque `fill` (dict) : wallet, coin, side(LONG/SHORT), action_type, price, size,
    notional_usdc, fill_ts_ms, leader_edge_bps, liquidity_score, leader_score, consensus_wallets.
    `mark_price[coin]` = prix marché RÉEL courant (None si indisponible -> NO_TRADE).
    """
    cfg = config or V9PipelineConfig()
    raw_leverage = os.environ.get("HYPERSMART_SIMULATION_LEVERAGE")
    leverage_violation = False
    if raw_leverage is not None:
        configured_leverage = _finite_float(raw_leverage)
        leverage_violation = configured_leverage != PAPER_LEVERAGE
    configured_equity = _finite_float(cfg.starting_equity_usdt)
    configured_position_cap = _finite_float(cfg.max_position_notional_usdt)
    configured_exposure_cap = _finite_float(cfg.max_total_exposure_usdt)
    minimum_entry_notional = _finite_float(cfg.min_entry_notional_usdt, minimum=0.0)
    capital_violation = (
        configured_equity is None
        or not math.isclose(configured_equity, PAPER_EQUITY_USD, rel_tol=0.0, abs_tol=1e-9)
    )
    risk_cap_violation = (
        configured_position_cap is None
        or configured_position_cap <= 0.0
        or configured_exposure_cap is None
        or configured_exposure_cap <= 0.0
        or minimum_entry_notional is None
        or minimum_entry_notional <= 0.0
    )
    cost_model_violation = any(
        _finite_float(value, minimum=0.0) is None
        for value in (
            cfg.fee_bps,
            cfg.spread_bps,
            cfg.slippage_bps,
            cfg.single_wallet_penalty_bps,
        )
    )
    min_liquidity_threshold = _finite_float(cfg.min_liquidity_score, minimum=0.0)
    risk_model_violation = (
        _finite_float(cfg.min_edge_bps, minimum=0.0) is None
        or _finite_float(cfg.single_wallet_min_edge_bps, minimum=0.0) is None
        or min_liquidity_threshold is None
        or min_liquidity_threshold > 1.0
    )
    execution_contract_violation = cfg.read_only is not True or cfg.execution != "forbidden"
    marks = mark_price or {}
    adm_cfg = FillAdmissionConfig(
        max_signal_age_ms=cfg.max_signal_age_ms,
        hard_backfill_age_ms=cfg.hard_backfill_age_ms,
        allow_add_as_entry=cfg.allow_add_as_entry,
        allow_exotic_markets=cfg.allow_exotic_markets,
    )

    book: dict[str, PaperPosition] = {}
    seen: set[str] = set()
    realized = 0.0
    entries = exits = reduces = 0
    events: list[CycleEvent] = []
    decisions: list[dict] = []

    for f in fills:
        coin = preserve_native_instrument_symbol(f.get("coin"))
        observed_mark = _finite_float(f.get("mark_price"), minimum=0.0)
        if observed_mark is not None and observed_mark > 0.0:
            marks[coin] = observed_mark
        side = str(f.get("side") or "").upper()
        action = str(f.get("action_type") or "").upper()
        wallet = str(f.get("wallet") or "")
        price = _finite_float(f.get("price"), minimum=0.0)
        size = _finite_float(f.get("size"), minimum=0.0)
        fill_ts_ms = _exact_positive_int(f.get("fill_ts_ms"))
        leader_edge_bps = _finite_float(f.get("leader_edge_bps"))
        liquidity_score = _finite_float(f.get("liquidity_score"), minimum=0.0)
        consensus_wallets = _exact_positive_int(f.get("consensus_wallets"))
        if (
            price is None or price <= 0 or size is None or size <= 0 or fill_ts_ms is None
            or leader_edge_bps is None or liquidity_score is None or consensus_wallets is None
        ):
            invalid_admission = FillAdmission(
                admit=False,
                kind=KIND_SKIP,
                reason="INVALID_FILL_MEASUREMENT",
                age_ms=0,
                log_decision=True,
                is_fresh=False,
            )
            events.append(CycleEvent(admission=invalid_admission))
            decisions.append(_decision(
                coin=coin,
                side=side,
                action_type=action,
                wallet=wallet,
                status="REFUSED",
                reason="INVALID_FILL_MEASUREMENT",
                raw_event_hash=_paper_ref(
                    "invalid_fill",
                    json.dumps(f, sort_keys=True, default=str),
                ),
            ))
            continue
        fid = fill_identity(
            wallet_address=wallet, coin=coin, side=side, action_type=action,
            price=price, size=size, ts_ms=fill_ts_ms,
        )
        key = _position_key(wallet, coin, side)
        adm = admit_live_fill(
            action_type=action, coin=coin, fill_ts_ms=fill_ts_ms, now_ms=now_ms,
            already_seen=fid in seen, has_matching_paper_position=key in book,
            leader_price=f.get("price"), config=adm_cfg,
        )
        seen.add(fid)

        if not adm.admit:
            events.append(CycleEvent(admission=adm))
            if adm.log_decision:
                decisions.append(_decision(
                    coin=coin,
                    side=side,
                    action_type=action,
                    wallet=wallet,
                    status="REFUSED",
                    reason=adm.reason,
                    raw_event_hash=fid,
                ))
            continue

        if adm.kind == KIND_ENTRY:
            mark = f.get("mark_price") if f.get("mark_price") is not None else marks.get(coin)
            mark = _finite_float(mark, minimum=0.0)
            if mark is None or mark <= 0:
                events.append(CycleEvent(admission=adm, accepted=False, refusal_reason="PRICE_MISSING"))
                decisions.append(_decision(
                    coin=coin,
                    side=side,
                    action_type=action,
                    wallet=wallet,
                    status="REFUSED",
                    reason="PRICE_MISSING",
                    raw_event_hash=fid,
                ))
                continue
            edge = None if cost_model_violation else _net_edge_bps(
                leader_edge_bps=leader_edge_bps,
                age_ms=adm.age_ms, consensus_wallets=consensus_wallets, cfg=cfg,
            )
            liquidity = liquidity_score
            consensus = consensus_wallets
            min_edge = cfg.single_wallet_min_edge_bps if consensus < 2 else cfg.min_edge_bps
            reason = None
            notional = 0.0
            if execution_contract_violation:
                reason = "PAPER_EXECUTION_CONTRACT_VIOLATION"
            elif leverage_violation:
                reason = "PAPER_LEVERAGE_CONTRACT_VIOLATION"
            elif capital_violation:
                reason = "PAPER_CAPITAL_CONTRACT_VIOLATION"
            elif risk_cap_violation:
                reason = "PAPER_RISK_CAP_UNAVAILABLE"
            elif cost_model_violation:
                reason = "PAPER_COST_MODEL_UNAVAILABLE"
            elif risk_model_violation:
                reason = "PAPER_RISK_MODEL_UNAVAILABLE"
            elif liquidity < cfg.min_liquidity_score:
                reason = "LIQUIDITY_TOO_LOW"
            elif edge is None or not math.isfinite(edge):
                reason = "PAPER_EDGE_UNMEASURABLE"
            elif edge < min_edge:
                reason = "EDGE_REMAINING_TOO_LOW"
            else:
                exposure = sum(p.notional_usdt for p in book.values())
                unrealized = 0.0
                equity_measurable = True
                for open_position in book.values():
                    position_mark = mark if open_position.coin == coin else marks.get(open_position.coin)
                    parsed_mark = _finite_float(position_mark, minimum=0.0)
                    if parsed_mark is None or parsed_mark <= 0.0:
                        equity_measurable = False
                        break
                    unrealized += _signed_pnl_usdt(
                        open_position.side,
                        open_position.notional_usdt,
                        open_position.entry_price,
                        parsed_mark,
                    )
                    unrealized -= (
                        open_position.notional_usdt
                        * _one_way_execution_cost_bps(cfg)
                        / 10_000.0
                    )
                if not equity_measurable:
                    reason = "PAPER_EQUITY_UNMEASURABLE"
                    notional = 0.0
                else:
                    available_equity = min(
                        PAPER_EQUITY_USD,
                        max(0.0, configured_equity + realized + unrealized),
                    )
                    gross_cap = min(
                        MAX_GROSS_EXPOSURE_USD,
                        available_equity,
                        max(0.0, configured_exposure_cap),
                    )
                    remaining_cash = max(0.0, available_equity - exposure)
                    entry_cost_rate = _one_way_execution_cost_bps(cfg) / 10_000.0
                    # Reserve both entry and estimated liquidation costs before sizing.
                    affordable_notional = remaining_cash / (1.0 + 2.0 * entry_cost_rate)
                    position_cap = min(
                        gross_cap,
                        max(0.0, configured_position_cap),
                    )
                    notional = min(
                        position_cap,
                        max(0.0, gross_cap - exposure),
                        affordable_notional,
                    )
                if notional <= 0:
                    reason = reason or "MAX_EXPOSURE_REACHED"
                elif minimum_entry_notional is not None and notional < minimum_entry_notional:
                    reason = "POSITION_SIZE_BELOW_MINIMUM"
                    notional = 0.0
            if reason:
                events.append(CycleEvent(admission=adm, accepted=False, refusal_reason=reason))
                decisions.append(_decision(
                    coin=coin,
                    side=side,
                    action_type=action,
                    wallet=wallet,
                    status="REFUSED",
                    reason=reason,
                    edge_bps=round(edge, 4) if edge is not None and math.isfinite(edge) else None,
                    raw_event_hash=fid,
                ))
                continue
            # OUVERTURE paper au prix marché réel
            existing = book.get(key)
            if existing:
                total_notional = existing.notional_usdt + notional
                avg_entry = (
                    existing.entry_price * existing.notional_usdt + float(mark) * notional
                ) / total_notional
                book[key] = PaperPosition(
                    coin=coin,
                    side=side,
                    notional_usdt=round(total_notional, 8),
                    entry_price=round(avg_entry, 10),
                    wallet=wallet,
                    opened_ts_ms=existing.opened_ts_ms,
                )
                status = "PAPER_INCREASE"
            else:
                book[key] = PaperPosition(
                    coin=coin, side=side, notional_usdt=notional, entry_price=mark,
                    wallet=wallet, opened_ts_ms=fill_ts_ms,
                )
                status = "PAPER_ENTRY"
            entry_cost_bps = _one_way_execution_cost_bps(cfg)
            entry_cost_usdt = notional * entry_cost_bps / 10_000.0
            realized -= entry_cost_usdt
            entries += 1
            events.append(CycleEvent(admission=adm, accepted=True))
            decisions.append(_decision(
                coin=coin,
                side=side,
                action_type=action,
                wallet=wallet,
                status=status,
                paper_ref=_paper_ref(status.lower(), fid, key, mark, notional),
                notional_usdt=round(notional, 4),
                position_notional_usdt=round(book[key].notional_usdt, 4),
                entry_price=float(mark),
                average_entry_price=book[key].entry_price,
                estimated_execution_cost_usdt=round(entry_cost_usdt, 8),
                estimated_execution_cost_bps=round(entry_cost_bps, 6),
                execution_cost_source="CONFIGURED_ESTIMATE",
                edge_bps=round(edge, 4),
                raw_event_hash=fid,
            ))

        elif adm.kind == KIND_EXIT:
            if execution_contract_violation or cost_model_violation:
                reason = (
                    "PAPER_EXECUTION_CONTRACT_VIOLATION"
                    if execution_contract_violation
                    else "PAPER_COST_MODEL_UNAVAILABLE"
                )
                events.append(CycleEvent(admission=adm, accepted=False, refusal_reason=reason))
                decisions.append(_decision(
                    coin=coin,
                    side=side,
                    action_type=action,
                    wallet=wallet,
                    status="REFUSED",
                    reason=reason,
                    raw_event_hash=fid,
                ))
                continue
            pos = book.get(key)
            mark = f.get("mark_price") if f.get("mark_price") is not None else marks.get(coin)
            mark = _finite_float(mark, minimum=0.0)
            if mark is None or mark <= 0:
                events.append(CycleEvent(admission=adm, accepted=False, refusal_reason="PRICE_MISSING_EXIT"))
                decisions.append(_decision(
                    coin=coin,
                    side=side,
                    action_type=action,
                    wallet=wallet,
                    status="REFUSED",
                    reason="PRICE_MISSING_EXIT",
                    raw_event_hash=fid,
                ))
                continue
            if pos:
                fraction = _exit_fraction(action, f, cfg)
                if fraction <= 0:
                    events.append(CycleEvent(admission=adm, accepted=False, refusal_reason="INVALID_REDUCE_FRACTION"))
                    decisions.append(_decision(
                        coin=coin,
                        side=pos.side,
                        action_type=action,
                        wallet=wallet,
                        status="REFUSED",
                        reason="INVALID_REDUCE_FRACTION",
                        raw_event_hash=fid,
                    ))
                    continue
                notional_closed = pos.notional_usdt * fraction
                full_pnl = _signed_pnl_usdt(pos.side, pos.notional_usdt, pos.entry_price, float(mark))
                pnl = full_pnl * fraction
                exit_cost_bps = _one_way_execution_cost_bps(cfg)
                exit_cost_usdt = notional_closed * exit_cost_bps / 10_000.0
                pnl -= exit_cost_usdt
                realized += pnl
                remaining = pos.notional_usdt - notional_closed
                full_close = fraction >= 0.999 or remaining < cfg.min_remaining_notional_usdt
                if full_close:
                    del book[key]
                    exits += 1
                    status = "PAPER_EXIT"
                    remaining = 0.0
                else:
                    book[key] = PaperPosition(
                        coin=pos.coin,
                        side=pos.side,
                        notional_usdt=round(remaining, 8),
                        entry_price=pos.entry_price,
                        wallet=pos.wallet,
                        opened_ts_ms=pos.opened_ts_ms,
                    )
                    reduces += 1
                    status = "PAPER_REDUCE"
                events.append(CycleEvent(admission=adm, accepted=True))
                decisions.append(_decision(
                    coin=coin,
                    side=pos.side,
                    action_type=action,
                    wallet=wallet,
                    status=status,
                    paper_ref=_paper_ref(status.lower(), fid, key, mark, fraction),
                    reduce_fraction=round(fraction, 6),
                    notional_closed_usdt=round(notional_closed, 6),
                    remaining_notional_usdt=round(remaining, 6),
                    realized_pnl_usdt=round(pnl, 6),
                    estimated_execution_cost_usdt=round(exit_cost_usdt, 8),
                    estimated_execution_cost_bps=round(exit_cost_bps, 6),
                    execution_cost_source="CONFIGURED_ESTIMATE",
                    exit_price=float(mark),
                    raw_event_hash=fid,
                ))

    # latent (mark-to-market sur prix réels)
    unrealized = 0.0
    for p in book.values():
        mark = _finite_float(marks.get(p.coin), minimum=0.0)
        if mark is not None and mark > 0:
            exit_cost = p.notional_usdt * _one_way_execution_cost_bps(cfg) / 10_000.0
            unrealized += (
                _signed_pnl_usdt(p.side, p.notional_usdt, p.entry_price, mark)
                - exit_cost
            )

    equity = cfg.starting_equity_usdt + realized + unrealized
    return V9SessionResult(
        starting_equity_usdt=cfg.starting_equity_usdt,
        realized_pnl_usdt=round(realized, 8),
        unrealized_pnl_usdt=round(unrealized, 8),
        equity_usdt=round(equity, 8),
        entries_opened=entries,
        exits_closed=exits,
        reduces_applied=reduces,
        open_positions=book,
        decisions=decisions,
        supply_report=build_entry_supply_report(events),
    )


__all__ = ["V9PipelineConfig", "PaperPosition", "V9SessionResult", "run_v9_paper_session"]
