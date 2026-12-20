"""Diagnostique la disponibilite des carnets de l'etude de spread."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from bisect import bisect_right
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE, RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from hl_observer.research.semantic_availability import _bbo_observe, _fill_observe  # noqa: E402
from tools import codex_etude_variation_spread as etude  # noqa: E402


def observation(index: tuple[list[int], list[dict]], cible: int, coin: str, *, instant_mesure: int | None = None) -> dict:
    dates, rows = index
    i = bisect_right(dates, cible) - 1
    if i < 0:
        return {"statut": "ABSENT", "age_ms": None}
    age = (cible if instant_mesure is None else instant_mesure) - dates[i]
    if i > 0 and dates[i - 1] == dates[i]:
        return {"statut": "AMBIGU", "age_ms": age}
    if age > etude.CONFIG["age_max_ms"]:
        return {"statut": "PERIME", "age_ms": age}
    if not _bbo_observe(rows[i], coin, externe=True) or rows[i].get("checkpoint_id"):
        return {"statut": "INVALIDE", "age_ms": age}
    return {"statut": "VALIDE", "age_ms": age}


def quantiles(ages: list[int]) -> dict:
    if not ages:
        return {"n": 0, "p50_ms": None, "p90_ms": None, "max_ms": None}
    valeurs = sorted(ages)
    n = len(valeurs)
    return {"n": n, "p50_ms": valeurs[(n - 1) // 2],
            "p90_ms": valeurs[(9 * n - 1) // 10], "max_ms": valeurs[-1]}


def diagnostiquer(tranche: Path) -> dict:
    base = etude.base
    manifeste = base.verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        signaux = base.audit.echantillon(flux, manifeste["tranche_debut_ms"],
                                         manifeste["tranche_fin_ms"], base.audit.PARAMETRES)
    livres = base.charger_livres(tranche, {r["coin"] for r in signaux})
    indexes = {coin: etude.indexer(rows) for coin, rows in livres.items()}
    comptes = {"avant": Counter(), "signal": Counter()}
    ages = {"avant": [], "signal": []}
    croisements = Counter()
    classes = Counter()
    for signal in signaux:
        ts, coin = signal.get("signal_ts_ms"), signal.get("coin")
        if type(ts) is not int or ts <= etude.CONFIG["recul_ms"] or not _fill_observe(signal, externe=True):
            classes["SIGNAL_INCONNU"] += 1
            continue
        index = indexes.get(coin, ([], []))
        a = observation(index, ts - etude.CONFIG["recul_ms"], coin)
        b = observation(index, ts - 1, coin, instant_mesure=ts)
        for nom, obs in (("avant", a), ("signal", b)):
            comptes[nom][obs["statut"]] += 1
            if obs["age_ms"] is not None:
                ages[nom].append(obs["age_ms"])
        croisements[a["statut"] + "/" + b["statut"]] += 1
        classes[etude.classer(signal, index)] += 1
    if base.verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiee")
    return {"signaux": len(signaux), "comptes": {k: dict(v) for k, v in comptes.items()},
            "ages_tous_carnets_anterieurs": {k: quantiles(v) for k, v in ages.items()},
            "croisements": dict(croisements), "classes": dict(classes),
            "manifeste": manifeste, "preuve_economique": False}


def sources() -> dict:
    return {"etude": etude.identite(), "diagnostic_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    ident = sources()
    resultat = diagnostiquer(a.tranche)
    if ident != sources():
        raise ValueError("sources modifiees")
    resultat.update({"sources": ident, "parametres": etude.CONFIG, "echantillon": etude.base.audit.PARAMETRES})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=True, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"comptes": resultat["comptes"], "croisements": resultat["croisements"]}))


if __name__ == "__main__":
    main()
