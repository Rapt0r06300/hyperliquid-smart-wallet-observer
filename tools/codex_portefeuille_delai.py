"""Expérience exploratoire isolée utilisant le replay et le grand livre PAPER existants."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE, RACINE / "src"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.backtesting.copy_vault_replay_coverage import couverture_replay  # noqa: E402
from hl_observer.simulation.economic_objective import STARTING_CAPITAL_USD  # noqa: E402
from tools.codex_identite_etude import identite_etude  # noqa: E402


def _sources() -> dict[str, str]:
    noms = ("copy_vault_executable.py", "copy_vault_executable_execution.py", "copy_vault_book_index.py",
            "copy_vault_funding_realise.py", "copy_vault_protocol.py", "copy_vault_labo_deux_phases.py",
            "copy_vault_replay_coverage.py", "copy_vault_evidence.py", "copy_vault_execution_math.py",
            "copy_vault_book_loader.py", "copy_vault_causal_selection.py")
    dossier = RACINE / "src/hl_observer/backtesting"
    empreintes = {nom: hashlib.sha256((dossier / nom).read_bytes()).hexdigest() for nom in noms}
    autres = ("collection/forward_poll_fills.py", "economics/assumptions.py", "economics/families.py",
              "economics/numeric.py", "economics/proof_binding.py", "config/frais_venues.py",
              "normalization/l2_book.py", "simulation/economic_objective.py")
    for chemin in autres:
        empreintes[chemin] = hashlib.sha256((RACINE / "src/hl_observer" / chemin).read_bytes()).hexdigest()
    # L'identité existante couvre aussi les imports indirects et différés du runtime.
    empreintes["runtime:identite_etude.v1"] = identite_etude(
        RACINE, ("tools/codex_portefeuille_delai.py",)
    )["sha256"]
    return empreintes


def portefeuille(ordres: list[dict], livres: dict[str, list[dict]], *, delai: int, horizon: int) -> dict:
    """Le remplacement temporaire est limité à ce processus d'étude mono-thread."""
    executer = replay.execute_metaorder

    def avec_delai(*args, **kwargs):
        return executer(*args, **kwargs, copy_delay_ms=delai)

    with patch.object(replay, "execute_metaorder", avec_delai):
        trades, compte = replay.replay_metaorders(ordres, livres, horizon_ms=horizon,
                                                  require_causal_observation=True,
                                                  require_local_forward_source=True)
    equities = {replay.decimal_value(t.get("paper_portfolio_final_equity_usd_exact_decimal")) for t in trades}
    comptable = (bool(trades) and len(equities) == 1 and None not in equities
                 and all(t.get("financeable_under_paper_policy") is True for t in trades))
    couverture = couverture_replay(compte)
    if compte.get("completed_positions") != len(trades):
        couverture = {"status": "UNPROVEN", "unresolved": {"TRADE_COUNT_MISMATCH": None}}
    valide = comptable and couverture["status"] == "NO_UNRESOLVED_REJECTION"
    pnl = str(replay.decimal_difference(next(iter(equities)), STARTING_CAPITAL_USD)) if comptable else None
    # Une sortie manquante peut libérer artificiellement du capital pour les trades suivants.
    return {"delai_ms": delai, "positions": len(trades), "pnl_paper_partiel_usd": pnl if valide else None,
            "pnl_exploratoire_censure_usd": pnl if not valide else None,
            "couverture": couverture, "comptage": compte, "portefeuille_reconciliable": valide}


def etudier(dossier: Path, config: dict) -> dict:
    manifeste = verifier_tranche_preparee(dossier)
    with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
    livres = {}
    with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            if bloc["coin"] in livres or any(r.get("coin") != bloc["coin"] for r in bloc["carnets"]):
                raise ValueError("identité de marché incohérente")
            livres[bloc["coin"]] = bloc["carnets"]
    try:
        resultats = [portefeuille(ordres, livres, delai=d, horizon=config["holding_ms_after_entry"])
                     for d in config["delays_ms"]]
        if verifier_tranche_preparee(dossier) != manifeste:
            raise ValueError("manifeste modifié pendant le replay")
    finally:
        oublier_les_index()
    return {"tranche": dossier.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "resultats": resultats}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut = a.predeclaration.read_bytes()
    config = json.loads(brut)
    sources = _sources()
    tranches = sorted(d for d in a.dossier.glob("t*") if d.is_dir())
    indices = config["tranche_indices_zero_based"]
    delais = config["delays_ms"]
    if (not isinstance(indices, list) or not indices
            or any(type(i) is not int or not 0 <= i < len(tranches) for i in indices)
            or len(set(indices)) != len(indices)):
        raise ValueError(f"indices de tranches invalides pour ce dossier ({len(tranches)} tranches)")
    if (not isinstance(delais, list) or not delais or any(type(d) is not int or d < 0 for d in delais)
            or len(set(delais)) != len(delais) or type(config["holding_ms_after_entry"]) is not int
            or config["holding_ms_after_entry"] <= 0):
        raise ValueError("délais ou horizon invalides")
    resultats = [etudier(tranches[i], config) for i in indices]
    if sources != _sources():
        raise ValueError("sources modifiées pendant l'étude")
    rapport = {"statut": "EXPLORATOIRE_LOCAL", "predeclaration_sha256": hashlib.sha256(brut).hexdigest(),
               "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               "sources_sha256": sources, "resultats": resultats, "economiquement_prouve": False,
               "limites": ["Capital réinitialisé à 100 USD par tranche et délai.",
                           "Le replay refuse les épisodes sans sortie observable. Cette censure peut biaiser le PnL.",
                           "Les résultats ne constituent pas une preuve SAFE ni un forward indépendant."]}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Rapport écrit : {a.sortie}", flush=True)


if __name__ == "__main__":
    main()
