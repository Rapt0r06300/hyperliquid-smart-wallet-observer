"""Étudie la concentration du côté exécuté du carnet au signal, hors PAPER certifié."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

import codex_audit_sens_recent as audit  # noqa: E402
from codex_etude_rejeu_telechargements import charger_livres  # noqa: E402
from codex_etude_taille_portefeuille import rejouer  # noqa: E402
from codex_identite_etude import identite_etude  # noqa: E402

from hl_observer.backtesting.copy_vault_book_index import (  # noqa: E402
    _last_at_or_before, figer_carnets, index_des_carnets, oublier_les_index,
)
from hl_observer.backtesting.copy_vault_execution_math import _book_side  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.backtesting.copy_vault_protocol import MAX_REFERENCE_LAG_MS  # noqa: E402
from hl_observer.research.semantic_availability import _bbo_observe, _fill_observe  # noqa: E402

CONFIG = {"niveaux": 5, "part_premier_min": 0.5, "delay_ms": 250,
          "holding_ms": 30_000, "notional_usd": 50, "age_max_ms": min(1_000, MAX_REFERENCE_LAG_MS)}
OUTILS = (*audit.OUTILS, "tools/codex_etude_forme_carnet.py")


def identite() -> str:
    return identite_etude(RACINE, OUTILS)["sha256"]


def classer(ordre: dict, ref: dict | None) -> str:
    """Part du notionnel au meilleur prix parmi les cinq niveaux opposés."""
    if not _fill_observe(ordre, externe=True):
        return "SIGNAL_INCONNU"
    ts, coin, sens = (ordre.get(k) for k in ("signal_ts_ms", "coin", "direction"))
    if type(sens) is not int or sens not in (-1, 1) or not isinstance(coin, str) or not coin:
        return "SENS_INCONNU"
    if not isinstance(ref, dict) or not _bbo_observe(ref, coin, externe=True):
        return "CARNET_INCONNU"
    age = ts - ref["received_at_ms"]
    if not 0 <= age <= CONFIG["age_max_ms"]:
        return "CARNET_NON_CAUSAL_OU_ANCIEN"
    cote = "asks5" if sens == 1 else "bids5"
    try:
        best = float(ref["ask"] if sens == 1 else ref["bid"])
        niveaux = _book_side(ref, cote, expected_best=best, descending=sens == -1)
        if niveaux is None or len(niveaux) != CONFIG["niveaux"]:
            return "PROFONDEUR_INCOMPLETE"
        notionnels = [p * q for p, q in niveaux]
        total = math.fsum(notionnels)
        if not math.isfinite(total) or total <= 0 or not all(math.isfinite(v) and v > 0 for v in notionnels):
            return "PROFONDEUR_INVALIDE"
        return "CONCENTRE" if notionnels[0] / total >= CONFIG["part_premier_min"] else "DIFFUS"
    except (KeyError, TypeError, ValueError, OverflowError):
        return "PROFONDEUR_INVALIDE"


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        cibles = audit.echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"], audit.PARAMETRES)
    livres = charger_livres(tranche, {r["coin"] for r in cibles})
    index = {}
    for coin, rows in livres.items():
        continus, refus = index_des_carnets(figer_carnets(rows)).continus()
        if not refus:
            figes = figer_carnets(continus)
            index[coin] = (figes, index_des_carnets(figes))
    groupes: dict[str, list[dict]] = {k: [] for k in ("TEMOIN", "CONCENTRE", "DIFFUS")}
    classes: Counter[str] = Counter()
    try:
        for ordre in cibles:
            rows, ix = index.get(ordre.get("coin"), ([], None))
            ts = ordre.get("signal_ts_ms")
            ref = (_last_at_or_before(rows, ts, CONFIG["age_max_ms"], ix)[0]
                   if type(ts) is int and ts > 0 else None)
            classe = classer(ordre, ref)
            classes[classe] += 1
            if classe in ("CONCENTRE", "DIFFUS"):
                groupes["TEMOIN"].append(ordre)
                groupes[classe].append(ordre)
        replays = {k: (rejouer(v, livres, taille=CONFIG["notional_usd"], delai=CONFIG["delay_ms"],
                               horizon=CONFIG["holding_ms"]) if v else None) for k, v in groupes.items()}
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée pendant l’étude")
    return {"classes": dict(classes), "signaux_groupes": {k: len(v) for k, v in groupes.items()},
            "replays": replays, "preuve_economique": False,
            "limites": ["Les groupes ne sont pas appariés et le témoin contient les deux groupes.",
                        "Échantillon externe déjà exploré, sans OOS ni forward.",
                        "Les cinq niveaux visibles ne décrivent pas toute la liquidité."]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    pre, ref, code = a.predeclaration.read_bytes(), a.reference.read_bytes(), identite()
    config = json.loads(pre)
    manifeste = verifier_tranche_preparee(a.tranche)
    matches = [r for r in json.loads(ref)["tranches"] if r.get("tranche") == a.tranche.name]
    cles = ("sha256_metaordres", "sha256_carnets")
    if (config.get("sources") != code or config.get("parametres") != CONFIG
            or config.get("echantillon") != audit.PARAMETRES or config.get("tranche") != a.tranche.name
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest() or len(matches) != 1
            or any(config.get(k) != manifeste.get(k) or matches[0].get(k) != manifeste.get(k) for k in cles)):
        raise ValueError("préengagement ou référence incompatible")
    resultat = etudier(a.tranche)
    if code != identite() or pre != a.predeclaration.read_bytes() or ref != a.reference.read_bytes():
        raise ValueError("sources modifiées pendant l’étude")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
                     "reference_sha256": hashlib.sha256(ref).hexdigest(), "tranche": a.tranche.name})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"classes": resultat["classes"], "groupes": resultat["signaux_groupes"]}))


if __name__ == "__main__":
    main()
