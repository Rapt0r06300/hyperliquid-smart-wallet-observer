"""Compare les méthodes de sélection sur des préfixes historiques prévus."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import labo_cerveau as cerveau
from codex_banc_echantillonnage import indices_stratifies, lire_journal
from codex_replication_echantillonnage import empreinte, sources

from hl_observer.backtesting import copy_vault_labo_substitut as substitut

RACINE = Path(__file__).resolve().parents[1]


def comparer_fenetre(essais: list[dict[str, Any]], domaines: dict[str, list[Any]], *,
                     n_train: int, graines: list[int]) -> dict[str, Any]:
    if not substitut.NOTES_MAX < n_train < len(essais):
        raise ValueError("fenêtre invalide")
    passe, futur = essais[:n_train], essais[n_train:]
    ensembles = {"regulier": passe}
    for graine in graines:
        indices = indices_stratifies(len(passe), substitut.NOTES_MAX, graine)
        ensembles[f"stratifie_{graine}"] = [passe[i] for i in indices]
    mesures = {}
    for nom, donnees in ensembles.items():
        modele = substitut.Substitut(domaines)
        if not modele.ajuster(donnees):
            mesures[nom] = {"statut": "REFUSED", "raison": modele.motif_refus}
            continue
        predictions, _ = modele.prevoir([r["parameters"] for r in futur])
        mae = sum(abs(float(p) - r["note"]) for p, r in zip(predictions, futur, strict=True)) / len(futur)
        mesures[nom] = {"statut": "MESURE", "mae_futur": mae, "support": modele.support}
    return mesures


def executer(config_path: Path) -> dict[str, Any]:
    brut = config_path.read_bytes()
    config = json.loads(brut)
    if config.get("schema") != "alina.codex.echantillonnage_fenetres.v1":
        raise ValueError("prédeclaration incompatible")
    avant = {**sources(), Path(__file__).name: empreinte(Path(__file__))}
    manifeste = (RACINE / config["manifest"]).read_bytes()
    entrees = {e["sha256"]: e for e in json.loads(manifeste)["journaux"]}
    domaines, _ = cerveau.moteur_du_labo()
    domaines = dict(cerveau.domaines_utiles(domaines))
    strates = cerveau.strates(domaines)
    resultats = []
    for sha in config["journal_sha256"]:
        entree = entrees[sha]
        path = RACINE / entree["path"]
        if empreinte(path) != sha:
            raise ValueError("journal différent du manifeste")
        for n in config["train_prefixes"]:
            try:
                essais, identite = lire_journal(path, domaines, strates, n + config["future_count"], n)
                mesures = comparer_fenetre(essais, domaines, n_train=n, graines=config["seeds"])
                resultats.append({"journal_sha256": sha, "n_train": n, "identite": identite, "mesures": mesures})
            except ValueError as exc:
                resultats.append({"journal_sha256": sha, "n_train": n, "statut": "NON_MESURABLE", "raison": str(exc)})
            print(f"Fenêtre {sha[:12]} / {n} terminée", flush=True)
        if empreinte(path) != sha:
            raise ValueError("journal modifié pendant l'étude")
    if (avant != {**sources(), Path(__file__).name: empreinte(Path(__file__))}
            or brut != config_path.read_bytes() or manifeste != (RACINE / config["manifest"]).read_bytes()):
        raise ValueError("sources modifiées pendant l'étude")
    return {"portee": "PREDICTION_EXPLORATOIRE_FENETRES_CORRELEES", "economiquement_prouve": False,
            "predeclaration_sha256": hashlib.sha256(brut).hexdigest(),
            "manifeste_sha256": hashlib.sha256(manifeste).hexdigest(), "sources_sha256": avant,
            "resultats": resultats}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predeclaration", type=Path, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    rapport = executer(args.predeclaration)
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
