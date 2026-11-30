r"""Puissance d'un test AVANT de le lancer (idee 118, « Labo » 30 ; 30/11/2026). Lecture seule, donnees simulees.

Question : si une piste rapporte vraiment ``effet`` par jour avec un bruit journalier ``ecart_type``, quelle chance a-t-on
de la PROUVER (t >= 3 a horizon fixe, ou sequence de confiance a 95 % regardee chaque jour) au bout de ``jours`` jours ?
Une mesure lancee sans assez de puissance ne peut rien conclure : on le sait avant, pas apres.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import regles_de_survie as RS  # noqa: E402


def puissance(effet: float, ecart_type: float, jours: int, *, seuil_t: float = 3.0, tirages: int = 2000, graine: int = 1) -> dict:
    """Part des tirages ou la piste est prouvee : t >= ``seuil_t`` au dernier jour, et sequence de confiance positive a
    un jour quelconque (regard quotidien). Les jours sont gaussiens : optimiste pour des pistes a queues lourdes."""
    rng = np.random.default_rng(graine)
    x = rng.normal(effet, ecart_type, (tirages, jours))
    t = x.mean(axis=1) / (x.std(axis=1, ddof=1) / np.sqrt(jours))
    sequentiel = 0
    for ligne in x[: min(tirages, 400)]:                                 # la sequence coute plus cher : 400 tirages suffisent
        if any(RS.sequence_de_confiance(ligne[:n])["verdict"] == "PROUVE_POSITIF" for n in range(5, jours + 1)):
            sequentiel += 1
    return {"effet": effet, "ecart_type": ecart_type, "jours": jours, "puissance_t3": round(float((t >= seuil_t).mean()), 3),
            "puissance_sequentielle": round(sequentiel / min(tirages, 400), 3)}


def jours_necessaires(effet: float, ecart_type: float, *, visee: float = 0.8, seuil_t: float = 3.0, maximum: int = 3650) -> int | None:
    """Plus petit nombre de jours pour atteindre la puissance ``visee`` au seuil t (approximation normale) ; None au-dela
    de ``maximum`` jours (dix ans) : la piste n'est pas prouvable a l'echelle d'une vie de bot."""
    if effet <= 0 or ecart_type <= 0:
        return None
    from statistics import NormalDist

    z = NormalDist().inv_cdf(visee)
    n = int(np.ceil(((seuil_t + z) * ecart_type / effet) ** 2))
    return n if n <= maximum else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--effet", type=float, required=True, help="gain moyen par jour (meme unite que l'ecart type)")
    ap.add_argument("--ecart-type", type=float, required=True)
    ap.add_argument("--jours", type=int, default=30)
    a = ap.parse_args(argv)
    r = puissance(a.effet, a.ecart_type, a.jours)
    r["jours_pour_80_pct_de_puissance"] = jours_necessaires(a.effet, a.ecart_type)
    print(json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
