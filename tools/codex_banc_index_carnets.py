"""Compare les décisions du replay brut et des carnets figés sur une tranche locale."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_portefeuille_delai import _sources  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_book_index import figer_carnets, oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402


def comparer(ordres: list[dict], livres: dict, *, delai: int, horizon: int) -> dict:
    def decisions(source: dict) -> list:
        return [replay.execute_metaorder(o, source.get(o["coin"], []), horizon_ms=horizon,
                                         copy_delay_ms=delai, require_causal_books=True) for o in ordres]

    oublier_les_index()
    debut = time.perf_counter()
    brut = decisions(livres)
    temps_brut = time.perf_counter() - debut
    oublier_les_index()
    debut = time.perf_counter()
    try:
        figes = {coin: figer_carnets(rows) for coin, rows in livres.items()}
        resultat = decisions(figes)
    finally:
        oublier_les_index()
    temps_fige = time.perf_counter() - debut
    if brut != resultat:
        raise ValueError("décisions ou valeurs différentes avec les carnets figés")
    return {"decisions_identiques": True, "signaux": len(ordres), "secondes_mutables": temps_brut,
            "secondes_figees_avec_copie": temps_fige,
            "motifs": dict(Counter(raison or "EXECUTION" for _, raison in brut))}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    p.add_argument("--limite", type=int, default=12, help="Nombre maximal de signaux, de 1 à 1000")
    p.add_argument("--tranche-index", type=int, default=0, help="Indice de tranche dans la référence")
    args = p.parse_args()
    reference, sources = args.reference.read_bytes(), _sources()
    tranches = json.loads(reference)["tranches"]
    if not 1 <= args.limite <= 1000 or not 0 <= args.tranche_index < len(tranches):
        raise ValueError("limite ou indice de tranche invalide")
    tranche = tranches[args.tranche_index]
    nom = tranche["tranche"]
    if (not isinstance(nom, str) or not nom.startswith("t") or "/" in nom or "\\" in nom
            or (args.dossier / nom).resolve().parent != args.dossier.resolve()):
        raise ValueError("tranche invalide")
    dossier = args.dossier / nom
    manifeste = verifier_tranche_preparee(dossier)
    if any(manifeste.get(k) != tranche.get(k) or not manifeste.get(k)
           for k in ("sha256_metaordres", "sha256_carnets")):
        raise ValueError("identité de tranche différente de la référence")
    with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
        from itertools import islice

        ordres = [json.loads(ligne) for ligne in islice((line for line in flux if line.strip()), args.limite)]
    coins = {o["coin"] for o in ordres}
    livres = {}
    with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(row.get("coin") != coin for row in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            if coin in coins:
                livres[coin] = bloc["carnets"]
    if not ordres or not livres:
        raise ValueError("échantillon vide")
    resultat = comparer(ordres, livres, delai=60_000, horizon=120_000)
    if (verifier_tranche_preparee(dossier) != manifeste or sources != _sources()
            or reference != args.reference.read_bytes()):
        raise ValueError("entrées ou sources modifiées")
    rapport = {"portee": "COMPARAISON_TECHNIQUE_LOCALE", "preuve_economique": False,
               "tranche": nom, "limite": args.limite,
               "manifestes": {k: manifeste[k] for k in ("sha256_metaordres", "sha256_carnets")},
               "reference_sha256": hashlib.sha256(reference).hexdigest(), "sources": sources,
               "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "resultat": resultat}
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps(resultat, ensure_ascii=True))


if __name__ == "__main__":
    main()
