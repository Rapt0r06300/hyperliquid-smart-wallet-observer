"""Teste des filtres de liquidité observables au signal sur un replay PAPER isolé."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_portefeuille_delai import _sources  # noqa: E402

from hl_observer.backtesting.copy_vault_book_index import (  # noqa: E402
    _last_at_or_before,
    figer_carnets,
    index_des_carnets,
    oublier_les_index,
)
from hl_observer.backtesting.copy_vault_executable import execute_metaorder  # noqa: E402
from hl_observer.backtesting.copy_vault_execution_math import _book_side, _walk_quote_notional  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.backtesting.copy_vault_protocol import MAX_REFERENCE_LAG_MS, NOTIONAL_USD  # noqa: E402
from hl_observer.research.semantic_availability import (  # noqa: E402
    _bbo_observe,
    _fill_observe,
    _profondeur_prouvee,
)


def sources() -> dict:
    return {"replay": _sources(), "outil": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "sondage": hashlib.sha256((RACINE / "src/hl_observer/research/semantic_availability.py").read_bytes()).hexdigest()}


def features(ordre: dict, livres: list[dict]) -> dict | None:
    """Ne lit que le carnet disponible au signal et ses niveaux visibles."""
    ts, coin, direction = ordre.get("signal_ts_ms"), ordre.get("coin"), ordre.get("direction")
    if (type(ts) is not int or ts <= 0 or type(direction) is not int or direction not in (-1, 1)
            or not isinstance(coin, str) or not coin):
        return None
    continus, refus = index_des_carnets(livres).continus()
    if refus:
        return None
    ref, age = _last_at_or_before(continus, ts, MAX_REFERENCE_LAG_MS)
    if ref is None or age is None or not _bbo_observe(ref, coin):
        return None
    try:
        bid, ask = float(ref["bid"]), float(ref["ask"])
        if not math.isfinite(bid + ask) or not 0 < bid < ask:
            return None
        cote = "asks5" if direction == 1 else "bids5"
        niveaux = _book_side(ref, cote, expected_best=ask if direction == 1 else bid,
                             descending=direction == -1)
        profondeur = niveaux is not None and _walk_quote_notional(niveaux, NOTIONAL_USD) is not None
        return {"age_ms": age, "spread_bps": (ask - bid) / ((ask + bid) / 2) * 10_000,
                "profondeur_entree": bool(profondeur)}
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def filtre(mesure: dict | None, config: dict) -> bool:
    return bool(mesure is not None and mesure["age_ms"] <= config["age_max_ms"]
                and mesure["spread_bps"] <= config["spread_max_bps"] and mesure["profondeur_entree"])


def etudier(tranche: Path, config: dict) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    livres = {}
    with (tranche / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(row.get("coin") != coin for row in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = figer_carnets(bloc["carnets"])
    comptes = Counter()
    try:
        with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
            for ligne in flux:
                ordre = json.loads(ligne)
                if not isinstance(ordre, dict):
                    raise ValueError("métaordre invalide")
                if not _fill_observe(ordre) or ordre.get("action") != "ADD":
                    continue
                rows = livres.get(ordre.get("coin"), [])
                mesure = features(ordre, rows)
                garde = filtre(mesure, config)
                resultat, raison = execute_metaorder(ordre, rows, horizon_ms=config["horizon_ms"],
                    copy_delay_ms=config["delai_ms"], require_causal_books=True)
                admis = resultat is not None and _profondeur_prouvee(resultat)
                etiquette = "admis" if admis else "refus"
                comptes["total"] += 1
                comptes["mesure_absente"] += mesure is None
                comptes[f"temoin_{etiquette}"] += 1
                comptes[f"{'garde' if garde else 'ecarte'}_{etiquette}"] += 1
                if not admis:
                    comptes["motif_" + (raison or "INCONNU")] += 1
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"tranche": tranche.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "comptes": dict(comptes)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("racine", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    reference, pre, empreintes = a.reference.read_bytes(), a.predeclaration.read_bytes(), sources()
    config = json.loads(pre)
    if (config["sources"] != empreintes or config["reference_sha256"] != hashlib.sha256(reference).hexdigest()
            or (config["delai_ms"], config["horizon_ms"]) != (250, 120_000)
            or config["age_max_ms"] != 1000 or config["spread_max_bps"] != 10):
        raise ValueError("prédéclaration incompatible")
    resultats, vus = [], set()
    for tranche in json.loads(reference)["tranches"]:
        nom = tranche["tranche"]
        if (not isinstance(nom, str) or not nom.startswith("t") or "/" in nom or "\\" in nom
                or nom in vus or (a.racine / nom).resolve().parent != a.racine.resolve()):
            raise ValueError("tranche invalide")
        vus.add(nom)
        resultat = etudier(a.racine / nom, config)
        if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
        resultats.append(resultat)
        print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if not resultats or sources() != empreintes or reference != a.reference.read_bytes() or pre != a.predeclaration.read_bytes():
        raise ValueError("entrées modifiées ou vides")
    rapport = {"statut": "EXPLORATOIRE_LOCAL", "preuve_economique": False, "resultats": resultats,
               "sources": empreintes, "reference_sha256": hashlib.sha256(reference).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
               "limite": "Admissibilité individuelle a posteriori, sans PnL de portefeuille ni preuve de fill réel."}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
