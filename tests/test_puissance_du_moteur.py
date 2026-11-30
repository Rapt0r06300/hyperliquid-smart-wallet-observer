"""Puissance des cellules du moteur : seules les cellules à moyenne positive, triées par jours nécessaires."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import puissance_du_moteur as P  # noqa: E402


def test_puissance_des_cellules():
    r = [{"id": "a", "selection": {"moyenne_bps": 10.0, "ecart_bps": 10.0}}, {"id": "b", "selection": {"moyenne_bps": 2.0, "ecart_bps": 40.0}},
         {"id": "c", "selection": {"moyenne_bps": -5.0, "ecart_bps": 10.0}}, {"id": "d", "selection": {}}]
    c = P.puissance_des_cellules(r)
    assert [x["id"] for x in c] == ["a", "b"]
    assert c[0]["jours_pour_80_pct"] == 15 and c[0]["puissance_en_30_jours"] > 0.95      # ((3 + 0,84) x 1)² = 14,8
    assert c[1]["jours_pour_80_pct"] is None and c[1]["puissance_en_30_jours"] < 0.01     # 5 900 jours : au-delà de dix ans
