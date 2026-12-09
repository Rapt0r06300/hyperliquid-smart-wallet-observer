"""Offline contract checks for the two-phase Windows launcher (D203/D204)."""
import ast
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_PREP = (_ROOT / "tools/labo_deux_phases.py").read_text(encoding="utf-8")
_CMD = (_ROOT / "LANCER_LAB_QUANT_COPY_VAULT.cmd").read_text(encoding="utf-8")


def test_only_explicit_ram_stop_requests_launcher_retry():
    tree = ast.parse(_PREP)
    names = {"LAB_RETRY_RAM", "LAB_NON_MESURABLE"}
    nodes = [
        node for node in tree.body
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id in names for target in node.targets)
        ) or (isinstance(node, ast.FunctionDef) and node.name == "_code_arret_preparation")
    ]
    namespace = {}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "<labo-contract>", "exec"), namespace)
    code = namespace["_code_arret_preparation"]
    assert code("RAM_INSUFFISANTE", contrat_lanceur=True) == 33
    assert code("PREPARATION_INCOMPLETE", contrat_lanceur=True) == 34
    assert code(None, contrat_lanceur=True) == 34
    assert code("RAM_INSUFFISANTE", contrat_lanceur=False) == 3


def test_launcher_guards_and_retries_are_bounded():
    for threshold in ("4.5", "6.0"):
        after_guard = _CMD.split(f"--attendre-go {threshold} --max-min 15\n", 1)[1]
        assert after_guard.startswith('set "ALINA_LAB_GARDE_RC=%ERRORLEVEL%"\n')
        branch = after_guard.split("\n)", 1)[0]
        assert "exit /b %ALINA_LAB_GARDE_RC%" in branch
    assert _CMD.count("--contrat-lanceur") == 2
    assert 'if not "%ALINA_LAB_2P_RC%"=="33" if not "%ALINA_LAB_2P_RC%"=="15"' in _CMD
    assert "if %ALINA_LAB_2P_TOURS% GEQ 6 (" in _CMD
    assert "Pas de relance memoire.\n  exit /b 34" in _CMD


def test_zero_trials_is_not_launcher_success():
    tree = ast.parse(_PREP)
    conduct = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_conduire")
    zero = next(
        n for n in ast.walk(conduct)
        if isinstance(n, ast.If) and ast.unparse(n.test) == "resultat.get('candidates_tested', 0) == 0"
    )
    assert any(
        isinstance(node, ast.Return)
        and isinstance(node.value, ast.Name)
        and node.value.id == "LAB_NON_MESURABLE"
        for node in ast.walk(zero)
    )
