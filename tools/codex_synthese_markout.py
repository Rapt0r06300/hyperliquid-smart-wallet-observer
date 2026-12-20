"""Synthèse descriptive des cases, avec retrait d'une tranche à la fois."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path


def synthetiser(rapport: dict) -> dict:
    frais = rapport["protocole"]["frais_aller_retour_pb"]
    if isinstance(frais, bool) or not isinstance(frais, (float, int)) or not math.isfinite(frais) or frais < 0:
        raise ValueError("frais invalides")
    groupes = defaultdict(list)
    for tranche in rapport["tranches"]:
        for case, horizons in tranche["par_case"].items():
            for horizon, bloc in horizons.items():
                n, mouvement, ecart = bloc["n"], bloc["mouvement_moyen_pb"], bloc["ecart_moyen_pb"]
                if (type(n) is not int or n <= 0 or any(isinstance(v, bool) or not isinstance(v, (int, float))
                        or not math.isfinite(v) for v in (mouvement, ecart)) or ecart < 0):
                    raise ValueError("mesure invalide")
                groupes[(case, horizon)].append((tranche["tranche"], n, mouvement, ecart))
    sortie = {}
    for (case, horizon), lignes in sorted(groupes.items()):
        if len({t for t, *_ in lignes}) != len(lignes):
            raise ValueError("tranche dupliquée")
        n = sum(ligne[1] for ligne in lignes)
        mouvement = sum(ligne[1] * ligne[2] for ligne in lignes) / n
        ecart = sum(ligne[1] * ligne[3] for ligne in lignes) / n
        net = mouvement - ecart - frais
        retraits = [(n * net - ligne[1] * (ligne[2] - ligne[3] - frais)) / (n - ligne[1]) for ligne in lignes if n > ligne[1]]
        sortie.setdefault(case, {})[horizon] = {"n": n, "tranches": len(lignes), "mouvement_pb": mouvement,
            "ecart_pb": ecart, "net_indicatif_pb": net,
            "tranches_net_positif": sum(ligne[2] - ligne[3] - frais > 0 for ligne in lignes),
            "minimum_sans_une_tranche_pb": min(retraits) if retraits else None}
    return sortie


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("rapport", type=Path)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut = a.rapport.read_bytes()
    rapport = json.loads(brut)
    if rapport.get("preuve_economique") is not False:
        raise ValueError("rapport exploratoire requis")
    resultat = {"portee": "EXPLORATOIRE_APRES_OBSERVATION", "preuve_economique": False,
                "reference_sha256": hashlib.sha256(brut).hexdigest(),
                "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "limites": ["Moyennes pondérées par signal, avec chevauchements possibles.",
                            "Retrait d'une tranche descriptif, sans garantie statistique.",
                            "Frais du protocole et spread moyen seulement, hors profondeur et funding.",
                            "Cases sélectionnées après observation, sans correction de multiplicité."],
                "cases": synthetiser(rapport)}
    if brut != a.rapport.read_bytes():
        raise ValueError("rapport modifié pendant la lecture")
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Synthèse écrite : {a.sortie}", flush=True)

if __name__ == "__main__":
    main()
