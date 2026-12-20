"""Teste une fenêtre sans règlement horaire dans le portefeuille PAPER."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_portefeuille_delai import portefeuille  # noqa: E402
from codex_portefeuille_spread import sources as sources_portefeuille  # noqa: E402

from hl_observer.backtesting.copy_vault_book_index import figer_carnets, oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.backtesting.copy_vault_protocol import MAX_TARGET_LAG_MS  # noqa: E402
from hl_observer.funding.funding_times import next_funding_time_ms  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe  # noqa: E402

DELAI_MS = 250
HORIZON_MS = 120_000


def sources() -> dict:
    return {"portefeuille": sources_portefeuille(), "outil": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "calendrier": hashlib.sha256((RACINE / "src/hl_observer/funding/funding_times.py").read_bytes()).hexdigest()}


def garder(signal_ms: object) -> bool:
    if type(signal_ms) is not int or signal_ms <= 0:
        return False
    # L'entrée et la sortie peuvent chacune attendre jusqu'au retard maximal
    # autorisé par le replay. La borne reste connue au moment du signal.
    derniere_sortie = signal_ms + DELAI_MS + 2 * MAX_TARGET_LAG_MS + HORIZON_MS
    prochain = next_funding_time_ms(signal_ms - 1, interval_hours=1)
    return prochain > derniere_sortie


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    livres = {}
    with (tranche / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(row.get("coin") != coin for row in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = figer_carnets(bloc["carnets"])
    try:
        with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
            ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
        retenus = [o for o in ordres if not (_fill_observe(o) and o.get("action") == "ADD")
                   or garder(o.get("signal_ts_ms"))]
        temoin = portefeuille(ordres, livres, delai=DELAI_MS, horizon=HORIZON_MS)
        variante = portefeuille(retenus, livres, delai=DELAI_MS, horizon=HORIZON_MS)
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"tranche": tranche.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "signaux_ecartes": len(ordres) - len(retenus),
            "temoin": temoin, "fenetre_sans_funding": variante}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("racine", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    ref, pre, code = a.reference.read_bytes(), a.predeclaration.read_bytes(), sources()
    c = json.loads(pre)
    if (c["sources"] != code or c["reference_sha256"] != hashlib.sha256(ref).hexdigest()
            or (c["delai_ms"], c["horizon_ms"], c["max_target_lag_ms"]) != (DELAI_MS, HORIZON_MS, MAX_TARGET_LAG_MS)):
        raise ValueError("prédéclaration incompatible")
    resultats, vus = [], set()
    for tranche in json.loads(ref)["tranches"]:
        nom = tranche["tranche"]
        if (not isinstance(nom, str) or not nom.startswith("t") or "/" in nom or "\\" in nom
                or nom in vus or (a.racine / nom).resolve().parent != a.racine.resolve()):
            raise ValueError("tranche invalide")
        vus.add(nom)
        resultat = etudier(a.racine / nom)
        if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
        resultats.append(resultat)
        print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if not resultats or code != sources() or ref != a.reference.read_bytes() or pre != a.predeclaration.read_bytes():
        raise ValueError("entrées modifiées ou vides")
    rapport = {"statut": "PAPER_EXPLORATOIRE_ADAPTATIF", "preuve_economique": False, "resultats": resultats,
               "sources": code, "reference_sha256": hashlib.sha256(ref).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
               "limite": "Capital réinitialisé par tranche, sélection adaptative. Une sortie manquante reste non réconciliable."}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
