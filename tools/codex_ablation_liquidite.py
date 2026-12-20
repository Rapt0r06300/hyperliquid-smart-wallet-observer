"""Ablation descriptive des critères de liquidité déjà préenregistrés."""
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

from codex_etude_liquidite_signal import features  # noqa: E402
from codex_etude_liquidite_signal import sources as sources_etude  # noqa: E402

from hl_observer.backtesting.copy_vault_book_index import figer_carnets, oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_executable import execute_metaorder  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe, _profondeur_prouvee  # noqa: E402

CRITERES = ("age", "spread", "profondeur")


def sources() -> dict:
    return {"etude": sources_etude(), "outil": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def decisions(mesure: dict | None) -> dict[str, bool]:
    if mesure is None:
        return {"+".join(c for i, c in enumerate(CRITERES) if masque & (1 << i)) or "temoin": masque == 0
                for masque in range(8)}
    criteres = (mesure["age_ms"] <= 1000, mesure["spread_bps"] <= 10, mesure["profondeur_entree"])
    return {"+".join(c for i, c in enumerate(CRITERES) if masque & (1 << i)) or "temoin":
            all(valeur for i, valeur in enumerate(criteres) if masque & (1 << i)) for masque in range(8)}


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    livres = {}
    with (tranche / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(row.get("coin") != coin for row in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = figer_carnets(bloc["carnets"])
    comptes = {nom: Counter() for nom in decisions(None)}
    try:
        with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
            for ligne in flux:
                ordre = json.loads(ligne)
                if not isinstance(ordre, dict):
                    raise ValueError("métaordre invalide")
                if not _fill_observe(ordre) or ordre.get("action") != "ADD":
                    continue
                rows = livres.get(ordre.get("coin"), [])
                choix = decisions(features(ordre, rows))
                resultat, _ = execute_metaorder(ordre, rows, horizon_ms=120_000,
                                                 copy_delay_ms=250, require_causal_books=True)
                etiquette = "admis" if resultat is not None and _profondeur_prouvee(resultat) else "refus"
                for nom, garde in choix.items():
                    comptes[nom][("garde_" if garde else "ecarte_") + etiquette] += 1
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"tranche": tranche.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "comptes": comptes}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("racine", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--resultat-precedent", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    reference, pre, empreintes = a.reference.read_bytes(), a.predeclaration.read_bytes(), sources()
    precedent = a.resultat_precedent.read_bytes()
    config = json.loads(pre)
    if (config["sources"] != empreintes or config["reference_sha256"] != hashlib.sha256(reference).hexdigest()
            or config["prior_result_sha256"] != hashlib.sha256(precedent).hexdigest()
            or config["criteres"] != list(CRITERES) or (config["delai_ms"], config["horizon_ms"]) != (250, 120_000)
            or (config["age_max_ms"], config["spread_max_bps"]) != (1000, 10)):
        raise ValueError("prédéclaration incompatible")
    anciens = {r["tranche"]: r for r in json.loads(precedent)["resultats"]}
    resultats, vus = [], set()
    for tranche in json.loads(reference)["tranches"]:
        nom = tranche["tranche"]
        if (not isinstance(nom, str) or not nom.startswith("t") or "/" in nom or "\\" in nom
                or nom in vus or (a.racine / nom).resolve().parent != a.racine.resolve()):
            raise ValueError("tranche invalide")
        vus.add(nom)
        resultat = etudier(a.racine / nom)
        if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
        ancien = anciens.get(nom)
        if ancien is None or any(ancien[k] != resultat[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("résultat précédent incompatible")
        if any(resultat["comptes"]["age+spread+profondeur"][k] != ancien["comptes"].get(k, 0)
               for k in ("garde_admis", "garde_refus", "ecarte_admis", "ecarte_refus")):
            raise ValueError("ablation combinée différente de l'étude précédente")
        resultats.append(resultat)
        print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if (not resultats or set(anciens) != vus or sources() != empreintes
            or reference != a.reference.read_bytes() or pre != a.predeclaration.read_bytes()
            or precedent != a.resultat_precedent.read_bytes()):
        raise ValueError("entrées modifiées ou vides")
    rapport = {"statut": "ABLATION_EXPLORATOIRE_ADAPTATIVE", "preuve_economique": False,
               "sources": empreintes, "reference_sha256": hashlib.sha256(reference).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(), "resultats": resultats,
               "limite": "Même échantillon que l'étude initiale. Comparaisons descriptives, sans preuve OOS."}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
