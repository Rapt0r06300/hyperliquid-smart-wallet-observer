"""Etudie la variation du spread observe avant un signal Copy-Vault."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE, RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from hl_observer.research.semantic_availability import _bbo_observe, _fill_observe  # noqa: E402
from tools import codex_etude_desaccord_vaults as base  # noqa: E402
from tools.codex_etude_reconstitution_l2 import _reference, indexer  # noqa: E402
from tools.codex_identite_etude import identite_etude  # noqa: E402

CONFIG = {"recul_ms": 10_000, "age_max_ms": 2_500, "variation_bps": "1",
          "delay_ms": 250, "holding_ms": 30_000, "notional_usd": 50}
GROUPES = ("ETROIT", "ELARGI", "STABLE")


def identite() -> str:
    return identite_etude(RACINE, (*base.OUTILS, "tools/codex_etude_variation_spread.py"))["sha256"]


def classer(signal: dict, index: tuple[list[int], list[dict]]) -> str:
    ts, coin, sens = (signal.get(k) for k in ("signal_ts_ms", "coin", "direction"))
    if (signal.get("action") != "ADD" or not _fill_observe(signal, externe=True)
            or type(ts) is not int or ts <= CONFIG["recul_ms"]
            or not isinstance(coin, str) or not coin or type(sens) is not int or sens not in (-1, 1)):
        return "SIGNAL_INCONNU"
    avant = _reference(index, ts - CONFIG["recul_ms"], CONFIG["age_max_ms"])
    actuel = _reference(index, ts - 1, CONFIG["age_max_ms"] - 1)
    if avant is None or actuel is None:
        return "CARNET_INSUFFISANT"
    if not all(_bbo_observe(r, coin, externe=True) and not r.get("checkpoint_id")
               for r in (avant, actuel)):
        return "CARNET_INVALIDE"
    if (avant["received_at_ms"] >= actuel["received_at_ms"]
            or avant["exchange_ts_ms"] >= actuel["exchange_ts_ms"]):
        return "CARNET_NON_CHRONOLOGIQUE"
    if (avant["connection_id"], avant["l2_gap_epoch"]) != (actuel["connection_id"], actuel["l2_gap_epoch"]):
        return "RUPTURE_L2"

    def spread_bps(row: dict) -> Decimal:
        bid, ask = Decimal(str(row["bid"])), Decimal(str(row["ask"]))
        return (ask - bid) * Decimal(20_000) / (ask + bid)

    variation = spread_bps(actuel) - spread_bps(avant)
    seuil = Decimal(CONFIG["variation_bps"])
    return "ETROIT" if variation <= -seuil else "ELARGI" if variation >= seuil else "STABLE"


def etudier(tranche: Path) -> dict:
    manifeste = base.verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        signaux = base.audit.echantillon(flux, manifeste["tranche_debut_ms"],
                                         manifeste["tranche_fin_ms"], base.audit.PARAMETRES)
    livres = base.charger_livres(tranche, {r["coin"] for r in signaux})
    indexes = {coin: indexer(rows) for coin, rows in livres.items()}
    groupes = {k: [] for k in ("TEMOIN", *GROUPES)}
    comptes = Counter()
    for signal in signaux:
        classe = classer(signal, indexes.get(signal.get("coin"), ([], [])))
        comptes[classe] += 1
        if classe in GROUPES:
            groupes[classe].append(signal)
            groupes["TEMOIN"].append(signal)
    replays = {
        nom: (base.rejouer(rows, livres, taille=CONFIG["notional_usd"],
                           delai=CONFIG["delay_ms"], horizon=CONFIG["holding_ms"]) if rows else None)
        for nom, rows in groupes.items()
    }
    if base.verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiee pendant l'etude")
    return {"classes": dict(comptes), "signaux_groupes": {k: len(v) for k, v in groupes.items()},
            "replays": replays, "preuve_economique": False,
            "limites": ["Corpus externe deja explore, sans preuve OOS ou forward.",
                        "Le spread n'identifie pas la cause du changement.",
                        "Chaque groupe utilise un portefeuille distinct de 100 USD."]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    pre, ref, code = a.predeclaration.read_bytes(), a.reference.read_bytes(), identite()
    config = json.loads(pre)
    manifeste = base.verifier_tranche_preparee(a.tranche)
    refs = [r for r in json.loads(ref)["tranches"] if r.get("tranche") == a.tranche.name]
    cles = ("sha256_metaordres", "sha256_carnets")
    if (config.get("sources") != code or config.get("parametres") != CONFIG
            or config.get("mode") != "EXPLORATORY_EXTERNAL_ALREADY_SEEN"
            or config.get("tranche") != a.tranche.name or config.get("echantillon") != base.audit.PARAMETRES
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest() or len(refs) != 1
            or any(config.get(k) != manifeste.get(k) or refs[0].get(k) != manifeste.get(k) for k in cles)):
        raise ValueError("preengagement ou reference incompatible")
    resultat = etudier(a.tranche)
    if code != identite() or pre != a.predeclaration.read_bytes() or ref != a.reference.read_bytes():
        raise ValueError("sources modifiees pendant l'etude")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
                     "reference_sha256": hashlib.sha256(ref).hexdigest(), "tranche": a.tranche.name})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"classes": resultat["classes"], "groupes": resultat["signaux_groupes"]}))


if __name__ == "__main__":
    main()
