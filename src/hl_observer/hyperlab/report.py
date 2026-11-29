"""[Bloc 56 / AUD-101,144] Rapport SIMPLE pour Flo : positions, PnL net, couts, drawdown, blocages
nommes, prochaine action. Honnete : les blocages ne sont jamais masques. deterministe."""
from __future__ import annotations

from collections.abc import Sequence


def _drawdown(equity_series: Sequence[float]) -> float:
    peak = float("-inf")
    dd = 0.0
    for v in equity_series:
        peak = max(peak, v)
        dd = min(dd, v - peak)
    return dd


def rapport_simple(moteur, *, blocages, prochaine_action: str,
                   equity_series: Sequence[float] | None = None, marks: dict | None = None) -> dict:
    eq = moteur.equity(marks or {})
    positions = [{"venue": v, "symbole": s, "notionnel_net_usd": round(n, 4)}
                 for (v, s), n in sorted(moteur._expo_par_cle.items()) if abs(n) > 1e-9]
    pnl = None if eq["equity"] is None else round(eq["equity"] - eq["capital"], 6)
    return {"status": eq["status"], "positions": positions,
            "pnl_net_usd": pnl,
            "couts_usd": round(eq["couts"], 6),
            "frais_usd": round(eq["frais"], 6),
            "slippage_estime_usd": round(eq["slippage_estime"], 6),
            "drawdown_usd": round(_drawdown(equity_series), 6) if equity_series else 0.0,
            "equity_usd": None if eq["equity"] is None else round(eq["equity"], 6),
            "expo_brute_usd": round(eq["expo_brute"], 4),
            "enveloppe_usd": moteur.enveloppe_usd,
            "blocages": list(blocages),
            "prochaine_action": prochaine_action}
