from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "LANCER_LAB_QUANT_COPY_VAULT.cmd"


def _actual_guard_block() -> list[str]:
    lines = LAUNCHER.read_text(encoding="utf-8-sig").splitlines()
    command = next(
        index for index, line in enumerate(lines)
        if "garde_memoire_labo.py\" --attendre-go 4.5 --max-min 15" in line
    )
    status = next(
        index for index in range(command + 1, len(lines))
        if 'set "ALINA_LAB_GARDE_RC=%ERRORLEVEL%"' in lines[index]
    )
    end = next(
        index for index in range(status + 1, len(lines))
        if lines[index].strip() == ")"
    )
    block = lines[command:end + 1]
    assert any("if not \"%ALINA_LAB_GARDE_RC%\"==\"0\"" in line for line in block)
    return block


def _execute_guard_block(tmp_path: Path, *, rc: int | None) -> subprocess.CompletedProcess[str]:
    comspec = os.environ.get("COMSPEC") or shutil.which("cmd.exe")
    if not comspec:
        pytest.skip("cmd.exe est nécessaire pour tester le lanceur Windows")

    fake_python = tmp_path / "fake_python.py"
    fake_python.write_text(
        "import os, sys\nsys.exit(int(os.environ['ALINA_TEST_GUARD_RC']))\n",
        encoding="utf-8",
    )
    if rc is None:
        executable = tmp_path / "interpreter_absent.exe"
        python_args = f'"{fake_python}"'
    else:
        executable = Path(sys.executable)
        python_args = f'"{fake_python}"'

    batch = tmp_path / "probe.cmd"
    script = [
        "@echo off",
        f'set "ALINA_LAB_PYTHON={executable}"',
        f'set "ALINA_LAB_PY_ARGS={python_args}"',
        f'set "ALINA_TEST_GUARD_RC={0 if rc is None else rc}"',
        *_actual_guard_block(),
        "echo PREPARATION_STARTED",
        "exit /b 0",
    ]
    batch.write_text(
        "\r\n".join(script) + "\r\n",
        encoding="mbcs",
        newline="",
    )
    return subprocess.run(
        [comspec, "/d", "/c", str(batch)],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        env={**os.environ, "ALINA_TEST_GUARD_RC": str(0 if rc is None else rc)},
        check=False,
        timeout=10,
    )


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows .cmd")
def test_d203_garde_ok_autorise_seul_le_debut_de_la_phase(tmp_path: Path) -> None:
    result = _execute_guard_block(tmp_path, rc=0)
    assert result.returncode == 0
    assert "PREPARATION_STARTED" in result.stdout


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows .cmd")
def test_d203_refus_memoire_n_ouvre_pas_la_phase_suivante(tmp_path: Path) -> None:
    result = _execute_guard_block(tmp_path, rc=3)
    assert result.returncode == 3
    assert "PREPARATION_STARTED" not in result.stdout
    assert "preparation non lancee" in result.stdout.lower()


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows .cmd")
def test_d203_interpreteur_absent_est_refuse_fail_closed(tmp_path: Path) -> None:
    result = _execute_guard_block(tmp_path, rc=None)
    assert result.returncode != 0
    assert "PREPARATION_STARTED" not in result.stdout
    assert "preparation non lancee" in result.stdout.lower()
