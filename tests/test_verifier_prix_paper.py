"""Prix PAPER contre carnet : dans la fourchette = OK, dehors = signalé, sans cotation = jamais OK."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import verifier_prix_paper as V  # noqa: E402


def test_ok_hors_du_carnet_et_pas_encore_verifiable():
    r = V.verifier({"A": 100.02, "B": 101.0, "C": 50.0}, {"A": (0, 100.0, 100.05), "B": (1, 100.0, 100.05)})
    assert r["A"]["etat"] == "OK" and r["B"]["etat"] == "HORS DU CARNET" and r["C"]["etat"] == "PAS ENCORE VERIFIABLE"
    assert r["B"]["ecart_au_milieu_bps"] > 90
