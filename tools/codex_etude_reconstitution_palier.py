"""Étudie la profondeur au même prix avant un signal Copy-Vault."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_etude_reconstitution_l2 import _profondeur, _reference, indexer  # noqa: E402
from codex_portefeuille_delai import _sources, portefeuille  # noqa: E402

from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.normalization.l2_book import normalize_l2_levels  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe  # noqa: E402

PARAMETRES = {"recul_ms": 10_000, "retard_max_ms": 5_000, "seuil": 0.1,
              "delai_ms": 250, "horizon_ms": 120_000}


def sources() -> dict:
    chemins = ("tools/codex_etude_reconstitution_palier.py", "tools/codex_etude_reconstitution_l2.py",
               "tools/codex_portefeuille_delai.py", "src/hl_observer/research/semantic_availability.py")
    return {"replay": _sources(), "outils": {p: hashlib.sha256((RACINE / p).read_bytes()).hexdigest()
                                           for p in chemins}}


def classer(ordre: dict, index: tuple[list[int], list[dict]]) -> str:
    if ordre.get("action") != "ADD":
        return "HORS_PERIMETRE"
    signal, sens, coin = ordre.get("signal_ts_ms"), ordre.get("direction"), ordre.get("coin")
    if (not _fill_observe(ordre) or type(signal) is not int or signal <= PARAMETRES["recul_ms"]
            or type(sens) is not int or sens not in (-1, 1) or not isinstance(coin, str) or not coin):
        return "SIGNAL_INCONNU"
    avant = _reference(index, signal - PARAMETRES["recul_ms"], PARAMETRES["retard_max_ms"])
    actuel = _reference(index, signal, PARAMETRES["retard_max_ms"])
    if avant is None or actuel is None:
        return "HISTORIQUE_INSUFFISANT"
    if _profondeur(avant, coin, sens) is None or _profondeur(actuel, coin, sens) is None:
        return "CARNET_INVALIDE"
    if (avant["connection_id"], avant["l2_gap_epoch"]) != (actuel["connection_id"], actuel["l2_gap_epoch"]):
        return "RUPTURE_L2"
    cote = "ask" if sens == 1 else "bid"
    niveaux = [normalize_l2_levels(r.get(cote + "s5"), side=cote) for r in (avant, actuel)]
    if any(n is None for n in niveaux):
        return "CARNET_INVALIDE"
    (prix_avant, taille_avant), (prix_actuel, taille_actuelle) = (n[0] for n in niveaux)
    if prix_avant != prix_actuel:
        return "PRIX_DEPLACE"
    variation = (taille_actuelle - taille_avant) / (taille_actuelle + taille_avant)
    return "RECONSTITUTION" if variation >= PARAMETRES["seuil"] else "AUTRE_AU_MEME_PRIX"


def etudier(dossier: Path) -> dict:
    manifeste = verifier_tranche_preparee(dossier)
    with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
    indexes, livres = {}, {}
    with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(r.get("coin") != coin for r in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = bloc["carnets"]
            indexes[coin] = indexer(livres[coin])
    comptes: Counter[str] = Counter()
    temoin, filtre = [], []
    for ordre in ordres:
        groupe = classer(ordre, indexes.get(ordre.get("coin"), ([], [])))
        comptes[groupe] += 1
        if groupe in ("RECONSTITUTION", "AUTRE_AU_MEME_PRIX"):
            temoin.append(ordre)
        if groupe == "RECONSTITUTION":
            filtre.append(ordre)
    try:
        resultats = {nom: portefeuille(selection, livres, delai=PARAMETRES["delai_ms"],
                                        horizon=PARAMETRES["horizon_ms"])
                     for nom, selection in (("temoin", temoin), ("filtre", filtre))}
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(dossier) != manifeste:
        raise ValueError("tranche modifiée")
    return {"tranche": dossier.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "groupes": dict(comptes), "replays": resultats}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("racine", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    pre, code = a.predeclaration.read_bytes(), sources()
    config = json.loads(pre)
    if config["sources"] != code or config["parametres"] != PARAMETRES:
        raise ValueError("prédéclaration incompatible")
    resultats, vus = [], set()
    for t in config["tranches"]:
        nom = t["tranche"]
        if not isinstance(nom, str) or not nom.startswith("t") or "/" in nom or "\\" in nom or nom in vus:
            raise ValueError("tranche invalide")
        if (a.racine / nom).resolve().parent != a.racine.resolve():
            raise ValueError("tranche hors racine")
        vus.add(nom)
        resultat = etudier(a.racine / nom)
        if any(resultat[k] != t[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente de la prédéclaration")
        resultats.append(resultat)
        print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if not resultats or sources() != code or a.predeclaration.read_bytes() != pre:
        raise ValueError("entrées modifiées ou vides")
    rapport = {"statut": "PAPER_EXPLORATOIRE", "preuve_economique": False, "sources": code,
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(), "resultats": resultats,
               "limite": "Taille affichée au meilleur prix inchangé, pas flux d'ordres natifs. Capital par tranche."}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
