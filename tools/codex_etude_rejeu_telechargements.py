"""Rejeu exploratoire borné d'une tranche téléchargée, sans admission SAFE ni forward."""
from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import sys
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from codex_portefeuille_delai import _sources  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.backtesting.copy_vault_replay_coverage import couverture_replay  # noqa: E402


def selectionner(dossier: Path, limite: int) -> list[dict]:
    if type(limite) is not int or not 1 <= limite <= 200:
        raise ValueError("limite hors budget")

    def candidats():
        with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
            for ligne in flux:
                if not ligne.strip():
                    continue
                row = json.loads(ligne)
                if row.get("action") == "ADD" and row.get("signal_source") == "TELECHARGE_RECU_EXTERNE":
                    if type(row.get("signal_ts_ms")) is not int or not row.get("metaorder_id"):
                        raise ValueError("signal externe sans identité ou horodatage")
                    yield row

    resultat = heapq.nsmallest(limite, candidats(), key=lambda r: (r["signal_ts_ms"], r["metaorder_id"]))
    if len({r["metaorder_id"] for r in resultat}) != len(resultat):
        raise ValueError("identité de signal dupliquée")
    return resultat


def charger_livres(dossier: Path, coins: set[str]) -> dict[str, list[dict]]:
    livres = {}
    with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin not in coins:
                continue
            if coin in livres or any(r.get("coin") != coin for r in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = bloc["carnets"]
    return livres


def rejouer(ordres: list[dict], livres: dict[str, list[dict]], *, delai: int, horizon: int) -> dict:
    executer = replay.execute_metaorder

    def avec_delai(*args, **kwargs):
        return executer(*args, **kwargs, copy_delay_ms=delai)

    with patch.object(replay, "execute_metaorder", avec_delai):
        trades, compte = replay.replay_metaorders(
            ordres, livres, horizon_ms=horizon, require_causal_observation=True,
            require_local_forward_source=False, economic_mode="EXPLORATORY",
        )
    couverture = couverture_replay(compte)
    return {"delai_ms": delai, "positions": len(trades), "comptage": compte, "couverture": couverture,
            "preuve_economique": False, "pnl_valide_usd": None}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut = a.predeclaration.read_bytes()
    config = json.loads(brut)
    delais, horizon = config["delais_ms"], config["horizon_ms"]
    if (not isinstance(delais, list) or not delais or len(set(delais)) != len(delais)
            or any(type(d) is not int or d < 0 for d in delais)
            or type(horizon) is not int or horizon <= 0):
        raise ValueError("délais ou horizon invalides")
    sources = _sources()
    if sources != config["sources_sha256"]:
        raise ValueError("sources modifiées depuis le préengagement")
    if config["tranche"] != a.dossier.name or config["mode"] != "EXPLORATORY":
        raise ValueError("préengagement incompatible")
    if config["outil_sha256"] != hashlib.sha256(Path(__file__).read_bytes()).hexdigest():
        raise ValueError("outil modifié depuis le préengagement")
    manifeste = verifier_tranche_preparee(a.dossier)
    if (manifeste.get("source_du_corpus") != "TELECHARGEMENTS"
            or any(manifeste.get(k) != config[k] for k in ("sha256_metaordres", "sha256_carnets"))):
        raise ValueError("tranche incompatible")
    ordres = selectionner(a.dossier, config["limite"])
    livres = charger_livres(a.dossier, {o["coin"] for o in ordres})
    resultats = [rejouer(ordres, livres, delai=d, horizon=horizon) for d in delais]
    if verifier_tranche_preparee(a.dossier) != manifeste or _sources() != sources:
        raise ValueError("tranche ou sources modifiées pendant le rejeu")
    oublier_les_index()
    rapport = {"mode": "EXPLORATORY", "predeclaration_sha256": hashlib.sha256(brut).hexdigest(),
               "signaux_selectionnes": len(ordres), "marches": len(livres), "resultats": resultats,
               "preuve_economique": False, "limites": ["Échantillon chronologique borné, non représentatif.",
               "Réceptions externes, sans preuve forward locale ni admission SAFE.",
               "Aucun PnL validé, coûts et couverture à vérifier séparément."]}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"signaux": len(ordres), "marches": len(livres),
                      "positions": [r["positions"] for r in resultats]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
