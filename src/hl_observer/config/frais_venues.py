"""§11.2 — SOURCE UNIQUE des frais taker par venue. Aucun hardcode concurrent dans le cross-venue.

Les modules cross-venue portaient chacun leur propre défaut de frais (3.5, 4.5, 6.0…), qui pouvaient
diverger — donc un PnL net incohérent selon le module. Ici UNE seule autorité, surchargée par
l'environnement `HYPERSMART_FEE_<VENUE>_BPS`. Les défauts sont conservateurs et à caler sur le tier
RÉEL du compte ; l'important est qu'il n'existe qu'une source. Pur, 0 réseau, 0 ordre réel.
"""
from __future__ import annotations

import math
import os

from hl_observer.economics.assumptions import (
    AssumptionClassification,
    EconomicAssumption,
    EconomicConfigError,
    EconomicRunMode,
    is_certifiable_mode,
    make_assumption,
)

#: Défauts taker (bps). À ajuster au tier réel via env ; NE PAS redéfinir ailleurs.
DEFAUTS_TAKER_BPS: dict[str, float] = {
    "HYPERLIQUID": 4.5,
    "BINANCE": 5.0,
    "BYBIT": 5.5,
    "OKX": 5.0,
    "GATE": 5.0,
    "BITGET": 6.0,
}

#: Défauts maker (bps). Même règle de provenance que les frais taker.
DEFAUTS_MAKER_BPS: dict[str, float] = {
    "HYPERLIQUID": 1.5,
    "BINANCE": 2.0,
    "BYBIT": 2.0,
    "OKX": 2.0,
    "GATE": 2.0,
    "BITGET": 2.0,
}

_ALIAS = {
    "HL": "HYPERLIQUID", "HYPERLIQUID": "HYPERLIQUID", "HYPER": "HYPERLIQUID",
    "BIN": "BINANCE", "BINANCE": "BINANCE",
    "BYBIT": "BYBIT",
    "OKX": "OKX",
    "GATE": "GATE", "GATEIO": "GATE", "GATE.IO": "GATE",
    "BITGET": "BITGET",
}

_SOURCE_REF = {
    "HYPERLIQUID": (
        "https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees.md"
        "#perps-fee-tiers"
    ),
    "BINANCE": (
        "https://www.binance.com/en-AU/support/faq/detail/360033544231"
        "#regular-user-usds-m-taker-read-2026-09-09"
    ),
    "BYBIT": (
        "https://www.bybit.com/en/help-center/article/Trading-Fee-Structure"
        "#vip0-perpetual-futures-read-2026-10-01"
    ),
    "OKX": (
        "https://www.okx.com/help/how-to-calculate-the-contract-transaction-fee"
        "#lv1-futures-read-2026-10-01"
    ),
    "GATE": (
        "https://www.gate.com/announcements/article/101365"
        "#vip0-usdtm-effective-2026-09-01"
    ),
    "BITGET": (
        "https://www.bitget.com/support/articles/12560603892733"
        "#standard-futures-published-2026-08-20"
    ),
}

_MAKER_SOURCE_REF = {
    "HYPERLIQUID": (
        "https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees"
        "#perps-tier-0-maker-read-2026-09-09"
    ),
    "BINANCE": (
        "https://www.binance.com/en-AU/support/faq/detail/360033544231"
        "#regular-user-usds-m-maker-read-2026-09-09"
    ),
    "BYBIT": (
        "https://www.bybit.com/en/help-center/article/Trading-Fee-Structure"
        "#vip0-perpetual-futures-maker-read-2026-10-01"
    ),
    "OKX": (
        "https://www.okx.com/help/how-to-calculate-the-contract-transaction-fee"
        "#lv1-futures-maker-read-2026-10-01"
    ),
    "GATE": (
        "https://www.gate.com/announcements/article/101365"
        "#vip0-usdtm-maker-effective-2026-09-01"
    ),
    "BITGET": (
        "https://www.bitget.com/support/articles/12560603892733"
        "#standard-futures-maker-published-2026-08-20"
    ),
}

# The external fee page was read on the date encoded in ``_SOURCE_TEMPORAL``.
# A certifiable run must stop treating that observation as fresh after the
# explicit review deadline. Internal project constants remain bound to their
# source hash and therefore do not need a wall-clock expiry.
_SOURCE_TEMPORAL = {
    "HYPERLIQUID": {
        "observed_at": "2026-11-28T00:31:22Z",
        "revalidate_after": "2027-02-26T00:31:22Z",
    },
    "BINANCE": {
        "observed_at": "2026-09-09T00:00:00Z",
        "revalidate_after": "2026-12-09T00:00:00Z",
    },
    "BYBIT": {
        "observed_at": "2026-10-01T00:00:00Z",
        "revalidate_after": "2027-01-01T00:00:00Z",
    },
    "OKX": {
        "observed_at": "2026-10-01T00:00:00Z",
        "revalidate_after": "2027-01-01T00:00:00Z",
    },
    "GATE": {
        "observed_at": "2026-09-01T00:00:00Z",
        "revalidate_after": "2026-12-01T00:00:00Z",
    },
    "BITGET": {
        "observed_at": "2026-08-20T00:00:00Z",
        "revalidate_after": "2026-11-20T00:00:00Z",
    },
}


def _fallback_assumption(
    *,
    venue: str,
    value: float,
    reason: str,
    certification_eligible: bool,
    source_ref: str,
) -> EconomicAssumption:
    temporal = _SOURCE_TEMPORAL.get(venue, {})
    return make_assumption(
        assumption_id=f"fee.taker.{venue.lower()}.bps",
        name=f"Frais taker {venue} par fill",
        value=float(value),
        unit="bps_per_fill",
        family_scope=("COPY_VAULT", "LEAD_LAG", "CROSS_VENUE"),
        classification=AssumptionClassification.CONSERVATIVE_DEFAULT,
        source_ref=source_ref,
        observed_at=temporal.get("observed_at"),
        effective_from=temporal.get("effective_from"),
        revalidate_after=temporal.get("revalidate_after"),
        fallback_reason=reason,
        certification_eligible=certification_eligible,
        owner="HyperSmart/economic-config",
    )


def hypothese_frais_taker(
    venue: object,
    *,
    defaut: float | None = None,
    mode: EconomicRunMode | str = EconomicRunMode.EXPLORATORY,
    fallback: EconomicAssumption | None = None,
) -> EconomicAssumption:
    """Resolve a taker fee together with its certification provenance.

    Exploratory callers retain the historical conservative fallback. Certifiable,
    OOS, forward and promotion callers fail closed on an explicit malformed
    override or on an unknown venue without a predeclared typed fallback.
    """

    certifiable = is_certifiable_mode(mode)
    v = _ALIAS.get(str(venue or "").strip().upper())
    if v is None:
        if fallback is not None:
            if (
                fallback.classification is not AssumptionClassification.CONSERVATIVE_DEFAULT
                or fallback.unit != "bps_per_fill"
                or not fallback.certification_eligible
            ):
                raise EconomicConfigError(
                    "fallback de frais inconnu non predeclare ou non certifiable",
                    field=str(venue),
                )
            return fallback
        if certifiable:
            raise EconomicConfigError(
                f"venue de frais inconnue sans fallback type: {venue!r}",
                field=str(venue),
            )
        value = float(defaut) if defaut is not None else max(DEFAUTS_TAKER_BPS.values())
        return _fallback_assumption(
            venue="UNKNOWN",
            value=value,
            reason=f"UNKNOWN_VENUE:{venue!r}",
            certification_eligible=False,
            source_ref="exploratory:unknown-venue-conservative-maximum",
        )

    env_key = f"HYPERSMART_FEE_{v}_BPS"
    raw = os.environ.get(env_key)
    if raw is not None:
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError) as exc:
            if certifiable:
                raise EconomicConfigError(
                    f"{env_key} invalide: {raw!r}",
                    field=env_key,
                ) from exc
            return _fallback_assumption(
                venue=v,
                value=DEFAUTS_TAKER_BPS[v],
                reason=f"INVALID_EXPLICIT_OVERRIDE:{env_key}",
                certification_eligible=False,
                source_ref=_SOURCE_REF[v],
            )
        if not math.isfinite(value) or value < 0.0:
            if certifiable:
                raise EconomicConfigError(
                    f"{env_key} doit etre un nombre fini positif ou nul",
                    field=env_key,
                )
            return _fallback_assumption(
                venue=v,
                value=DEFAUTS_TAKER_BPS[v],
                reason=f"INVALID_EXPLICIT_OVERRIDE:{env_key}",
                certification_eligible=False,
                source_ref=_SOURCE_REF[v],
            )
        return make_assumption(
            assumption_id=f"fee.taker.{v.lower()}.bps",
            name=f"Frais taker {v} par fill",
            value=value,
            unit="bps_per_fill",
            family_scope=("COPY_VAULT", "LEAD_LAG", "CROSS_VENUE"),
            classification=AssumptionClassification.CONFIGURED,
            source_ref=f"env:{env_key}",
            effective_from="run_bootstrap",
            owner="HyperSmart/operator-config",
            certification_eligible=True,
        )

    fallback_reason = (
        "BASE_PERPS_TIER_ZERO_TAKER_RATE_NO_ACCOUNT_SPECIFIC_DISCOUNT_ASSUMED"
        if v == "HYPERLIQUID"
        else "NO_EXPLICIT_OVERRIDE_USE_PREDECLARED_DEFAULT"
    )
    return _fallback_assumption(
        venue=v,
        value=DEFAUTS_TAKER_BPS[v],
        reason=fallback_reason,
        certification_eligible=True,
        source_ref=_SOURCE_REF[v],
    )


def hypothese_frais_maker(
    venue: object,
    *,
    mode: EconomicRunMode | str = EconomicRunMode.EXPLORATORY,
) -> EconomicAssumption:
    """Resolve a maker fee with explicit, certifiable provenance."""

    certifiable = is_certifiable_mode(mode)
    v = _ALIAS.get(str(venue or "").strip().upper())
    if v not in DEFAUTS_MAKER_BPS:
        if certifiable:
            raise EconomicConfigError(
                f"venue de frais maker inconnue: {venue!r}",
                field=str(venue),
            )
        v = "HYPERLIQUID"
        eligible = False
        reason = f"UNKNOWN_MAKER_VENUE:{venue!r}"
    else:
        eligible = True
        reason = "NO_EXPLICIT_OVERRIDE_USE_PREDECLARED_DEFAULT"

    env_key = f"HYPERSMART_FEE_{v}_MAKER_BPS"
    raw = os.environ.get(env_key)
    if raw is not None:
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError) as exc:
            if certifiable:
                raise EconomicConfigError(
                    f"{env_key} invalide: {raw!r}", field=env_key
                ) from exc
            value = DEFAUTS_MAKER_BPS[v]
            eligible = False
            reason = f"INVALID_EXPLICIT_OVERRIDE:{env_key}"
        else:
            if not math.isfinite(value) or value < 0.0:
                if certifiable:
                    raise EconomicConfigError(
                        f"{env_key} doit etre un nombre fini positif ou nul",
                        field=env_key,
                    )
                value = DEFAUTS_MAKER_BPS[v]
                eligible = False
                reason = f"INVALID_EXPLICIT_OVERRIDE:{env_key}"
            else:
                return make_assumption(
                    assumption_id=f"fee.maker.{v.lower()}.bps",
                    name=f"Frais maker {v} par fill",
                    value=value,
                    unit="bps_per_fill",
                    family_scope=("LEAD_LAG", "CROSS_VENUE"),
                    classification=AssumptionClassification.CONFIGURED,
                    source_ref=f"env:{env_key}",
                    effective_from="run_bootstrap",
                    owner="HyperSmart/operator-config",
                    certification_eligible=True,
                )
    else:
        value = DEFAUTS_MAKER_BPS[v]

    temporal = _SOURCE_TEMPORAL.get(v, {})
    return make_assumption(
        assumption_id=f"fee.maker.{v.lower()}.bps",
        name=f"Frais maker {v} par fill",
        value=float(value),
        unit="bps_per_fill",
        family_scope=("LEAD_LAG", "CROSS_VENUE"),
        classification=AssumptionClassification.CONSERVATIVE_DEFAULT,
        source_ref=_MAKER_SOURCE_REF[v],
        observed_at=temporal.get("observed_at"),
        revalidate_after=temporal.get("revalidate_after"),
        fallback_reason=reason,
        certification_eligible=eligible,
        owner="HyperSmart/economic-config",
    )


def frais_maker_bps(
    venue: object,
    *,
    mode: EconomicRunMode | str = EconomicRunMode.EXPLORATORY,
) -> float:
    """Frais maker (bps) de la venue depuis la source unique et versionnée."""
    return float(hypothese_frais_maker(venue, mode=mode).value)


def frais_taker_bps(
    venue: object,
    *,
    defaut: float | None = None,
    mode: EconomicRunMode | str = EconomicRunMode.EXPLORATORY,
    fallback: EconomicAssumption | None = None,
) -> float:
    """Frais taker (bps) de la venue, depuis l'unique source. Env `HYPERSMART_FEE_<VENUE>_BPS` prioritaire."""
    return float(
        hypothese_frais_taker(
            venue,
            defaut=defaut,
            mode=mode,
            fallback=fallback,
        ).value
    )


__all__ = [
    "DEFAUTS_MAKER_BPS",
    "DEFAUTS_TAKER_BPS",
    "frais_maker_bps",
    "frais_taker_bps",
    "hypothese_frais_maker",
    "hypothese_frais_taker",
]
