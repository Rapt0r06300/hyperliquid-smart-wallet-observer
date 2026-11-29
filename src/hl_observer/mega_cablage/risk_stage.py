"""[CABLAGE étage E] RISK STAGE : dernier filtre AVANT le PaperEngine. Un candidat canonique ne devient un fill
que s'il passe les VRAIS garde-fous pretrade :
  - risk_gates.quote_quantity_pretrade : le VRAI notional (USD) ≤ plafond (jamais confondre base/quote) ;
  - risk_gates.account_equity_max_drawdown : compte HALTED si l'equity a chuté au-delà du seuil (cooldown) ;
  - risk_gates.low_profit_module_lock : coin/module en cooldown faible-profit → refusé.
Toute garde qui bloque → autorise=False + raison (aucun ordre). Fail-closed : gate optionnelle absente = ignorée,
mais présente et bloquante = refus. 0 réseau, 0 ordre réel.
"""
from __future__ import annotations

import math
from typing import Any

from hl_observer.contrat_paper import MAX_GROSS_EXPOSURE_USD
from hl_observer.risk_gates.quote_quantity_pretrade import valider as valider_notional


def filtrer_risque(candidat: dict[str, Any] | None, *, notional_max: float, coin: Any, now_ms: Any,
                   drawdown_gate: Any = None, verrou: Any = None, equity: Any = None,
                   existing_gross_exposure_usd: float,
                   available_capital_usd: float,
                   cost_reserve_bps: float, is_reduction: bool = False,
                   reducible_notional_usd: float = 0.0) -> dict[str, Any]:
    """candidat = sortie de creer_candidat. Ordre des gardes : candidat valide → drawdown → verrou module →
    plafond notional. Retourne {autorise, raison, notional?, detail?}."""
    if not candidat or not candidat.get("valide"):
        return {"autorise": False, "raison": "CANDIDAT_INVALIDE"}
    try:
        plafond = float(notional_max)
    except (TypeError, ValueError):
        return {"autorise": False, "raison": "CAPITAL_PAPER_CONTRACT_INVALID"}
    if not math.isfinite(plafond) or not 0 < plafond <= MAX_GROSS_EXPOSURE_USD:
        return {"autorise": False, "raison": "CAPITAL_PAPER_CONTRACT_INVALID"}
    if drawdown_gate is not None and equity is not None:
        dd = drawdown_gate.evaluer(equity, now_ms=now_ms)
        if dd.get("etat") == "HALTED":
            return {"autorise": False, "raison": "MAX_DRAWDOWN_HALTED", "detail": dd}
    if verrou is not None:
        vv = verrou.est_verrouille(coin, now_ms)
        if vv.get("verrouille"):
            return {"autorise": False, "raison": "MODULE_VERROUILLE", "detail": vv}
    notional = candidat.get("notional")
    vn = valider_notional(notional, unite="QUOTE", notional_max=plafond)
    if not vn.get("ok"):
        return {"autorise": False, "raison": vn.get("raison"), "notional": notional}
    try:
        gross = float(existing_gross_exposure_usd)
        available = float(available_capital_usd)
        cost_bps = float(cost_reserve_bps)
    except (TypeError, ValueError):
        return {"autorise": False, "raison": "CAPITAL_PAPER_CONTRACT_INVALID"}
    if (any(not math.isfinite(value) for value in (gross, available, cost_bps))
            or gross < 0 or gross > MAX_GROSS_EXPOSURE_USD
            or available < 0 or available > MAX_GROSS_EXPOSURE_USD or cost_bps < 0):
        return {"autorise": False, "raison": "CAPITAL_PAPER_CONTRACT_INVALID"}
    reserve = float(notional) * cost_bps / 10_000.0
    if is_reduction:
        try:
            reducible = float(reducible_notional_usd)
        except (TypeError, ValueError):
            return {"autorise": False, "raison": "CAPITAL_PAPER_CONTRACT_INVALID"}
        if not math.isfinite(reducible) or reducible < 0:
            return {"autorise": False, "raison": "CAPITAL_PAPER_CONTRACT_INVALID"}
        if float(notional) > reducible + 1e-9 or reserve > available + 1e-9:
            return {"autorise": False, "raison": "CAPITAL_PAPER_INSUFFISANT",
                    "notional": notional, "exposition_reductible": reducible,
                    "capital_disponible": available, "reserve_couts": reserve}
    else:
        remaining_gross = max(0.0, min(plafond, MAX_GROSS_EXPOSURE_USD) - gross)
        if float(notional) > remaining_gross + 1e-9 or float(notional) + reserve > available + 1e-9:
            return {"autorise": False, "raison": "CAPITAL_PAPER_INSUFFISANT",
                    "notional": notional, "exposition_existante": gross,
                    "capital_disponible": available, "reserve_couts": reserve}
    return {"autorise": True, "raison": "OK", "notional": notional}


__all__ = ["filtrer_risque"]
