"""Offline checks for the certificate / replay handoff contract (D37/D38)."""
import ast
import hashlib
import json
import re
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PLANNER = (ROOT / "tools/conduire_labo_par_tranches.py").read_text(encoding="utf-8")
CERT = (ROOT / "Certificateur Coffre Fort.cmd").read_text(encoding="utf-8")
EXTERNAL = (ROOT / "TELECHARGER_TOUT_CRYPTOHFTDATA.cmd").read_text(encoding="utf-8")
LAB = (ROOT / "tools/labo_deux_phases.py").read_text(encoding="utf-8")


def _isolated_plan_helpers():
    source = ast.parse(PLANNER)
    symbols = {"_sha256_fichier", "verifier_plan_coffre", "_ecrire_plan_atomique"}
    nodes = [node for node in source.body if isinstance(node, ast.FunctionDef) and node.name in symbols]
    state = {"Path": Path, "Any": Any, "hashlib": hashlib, "tempfile": tempfile, "json": json}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "<plan-contract>", "exec"), state)
    return state


def test_plan_bound_to_both_indexes():
    f = _isolated_plan_helpers()
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        coffre = root / "runtime/coffre_certifie"
        coffre.mkdir(parents=True)
        local, catalogue = coffre / "LOCAL_INDEX.json", coffre / "COFFRE_INDEX.json"
        local.write_bytes(b'{"shards":[]}')
        catalogue.write_bytes(b'{"catalogue":"v1"}')
        plan = dict(local_index_sha256=f["_sha256_fichier"](local),
                    catalogue_coffre_sha256=f["_sha256_fichier"](catalogue))
        assert f["verifier_plan_coffre"](plan, root) is None
        dest = root / "runtime/reports/plan_tranches.json"
        f["_ecrire_plan_atomique"](dest, plan)
        assert json.loads(dest.read_bytes()) == plan
        assert list(dest.parent.iterdir()) == [dest]
        catalogue.write_bytes(b'{"catalogue":"v2"}')
        assert f["verifier_plan_coffre"](plan, root) == "PLAN_PERIME_OU_NON_LIE:COFFRE_INDEX.json"
        local.write_bytes(b'{"shards":[{}]}')
        assert f["verifier_plan_coffre"](plan, root) == "PLAN_PERIME_OU_NON_LIE:LOCAL_INDEX.json"
        local.unlink()
        assert f["verifier_plan_coffre"](plan, root) == "PLAN_SOURCE_ILLISIBLE:LOCAL_INDEX.json"


def test_replay_needs_valid_canonical_plan():
    failure = CERT.split('if not "!RC_PLAN!"=="0" (', 1)[1].split(") else (", 1)[0]
    assert "[INCOMPLET]" in failure
    # 9/12/2026 : depuis 5edd984e, le statut 34 est posé juste APRÈS le bloc du plan (même effet), avant l'annonce finale.
    apres = CERT.split('RESULT plan-tranches "conduire_labo_par_tranches.py" "!RC_PLAN!"', 1)[1]
    statut = 'if "%RC%"=="0" if not "%RC_PLAN%"=="0" set "RC=34"'
    assert statut in apres and apres.index(statut) < apres.index('if "%RC%"=="0" (')
    assert 'plan=!RC_PLAN!' in CERT
    assert "verifier_plan_coffre(plan, RACINE)" in PLANNER
    # 11/12/2026 : l'appel s'écrit sur deux lignes et porte `exiger_provenance` (fusion du 10/12) ; le contrat reste :
    # le plan est vérifié contre le coffre de l'espace de travail.
    assert re.search(r"_tranches_du_plan\(\s*plan,\s*verifier_coffre=workspace\b", LAB)


def test_external_certification_and_plan_only_are_distinct():
    assert 'if defined TC_PLAN goto :plan_done' in EXTERNAL
    assert EXTERNAL.index("goto :plan_done") < EXTERNAL.index("certifier_externe_cryptohftdata.py")
    assert 'if "%RC%"=="0" if "%TC_CERT_RC%"=="0" echo [OK]' in EXTERNAL
    assert 'if "%RC%"=="0" if not "%TC_CERT_RC%"=="0" set "RC=%TC_CERT_RC%"' in EXTERNAL
