"""Explique les carnets indisponibles d'une étude de forme déjà figée."""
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


def diagnostiquer(tranche: Path) -> dict:
    manifeste = etude.verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        cibles = etude.audit.echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"],
                                        etude.audit.PARAMETRES)
    livres = etude.charger_livres(tranche, {r["coin"] for r in cibles})
    index = {}
    for coin, rows in livres.items():
        continus, refus = index_des_carnets(figer_carnets(rows)).continus()
        if not refus:
            figes = figer_carnets(continus)
            index[coin] = (figes, index_des_carnets(figes))
    classes, raisons = Counter(), Counter()
    try:
        for ordre in cibles:
            coin, ts = ordre.get("coin"), ordre.get("signal_ts_ms")
            rows, ix = index.get(coin, ([], None))
            ref, _ = (_last_at_or_before(rows, ts, etude.CONFIG["age_max_ms"], ix)
                      if type(ts) is int and ts > 0 else (None, None))
            classe = etude.classer(ordre, ref)
            classes[classe] += 1
            if classe != "CARNET_INCONNU":
                continue
            if not _fill_observe(ordre, externe=True):
                raise ValueError("classe incoherente avec le signal")
            if coin not in index:
                raison = "SERIE_ABSENTE_OU_INVALIDE"
            elif ref is None:
                raison = "AUCUN_CARNET_DANS_LA_FENETRE_CAUSALE"
            elif not _bbo_observe(ref, coin, externe=True):
                raison = "ORIGINE_OU_NIVEAUX_INVALIDES"
            else:
                raise ValueError("raison de rejet inconnue")
            raisons[raison] += 1
    finally:
        oublier_les_index()
    if etude.verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"classes": dict(classes), "raisons": dict(raisons)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--resultat", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut = a.resultat.read_bytes()
    resultat = json.loads(brut)
    pre = a.predeclaration.read_bytes()
    declaration = json.loads(pre)
    manifeste = etude.verifier_tranche_preparee(a.tranche)
    if (resultat.get("tranche") != a.tranche.name or resultat.get("sources") != etude.identite()
            or resultat.get("predeclaration_sha256") != hashlib.sha256(pre).hexdigest()
            or declaration.get("tranche") != a.tranche.name
            or any(declaration.get(k) != manifeste.get(k) for k in ("sha256_metaordres", "sha256_carnets"))):
        raise ValueError("résultat ou sources incompatibles")
    diagnostic = diagnostiquer(a.tranche)
    if (diagnostic["classes"] != resultat["classes"] or a.resultat.read_bytes() != brut
            or a.predeclaration.read_bytes() != pre or etude.identite() != resultat["sources"]):
        raise ValueError("diagnostic non reproductible")
    diagnostic.update({"resultat_sha256": hashlib.sha256(brut).hexdigest(),
                       "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
                       "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                       "sources": resultat["sources"], "preuve_economique": False})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(diagnostic, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps(diagnostic["raisons"]))


if __name__ == "__main__":
    main()
