"""Étudie la cadence de deux fills déjà reçus, à nombre de fills constant.

Le replay reste exploratoire et réinitialise le capital à chaque tranche.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_etude_burst_observe import nombre_fills_observes  # noqa: E402
from codex_portefeuille_delai import _sources, portefeuille  # noqa: E402

from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.backtesting.copy_vault_replay_coverage import couverture_replay  # noqa: E402


def classe_cadence(signal: dict[str, Any], fenetre_ms: int, seuil_ms: int) -> str:
    """Classe exactement deux identités reçues dans la fenêtre, sans lire le futur."""
    if type(seuil_ms) is not int or not 0 < seuil_ms < fenetre_ms:
        raise ValueError("seuil de cadence invalide")
    if nombre_fills_observes(signal, fenetre_ms) != 2:
        return "HORS_GROUPE_OU_INCONNU"
    ts = signal["signal_ts_ms"]
    receptions = {m["event_id"]: m["local_receipt_at_ms"] for m in signal["member_events"]
                  if m["local_receipt_at_ms"] <= ts and m["local_receipt_at_ms"] >= ts - fenetre_ms}
    if len(receptions) != 2:
        return "HORS_GROUPE_OU_INCONNU"
    duree = max(receptions.values()) - min(receptions.values())
    return "RAPIDE" if duree <= seuil_ms else "LENTE"


def empreintes() -> dict[str, Any]:
    chemins = ("tools/codex_etude_cadence.py", "tools/codex_etude_burst_observe.py",
               "tools/codex_portefeuille_delai.py")
    return {"replay": _sources(), "outils": {p: hashlib.sha256((RACINE / p).read_bytes()).hexdigest()
                                           for p in chemins}}


def etudier(dossier: Path, config: dict[str, Any]) -> dict[str, Any]:
    manifeste = verifier_tranche_preparee(dossier)
    groupes: dict[str, list[dict]] = {"temoin": [], "RAPIDE": [], "LENTE": []}
    comptes: Counter[str] = Counter()
    with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            if not ligne.strip():
                continue
            ordre = json.loads(ligne)
            classe = classe_cadence(ordre, config["fenetre_ms"], config["seuil_ms"])
            comptes[classe] += 1
            if classe in {"RAPIDE", "LENTE"}:
                groupes["temoin"].append(ordre)
                groupes[classe].append(ordre)
    livres = {}
    with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(r.get("coin") != coin for r in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = bloc["carnets"]
    try:
        resultats = {}
        for nom, ordres in groupes.items():
            bilan = portefeuille(ordres, livres, delai=config["delai_ms"], horizon=config["horizon_ms"])
            resultats[nom] = {"signaux": len(ordres), "replay": bilan,
                              "couverture": couverture_replay(bilan["comptage"])}
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(dossier) != manifeste:
        raise ValueError("tranche modifiée pendant l'étude")
    return {"tranche": dossier.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "comptes": dict(comptes), "groupes": resultats}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dossier", type=Path)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--predeclaration", type=Path, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    reference, pre, sources = args.reference.read_bytes(), args.predeclaration.read_bytes(), empreintes()
    config = json.loads(pre)
    if (config["reference_sha256"] != hashlib.sha256(reference).hexdigest()
            or config["sources"] != sources or config["fenetre_ms"] != 60_000
            or config["seuil_ms"] != 10_000 or config["delai_ms"] != 60_000
            or config["horizon_ms"] != 120_000):
        raise ValueError("prédéclaration incompatible")
    resultats, vus = [], set()
    for tranche in json.loads(reference)["tranches"]:
        nom = tranche["tranche"]
        if (not isinstance(nom, str) or Path(nom).name != nom or "/" in nom or "\\" in nom
                or not nom.startswith("t") or nom in vus or (args.dossier / nom).resolve().parent != args.dossier.resolve()):
            raise ValueError("tranche invalide ou dupliquée")
        vus.add(nom)
        resultat = etudier(args.dossier / nom, config)
        if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente de la référence")
        resultats.append(resultat)
        print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if not resultats or sources != empreintes() or reference != args.reference.read_bytes() or pre != args.predeclaration.read_bytes():
        raise ValueError("entrées ou sources modifiées")
    rapport = {"statut": "EXPLORATOIRE_LOCAL", "preuve_economique": False, "sources": sources,
               "reference_sha256": hashlib.sha256(reference).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(), "tranches": resultats,
               "limites": ["Historique déjà exploré, aucun OOS indépendant.",
                           "Capital réinitialisé par tranche et groupe. Les rejets non résolus censurent le PnL."]}
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
