"""Audite les compteurs d'études locales sans relancer les replays."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from hl_observer.backtesting.copy_vault_replay_coverage import couverture_replay


def auditer(path: Path) -> dict[str, Any]:
    contenu = path.read_bytes()
    rapport = json.loads(contenu)
    tranches = rapport.get("resultats")
    if not isinstance(tranches, list):
        raise ValueError(f"rapport sans résultats : {path}")
    statuts: Counter[str] = Counter()
    motifs: Counter[str] = Counter()
    lignes = []
    for tranche in tranches:
        for ligne in tranche["resultats"]:
            replay = ligne.get("replay", ligne)
            couverture = couverture_replay(replay.get("comptage"))
            statuts[couverture["status"]] += 1
            motifs.update(couverture["unresolved"].keys())
            lignes.append({"tranche": tranche["tranche"], "delai_ms": replay.get("delai_ms"),
                           "spread_max_bps": ligne.get("spread_max_bps"), **couverture})
    return {"fichier": str(path), "sha256": hashlib.sha256(contenu).hexdigest(),
            "statuts": dict(statuts), "occurrences_motifs": dict(motifs), "lignes": lignes}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rapports", nargs="+", type=Path)
    parser.add_argument("--sortie", type=Path)
    args = parser.parse_args()
    resultat = {"portee": "compteurs historiques uniquement, aucune preuve de rentabilité",
                "rapports": [auditer(path) for path in args.rapports]}
    texte = json.dumps(resultat, ensure_ascii=False, indent=2) + "\n"
    if args.sortie:
        with args.sortie.open("x", encoding="utf-8") as sortie:
            sortie.write(texte)
    else:
        print(texte, end="")


if __name__ == "__main__":
    main()
