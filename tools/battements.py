r"""Battement de coeur de chaque composant du bot (« Survie » 43, 30/11/2026). Lecture seule, aucun processus touche.

Pour chaque composant : l'age de sa derniere ecriture, compare a son rythme normal. EN RETARD au-dela de deux fois ce
rythme. Un journal qui n'avance plus = un composant arrete ou bloque, meme si son processus existe encore.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = Path("runtime") / "reports" / "copy_vault_quant_lab"

#: (composant, motif de fichier sous la racine, rythme normal en heures)
COMPOSANTS = (
    ("collecteurs : journaux (le plus recent)", "runtime/logs/economic-*.log", 0.25),
    ("certificateur du coffre (lance par Florent)", "runtime/logs/economic-coffre-certificateur.log", 12.0),
    ("passage quotidien du labo", str(BASE / "SUIVI_QUOTIDIEN_DERNIER.json"), 24.0),
    ("compte PAPER V2", str(BASE / "COMPTE_PAPER_UNIQUE_V2.json"), 24.0),
    ("suivi du portage couvert", str(BASE / "facteurs_marche" / "SUIVI_PORTAGE_COUVERT.json"), 24.0),
    ("suivi des vaults (HLP)", str(BASE / "copiabilite" / "SUIVI_SELECTION_VAULTS.json"), 24.0),
    ("compteur d'erreurs", str(BASE / "COMPTEUR_ERREURS.ndjson"), 24.0),
    ("revue hebdomadaire", str(BASE / "REVUE_HEBDOMADAIRE.ndjson"), 24.0 * 7),
)


def battements(root: Path, now: float | None = None, composants=COMPOSANTS) -> list[dict]:
    t = time.time() if now is None else now
    sortie = []
    for nom, motif, rythme_h in composants:
        fichiers = [f for f in root.glob(motif) if f.is_file()]
        if not fichiers:
            sortie.append({"composant": nom, "etat": "ABSENT", "age_h": None, "rythme_h": rythme_h})
            continue
        dernier = max(f.stat().st_mtime for f in fichiers)
        age = (t - dernier) / 3600
        sortie.append({"composant": nom, "age_h": round(age, 2), "rythme_h": rythme_h,
                       "etat": "OK" if age <= 2 * rythme_h else "EN RETARD"})
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    b = battements(Path(a.root))
    if a.json:
        print(json.dumps(b, ensure_ascii=False, indent=1))
    else:
        for x in b:
            age = "jamais" if x["age_h"] is None else f"il y a {x['age_h']:.1f} h"
            print(f"{x['etat']:<10} {x['composant']:<42} {age} (rythme normal : {x['rythme_h']} h)")
    return 0 if all(x["etat"] == "OK" for x in b) else 1


if __name__ == "__main__":
    raise SystemExit(main())
