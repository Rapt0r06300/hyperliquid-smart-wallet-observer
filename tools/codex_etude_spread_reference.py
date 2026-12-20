"""Étude locale exploratoire du spread au signal avec le replay PAPER existant."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

from codex_portefeuille_delai import _sources, portefeuille

from hl_observer.backtesting.copy_vault_book_index import (
    _last_at_or_before,
    index_des_carnets,
    oublier_les_index,
)
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee

MAX_AGE_MS = 30_000


def spread_reference(signal: dict, livres: dict, index: dict) -> float | None:
    """Spread en points de base du dernier carnet reçu avant le signal."""
    ts = signal.get("signal_ts_ms")
    coin = signal.get("coin")
    if type(ts) is not int or ts <= 0 or coin not in index:
        return None
    rows = livres[coin]
    book, _ = _last_at_or_before(rows, ts, MAX_AGE_MS, index[coin])
    if book is None or book.get("causal_observation") is not True:
        return None
    received = book.get("received_at_ms")
    if type(received) is not int or not 0 < received <= ts:
        return None
    try:
        bid, ask = float(book["bid"]), float(book["ask"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if not (math.isfinite(bid) and math.isfinite(ask) and 0 < bid <= ask):
        return None
    return (ask - bid) / ((ask + bid) / 2) * 10_000


def etudier(dossier: Path, config: dict) -> dict:
    manifeste = verifier_tranche_preparee(dossier)
    with (dossier / "metaordres.jsonl").open(encoding="utf-8") as f:
        ordres = [json.loads(ligne) for ligne in f if ligne.strip()]
    livres = {}
    with (dossier / "carnets.jsonl").open(encoding="utf-8") as f:
        for ligne in f:
            bloc = json.loads(ligne)
            if bloc["coin"] in livres or any(r.get("coin") != bloc["coin"] for r in bloc["carnets"]):
                raise ValueError("identité de marché incohérente")
            livres[bloc["coin"]] = bloc["carnets"]
    index = {coin: index_des_carnets(rows) for coin, rows in livres.items()}
    spreads = [spread_reference(o, livres, index) for o in ordres]
    resultats = []
    for seuil in config["spread_max_bps"]:
        selection = ordres if seuil is None else [o for o, s in zip(ordres, spreads, strict=True)
                                                    if s is not None and s <= seuil]
        resultats.append({"spread_max_bps": seuil, "signaux_retenus": len(selection),
                          "spread_inconnu": sum(s is None for s in spreads),
                          "replay": portefeuille(selection, livres, delai=config["delay_ms"],
                                                horizon=config["holding_ms_after_entry"])})
    if verifier_tranche_preparee(dossier) != manifeste:
        raise ValueError("manifeste modifié pendant l'étude")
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
    if (not indices or any(type(i) is not int or not 0 <= i < len(tranches) for i in indices)
            or len(set(indices)) != len(indices)):
        raise ValueError("indices de tranches absents, invalides ou dupliqués")
    outil_replay = Path(__file__).with_name("codex_portefeuille_delai.py")
    sha_outil_replay = hashlib.sha256(outil_replay.read_bytes()).hexdigest()
    resultats = []
    for i in indices:
        resultats.append(etudier(tranches[i], config))
        print(f"Tranche {len(resultats)}/{len(indices)} terminée", flush=True)
    if (sources != _sources() or brut != a.predeclaration.read_bytes()
            or sha_outil_replay != hashlib.sha256(outil_replay.read_bytes()).hexdigest()):
        raise ValueError("sources modifiées pendant l'étude")
    rapport = {"statut": "EXPLORATOIRE_LOCAL", "economiquement_prouve": False,
               "predeclaration_sha256": hashlib.sha256(brut).hexdigest(),
               "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               "outil_replay_sha256": sha_outil_replay,
               "sources_sha256": sources, "resultats": resultats,
               "limites": ["Capital réinitialisé par tranche et seuil.",
                           "Sorties inconnues censurées par le replay, biais possible.",
                           "Aucune preuve SAFE ou forward indépendante."]}
    with a.sortie.open("x", encoding="utf-8") as f:
        json.dump(rapport, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")
    print(f"Rapport écrit : {a.sortie}", flush=True)


if __name__ == "__main__":
    main()
