"""Mesure hors ligne la disponibilité des métadonnées au signal du replay."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_identite_etude import identite_etude  # noqa: E402
from codex_portefeuille_delai import _sources  # noqa: E402
from codex_precision_dimensionnement import empreinte, examiner_taille  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.collection.forward_poll_fills import is_local_forward_source  # noqa: E402
from hl_observer.datasets import sz_decimals_certifies as precision  # noqa: E402


def mesurer(ordres: list[dict], livres: dict, historique: dict, *, delai: int, horizon: int,
            notionnel: float) -> dict:
    compte: Counter[str] = Counter()
    marches: dict[str, Counter[str]] = defaultdict(Counter)
    for ordre in ordres:
        if (not is_local_forward_source(ordre.get("signal_source"))
                or ordre.get("signal_time_basis") != "LOCAL_RECEIPT"
                or ordre.get("causal_forward_eligible") is not True):
            continue
        coin = ordre["coin"]
        trade, _ = replay.execute_metaorder(ordre, livres.get(coin, []), horizon_ms=horizon,
                                             copy_delay_ms=delai, notional_usd=notionnel,
                                             require_causal_books=True)
        if trade is None:
            continue
        instant = ordre.get("signal_ts_ms")
        if type(instant) is not int or instant <= 0:
            categorie = "SIGNAL_SANS_RECEPTION_PROUVEE"
        else:
            sz = precision.precision_a(historique, coin, instant)
            categorie = examiner_taille(trade, {} if sz is None else {coin: sz})
        compte[categorie] += 1
        marches[coin][categorie] += 1
    return {"total": dict(sorted(compte.items())),
            "par_marche": {k: dict(sorted(v.items())) for k, v in sorted(marches.items())}}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut, pre = a.reference.read_bytes(), a.predeclaration.read_bytes()
    ref, config = json.loads(brut), json.loads(pre)
    outils = ("tools/codex_precision_causale.py", "tools/codex_precision_dimensionnement.py",
              "tools/codex_portefeuille_delai.py")
    identite_sources = identite_etude(RACINE, outils)
    sources = _sources()
    if ref["sources_sha256"] != sources:
        raise ValueError("sources du replay incompatibles")
    historique, rapport = precision.lire_historique(RACINE)
    identite = empreinte([historique, rapport])
    resultats, vus = [], set()
    for tranche in ref["tranches"]:
        nom = tranche["tranche"]
        if not isinstance(nom, str) or Path(nom).name != nom or not nom.startswith("t") or nom in vus:
            raise ValueError("tranche invalide ou dupliquée")
        vus.add(nom)
        dossier = a.dossier / nom
        manifeste = verifier_tranche_preparee(dossier)
        if any(not manifeste.get(k) or manifeste[k] != tranche.get(k) for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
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
        mesure = mesurer(ordres, livres, historique, delai=config["delai_ms"], horizon=config["horizon_ms"],
                         notionnel=50)
        attendu = tranche["mesures"]["50"]["comptage"]
        candidats = sum(attendu.get(k, 0) for k in ("completed_positions", "portfolio_capacity_rejected",
            "capital_margin_rejected", "capital_cost_reserve_rejected", "capital_accounting_unmeasurable",
            "capital_finalization_rejected", "DUPLICATE_TRADE_ID_REJECTED"))
        if sum(mesure["total"].values()) != candidats or verifier_tranche_preparee(dossier) != manifeste:
            raise ValueError("candidats ou tranche différents du témoin")
        resultats.append({"tranche": nom, **{k: manifeste[k] for k in ("sha256_metaordres", "sha256_carnets")},
                          "mesure": mesure})
        oublier_les_index()
        del livres, ordres
    if (not resultats or sources != _sources() or empreinte(precision.lire_historique(RACINE)) != identite
            or identite_sources != identite_etude(RACINE, outils)
            or brut != a.reference.read_bytes() or pre != a.predeclaration.read_bytes()):
        raise ValueError("entrées modifiées pendant la mesure")
    sortie = {"portee": "SCREENING_CAUSAL_EXPLORATOIRE", "preuve_economique": False,
              "historique_sha256": identite, "rapport_precision": rapport, "sources_replay": sources,
              "identite_etude": identite_sources,
              "reference_sha256": hashlib.sha256(brut).hexdigest(), "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
              "sources_precision": hashlib.sha256(Path(precision.__file__).read_bytes()).hexdigest(),
              "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "tranches": resultats}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(sortie, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Contrôle causal écrit : {a.sortie}", flush=True)


if __name__ == "__main__":
    main()
