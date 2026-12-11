"""Serialization fields for realized or estimate-only funding diagnostics."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hl_observer.economics.numeric import decimal_sum, decimal_value


def champs_de_portage(net: float, portage: Mapping[str, Any] | None) -> dict[str, Any]:
    """
    Return separate fields for settled carry or an explicitly labelled diagnostic estimate.

    The execution net is never rewritten. For ESTIMATED funding, certified carry and
    net-after-carry remain null; only estimate-specific fields are populated.
    """
    if portage is None:
        return {
            "carry_pnl_usd": 0.0,
            "carry_status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED",
            "carry_provenance": None,
            "settlement_crossing_count": 0,
            "carry_pnl_usd_exact_decimal": "0",
            "net_after_carry_usd": net,
            "net_after_carry_usd_exact_decimal": (
                format(decimal_value(net), "f") if decimal_value(net) is not None else None
            ),
        }
    if portage.get("status") == "ESTIMATED":
        estimate = float(portage["estimated_carry_pnl_usd"])
        return {
            "carry_pnl_usd": None,
            "carry_status": "ESTIMATED",
            "carry_provenance": portage.get("provenance"),
            "settlement_crossing_count": int(portage["settlement_crossing_count"]),
            "settlement_valuation_basis": "ENTRY_NOTIONAL_RATE_PROXY",
            "net_after_carry_usd": None,
            "estimated_carry_pnl_usd": estimate,
            "net_after_carry_estimate_usd": net + estimate,
        }
    carry = float(portage["carry_pnl_usd"])
    carry_exact = decimal_value(portage.get("carry_pnl_usd_exact_decimal"))
    if carry_exact is None:
        carry_exact = decimal_value(carry)
    net_exact = decimal_value(net)
    after_exact = (
        decimal_sum((net_exact, carry_exact))
        if net_exact is not None and carry_exact is not None
        else None
    )
    return {
        "carry_pnl_usd": carry,
        "carry_pnl_usd_exact_decimal": format(carry_exact, "f") if carry_exact is not None else None,
        "carry_status": str(portage["status"]),
        "carry_provenance": portage.get("provenance"),
        "settlement_crossing_count": int(portage["settlement_crossing_count"]),
        "net_after_carry_usd": net + carry,
        "net_after_carry_usd_exact_decimal": format(after_exact, "f") if after_exact is not None else None,
    }
