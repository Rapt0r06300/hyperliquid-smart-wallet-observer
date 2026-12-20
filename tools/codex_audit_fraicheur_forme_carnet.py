"""Mesure les âges des carnets reçus avant les signaux de l'étude de forme."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

import codex_etude_forme_carnet as etude
from hl_observer.backtesting.copy_vault_book_index import (
    _last_at_or_before, figer_carnets, index_des_carnets, oublier_les_index,
)
from hl_observer.research.semantic_availability import _bbo_observe, _fill_observe


def tranche_age(age: int | None) -> str:
    if type(age) is not int or age < 0:
        return "INCONNU"
    if age <= 1_000:
        return "0_1S"
    if age <= 5_000:
        return "1_5S"
    if age <= 30_000:
        return "5_30S"
    return "PLUS_DE_30S"


def mesurer(tranche: Path) -> dict:
    manifeste = etude.verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = etude.audit.echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"],
                                         etude.audit.PARAMETRES)
    livres = etude.charger_livres(tranche, {r["coin"] for r in ordres})
    index = {}
    for coin, rows in livres.items():
        continus, refus = index_des_carnets(figer_carnets(rows)).continus()
        if not refus:
            figes = figer_carnets(continus)
            index[coin] = (figes, index_des_carnets(figes))
    ages, controles = Counter(), Counter()
    try:
        for ordre in ordres:
            if not _fill_observe(ordre, externe=True):
                ages["INCONNU"] += 1
                continue
            ts, coin = ordre["signal_ts_ms"], ordre.get("coin")
            rows, ix = index.get(coin, ([], None))
            ref, age = _last_at_or_before(rows, ts, ts, ix)
            if ref is None or not _bbo_observe(ref, coin, externe=True):
                ages["AUCUN_CARNET_CAUSAL_VALIDE"] += 1
                continue
            categorie = tranche_age(age)
            ages[categorie] += 1
            if categorie == "0_1S":
                complet = all(isinstance(ref.get(k), list) and len(ref[k]) == 5 for k in ("bids5", "asks5"))
                controles["CINQ_NIVEAUX_DES_DEUX_COTES" if complet else "AUTRE_PROFONDEUR"] += 1
    finally:
        oublier_les_index()
    if etude.verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"ages": dict(ages), "controles_0_1s": dict(controles), "preuve_economique": False}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--resultat", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    pre, resultat = a.predeclaration.read_bytes(), a.resultat.read_bytes()
    d, r, code = json.loads(pre), json.loads(resultat), etude.identite()
    manifeste = etude.verifier_tranche_preparee(a.tranche)
    if (r.get("sources") != code or r.get("tranche") != a.tranche.name or d.get("tranche") != a.tranche.name
            or r.get("predeclaration_sha256") != hashlib.sha256(pre).hexdigest()
            or any(d.get(k) != manifeste.get(k) for k in ("sha256_metaordres", "sha256_carnets"))):
        raise ValueError("étude ou sources incompatibles")
    rapport = mesurer(a.tranche)
    if (sum(rapport["ages"].values()) != sum(r["classes"].values()) or code != etude.identite()
            or pre != a.predeclaration.read_bytes() or resultat != a.resultat.read_bytes()):
        raise ValueError("entrées modifiées")
    rapport.update({"tranche": a.tranche.name, "sources": code,
                    "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
                    "resultat_sha256": hashlib.sha256(resultat).hexdigest()})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps(rapport["ages"]))


if __name__ == "__main__":
    main()
