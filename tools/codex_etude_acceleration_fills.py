"""Étudie l'accélération des trois fills reçus avant une décision Copy-Vault."""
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

from codex_etude_burst_observe import nombre_fills_observes  # noqa: E402
from codex_portefeuille_delai import _sources, portefeuille  # noqa: E402

from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.backtesting.copy_vault_replay_coverage import couverture_replay  # noqa: E402

GROUPES = ("ACCELERATION", "RALENTISSEMENT", "INTERVALLES_COMPARABLES")


def classer(signal: dict, fenetre_ms: int, ratio: int) -> str:
    if type(ratio) is not int or ratio < 2:
        raise ValueError("ratio invalide")
    if nombre_fills_observes(signal, fenetre_ms) != 3:
        return "HORS_GROUPE_OU_INCONNU"
    ts = signal["signal_ts_ms"]
    temps = {m["event_id"]: m["ts_ms"] for m in signal["member_events"]
             if ts - fenetre_ms <= m["local_receipt_at_ms"] <= ts}
    if len(temps) != 3:
        return "HORS_GROUPE_OU_INCONNU"
    a, b, c = sorted(temps.values())
    if a == b or b == c:
        return "INTERVALLES_INDETERMINES"
    premier, dernier = b - a, c - b
    if premier >= ratio * dernier:
        return "ACCELERATION"
    if dernier >= ratio * premier:
        return "RALENTISSEMENT"
    return "INTERVALLES_COMPARABLES"


def empreintes() -> dict:
    chemins = ("tools/codex_etude_acceleration_fills.py", "tools/codex_etude_burst_observe.py",
               "tools/codex_portefeuille_delai.py")
    return {"replay": _sources(), "outils": {p: hashlib.sha256((RACINE / p).read_bytes()).hexdigest()
                                            for p in chemins}}


def etudier(tranche: Path, config: dict) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    groupes: dict[str, list] = {"temoin": [], **{g: [] for g in GROUPES}}
    comptes = Counter()
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            if not ligne.strip():
                continue
            ordre = json.loads(ligne)
            classe = classer(ordre, config["fenetre_ms"], config["ratio"])
            comptes[classe] += 1
            if classe in GROUPES:
                groupes["temoin"].append(ordre)
                groupes[classe].append(ordre)
    livres = {}
    with (tranche / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(r.get("coin") != coin for r in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = bloc["carnets"]
    try:
        bilans = {}
        for nom, ordres in groupes.items():
            replay = portefeuille(ordres, livres, delai=config["delai_ms"], horizon=config["horizon_ms"])
            bilans[nom] = {"signaux": len(ordres), "replay": replay,
                           "couverture": couverture_replay(replay["comptage"])}
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"tranche": tranche.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "comptes": dict(comptes), "groupes": bilans}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dossier", type=Path)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--predeclaration", type=Path, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    ref, pre, sources = args.reference.read_bytes(), args.predeclaration.read_bytes(), empreintes()
    config = json.loads(pre)
    if (config["sources"] != sources or config["reference_sha256"] != hashlib.sha256(ref).hexdigest()
            or (config["fenetre_ms"], config["ratio"], config["delai_ms"], config["horizon_ms"])
            != (60_000, 2, 60_000, 120_000)):
        raise ValueError("prédéclaration incompatible")
    resultats, vus = [], set()
    for tranche in json.loads(ref)["tranches"]:
        nom = tranche["tranche"]
        if (not isinstance(nom, str) or Path(nom).name != nom or "/" in nom or "\\" in nom
                or not nom.startswith("t") or nom in vus
                or (args.dossier / nom).resolve().parent != args.dossier.resolve()):
            raise ValueError("tranche invalide ou dupliquée")
        vus.add(nom)
        resultat = etudier(args.dossier / nom, config)
        if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
        resultats.append(resultat)
        print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if not resultats or sources != empreintes() or ref != args.reference.read_bytes() or pre != args.predeclaration.read_bytes():
        raise ValueError("entrées modifiées ou vides")
    rapport = {"statut": "EXPLORATOIRE_LOCAL", "preuve_economique": False, "sources": sources,
               "reference_sha256": hashlib.sha256(ref).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(), "tranches": resultats,
               "limites": ["Historique déjà exploré, sans OOS indépendant.",
                           "Capital réinitialisé par tranche et groupe. Les refus censurent le PnL."]}
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
