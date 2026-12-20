"""Réplique l'étude d'échantillonnage sur un ensemble de journaux figé."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import labo_cerveau as cerveau
from codex_banc_echantillonnage import comparer, lire_journal

from hl_observer.backtesting import copy_vault_labo_apprenant as apprenant
from hl_observer.backtesting import copy_vault_labo_substitut as substitut

RACINE = Path(__file__).resolve().parents[1]
CORPUS = Path("runtime/codex_research/copy_vault_continuous_lab")
TAILLE_MAX = 15 * 1024 * 1024
N_TRAIN, N_FUTUR = 512, 96


def empreinte(path: Path) -> str:
    with path.open("rb") as flux:
        return hashlib.file_digest(flux, "sha256").hexdigest()


def sources() -> dict[str, str]:
    modules = (cerveau, apprenant, substitut)
    outils = (Path(__file__), Path(__file__).with_name("codex_banc_echantillonnage.py"))
    return {str(p.name): empreinte(p) for p in (*outils, *(Path(m.__file__) for m in modules))}


def figer(racine: Path) -> dict[str, Any]:
    """Sélection par taille et emplacement uniquement, avant calcul des scores."""
    dossiers = sorted((racine / CORPUS).iterdir())
    journaux = []
    for dossier in dossiers:
        path = dossier / "TRIALS.jsonl"
        if dossier.is_symlink() or path.is_symlink() or not path.is_file():
            continue
        taille = path.stat().st_size
        if 0 < taille <= TAILLE_MAX:
            journaux.append({"path": path.relative_to(racine).as_posix(),
                             "octets": taille, "sha256": empreinte(path)})
    return {"schema": "alina.codex.replication_echantillonnage.v1", "n_train": N_TRAIN,
            "n_futur": N_FUTUR, "taille_max": TAILLE_MAX, "journaux": journaux,
            "limite": "Sélection par taille, historique exploratoire potentiellement corrélé."}


def evaluer(racine: Path, manifeste: dict[str, Any]) -> dict[str, Any]:
    if (manifeste.get("schema") != "alina.codex.replication_echantillonnage.v1"
            or manifeste.get("n_train") != N_TRAIN or manifeste.get("n_futur") != N_FUTUR
            or manifeste.get("taille_max") != TAILLE_MAX):
        raise ValueError("manifeste incompatible")
    avant = sources()
    domaines, _ = cerveau.moteur_du_labo()
    domaines = dict(cerveau.domaines_utiles(domaines))
    strates = cerveau.strates(domaines)
    resultats, vus = [], set()
    for entree in manifeste["journaux"]:
        relatif = Path(entree["path"])
        if relatif.is_absolute() or ".." in relatif.parts or relatif in vus:
            raise ValueError("chemin de journal invalide ou dupliqué")
        vus.add(relatif)
        path = racine / relatif
        if (not path.resolve().is_relative_to((racine / CORPUS).resolve())
                or path.stat().st_size != entree["octets"] or empreinte(path) != entree["sha256"]):
            raise ValueError(f"journal modifié ou hors corpus : {relatif}")
        try:
            essais, identite = lire_journal(path, domaines, strates, N_TRAIN + N_FUTUR, N_TRAIN)
            mesures = comparer(essais, domaines, n_train=N_TRAIN)
            resultat = {"identite": identite, "mesures": mesures}
        except ValueError as exc:
            resultat = {"statut": "NON_MESURABLE", "raison": str(exc)}
        if empreinte(path) != entree["sha256"]:
            raise ValueError(f"journal modifié pendant la mesure : {relatif}")
        resultats.append({"journal": entree, **resultat})
        print(f"Journal {len(resultats)}/{len(manifeste['journaux'])} terminé", flush=True)
    if sources() != avant:
        raise ValueError("sources modifiées pendant la réplication")
    return {"portee": "PREDICTION_HISTORIQUE_EXPLORATOIRE", "resultats": resultats,
            "economiquement_prouve": False, "code_sha256": avant}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--figer", action="store_true")
    parser.add_argument("--manifeste", type=Path, required=True)
    parser.add_argument("--sortie", type=Path)
    args = parser.parse_args()
    if args.figer:
        cible, contenu = args.manifeste, figer(RACINE)
    else:
        if args.sortie is None:
            parser.error("--sortie est requis pour la mesure")
        brut = args.manifeste.read_bytes()
        contenu = evaluer(RACINE, json.loads(brut))
        contenu["manifeste_sha256"] = hashlib.sha256(brut).hexdigest()
        cible = args.sortie
    with cible.open("x", encoding="utf-8") as flux:
        json.dump(contenu, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
