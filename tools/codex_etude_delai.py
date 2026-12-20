"""Compare les délais Copy-Vault sur des signaux communs avec le replay existant."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE, RACINE / "src"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from hl_observer.backtesting.copy_vault_executable import execute_metaorder  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.collection.forward_poll_fills import is_local_forward_source  # noqa: E402
from tools.codex_portefeuille_delai import _sources as sources_replay  # noqa: E402

SOURCES = (
    "tools/codex_etude_delai.py",
    "src/hl_observer/backtesting/copy_vault_executable.py",
    "src/hl_observer/backtesting/copy_vault_executable_execution.py",
    "src/hl_observer/backtesting/copy_vault_book_index.py",
    "src/hl_observer/backtesting/copy_vault_funding_realise.py",
    "src/hl_observer/backtesting/copy_vault_protocol.py",
    "src/hl_observer/backtesting/copy_vault_labo_deux_phases.py",
    "src/hl_observer/collection/forward_poll_fills.py",
    "src/hl_observer/economics/numeric.py",
)


def empreintes_sources() -> dict[str, str]:
    return {**sources_replay(), **{p: hashlib.sha256((RACINE / p).read_bytes()).hexdigest() for p in SOURCES}}


def comparer_ordre(ordre: dict[str, Any], livres: list[dict[str, Any]], config: dict[str, Any],
                   *, executer: Any = execute_metaorder) -> tuple[dict[int, float] | None, dict[int, str]]:
    """Une comparaison exige une exécution acceptée pour chaque délai du même signal."""
    if (ordre.get("causal_forward_eligible") is not True or ordre.get("signal_time_basis") != "LOCAL_RECEIPT"
            or not is_local_forward_source(ordre.get("signal_source"))):
        return None, {-1: "SIGNAL_NON_OBSERVE"}
    valeurs, refus = {}, {}
    for delai in config["delays_ms"]:
        resultat, raison = executer(ordre, livres, horizon_ms=config["holding_ms_after_entry"],
                                   copy_delay_ms=delai, notional_usd=config["notional_usd"],
                                   max_reference_lag_ms=config["reference_lag_ms"],
                                   max_target_lag_ms=config["target_lag_ms"], require_causal_books=True)
        if resultat is None:
            refus[delai] = raison
        else:
            valeur = float(resultat["net_pnl_usd"])
            if not math.isfinite(valeur):
                refus[delai] = "PNL_NON_FINI"
            else:
                valeurs[delai] = valeur
    return (None if refus else valeurs), refus


def etudier_tranche(dossier: Path, config: dict[str, Any]) -> dict[str, Any]:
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
    refus: dict[str, Counter[str]] = defaultdict(Counter)
    ecarts: dict[int, list[float]] = {d: [] for d in config["delays_ms"][1:]}
    admis = 0
    for ordre in ordres:
        valeurs, rejets = comparer_ordre(ordre, livres.get(ordre.get("coin"), []), config)
        for delai, raison in rejets.items():
            refus[str(delai)][raison] += 1
        if valeurs is None:
            continue
        admis += 1
        reference = valeurs[config["delays_ms"][0]]
        for delai in ecarts:
            ecarts[delai].append(valeurs[delai] - reference)
    if verifier_tranche_preparee(dossier) != manifeste:
        raise ValueError("manifeste modifié pendant la lecture")
    return {"tranche": dossier.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "signaux": len(ordres), "communs": admis,
            "refus_par_delai": dict(refus), "ecarts_usd_par_signal": {
                str(d): {"n": len(v), "moyenne": mean(v) if v else None, "mediane": median(v) if v else None}
                for d, v in ecarts.items()}}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut = a.predeclaration.read_bytes()
    spec = json.loads(brut)
    sources = empreintes_sources()
    tranches = sorted(d for d in a.dossier.glob("t*") if d.is_dir())
    resultats = [etudier_tranche(tranches[i], spec) for i in spec["tranche_indices_zero_based"]]
    if sources != empreintes_sources():
        raise ValueError("sources du replay modifiées pendant l'étude")
    rapport = {"statut": "EXPLORATOIRE_LOCAL", "predeclaration_sha256": hashlib.sha256(brut).hexdigest(),
               "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               "sources_sha256": sources,
               "resultats": resultats, "economiquement_prouve": False,
               "limites": ["Replay par épisode, sans portefeuille partagé.",
                           "La durée de détention commence à chaque entrée décalée, donc les sorties diffèrent aussi.",
                           "Net du replay hors portage, voir les règles du moteur pour les refus funding.",
                           "Cohorte commune conditionnée par la disponibilité future des carnets.",
                           "Aucune indépendance statistique supposée ni promotion."]}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Rapport écrit : {a.sortie}", flush=True)


if __name__ == "__main__":
    main()
