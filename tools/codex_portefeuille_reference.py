"""Replay exploratoire du choix de connexion à la référence, avec le grand livre canonique."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_continuite_reference import indexer_identites, livres_de_reference  # noqa: E402
from codex_portefeuille_delai import _sources  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.backtesting.copy_vault_replay_coverage import couverture_replay  # noqa: E402
from hl_observer.simulation.economic_objective import STARTING_CAPITAL_USD  # noqa: E402


def portefeuille(ordres: list[dict], livres: dict, *, delai: int, horizon: int) -> dict:
    """La sélection est figée au signal ; le moteur applique les coûts et le capital."""
    groupes = {coin: indexer_identites(rows) for coin, rows in livres.items()}
    executer = replay.execute_metaorder

    def avec_reference(ordre, rows, **options):
        if replay.index_des_carnets(rows).points_de_controle(str(ordre.get("metaorder_id") or "")):
            selection = rows  # Les points de contrôle exacts restent autoritatifs.
        else:
            selection = livres_de_reference(ordre, rows, groupes.get(ordre.get("coin"), {})) or []
        return executer(ordre, selection, **options, copy_delay_ms=delai)

    with patch.object(replay, "execute_metaorder", avec_reference):
        trades, compte = replay.replay_metaorders(ordres, livres, horizon_ms=horizon,
                                                  require_causal_observation=True,
                                                  require_local_forward_source=True)
    couverture = couverture_replay(compte)
    if compte.get("completed_positions") != len(trades):
        couverture = {"status": "UNPROVEN", "unresolved": {"TRADE_COUNT_MISMATCH": None}}
    equities = {replay.decimal_value(t.get("paper_portfolio_final_equity_usd_exact_decimal")) for t in trades}
    comptable = (bool(trades) and len(equities) == 1 and None not in equities
                 and all(t.get("financeable_under_paper_policy") is True for t in trades))
    pnl = str(replay.decimal_difference(next(iter(equities)), STARTING_CAPITAL_USD)) if comptable else None
    valide = comptable and couverture["status"] == "NO_UNRESOLVED_REJECTION"
    return {"positions": len(trades), "comptage": compte, "couverture": couverture,
            "pnl_paper_partiel_usd": pnl if valide else None,
            "pnl_exploratoire_censure_usd": pnl if not valide else None}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut, pre = a.reference.read_bytes(), a.predeclaration.read_bytes()
    reference, config = json.loads(brut), json.loads(pre)
    sources = _sources()
    if (reference["sources_sha256"] != sources or config["capital_usd"] != STARTING_CAPITAL_USD
            or config["delai_ms"] != 60000 or config["horizon_ms"] != 120000):
        raise ValueError("sources ou paramètres incompatibles")
    resultats = []
    noms_vus = set()
    for tranche in reference["resultats"]:
        nom = tranche["tranche"]
        if not isinstance(nom, str) or Path(nom).name != nom or not nom.startswith("t") or nom in noms_vus:
            raise ValueError("nom de tranche invalide")
        noms_vus.add(nom)
        temoins = [r for r in tranche["resultats"] if r["delai_ms"] == config["delai_ms"]]
        if len(temoins) != 1:
            raise ValueError("témoin du délai absent ou dupliqué")
        dossier = a.dossier / nom
        manifeste = verifier_tranche_preparee(dossier)
        if any(not manifeste.get(k) or manifeste[k] != tranche.get(k) for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("identité de tranche différente de la référence")
        with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
            ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
        if temoins[0]["comptage"].get("metaorders_considered") != len(ordres):
            raise ValueError("population du témoin différente des métaordres")
        livres = {}
        with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
            for ligne in flux:
                bloc = json.loads(ligne)
                coin = bloc["coin"]
                if coin in livres or any(r.get("coin") != coin for r in bloc["carnets"]):
                    raise ValueError("identité de carnet incohérente")
                livres[coin] = bloc["carnets"]
        resultat = portefeuille(ordres, livres, delai=config["delai_ms"], horizon=config["horizon_ms"])
        if resultat["comptage"].get("metaorders_considered") != len(ordres):
            raise ValueError("population du portefeuille différente")
        if verifier_tranche_preparee(dossier) != manifeste:
            raise ValueError("tranche modifiée pendant le replay")
        resultats.append({"tranche": nom, "sha256_metaordres": manifeste["sha256_metaordres"],
                          "sha256_carnets": manifeste["sha256_carnets"], **resultat})
        oublier_les_index()
        del livres, ordres
    if not resultats:
        raise ValueError("aucune tranche de référence")
    if sources != _sources() or brut != a.reference.read_bytes() or pre != a.predeclaration.read_bytes():
        raise ValueError("sources ou paramètres modifiés pendant le replay")
    sortie = {"portee": "EXPLORATOIRE_LOCAL_NON_PROBANT", "economiquement_prouve": False,
              "reference_sha256": hashlib.sha256(brut).hexdigest(), "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
              "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "selection_sha256": hashlib.sha256((RACINE / "tools/codex_continuite_reference.py").read_bytes()).hexdigest(),
              "sources_sha256": sources, "tranches": resultats}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(sortie, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Portefeuille écrit : {a.sortie}", flush=True)


if __name__ == "__main__":
    main()
