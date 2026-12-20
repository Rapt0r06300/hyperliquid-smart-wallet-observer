"""Écran exploratoire des tailles arrondies sur métadonnées certifiées actuelles.

Le prix moyen du replay sert à estimer le notionnel après arrondi. Ce contrôle
ne prouve ni le prix du nouvel ordre, ni les règles historiques du marché.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_portefeuille_delai import _sources  # noqa: E402
from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.collection.forward_poll_fills import is_local_forward_source  # noqa: E402
from hl_observer.datasets import sz_decimals_certifies as precision  # noqa: E402
from hl_observer.fees.hyperliquid_fees import MIN_ORDER_VALUE_USD  # noqa: E402
from hl_observer.market.execution_constraints import MAX_DECIMALS_PERP, arrondir_taille  # noqa: E402


def examiner_taille(trade: dict, precisions: dict[str, int]) -> str:
    """Classe un candidat sans lui attribuer de PnL après arrondi."""
    sz = precisions.get(trade.get("coin"))
    if type(sz) is not int or not 0 <= sz <= MAX_DECIMALS_PERP:
        return "PRECISION_NON_PROUVEE"
    q, prix = trade.get("quantity"), trade.get("entry_price")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0
           for v in (q, prix)):
        return "QUANTITE_OU_PRIX_INVALIDE"
    arrondie = arrondir_taille(q, sz_decimals=sz)
    if arrondie <= 0:
        return "QUANTITE_NULLE"
    if arrondie * prix < MIN_ORDER_VALUE_USD:
        return "SOUS_MINIMUM_ESTIME"
    return "SCREENING_PASSE"


def mesurer(ordres: list[dict], livres: dict, precisions: dict[str, int], *, taille: float,
            delai: int, horizon: int) -> dict:
    total: Counter[str] = Counter()
    marches: dict[str, Counter[str]] = defaultdict(Counter)
    for ordre in ordres:
        if (not is_local_forward_source(ordre.get("signal_source"))
                or ordre.get("signal_time_basis") != "LOCAL_RECEIPT"
                or ordre.get("causal_forward_eligible") is not True):
            continue
        coin = ordre["coin"]
        trade, refus = replay.execute_metaorder(ordre, livres.get(coin, []), horizon_ms=horizon,
                                                copy_delay_ms=delai, notional_usd=taille,
                                                require_causal_books=True)
        if trade is None:
            continue
        categorie = examiner_taille(trade, precisions)
        total[categorie] += 1
        marches[coin][categorie] += 1
    return {"total": dict(sorted(total.items())),
            "par_marche": {k: dict(sorted(v.items())) for k, v in sorted(marches.items())}}


def empreinte(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--dimensionnement", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut, pre = a.dimensionnement.read_bytes(), a.predeclaration.read_bytes()
    reference, config = json.loads(brut), json.loads(pre)
    sources = _sources()
    if reference["sources_sha256"] != sources:
        raise ValueError("sources du replay incompatibles")
    precisions, rapport = precision.lire(RACINE)
    identite_precision = empreinte([precisions, rapport])
    resultats, vus = [], set()
    for tranche in reference["tranches"]:
        nom = tranche["tranche"]
        if not isinstance(nom, str) or Path(nom).name != nom or not nom.startswith("t") or nom in vus:
            raise ValueError("tranche invalide ou dupliquée")
        vus.add(nom)
        dossier = a.dossier / nom
        manifeste = verifier_tranche_preparee(dossier)
        if any(not manifeste.get(k) or manifeste[k] != tranche.get(k) for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du dimensionnement")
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
        for taille in config["notionnels_usd"]:
            mesure = mesurer(ordres, livres, precisions, taille=taille,
                             delai=config["delai_ms"], horizon=config["horizon_ms"])
            attendu = tranche["mesures"][str(taille)]["comptage"]
            candidats = sum(attendu.get(k, 0) for k in ("completed_positions", "portfolio_capacity_rejected",
                "capital_margin_rejected", "capital_cost_reserve_rejected", "capital_accounting_unmeasurable",
                "capital_finalization_rejected", "DUPLICATE_TRADE_ID_REJECTED"))
            if sum(mesure["total"].values()) != candidats:
                raise ValueError("candidats différents du replay de dimensionnement")
            mesures[str(taille)] = mesure
        if verifier_tranche_preparee(dossier) != manifeste:
            raise ValueError("tranche modifiée pendant la mesure")
        resultats.append({"tranche": nom, **{k: manifeste[k] for k in ("sha256_metaordres", "sha256_carnets")},
                          "mesures": mesures})
        oublier_les_index()
        del livres, ordres
    if (not resultats or sources != _sources() or empreinte(precision.lire(RACINE)) != identite_precision
            or brut != a.dimensionnement.read_bytes() or pre != a.predeclaration.read_bytes()):
        raise ValueError("sources ou paramètres modifiés pendant la mesure")
    dependances = ("datasets/sz_decimals_certifies.py", "market/execution_constraints.py", "fees/hyperliquid_fees.py")
    sortie = {"portee": "SCREENING_EXPLORATOIRE_PRECISION_ACTUELLE_NON_HISTORIQUE", "preuve_economique": False,
              "precision_sha256": identite_precision, "rapport_precision": rapport,
              "dimensionnement_sha256": hashlib.sha256(brut).hexdigest(), "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
              "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "sources_replay": sources,
              "sources_precision": {k: hashlib.sha256((RACINE / "src/hl_observer" / k).read_bytes()).hexdigest() for k in dependances},
              "tranches": resultats}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(sortie, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Écran de précision écrit : {a.sortie}", flush=True)

if __name__ == "__main__":
    main()
