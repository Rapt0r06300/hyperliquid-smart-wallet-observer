"""Compare les tailles fixes sur le replay PAPER existant, sans promotion automatique."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_portefeuille_delai import _sources, portefeuille  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.simulation.economic_objective import STARTING_CAPITAL_USD  # noqa: E402


def mesurer(ordres: list[dict], livres: dict, *, notionnel: float, delai: int, horizon: int) -> dict:
    """Le moteur conserve coûts, profondeur, réserves et contraintes de capital."""
    if isinstance(notionnel, bool) or not math.isfinite(notionnel) or not 0 < notionnel <= replay.NOTIONAL_USD:
        raise ValueError("notionnel hors limites du protocole")
    executer = replay.execute_metaorder

    def avec_taille(*args, **kwargs):
        return executer(*args, **kwargs, notional_usd=notionnel)

    with patch.object(replay, "execute_metaorder", avec_taille):
        resultat = portefeuille(ordres, livres, delai=delai, horizon=horizon)
    # Les montants des portfolios censurés ne servent pas à classer les tailles.
    return {k: resultat[k] for k in ("positions", "comptage", "couverture", "portefeuille_reconciliable",
                                     "pnl_paper_partiel_usd")}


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
    tailles = config["notionnels_usd"]
    if (reference["sources_sha256"] != sources or config["capital_usd"] != STARTING_CAPITAL_USD
            or config["delai_ms"] != 60000 or config["horizon_ms"] != 120000
            or not isinstance(tailles, list) or not tailles or len(set(tailles)) != len(tailles)
            or replay.NOTIONAL_USD not in tailles):
        raise ValueError("paramètres ou sources incompatibles")
    resultats, vus = [], set()
    for tranche in reference["resultats"]:
        nom = tranche["tranche"]
        if not isinstance(nom, str) or Path(nom).name != nom or not nom.startswith("t") or nom in vus:
            raise ValueError("tranche invalide ou dupliquée")
        vus.add(nom)
        temoins = [r for r in tranche["resultats"] if r["delai_ms"] == config["delai_ms"]]
        if len(temoins) != 1:
            raise ValueError("témoin absent ou dupliqué")
        dossier = a.dossier / nom
        manifeste = verifier_tranche_preparee(dossier)
        if any(not manifeste.get(k) or manifeste[k] != tranche.get(k) for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("identité de tranche différente du témoin")
        with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
            ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
        livres = {}
        with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
            for ligne in flux:
                bloc = json.loads(ligne)
                coin = bloc["coin"]
                if coin in livres or any(r.get("coin") != coin for r in bloc["carnets"]):
                    raise ValueError("identité de carnet incohérente")
                livres[coin] = bloc["carnets"]
        mesures = {}
        for taille in tailles:
            resultat = mesurer(ordres, livres, notionnel=taille, delai=config["delai_ms"], horizon=config["horizon_ms"])
            if taille == replay.NOTIONAL_USD and resultat["comptage"] != temoins[0]["comptage"]:
                raise ValueError("le témoin de dimensionnement diffère du replay canonique")
            mesures[str(taille)] = resultat
        if verifier_tranche_preparee(dossier) != manifeste:
            raise ValueError("tranche modifiée pendant l'étude")
        resultats.append({"tranche": nom, **{k: manifeste[k] for k in ("sha256_metaordres", "sha256_carnets")},
                          "mesures": mesures})
        oublier_les_index()
        del livres, ordres
    if not resultats or sources != _sources() or brut != a.reference.read_bytes() or pre != a.predeclaration.read_bytes():
        raise ValueError("sources ou paramètres modifiés, ou population vide")
    sortie = {"portee": "EXPLORATOIRE_LOCAL_NON_PROBANT", "economiquement_prouve": False,
              "reference_sha256": hashlib.sha256(brut).hexdigest(), "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
              "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "portefeuille_sha256": hashlib.sha256((RACINE / "tools/codex_portefeuille_delai.py").read_bytes()).hexdigest(),
              "sources_sha256": sources, "tranches": resultats}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(sortie, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Dimensionnement écrit : {a.sortie}", flush=True)

if __name__ == "__main__":
    main()
