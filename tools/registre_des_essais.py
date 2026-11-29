r"""Bilan du registre des essais et seuil global (29/11/2026). Lecture seule.

« Idee 119 » et « Labo 37 » : toutes les mesures du labo de recherche sont declarees dans UN registre
(``runtime/reports/copy_vault_quant_lab/facteurs_marche/REGISTRE.ndjson``, une ligne ecrite AVANT chaque mesure). Cet
outil les compte et en deduit le seuil qu'un resultat doit depasser pour ne pas etre un simple effet du nombre d'essais.

Regle (Bonferroni, prudente) : avec N essais, un resultat n'est « significatif a 5 % au total » que si son |t| depasse
le quantile normal a 1 - 0,025 / N. Le seuil de travail du labo (|t| >= 3) laisse passer en moyenne 0,0027 x N faux
positifs : on l'affiche aussi, pour savoir combien de « t >= 3 » le hasard seul fabriquerait.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path
from statistics import NormalDist

ROOT = Path(__file__).resolve().parents[1]
REGISTRE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "REGISTRE.ndjson"
SORTIE = REGISTRE.with_name("REGISTRE_BILAN.json")
#: nombre de tests portes par une ligne quand elle le dit ; sinon une ligne = un test
CLES_DE_COMPTE = ("tests", "essais", "n_cellules")


def seuil_global(n_essais: int, alpha: float = 0.05) -> float:
    """|t| a depasser pour que le risque total de faux positif reste sous ``alpha`` avec ``n_essais`` essais."""
    return NormalDist().inv_cdf(1.0 - alpha / (2.0 * max(1, n_essais)))


def bilan(lignes: list[dict]) -> dict:
    """Compte les lignes par nature (premier mot de l'evenement) et les essais declares."""
    natures: Counter = Counter()
    essais = 0
    jours: Counter = Counter()
    for r in lignes:
        ev = str(r.get("evenement") or "INCONNU")
        nature = ev.split("_", 1)[0]
        natures[nature] += 1
        if nature in ("DECLARATION", "CONTROLE", "VERIFICATION"):
            n = next((int(r[k]) for k in CLES_DE_COMPTE if isinstance(r.get(k), (int, float))), 1)
            essais += max(1, n)
        if isinstance(r.get("ts"), (int, float)):
            jours[time.strftime("%Y-%m-%d", time.gmtime(r["ts"]))] += 1
    seuil = seuil_global(essais)
    return {"lignes": len(lignes), "par_nature": dict(natures), "essais_declares_au_moins": essais,
            "lignes_par_jour": dict(sorted(jours.items())),
            "seuil_global_t": round(seuil, 2), "seuil_de_travail_t": 3.0,
            "faux_positifs_attendus_au_seuil_de_travail": round(2 * (1 - NormalDist().cdf(3.0)) * essais, 2),
            "lecture": "un resultat isole a |t| entre 3 et le seuil global reste une indication, pas une preuve ; au-dela, il "
                       "merite un controle puis un test en avant"}


def lire(root: Path) -> list[dict]:
    sortie = []
    chemin = root / REGISTRE
    if chemin.is_file():
        for ligne in chemin.read_text(encoding="utf-8").splitlines():
            try:
                sortie.append(json.loads(ligne))
            except ValueError:
                continue
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    b = bilan(lire(Path(a.root)))
    b["calcule_a"] = time.time()
    if not a.sans_ecriture:
        (Path(a.root) / SORTIE).write_text(json.dumps(b, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(b, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
