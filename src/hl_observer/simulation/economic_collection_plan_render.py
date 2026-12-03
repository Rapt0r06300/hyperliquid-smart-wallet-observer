"""Human-readable rendering for the canonical economic collection plan."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any


def render_collection_plan(plan: Mapping[str, Any]) -> str:
    lines = [
        "# Reprise des campagnes economiques",
        "",
        f"- Preuve economique de la campagne courante complete : **{plan.get('current_campaign_proof_complete')}**",
        f"- Logiciels de preuve prets : **{plan.get('all_software_pipelines_ready')}**",
        "- Seules des donnees futures manquent : "
        f"**{plan.get('safe_to_claim_future_data_required_only')}**",
        "- Mode : PAPER / READ-ONLY ; execution reelle : false",
        f"- Surface de collecte : **{plan.get('collection_surface')}**",
        f"- Observateur paper actif : **{plan.get('paper_observer_active')}**",
        f"- Simulation de revenus cloud : **{plan.get('cloud_revenue_simulation')}**",
        "",
    ]
    for row in plan.get("families") or []:
        progress = row.get("progress") or {}
        lines.extend(
            [
                f"## {row.get('family')}",
                "",
                f"- Verdict objectif : **{row.get('objective_status')}**",
                f"- Etat de preuve : **{row.get('evidence_state')}**",
                f"- Pipeline logiciel pret : **{row.get('software_pipeline_ready')}**",
                f"- Donnees futures uniquement : **{row.get('future_data_required_only')}**",
                f"- Collecte encore actionnable : **{row.get('collection_actionable')}**",
                f"- Action methodologique : **{row.get('methodology_action')}**",
                f"- Progression : `{json.dumps(progress, ensure_ascii=False, sort_keys=True)}`",
                "- Manque exact : " + "; ".join(row.get("exact_missing_evidence") or []),
                f"- Condition de relance : {row.get('rerun_condition')}",
                "",
            ]
        )
    lines.extend(
        [
            "## Collecte",
            "",
            "Collecteurs requis : " + ", ".join(plan.get("required_collectors") or []),
            "",
            "Commande : `" + str(plan.get("rerun_command")) + "`",
            "",
        ]
    )
    return "\n".join(lines)
