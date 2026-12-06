"""Portage optimal (6/12/2026) : la référence redonne EXACTEMENT la simulation existante ; les prévisions et la règle
« couvre ses coûts » font ce qu'elles disent ; rien n'est mesuré sans pré-enregistrement."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import etude_portage_elargi as E  # noqa: E402
import portage_optimal as P  # noqa: E402


def _journal(fundings: list[float], debut: int = 20_000):
    import pandas as pd

    n = len(fundings)
    return pd.DataFrame({"heures": [24] * n, "funding": fundings, "rapport": [1.0] * n, "rapport_sd": [0.0001] * n,
                         "couverture": [0.0] * n}, index=list(range(debut, debut + n)))


def _univers():
    import random

    hasard = random.Random(3)
    journaux = {f"P{k}": _journal([max(0.0, 0.0004 + hasard.gauss(0, 0.0004) + 0.0003 * (k % 3)) for _ in range(90)])
                for k in range(7)}
    couts = {f"P{k}": 0.0008 + 0.0004 * (k % 2) for k in range(7)}
    return journaux, couts


def test_la_reference_redonne_exactement_la_simulation_existante() -> None:
    journaux, couts = _univers()
    ref = P.simuler_optimal(journaux, couts, "moyenne_14", "seuil_12")
    avant = E.simuler(journaux, couts, 14, 12.0)
    assert list(ref.index) == list(avant.index)
    assert list(ref["paires"]) == list(avant["paires"])
    assert all(abs(a - b) < 1e-15 for a, b in zip(ref["rendement"], avant["rendement"], strict=True))


def test_les_previsions_font_ce_qu_elles_disent() -> None:
    passe = _journal([0.0] * 7 + [0.001] * 7)
    assert abs(P.prevoir(passe, "moyenne_14") - 0.0005) < 1e-12
    assert P.prevoir(passe, "ewma_7") > 0.0005, "la moyenne exponentielle pèse plus les jours récents"
    assert P.prevoir(passe, "retrecie_14", moyenne_transversale=0.0) == 0.0005 * 14 / 28
    assert P.prevoir(passe, "retrecie_14", moyenne_transversale=None) == P.prevoir(passe, "moyenne_14")


def test_couvre_ses_couts_n_entre_que_si_le_funding_prevu_paie_le_passage() -> None:
    funding = 0.0004                                            # 14,6 %/an : au-dessus du seuil de 12 %/an
    journaux = {"CHER": _journal([funding] * 40), "BON": _journal([funding] * 40)}
    couts = {"CHER": 0.004, "BON": 0.0001}                     # 40 pb le passage contre 1 pb
    seuil = P.simuler_optimal(journaux, couts, "moyenne_14", "seuil_12")
    paie = P.simuler_optimal(journaux, couts, "moyenne_14", "couvre_ses_couts")
    assert "CHER" in seuil["paires"].iloc[-1] and "BON" in seuil["paires"].iloc[-1]
    assert paie["paires"].iloc[-1] == "BON", "14 j × 4 pb/j ne paient pas deux fois 40 pb : on n'entre pas"


def test_rien_n_est_mesure_sans_preenregistrement(tmp_path: Path) -> None:
    assert P.main(["--mesurer", "--root", str(tmp_path), "--paires", "x.json"]) == 2
    assert P.main(["--preenregistrer", "--root", str(tmp_path)]) == 0
    assert P.main(["--preenregistrer", "--root", str(tmp_path)]) == 2, "un seul gel"
