"""[Bloc 5-7/37/56 / AUD-071,221,222] Orchestrateur UNIQUE hyperlab_master.

run(mode) : quick / full / deep / maximum / resume. UN SEUL chemin economique (AUD-071) : toutes les
familles passent par le moteur paper unique et l'enveloppe 100 USD. Pipeline REEL :
ingest (data_plane -> Bronze/Silver/Gold/catalogue) -> familles -> moteur paper -> ledger/equity ->
rapport. `deep`/`maximum` ajoutent la validation statistique. `resume` reprend depuis un etat.
Carry reste DISABLED_BY_SCOPE (hors familles). 0 reseau, 0 ordre reel.
"""
from __future__ import annotations

import math
from collections.abc import Mapping

from hl_observer.contrat_paper import MAX_GROSS_EXPOSURE_USD, PAPER_EQUITY_USD
from hl_observer.strategies.active_scope import active_strategy_families, require_active_strategy

from . import data_plane
from . import report as _report
from . import validation as _val
from .moteur_paper_unique import MoteurPaper
from .strategies import CopyVault

MODES = {
    "quick":   {"familles": ("copy_vault",), "validation": False, "notionnel": 100.0},
    "full":    {"familles": ("copy_vault",), "validation": False, "notionnel": 25.0},
    "deep":    {"familles": ("copy_vault",), "validation": True, "notionnel": 25.0},
    "maximum": {"familles": ("copy_vault",), "validation": True, "notionnel": 25.0},
}
ETAPES = ("ingest", "strategies", "execution", "validation", "report")


def _configurer_scope_et_budget(mode: str, etat: Mapping | None) -> tuple[dict, set[str]]:
    """Valide le périmètre et le budget restaurés avant tout accès aux données."""
    if mode == "resume":
        if etat is None or not isinstance(etat.get("cfg"), Mapping):
            raise ValueError("resume exige une configuration d'état valide")
        cfg = dict(etat["cfg"])
        faites = set(etat.get("faites", []))
    else:
        if mode not in MODES:
            raise ValueError(f"mode inconnu: {mode}")
        cfg = dict(MODES[mode], mode=mode)
        faites = set()

    raw_families = cfg.get("familles")
    if isinstance(raw_families, str) or not isinstance(raw_families, (tuple, list)):
        raise ValueError("DISABLED_BY_SCOPE:configuration de familles invalide")
    familles = tuple(require_active_strategy(family) for family in raw_families)
    if len(familles) != 1 or set(familles) != active_strategy_families():
        raise ValueError("DISABLED_BY_SCOPE:HyperLab accepte Copy-Vault seul")

    try:
        notionnel = float(cfg["notionnel"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("budget de stratégie invalide") from exc
    if not math.isfinite(notionnel) or notionnel <= 0 or notionnel > MAX_GROSS_EXPOSURE_USD:
        raise ValueError(f"notionnel PAPER doit être > 0 et <= {MAX_GROSS_EXPOSURE_USD:.2f} USD")
    try:
        capital = float(cfg.get("capital_usd", PAPER_EQUITY_USD))
    except (TypeError, ValueError) as exc:
        raise ValueError("capital PAPER invalide") from exc
    if not math.isfinite(capital) or capital != PAPER_EQUITY_USD:
        raise ValueError(f"capital PAPER contractuel: {PAPER_EQUITY_USD:.2f} USD exactement")
    cfg["familles"] = familles
    cfg["notionnel"] = notionnel
    cfg["mode"] = str(cfg.get("mode", mode))
    cfg["capital_usd"] = capital
    return cfg, faites


def run(mode: str, *, root: str, conn, fixtures: Mapping, etat: Mapping | None = None,
        blocages=(), prochaine_action: str = "collecte live (REQUIRES_NETWORK)") -> dict:
    cfg, faites = _configurer_scope_et_budget(mode, etat)

    ts = fixtures.get("ts", 1000.0)
    venue = fixtures.get("venue", "bybit")
    moteur = MoteurPaper(cfg["capital_usd"])

    if "ingest" not in faites:
        data_plane.ingerer(root, conn, venue, fixtures["records"], ts=ts)
        faites.add("ingest")

    intents = []
    if fixtures.get("copy_action"):
        intents += CopyVault().generer_intents(fixtures["copy_action"], notionnel_usd=cfg["notionnel"], ts=ts)
    faites.add("strategies")
    resultats = [moteur.soumettre(i) for i in intents]
    faites.add("execution")

    val = None
    if cfg["validation"] and fixtures.get("perf_is") is not None:
        val = {"pbo": _val.pbo(fixtures["perf_is"], fixtures["perf_oos"]),
               "dsr": _val.deflated_sharpe(fixtures.get("sr", 1.0), fixtures.get("n_trials", 20),
                                           fixtures.get("T", 250))}
    faites.add("validation")

    rap = _report.rapport_simple(moteur, blocages=list(blocages), prochaine_action=prochaine_action,
                                 equity_series=fixtures.get("equity_series"), marks=fixtures.get("marks"))
    faites.add("report")

    return {"mode": cfg["mode"], "intents": len(intents), "fills": len(moteur.fills),
            "refus": sum(1 for r in resultats if not r["accepte"]),
            "validation": val, "rapport": rap, "scope": {"familles": list(cfg["familles"]),
                                                             "capital_usd": moteur.capital_usd,
                                                             "levier": 1.0},
            "etat": {"cfg": cfg, "faites": sorted(faites)}}
