"""Legacy carry/arbitrage command must not read scans or write a backtest receipt."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def test_legacy_backtest_cli_refuses_scope_without_touching_data(tmp_path):
    project = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(project / "tools" / "backtest_carry_cli.py"), str(tmp_path)],
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )

    assert result.returncode == 0
    assert "DISABLED_BY_SCOPE" in result.stdout
    assert not (tmp_path / "runtime").exists()
