"""Étudie la variation de profondeur opposée avant un signal Copy-Vault."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from bisect import bisect_right
from collections import Counter
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_portefeuille_delai import _sources, portefeuille  # noqa: E402

from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.collection.forward_poll_fills import is_local_forward_source  # noqa: E402
from hl_observer.normalization.l2_book import normalize_l2_levels  # noqa: E402


def indexer(livres: list[dict[str, Any]]) -> tuple[list[int], list[dict[str, Any]]]:
    """Conserve les observations ambiguës pour que la sélection puisse les refuser."""
    if any(type(r.get("ts_ms")) is not int or r["ts_ms"] <= 0 for r in livres):
        raise ValueError("horodatage de carnet invalide")
    rows = sorted(livres, key=lambda r: r["ts_ms"])
    return [r["ts_ms"] for r in rows], rows


def _reference(index: tuple[list[int], list[dict[str, Any]]], cible: int,
               retard_max: int) -> dict[str, Any] | None:
    dates, rows = index
    i = bisect_right(dates, cible) - 1
    if i < 0 or cible - dates[i] > retard_max or (i > 0 and dates[i - 1] == dates[i]):
        return None
    return rows[i]


def _profondeur(row: dict[str, Any], coin: str, sens: int) -> float | None:
    ts, recu, exchange = row.get("ts_ms"), row.get("received_at_ms"), row.get("exchange_ts_ms")
    epoch, connexion = row.get("l2_gap_epoch"), row.get("connection_id")
    if (row.get("coin") != coin or row.get("causal_observation") is not True
            or row.get("data_origin") != "REAL_OBSERVED" or row.get("source") != "HYPERLIQUID_L2_WS"
            or row.get("checkpoint_id") or "connection_id_observee" in row
            or type(ts) is not int or type(recu) is not int or type(exchange) is not int
            or not 0 < exchange <= recu == ts or type(epoch) is not int or epoch < 0
            or not isinstance(connexion, str) or not connexion or connexion.startswith("chaine:")):
        return None
    bids = normalize_l2_levels(row.get("bids5"), side="bid")
    asks = normalize_l2_levels(row.get("asks5"), side="ask")
    if bids is None or asks is None or bids[0][0] >= asks[0][0]:
        return None
    profondeur = sum(p * q for p, q in (asks if sens == 1 else bids))
    return profondeur if math.isfinite(profondeur) and profondeur > 0 else None


def classer(ordre: dict[str, Any], index: tuple[list[int], list[dict[str, Any]]],
            *, recul_ms: int, retard_max_ms: int, ratio_min: float) -> str:
    """Compare deux profondeurs reçues avant le signal, sur une même époque L2."""
    if (type(recul_ms) is not int or recul_ms <= 0 or type(retard_max_ms) is not int
            or retard_max_ms < 0 or not math.isfinite(ratio_min) or ratio_min <= 1):
        raise ValueError("paramètres de reconstitution invalides")
    signal, sens, coin = ordre.get("signal_ts_ms"), ordre.get("direction"), ordre.get("coin")
    if (type(signal) is not int or signal <= recul_ms or type(sens) is not int or sens not in (-1, 1)
            or not isinstance(coin, str) or not coin or ordre.get("causal_forward_eligible") is not True
            or ordre.get("signal_time_basis") != "LOCAL_RECEIPT"
            or not is_local_forward_source(ordre.get("signal_source"))):
        return "SIGNAL_INCONNU"
    avant = _reference(index, signal - recul_ms, retard_max_ms)
    actuel = _reference(index, signal, retard_max_ms)
    if avant is None or actuel is None:
        return "HISTORIQUE_INSUFFISANT"
    ancienne, nouvelle = _profondeur(avant, coin, sens), _profondeur(actuel, coin, sens)
    if ancienne is None or nouvelle is None:
        return "CARNET_NON_CAUSAL_OU_INVALIDE"
    if (avant["connection_id"], avant["l2_gap_epoch"]) != (actuel["connection_id"], actuel["l2_gap_epoch"]):
        return "RUPTURE_L2"
    return "RECONSTITUTION" if nouvelle / ancienne >= ratio_min else "AUTRE"


def empreintes() -> dict[str, Any]:
    fichiers = ("tools/codex_etude_reconstitution_l2.py", "tools/codex_portefeuille_delai.py")
    return {"replay": _sources(), "outils": {p: hashlib.sha256((RACINE / p).read_bytes()).hexdigest()
                                           for p in fichiers}}


def etudier(dossier: Path, config: dict[str, Any]) -> dict[str, Any]:
    manifeste = verifier_tranche_preparee(dossier)
    with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
    indexes = {}
    with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            if bloc["coin"] in indexes or any(r.get("coin") != bloc["coin"] for r in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            indexes[bloc["coin"]] = indexer(bloc["carnets"])
    comptes: Counter[str] = Counter()
    groupes: dict[str, list[dict]] = {"temoin": [], "RECONSTITUTION": [], "AUTRE": []}
    for ordre in ordres:
        groupe = classer(ordre, indexes.get(ordre.get("coin"), ([], [])),
                          recul_ms=config["recul_ms"], retard_max_ms=config["retard_max_ms"],
                          ratio_min=config["ratio_min"])
        comptes[groupe] += 1
        if groupe in ("RECONSTITUTION", "AUTRE"):
            groupes["temoin"].append(ordre)
            groupes[groupe].append(ordre)
    try:
        resultats = {nom: {"signaux": len(selection), "replay": portefeuille(
            selection, {coin: index[1] for coin, index in indexes.items()},
            delai=config["delai_ms"], horizon=config["horizon_ms"])}
            for nom, selection in groupes.items()}
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(dossier) != manifeste:
        raise ValueError("tranche modifiée pendant l'étude")
    return {"tranche": dossier.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "comptes": dict(comptes), "groupes": resultats}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dossier", type=Path)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--predeclaration", type=Path, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    reference, pre, sources = args.reference.read_bytes(), args.predeclaration.read_bytes(), empreintes()
    config = json.loads(pre)
    if (config["reference_sha256"] != hashlib.sha256(reference).hexdigest() or config["sources"] != sources
            or (config["recul_ms"], config["retard_max_ms"], config["ratio_min"],
                config["delai_ms"], config["horizon_ms"]) != (10_000, 5_000, 1.1, 60_000, 120_000)):
        raise ValueError("prédéclaration incompatible")
    resultats, vus = [], set()
    for tranche in json.loads(reference)["tranches"]:
        nom = tranche["tranche"]
        if (not isinstance(nom, str) or Path(nom).name != nom or "/" in nom or "\\" in nom
                or not nom.startswith("t") or nom in vus or (args.dossier / nom).resolve().parent != args.dossier.resolve()):
            raise ValueError("tranche invalide ou dupliquée")
        vus.add(nom)
        resultat = etudier(args.dossier / nom, config)
        if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
        resultats.append(resultat)
        print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if not resultats or sources != empreintes() or reference != args.reference.read_bytes() or pre != args.predeclaration.read_bytes():
        raise ValueError("sources ou entrées modifiées")
    rapport = {"statut": "EXPLORATOIRE_LOCAL", "preuve_economique": False, "sources": sources,
               "reference_sha256": hashlib.sha256(reference).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(), "tranches": resultats,
               "limites": ["Historique déjà exploré, seuil fixé avant ce calcul seulement.",
                           "Profondeur affichée, pas preuve de nouveaux ordres ni de remplissage.",
                           "Capital réinitialisé par tranche et groupe, refus non résolus censurés."]}
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
