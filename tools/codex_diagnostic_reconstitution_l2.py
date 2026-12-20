"""Localise les lacunes des références L2 dans les tranches préparées."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

import codex_etude_reconstitution_l2 as etude
from codex_etude_reconstitution_l2 import _reference, indexer

from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee


def diagnostic(signal: object, index: tuple[list[int], list[dict]], recul: int, retard: int) -> str:
    if type(signal) is not int or signal <= recul or recul <= 0 or retard < 0:
        return "HORLOGE_INVALIDE"
    avant = _reference(index, signal - recul, retard)
    actuel = _reference(index, signal, retard)
    if avant is None and actuel is None:
        return "DEUX_REFERENCES_ABSENTES_OU_AMBIGUES"
    if avant is None:
        return "REFERENCE_ANTERIEURE_ABSENTE_OU_AMBIGUE"
    if actuel is None:
        return "REFERENCE_SIGNAL_ABSENTE_OU_AMBIGUE"
    return "DEUX_REFERENCES_TEMPORELLES_PRESENTES"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dossier", type=Path)
    parser.add_argument("--rapport", type=Path, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    brut = args.rapport.read_bytes()
    rapport = json.loads(brut)
    if rapport.get("preuve_economique") is not False:
        raise ValueError("rapport exploratoire requis")
    resultat, vus = [], set()
    for tranche in rapport["tranches"]:
        nom = tranche["tranche"]
        if (not isinstance(nom, str) or Path(nom).name != nom or "/" in nom or "\\" in nom
                or not nom.startswith("t") or nom in vus or (args.dossier / nom).resolve().parent != args.dossier.resolve()):
            raise ValueError("tranche invalide")
        vus.add(nom)
        dossier = args.dossier / nom
        manifeste = verifier_tranche_preparee(dossier)
        if any(manifeste[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du rapport")
        indexes = {}
        with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
            for ligne in flux:
                bloc = json.loads(ligne)
                if bloc["coin"] in indexes or any(r.get("coin") != bloc["coin"] for r in bloc["carnets"]):
                    raise ValueError("identité de carnet incohérente")
                indexes[bloc["coin"]] = indexer(bloc["carnets"])
        comptes: Counter[str] = Counter()
        with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
            for ligne in flux:
                if ligne.strip():
                    ordre = json.loads(ligne)
                    comptes[diagnostic(ordre.get("signal_ts_ms"), indexes.get(ordre.get("coin"), ([], [])),
                                       10_000, 5_000)] += 1
        if verifier_tranche_preparee(dossier) != manifeste:
            raise ValueError("tranche modifiée pendant le diagnostic")
        resultat.append({"tranche": nom, "sha256_metaordres": manifeste["sha256_metaordres"],
                         "sha256_carnets": manifeste["sha256_carnets"], "comptes": dict(comptes)})
    if not resultat or args.rapport.read_bytes() != brut:
        raise ValueError("rapport vide ou modifié")
    sortie = {"statut": "DIAGNOSTIC_TRANCHE_EXPLORATOIRE", "preuve_economique": False,
              "rapport_sha256": hashlib.sha256(brut).hexdigest(),
              "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "classificateur_sha256": hashlib.sha256(Path(etude.__file__).read_bytes()).hexdigest(),
              "recul_ms": 10_000, "retard_max_ms": 5_000,
              "tranches": resultat,
              "limite": "Présence temporelle dans les tranches préparées uniquement, sans preuve de validité ni de disponibilité du brut."}
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(sortie, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
