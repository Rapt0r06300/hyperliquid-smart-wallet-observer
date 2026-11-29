"""Tick EXPLORATORY_PAPER (--une-fois, pour boucle_collecteur) — cohorte d'apprentissage isolée.

Ouvre de vraies positions PAPER sur les mouvements LIVE des vaults retenus, gatées par un edge
PRÉLIMINAIRE positif (copy_prelim_edge.json), L2 <1 s, VWAP, coûts complets, sortie définie (leader/
stop/horizon). Budget PAPER de 100 USD, levier x1, exposition brute plafonnée à 100 USD. Gaté par HYPERSMART_EXPLORATORY_PAPER=1.
PAPER-only : aucun ordre réel, aucune signature. Aucun signal synthétique, aucun trade forcé."""
from __future__ import annotations

import argparse
import json
import math
import os

from hl_observer.experimental.exploratoire import tick


def _format_metric(value: object, *, suffix: str = "") -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)):
        return f"{float(value):.2f}{suffix}"
    return "INCONNUE"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Tick EXPLORATORY_PAPER (paper-only).")
    p.add_argument("--root", default=".")
    p.add_argument("--une-fois", action="store_true")
    a = p.parse_args(argv)
    if os.environ.get("HYPERSMART_EXPLORATORY_PAPER", "0") != "1":
        print("[exploratoire] DESACTIVE (HYPERSMART_EXPLORATORY_PAPER != 1)", flush=True)
        return 0
    r = tick(a.root)
    st = r["statut"]
    tick_status = st.get("tick_status")
    if tick_status:
        print(
            f"[exploratoire] BLOQUÉ ({tick_status}) ; budget={_format_metric(st.get('budget_total_usd'), suffix='$')} ; "
            f"refus={json.dumps(r.get('refus_par_motif', {}), ensure_ascii=False)}",
            flush=True,
        )
        return 2
    print(
        f"[exploratoire] ouvertures={len(r.get('ouvertures') or [])} "
        f"fermetures={len(r.get('fermetures') or [])} positions={st.get('positions_ouvertes', 'INCONNUE')} "
        f"equity={_format_metric(st.get('equity_usd'), suffix='$')} "
        f"ROI={_format_metric(st.get('roi_cumulatif_pct'), suffix='%')} "
        f"coins_prelim+={st.get('n_coins_prelim_positifs', 'INCONNUE')} "
        f"refus={json.dumps(r.get('refus_par_motif', {}), ensure_ascii=False)}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
