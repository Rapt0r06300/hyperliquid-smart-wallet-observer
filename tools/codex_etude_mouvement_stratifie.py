"""Rejeu exploratoire du mouvement préalable sur un échantillon stratifié."""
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

from codex_audit_couverture_mouvement import (  # noqa: E402
    PARAMETRES,
    charger_livres,
    echantillon,
    identite_sources,
    indexer,
    verifier_tranche_preparee,
)
from codex_etude_mouvement_precedent import classer  # noqa: E402
from codex_etude_taille_portefeuille import rejouer  # noqa: E402


def sources_rejeu() -> dict:
    return {"dependances": identite_sources(),
            "outil": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def partitionner(rows: list[dict], index: dict) -> tuple[dict, dict]:
    groupes = {nom: [] for nom in ("ALIGNE", "OPPOSE", "STABLE")}
    comptes = Counter()
    for row in rows:
        groupe = classer(row, index.get(row.get("coin"), ([], [])),
                         recul_ms=PARAMETRES["recul_ms"], retard_max_ms=PARAMETRES["retard_max_ms"])
        comptes[groupe] += 1
        if groupe in groupes:
            groupes[groupe].append(row)
    return groupes, dict(comptes)


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        rows = echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"], PARAMETRES)
    livres = charger_livres(tranche, {r["coin"] for r in rows})
    index = {coin: indexer(rs) for coin, rs in livres.items()}
    groupes, comptes = partitionner(rows, index)
    admissibles = sorted((r for groupe in groupes.values() for r in groupe),
                         key=lambda r: (r["signal_ts_ms"], r["metaorder_id"]))
    selections = {"TEMOIN_ADMISSIBLE": admissibles, **groupes}
    replays = {nom: (rejouer(rs, livres, taille=50, delai=250, horizon=300_000) if rs else None)
               for nom, rs in selections.items()}
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiee")
    return {"tranche": manifeste["identite"], "echantillon": len(rows), "groupes": comptes,
            "replays": replays, "abstention_pnl_usd_exact": "0", "preuve_economique": False,
            "portee": "EXPLORATOIRE_ECHANTILLON_EXTERNE_NON_EXECUTABLE_EN_LIGNE"}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut, ref = a.predeclaration.read_bytes(), a.reference.read_bytes()
    config, code = json.loads(brut), sources_rejeu()
    manifeste = verifier_tranche_preparee(a.tranche)
    correspondances = [t for t in json.loads(ref)["tranches"] if t.get("tranche") == a.tranche.name]
    if (config.get("sources") != code or config.get("parametres") != PARAMETRES
            or config.get("tranche") != a.tranche.name or len(correspondances) != 1
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest()
            or config.get("execution") != {"taille_usd": 50, "delai_ms": 250, "horizon_ms": 300_000}
            or any(config.get(k) != manifeste.get(k) or correspondances[0].get(k) != manifeste.get(k)
                   for k in ("sha256_metaordres", "sha256_carnets"))):
        raise ValueError("predeclaration ou reference incompatible")
    resultat = etudier(a.tranche)
    if code != sources_rejeu() or a.predeclaration.read_bytes() != brut or a.reference.read_bytes() != ref:
        raise ValueError("sources modifiees pendant le rejeu")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(brut).hexdigest()})
    with a.sortie.open("x", encoding="utf-8") as f:
        json.dump(resultat, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")
    print(json.dumps({"groupes": resultat["groupes"], "preuve_economique": False}))


if __name__ == "__main__":
    main()
