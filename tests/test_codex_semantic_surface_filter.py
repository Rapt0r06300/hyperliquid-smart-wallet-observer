"""Tests du filtre de planification par surfaces observees."""
import subprocess
import sys
from pathlib import Path

import pytest

from tools.codex_semantic_discovery import _observed_surface_plans

ROOT = Path(__file__).resolve().parents[1]


def test_surfaces_observees_uniquement():
    plans = [{"data_surface": "USER-FILLS"}, {"data_surface": "hl-bbo"},
             {"data_surface": "leader-position-state"}, {"data_surface": "funding"}]
    sample = {"scope": "EXTERNAL_EXPLORATORY_SAMPLE", "checked_surfaces": ["user-fills", "hl-bbo", "funding"],
              "observed_counts": {"user-fills": 3, "hl-bbo": 2, "funding": 0}}
    assert _observed_surface_plans(plans, sample) == plans[:2]
    assert len(plans) == 4


@pytest.mark.parametrize("sample", [
    None,
    {"scope": "UNVERIFIED", "checked_surfaces": [], "observed_counts": {}},
    {"scope": "EXTERNAL_EXPLORATORY_SAMPLE", "checked_surfaces": ["hl-bbo"], "observed_counts": {}},
    {"scope": "EXTERNAL_EXPLORATORY_SAMPLE", "checked_surfaces": ["hl-bbo"], "observed_counts": {"hl-bbo": True}},
    {"scope": "EXTERNAL_EXPLORATORY_SAMPLE", "checked_surfaces": ["hl-bbo"], "observed_counts": {"hl-bbo": -1}},
])
def test_preuve_de_surface_absente_ou_invalide(sample):
    with pytest.raises(ValueError):
        _observed_surface_plans([{"data_surface": "hl-bbo"}], sample)


def test_cli_exige_une_reference():
    result = subprocess.run([sys.executable, "-I", str(ROOT / "tools/codex_semantic_discovery.py"),
                             "--family", "copy_vault", "--observed-surfaces-only"],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert "BLOCKED" in result.stderr
