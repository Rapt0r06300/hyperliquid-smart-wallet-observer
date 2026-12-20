"""Compare deux sélections de 384 observations pour le substitut, sans modifier le labo."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from hl_observer.backtesting import copy_vault_labo_apprenant as apprenant
from hl_observer.backtesting import copy_vault_labo_substitut as substitut


def indices_stratifies(n: int, limite: int, graine: int = 0) -> list[int]:
    """Un indice déterministe par intervalle temporel, indépendant des résultats."""
    if type(n) is not int or type(limite) is not int or n < 0 or limite <= 0:
        raise ValueError("taille invalide")
    if n <= limite:
        return list(range(n))
    indices = []
    for k in range(limite):
        debut, fin = k * n // limite, (k + 1) * n // limite
        empreinte = hashlib.sha256(f"{graine}:{k}".encode("ascii")).digest()
        indices.append(debut + int.from_bytes(empreinte[:8], "big") % (fin - debut))
    return indices


def _monde(n: int, mode: str) -> list[dict[str, Any]]:
    resultat = []
    for i in range(n):
        a, b = i % 2, (i // 2) % 8
        if mode == "periodique":
            note = 2.0 * a + b / 8
        elif mode == "derive":
            note = a * (1 + i / n) + b / 8
        elif mode == "sans_signal":
            note = math.sin(i * 1.61803398875)
        else:
            raise ValueError(mode)
        resultat.append({"parameters": {"a": a, "b": b}, "note": note})
    return resultat


def comparer(essais: list[dict[str, Any]], domaines: dict[str, list[Any]], *, n_train: int) -> dict[str, Any]:
    if not 0 < n_train < len(essais):
        raise ValueError("séparation temporelle invalide")
    passe, futur = essais[:n_train], essais[n_train:]
    indices = indices_stratifies(len(passe), substitut.NOTES_MAX)
    ensembles = {"regulier_existant": passe, "stratifie_candidat": [passe[i] for i in indices]}
    mesures = {}
    for nom, donnees in ensembles.items():
        modele = substitut.Substitut(domaines)
        if not modele.ajuster(donnees):
            mesures[nom] = {"statut": "REFUSED", "raison": modele.motif_refus}
            continue
        predictions, _ = modele.prevoir([r["parameters"] for r in futur])
        erreur = sum(abs(float(p) - r["note"]) for p, r in zip(predictions, futur, strict=True)) / len(futur)
        mesures[nom] = {"statut": "MESURE", "mae_futur": erreur, "support": modele.support}
    return mesures


def lire_journal(path: Path, domaines: dict[str, list[Any]], strates: tuple[str, ...],
                 nombre: int, n_train: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Lit un préfixe historique et ajuste la normalisation sur TRAIN seulement."""
    empreinte = hashlib.sha256()
    with path.open("rb") as flux:
        for bloc in iter(lambda: flux.read(1024 * 1024), b""):
            empreinte.update(bloc)
    validateur = substitut.Substitut(domaines)
    essais = []
    lignes = refuses = 0
    precedent = None
    with path.open(encoding="utf-8") as flux:
        for ligne in flux:
            lignes += 1
            essai = json.loads(ligne)
            seq = essai.get("sequence_index")
            if type(seq) is not int or (precedent is not None and seq <= precedent):
                raise ValueError("ordre chronologique du journal non établi")
            precedent = seq
            note = apprenant.pb_par_trade(essai)
            if (validateur._valider_reglages(essai.get("parameters")) is not None
                    or not substitut._finie(note)):
                refuses += 1
                continue
            essais.append({"parameters": essai["parameters"], "note": note})
            if len(essais) == nombre:
                break
    if len(essais) != nombre:
        raise ValueError("journal insuffisant")
    facteurs = apprenant.ajuster_echelle_egale(essais[:n_train], strates)
    notes = apprenant.appliquer_echelle_egale(essais, strates, facteurs)
    if any(not substitut._finie(note) for note in notes):
        raise ValueError("normalisation historique non mesurable")
    with path.open("rb") as flux:
        verification = hashlib.file_digest(flux, "sha256").hexdigest()
    if verification != empreinte.hexdigest():
        raise ValueError("journal modifié pendant la lecture")
    return [{**e, "note": n} for e, n in zip(essais, notes, strict=True)], {
        "sha256": verification, "lignes_lues": lignes, "refusees": refuses,
        "normalisation": "PREFIXE_TRAIN_SEULEMENT"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sortie", type=Path, required=True)
    parser.add_argument("--journal", type=Path)
    args = parser.parse_args()
    n_train = 2 * substitut.NOTES_MAX - 1
    domaines = {"a": [0, 1], "b": list(range(8))}
    mesures = {mode: comparer(_monde(n_train + 96, mode), domaines, n_train=n_train)
               for mode in ("periodique", "derive", "sans_signal")}
    rapport = {"portee": "SYNTHETIQUE_PREDICTIF_NON_ECONOMIQUE", "n_train": n_train,
               "n_futur": 96, "limite": substitut.NOTES_MAX, "mesures": mesures,
               "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               "substitut_sha256": hashlib.sha256(Path(substitut.__file__).read_bytes()).hexdigest()}
    if args.journal:
        import labo_cerveau as cerveau

        domaines_reels, _ = cerveau.moteur_du_labo()
        domaines_reels = dict(cerveau.domaines_utiles(domaines_reels))
        n_train_reel = 512
        essais, identite = lire_journal(args.journal, domaines_reels, cerveau.strates(domaines_reels),
                                       n_train_reel + 96, n_train_reel)
        rapport["historique_exploratoire"] = {"identite": identite, "n_train": n_train_reel, "n_futur": 96,
            "mesures": comparer(essais, domaines_reels, n_train=n_train_reel)}
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
