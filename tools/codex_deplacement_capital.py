"""Compare les admissions des deux replays exploratoires, hors ligne et sans PnL publié."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_continuite_reference import indexer_identites, livres_de_reference  # noqa: E402
from codex_portefeuille_delai import _sources  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402


def observer(ordres: list[dict], livres: dict, *, delai: int, horizon: int, reference: bool) -> tuple[dict, dict]:
    """Associe chaque signal à son refus, sa candidature ou son admission finale."""
    identites = [o.get("metaorder_id") for o in ordres]
    if any(not isinstance(i, str) or not i for i in identites) or len(set(identites)) != len(identites):
        raise ValueError("identités de métaordres absentes ou dupliquées")
    groupes = {coin: indexer_identites(rows) for coin, rows in livres.items()} if reference else {}
    executer = replay.execute_metaorder
    etats = {i: "HORS_SOURCE_OU_NON_CAUSAL" for i in identites}

    def observer_execution(ordre, rows, **options):
        if reference and not replay.index_des_carnets(rows).points_de_controle(str(ordre.get("metaorder_id") or "")):
            rows = livres_de_reference(ordre, rows, groupes.get(ordre.get("coin"), {})) or []
        trade, raison = executer(ordre, rows, **options, copy_delay_ms=delai)
        etats[ordre["metaorder_id"]] = "CANDIDAT_NON_ADMIS" if trade is not None else str(raison or "REFUS_INCONNU")
        return trade, raison

    with patch.object(replay, "execute_metaorder", observer_execution):
        trades, compte = replay.replay_metaorders(ordres, livres, horizon_ms=horizon,
                                                  require_causal_observation=True, require_local_forward_source=True)
    for trade in trades:
        identite = trade.get("metaorder_id")
        if etats.get(identite) != "CANDIDAT_NON_ADMIS":
            raise ValueError("admission sans candidat unique")
        etats[identite] = "ADMIS"
    if compte.get("completed_positions") != len(trades) or sum(s == "ADMIS" for s in etats.values()) != len(trades):
        raise ValueError("décompte des admissions incohérent")
    return etats, compte


def comparer(ordres: list[dict], ancien: dict, nouveau: dict) -> dict:
    if ancien.keys() != nouveau.keys():
        raise ValueError("populations différentes")
    transitions: Counter[str] = Counter()
    marches: dict[str, Counter[str]] = defaultdict(Counter)
    for ordre in ordres:
        identite, coin = ordre["metaorder_id"], ordre["coin"]
        a, b = ancien[identite], nouveau[identite]
        transitions[f"{a} -> {b}"] += 1
        categorie = ("COMMUN" if a == b == "ADMIS" else "GAGNE" if b == "ADMIS"
                     else "DEPLACE" if a == "ADMIS" else "NON_ADMIS")
        marches[coin][categorie] += 1
    return {"transitions": dict(sorted(transitions.items())),
            "par_marche": {k: dict(v) for k, v in sorted(marches.items())}}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--temoin", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    bruts = [a.temoin.read_bytes(), a.reference.read_bytes()]
    temoin, reference = (json.loads(b) for b in bruts)
    sources = _sources()
    if any(r["sources_sha256"] != sources for r in (temoin, reference)):
        raise ValueError("sources du replay incompatibles")
    if reference["reference_sha256"] != hashlib.sha256(bruts[0]).hexdigest():
        raise ValueError("témoin différent de celui de l'expérience")
    if reference["selection_sha256"] != hashlib.sha256((RACINE / "tools/codex_continuite_reference.py").read_bytes()).hexdigest():
        raise ValueError("sélection modifiée")
    references = {r["tranche"]: r for r in reference["tranches"]}
    if len(references) != len(reference["tranches"]) or not references:
        raise ValueError("tranches de référence invalides")
    resultats = []
    for tranche in temoin["resultats"]:
        nom = tranche["tranche"]
        if not isinstance(nom, str) or Path(nom).name != nom or nom not in references:
            raise ValueError("tranche témoin invalide")
        autre = references.pop(nom)
        candidats = [r for r in tranche["resultats"] if r["delai_ms"] == 60000]
        if len(candidats) != 1:
            raise ValueError("témoin du délai absent ou dupliqué")
        dossier = a.dossier / nom
        manifeste = verifier_tranche_preparee(dossier)
        if any(not manifeste.get(k) or manifeste[k] != r.get(k) for r in (tranche, autre)
               for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente des références")
        with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
            ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
        livres = {}
        with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
            for ligne in flux:
                bloc = json.loads(ligne)
                coin = bloc["coin"]
                if coin in livres or any(r.get("coin") != coin for r in bloc["carnets"]):
                    raise ValueError("identité de carnet incohérente")
                livres[coin] = bloc["carnets"]
        ancien, compte_a = observer(ordres, livres, delai=60000, horizon=120000, reference=False)
        nouveau, compte_b = observer(ordres, livres, delai=60000, horizon=120000, reference=True)
        if compte_a != candidats[0]["comptage"] or compte_b != autre["comptage"]:
            raise ValueError("replay différent des décomptes de référence")
        if verifier_tranche_preparee(dossier) != manifeste:
            raise ValueError("tranche modifiée pendant l'étude")
        resultats.append({"tranche": nom, **{k: manifeste[k] for k in ("sha256_metaordres", "sha256_carnets")},
                          **comparer(ordres, ancien, nouveau)})
        oublier_les_index()
        del livres, ordres
    if references or sources != _sources() or bruts != [a.temoin.read_bytes(), a.reference.read_bytes()]:
        raise ValueError("population ou sources modifiées")
    sortie = {"portee": "ADMISSIONS_EXPLORATOIRES_SANS_PREUVE_PNL", "tranches": resultats,
              "temoin_sha256": hashlib.sha256(bruts[0]).hexdigest(), "reference_sha256": hashlib.sha256(bruts[1]).hexdigest(),
              "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "sources_sha256": sources}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(sortie, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Comparaison écrite : {a.sortie}", flush=True)


if __name__ == "__main__":
    main()
