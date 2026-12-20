"""Contrôle de couverture des résultats du replay Copy-Vault avant publication."""
from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any

from hl_observer.backtesting.copy_vault_evidence import temporal_evidence

# Seuls les refus de capacité du portefeuille sont comptabilisés ici comme résolus.
# Une absence de données à l'entrée peut masquer une position qui aurait été ouverte.
_COMPTEURS = frozenset({
    "metaorders_considered", "completed_positions", "portfolio_capacity_rejected",
    "capital_margin_rejected", "capital_cost_reserve_rejected",
})


def couverture_replay(diagnostics: object) -> dict[str, Any]:
    """Les refus dont la dépendance temporelle est inconnue empêchent la preuve."""
    if not isinstance(diagnostics, Mapping) or not {
        "metaorders_considered", "completed_positions"
    }.issubset(diagnostics):
        return {"status": "UNPROVEN", "unresolved": {"DIAGNOSTICS_MISSING": None}}
    inconnus = {}
    for reason, count in diagnostics.items():
        if not isinstance(reason, str) or type(count) is not int or count < 0:
            inconnus["INVALID_DIAGNOSTICS"] = None
        elif count and reason not in _COMPTEURS:
            inconnus[reason] = count
    if not inconnus:
        resolved = sum(diagnostics.get(key, 0) for key in _COMPTEURS
                       if key != "metaorders_considered")
        if resolved != diagnostics["metaorders_considered"]:
            inconnus["COUNTS_DO_NOT_RECONCILE"] = None
    return {"status": "UNPROVEN" if inconnus else "NO_UNRESOLVED_REJECTION", "unresolved": inconnus}


def filtrer_selection_train(calibration: Mapping[str, Any]) -> dict[str, Any]:
    """Une sélection TRAIN censurée reste descriptive et ne peut pas être gelée."""
    resultat = dict(calibration)
    if calibration.get("selection_eligible") is not True:
        return resultat
    horizon = calibration.get("selected_horizon_ms")
    grid = calibration.get("grid")
    lignes = [r for r in (grid if isinstance(grid, list) else [])
              if isinstance(r, Mapping) and r.get("horizon_ms") == horizon]
    if (type(horizon) is not int or horizon <= 0 or len(lignes) != 1
            or couverture_replay(lignes[0].get("diagnostics"))["status"] == "UNPROVEN"):
        resultat["selection_eligible"] = False
        resultat["status"] = "KILL_TRAIN_COVERAGE_UNPROVEN"
    return resultat


def _couverture_resultat(segment: Mapping[str, Any], *, trades: object = None,
                         verifier_trades: bool = False) -> dict[str, Any]:
    couverture = couverture_replay(segment.get("diagnostics"))
    if couverture["status"] == "UNPROVEN":
        return couverture
    diagnostics = segment["diagnostics"]
    summary = segment.get("summary")
    nombre = summary.get("positions_fermees") if isinstance(summary, Mapping) else None
    if type(nombre) is not int or nombre < 0 or nombre != diagnostics["completed_positions"]:
        return {"status": "UNPROVEN", "unresolved": {"SUMMARY_COUNT_MISMATCH": None}}
    if (type(summary.get("trade_ids_count")) is not int or summary["trade_ids_count"] != nombre
            or type(summary.get("duplicate_trade_ids")) is not int
            or summary["duplicate_trade_ids"] != 0
            or not isinstance(summary.get("trade_ids_sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", summary["trade_ids_sha256"])):
        return {"status": "UNPROVEN", "unresolved": {"TRADE_IDENTITY_UNPROVEN": None}}
    if verifier_trades and (not isinstance(trades, list) or len(trades) != nombre
                            or any(not isinstance(trade, Mapping) for trade in trades)):
        return {"status": "UNPROVEN", "unresolved": {"TRADE_COUNT_MISMATCH": None}}
    if verifier_trades:
        ids = [trade.get("trade_id") for trade in trades]
        if (any(not isinstance(identity, str) or not identity for identity in ids)
                or len(set(ids)) != nombre
                or hashlib.sha256("\n".join(sorted(ids)).encode("utf-8")).hexdigest()
                != summary["trade_ids_sha256"]):
            return {"status": "UNPROVEN", "unresolved": {"TRADE_IDENTITY_MISMATCH": None}}
    return couverture


def filtrer_preuve_replay(evaluation: Mapping[str, Any]) -> dict[str, Any]:
    """Conserve les résultats partiels pour l'étude et ferme les segments non couverts."""
    resultat = dict(evaluation)
    segments = evaluation.get("segments")
    if not isinstance(segments, Mapping) or not {"train", "validation", "oos", "forward"}.issubset(segments):
        raise ValueError("segments du replay absents")
    resultat["segments"] = {}
    source_trades = evaluation.get("trades")
    trades = dict(source_trades) if isinstance(source_trades, Mapping) else {}
    proprietaires: dict[str, str] = {}
    segments_partages: set[str] = set()
    for nom in segments:
        lignes = trades.get(nom)
        if isinstance(lignes, list):
            for ligne in lignes:
                identite = ligne.get("trade_id") if isinstance(ligne, Mapping) else None
                if isinstance(identite, str) and identite:
                    precedent = proprietaires.setdefault(identite, nom)
                    if precedent != nom:
                        segments_partages.update((precedent, nom))
    partiels = {}
    incomplet = False
    for nom, segment in segments.items():
        if not isinstance(segment, Mapping):
            raise ValueError("segment du replay invalide")
        couverture = _couverture_resultat(segment, trades=trades.get(nom), verifier_trades=True)
        if nom in segments_partages:
            couverture = {"status": "UNPROVEN", "unresolved": {"TRADE_ID_SHARED_ACROSS_SEGMENTS": None}}
        copie = {**segment, "coverage": couverture}
        if couverture["status"] == "UNPROVEN":
            incomplet = True
            copie["exploratory_partial_summary"] = segment.get("summary")
            copie["summary"] = {"positions_fermees": None, "LIQUIDATABLE_NET": False,
                                "portfolio_financeability_ok": False}
            partiels[nom] = trades.pop(nom, [])
        resultat["segments"][nom] = copie
    placebo = evaluation.get("placebo_inverted_oos")
    if not isinstance(placebo, Mapping):
        incomplet = True
        resultat["placebo_inverted_oos"] = {
            "coverage": {"status": "UNPROVEN", "unresolved": {"PLACEBO_MISSING": None}},
            "summary": {"positions_fermees": None, "LIQUIDATABLE_NET": False},
        }
    else:
        couverture = _couverture_resultat(placebo)
        copie = {**placebo, "coverage": couverture}
        if couverture["status"] == "UNPROVEN":
            incomplet = True
            copie["exploratory_partial_summary"] = placebo.get("summary")
            copie["summary"] = {"positions_fermees": None, "LIQUIDATABLE_NET": False}
        resultat["placebo_inverted_oos"] = copie
    if incomplet:
        resultat["exploratory_partial_combined_summary"] = evaluation.get("combined_summary")
        resultat["combined_summary"] = {"positions_fermees": None, "LIQUIDATABLE_NET": False,
                                        "portfolio_financeability_ok": False}
        resultat["exploratory_partial_trades"] = partiels
    resultat["coverage_complete"] = not incomplet
    resultat["trades"] = trades
    return resultat


def preuve_temporelle_couverte(evaluation: Mapping[str, Any]) -> dict[str, Any]:
    """Une sélection ou un témoin incomplet interdit aussi la preuve finale."""
    preuve = temporal_evidence(evaluation)
    if evaluation.get("coverage_complete") is not True:
        for nom in ("oos", "forward"):
            preuve[nom] = {"sample_count": None, "liquidatable_net": False}
        preuve["placebos"] = {"beaten": False, "candidate_net_usd": None,
                              "placebo_net_usd": None, "method": "same_metaorders_inverted_direction"}
    return preuve
