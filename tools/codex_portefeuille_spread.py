"""Compare en PAPER le témoin et un filtre de spread connu au signal."""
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

from codex_ablation_liquidite import sources as sources_ablation  # noqa: E402
from codex_etude_liquidite_signal import features  # noqa: E402
from codex_portefeuille_delai import portefeuille  # noqa: E402

from hl_observer.backtesting.copy_vault_book_index import figer_carnets, oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe  # noqa: E402


def sources() -> dict:
    dependances = ("tools/codex_portefeuille_delai.py",
                   "src/hl_observer/backtesting/copy_vault_replay_coverage.py")
    return {"ablation": sources_ablation(), "outil": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "dependances": {p: hashlib.sha256((RACINE / p).read_bytes()).hexdigest() for p in dependances}}


def garder(ordre: dict, livres: dict[str, list[dict]]) -> bool:
    mesure = features(ordre, livres.get(ordre.get("coin"), []))
    return mesure is not None and mesure["spread_bps"] <= 10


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
        # Le témoin et la variante partagent le même univers de départ.
        # Les autres actions restent présentes pour préserver les règles du replay.
        retenus = [o for o in ordres if not (_fill_observe(o) and o.get("action") == "ADD")
                   or garder(o, livres)]
        temoin = portefeuille(ordres, livres, delai=250, horizon=120_000)
        variante = portefeuille(retenus, livres, delai=250, horizon=120_000)
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"tranche": tranche.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "signaux_ecartes": len(ordres) - len(retenus),
            "temoin": temoin, "spread": variante}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("racine", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--resultat-precedent", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    reference, pre, empreintes = a.reference.read_bytes(), a.predeclaration.read_bytes(), sources()
    precedent = a.resultat_precedent.read_bytes()
    config = json.loads(pre)
    if (config["sources"] != empreintes or config["reference_sha256"] != hashlib.sha256(reference).hexdigest()
            or config["prior_result_sha256"] != hashlib.sha256(precedent).hexdigest()
            or (config["spread_max_bps"], config["delai_ms"], config["horizon_ms"]) != (10, 250, 120_000)):
        raise ValueError("prédéclaration incompatible")
    anciens = {r["tranche"]: r for r in json.loads(precedent)["resultats"]}
    resultats, vus = [], set()
    for tranche in json.loads(reference)["tranches"]:
        nom = tranche["tranche"]
        if (not isinstance(nom, str) or not nom.startswith("t") or "/" in nom or "\\" in nom
                or nom in vus or (a.racine / nom).resolve().parent != a.racine.resolve()):
            raise ValueError("tranche invalide")
        vus.add(nom)
        resultat = etudier(a.racine / nom)
        if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
        ancien = anciens.get(nom)
        if ancien is None or any(ancien[k] != resultat[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("ablation incompatible")
        comptes = ancien["comptes"]["spread"]
        if resultat["signaux_ecartes"] != comptes.get("ecarte_admis", 0) + comptes.get("ecarte_refus", 0):
            raise ValueError("filtre différent de l'ablation")
        resultats.append(resultat)
        print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if (not resultats or set(anciens) != vus or sources() != empreintes
            or reference != a.reference.read_bytes() or pre != a.predeclaration.read_bytes()
            or precedent != a.resultat_precedent.read_bytes()):
        raise ValueError("entrées modifiées ou vides")
    rapport = {"statut": "PAPER_EXPLORATOIRE_ADAPTATIF", "preuve_economique": False, "resultats": resultats,
               "sources": empreintes, "reference_sha256": hashlib.sha256(reference).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
               "limite": "Capital réinitialisé par tranche. PnL censuré si couverture incomplète. Aucun OOS indépendant."}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
