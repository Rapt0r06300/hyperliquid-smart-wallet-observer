"""Portage en marge de portefeuille (6/12/2026) : capital divisé par deux, intérêts payés, seuil de liquidation officiel."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import portage_marge_portefeuille as M  # noqa: E402


def _journal(n: int, funding: float, prix: list[float] | None = None):
    import pandas as pd

    d = pd.DataFrame({"funding": [funding] * n, "couverture": [0.0] * n}, index=list(range(20_000, 20_000 + n)))
    if prix is not None:
        d["prix"] = prix
    return d


def test_le_meme_funding_rapporte_le_double_du_capital_moins_les_interets() -> None:
    s = M.simuler_paire(_journal(10, 0.0004), 0.0, 0.65, levier=5.0, taux=0.0, remise=0.5)
    assert all(abs(m - 2 * c) < 1e-15 for m, c in zip(s["marge"], s["classique"], strict=True))
    avec = M.simuler_paire(_journal(10, 0.0004), 0.0, 0.65, levier=5.0, taux=0.05, remise=0.5)
    assert abs(avec["marge"][0] - (0.0004 - 0.2 * 0.05 / 365)) < 1e-15, "intérêt sur la marge initiale (1/5)"


def test_les_couts_sont_payes_a_l_entree_a_la_sortie_et_a_chaque_remise_a_niveau() -> None:
    s = M.simuler_paire(_journal(3, 0.0, [1.0, 1.6, 1.6]), 0.001, 0.65, levier=5.0, taux=0.0, remise=0.5)
    assert s["classique"] == [-0.0005, -0.0005, -0.0005]       # entrée, remise à niveau (+60 %), sortie


def test_la_distance_au_seuil_suit_la_regle_officielle() -> None:
    s = M.simuler_paire(_journal(2, 0.0, [1.0, 1.3]), 0.0, 0.65, levier=5.0, taux=0.0, remise=10.0)
    emprunt, valeur = 0.2 + 0.3, 1.3
    assert abs(s["distance_min"] - round(1 - emprunt / (valeur * (0.65 + 0.35 / 2)), 4)) < 1e-12


def test_rien_n_est_mesure_sans_preenregistrement(tmp_path: Path) -> None:
    assert M.main(["--mesurer", "--root", str(tmp_path), "--paires", "x.json"]) == 2
    assert M.main(["--preenregistrer", "--root", str(tmp_path)]) == 0
    assert M.main(["--preenregistrer", "--root", str(tmp_path)]) == 2
