"""Étudie une sélection des configurations distinctes sans regarder leurs notes."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import labo_cerveau as cerveau
from codex_banc_echantillonnage import indices_stratifies, lire_journal
from codex_replication_echantillonnage import empreinte, sources

from hl_observer.backtesting import copy_vault_labo_apprenant as apprenant
from hl_observer.backtesting import copy_vault_labo_substitut as substitut

RACINE = Path(__file__).resolve().parents[1]


def indices_diversite(reglages: Sequence[Mapping[str, Any]], noms: Sequence[str], limite: int) -> list[int]:
    """Préserve des configurations distinctes puis répartit le reste dans le temps."""
    if type(limite) is not int or limite <= 0 or not noms:
        raise ValueError("budget ou axes invalides")
    if len(reglages) <= limite:
        return list(range(len(reglages)))
    premiers, vus = [], set()
    for i, reglage in enumerate(reglages):
        cle = apprenant.cle_des_reglages({nom: reglage[nom] for nom in noms})
        if cle not in vus:
            premiers.append(i)
            vus.add(cle)
    quota = min(len(premiers), max(1, limite // 2))
    retenus = {premiers[i * len(premiers) // quota] for i in range(quota)}
    autres = [i for i in range(len(reglages)) if i not in retenus]
    reste = limite - len(retenus)
    retenus.update(autres[i * len(autres) // reste] for i in range(reste))
    return sorted(retenus)


def comparer(essais: list[dict[str, Any]], domaines: dict[str, list[Any]], n_train: int) -> dict[str, Any]:
    if not substitut.NOTES_MAX < n_train < len(essais):
        raise ValueError("fenêtre invalide")
    passe, futur = essais[:n_train], essais[n_train:]
    limite = substitut.NOTES_MAX
    selections = {
        "regulier": passe,
        "temporel": [passe[i] for i in indices_stratifies(n_train, limite)],
        "diversite": [passe[i] for i in indices_diversite([e["parameters"] for e in passe], list(domaines), limite)],
    }
    mesures = {}
    for nom, donnees in selections.items():
        modele = substitut.Substitut(domaines)
        if not modele.ajuster(donnees):
            mesures[nom] = {"statut": "REFUSED", "raison": modele.motif_refus}
            continue
        predictions, _ = modele.prevoir([r["parameters"] for r in futur])
        erreur = sum(abs(float(p) - r["note"]) for p, r in zip(predictions, futur, strict=True)) / len(futur)
        mesures[nom] = {"statut": "MESURE", "mae_futur": erreur, "support": modele.support}
    return mesures


def executer(config_path: Path) -> dict[str, Any]:
    brut = config_path.read_bytes()
    config = json.loads(brut)
    if config.get("schema") != "alina.codex.diversite.v1":
        raise ValueError("prédeclaration incompatible")
    avant = {**sources(), Path(__file__).name: empreinte(Path(__file__))}
    manifeste = (RACINE / config["manifest"]).read_bytes()
    entrees = {e["sha256"]: e for e in json.loads(manifeste)["journaux"]}
    domaines, _ = cerveau.moteur_du_labo()
    domaines = dict(cerveau.domaines_utiles(domaines))
    strates = cerveau.strates(domaines)
    resultats = []
    for sha in config["journal_sha256"]:
        path = RACINE / entrees[sha]["path"]
        if empreinte(path) != sha:
            raise ValueError("journal différent du manifeste")
        for n in config["train_prefixes"]:
            try:
                essais, identite = lire_journal(path, domaines, strates, n + config["future_count"], n)
                resultats.append({"journal_sha256": sha, "n_train": n, "identite": identite,
                                  "mesures": comparer(essais, domaines, n)})
            except ValueError as exc:
                resultats.append({"journal_sha256": sha, "n_train": n, "statut": "NON_MESURABLE", "raison": str(exc)})
            print(f"Fenêtre {sha[:12]} / {n} terminée", flush=True)
        if empreinte(path) != sha:
            raise ValueError("journal modifié pendant l'étude")
    if (avant != {**sources(), Path(__file__).name: empreinte(Path(__file__))}
            or brut != config_path.read_bytes() or manifeste != (RACINE / config["manifest"]).read_bytes()):
        raise ValueError("sources modifiées pendant l'étude")
    return {"portee": "PREDICTION_EXPLORATOIRE", "economiquement_prouve": False,
            "predeclaration_sha256": hashlib.sha256(brut).hexdigest(),
            "manifeste_sha256": hashlib.sha256(manifeste).hexdigest(), "sources_sha256": avant, "resultats": resultats}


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
