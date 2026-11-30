"""Budget mémoire : le pic est relevé, un dépassement ou une machine à court arrête l'étude au point de contrôle."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import budget_memoire as B  # noqa: E402


def test_dans_le_budget_le_pic_est_rendu():
    with B.budget(2.0, periode_s=0.01, mesurer_rss=lambda: 0.5, mesurer_libre=lambda: 8.0) as s:
        time.sleep(0.05)
        s.controle()
    assert s.bilan() == {"budget_go": 2.0, "pic_go": 0.5, "depasse": None}


def test_depassement_du_budget_ou_machine_a_court():
    with pytest.raises(B.BudgetDepasse, match="budget declare"):
        with B.budget(1.0, periode_s=0.01, mesurer_rss=lambda: 1.3, mesurer_libre=lambda: 8.0) as s:
            time.sleep(0.05)
            s.controle()
    with pytest.raises(B.BudgetDepasse, match="collecteurs passent avant"):
        with B.budget(4.0, periode_s=0.01, mesurer_rss=lambda: 0.2, mesurer_libre=lambda: 0.9) as s:
            time.sleep(0.05)
