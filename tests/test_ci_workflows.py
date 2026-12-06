"""FIX-55 — la CI GitHub est réellement OBSERVABLE au HEAD et couvre toutes les dimensions requises :
Linux shards / Windows / safety / Factory / runtime-replay / JUnit / artefacts / timeouts.

Garde-fou : si une dimension disparaît d'un workflow, ce test échoue (plus de CI muette). Assertions par TEXTE
(sans dépendance YAML) pour rester vert même dans un shard CI minimal.
"""

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))
WF = RACINE / ".github" / "workflows"


def _texte(nom: str) -> str:
    return (WF / nom).read_text(encoding="utf-8")


def test_fix55_ci_couvre_toutes_les_dimensions_observables():
    txt = _texte("ci.yml")
    besoins = [
        "securite:", "tests-linux:", "tests-windows:", "runtime-replay:",   # jobs nommés/observables
        "shard: [1, 2, 3, 4, 5, 6]",     # Linux shards (partition complète)
        "windows-latest",                 # Windows = vrai OS cible
        "safety-audit",                   # audits de sécurité (aucun ordre réel)
        "--junitxml",                     # rapports JUnit
        "actions/upload-artifact",        # artefacts
        "timeout-minutes",                # bornes de temps
        "push:", "branches: [main]",      # déclenché sur push main => observable au HEAD
    ]
    for b in besoins:
        assert b in txt, f"dimension CI manquante dans ci.yml: {b}"
    assert txt.count("timeout-minutes") >= 4          # un timeout par job (aucun job sans borne)


def test_fix55_job_runtime_replay_reference_des_preuves_reelles():
    txt = _texte("ci.yml")
    preuves = ["test_paper_pipeline_e2e.py", "test_producer_consumer.py",
               "test_market_truth_replay_stage.py", "test_forward_causal_parity_bloc17.py"]
    for f in preuves:
        assert f in txt, f"le job runtime-replay ne cite pas {f}"
        assert (RACINE / "tests" / f).exists(), f"job runtime-replay fantôme : {f} absent du dépôt"


def test_fix55_factory_observable_linux_et_windows():
    txt = _texte("alpha-factory.yml")
    for b in ["ubuntu-latest", "windows-latest", "timeout-minutes", "--junitxml",
              "actions/upload-artifact", "test_run_factory.py", "test_factory_coverage.py"]:
        assert b in txt, f"dimension Factory manquante dans alpha-factory.yml: {b}"
    assert "push:" in txt and "branches: [main]" in txt      # Factory aussi observable au HEAD


def test_ci_jobs_runtime_utilisent_un_python_isole():
    txt = _texte("ci.yml")
    for job in ["securite:", "tests-linux:", "tests-windows:", "runtime-replay:"]:
        bloc = txt.split(f"  {job}", 1)[1]
        assert "python -m venv .ci-venv" in bloc, f"venv manquant dans {job}"
        assert "GITHUB_PATH" in bloc, f"PATH CI non isole dans {job}"


def test_copy_vault_hosted_jobs_ne_telechargent_pas_le_reservoir_brut():
    """Les jobs code-only gardent le dépôt utile sans hydrater 1.8M shards bruts."""
    for nom in ("hyperlab-ci.yml", "labo-continu-ci.yml"):
        txt = _texte(nom)
        assert "filter: blob:none" in txt, f"clone blobless manquant dans {nom}"
        assert "sparse-checkout-cone-mode: false" in txt, f"mode sparse explicite manquant dans {nom}"
    hyperlab = _texte("hyperlab-ci.yml")
    assert "!/datasets/" in hyperlab and "/*" in hyperlab


def test_labo_continu_sparse_checkout_ne_garde_que_ses_surfaces_utiles():
    txt = _texte("labo-continu-ci.yml")
    for required in (
        "            /src/",
        "            /tools/",
        "            /tests/",
        "            /conftest.py",
        "            /pyproject.toml",
        "            /requirements-ci-bootstrap.txt",
        "            /requirements-recherche.txt",
    ):
        assert required in txt
    assert "            /*" not in txt
    assert "            !/datasets/" not in txt


def test_labo_continu_installs_runtime_import_dependencies():
    txt = _texte("labo-continu-ci.yml")
    assert 'python -m pip install --disable-pip-version-check pytest PyYAML httpx pydantic "websockets>=17,<18"' in txt


def test_local_l2_hosted_job_installs_import_dependencies():
    txt = _texte("local-l2-certification-tests.yml")
    assert 'python -m pip install --disable-pip-version-check pytest PyYAML httpx pydantic "websockets>=17,<18"' in txt


def test_local_l2_hosted_job_avoids_raw_dataset_checkout():
    txt = _texte("local-l2-certification-tests.yml")
    for required in (
        "filter: blob:none",
        "sparse-checkout-cone-mode: false",
        "            /src/",
        "            /tools/",
        "            /tests/",
        "            /pyproject.toml",
    ):
        assert required in txt


def test_continuous_lab_runs_the_fail_closed_copy_vault_closure_gate():
    txt = _texte("labo-continu-ci.yml")
    assert "tests/test_copy_vault_closure_gate.py" in txt


def test_operator_intent_has_one_top_level_env_block():
    """YAML ne doit pas écraser PYTHONPATH par un second mapping ``env``."""
    txt = _texte("alina-operator-intent.yml")
    assert txt.count("\nenv:\n") == 1
    assert '  PYTHONPATH: "${{ github.workspace }}:${{ github.workspace }}/src"' in txt
    assert '  GH_TOKEN: "${{ github.token }}"' in txt


def test_labo_hosted_job_runs_read_only_evidence_inventory():
    txt = _texte("labo-continu-ci.yml")
    assert "tests/test_copy_vault_evidence_inventory.py" in txt


def test_labo_hosted_job_runs_the_all_ten_task_closure_audit():
    txt = _texte("labo-continu-ci.yml")
    assert "tests/test_copy_vault_task_closure_plans.py" in txt


def test_labo_hosted_job_publishes_an_exact_sha_bound_junit_receipt():
    txt = _texte("labo-continu-ci.yml")
    assert "--junitxml=reports/labo-continu.xml" in txt
    assert "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02" in txt
    assert "labo-continu-junit-${{ github.run_id }}-${{ env.COPY_VAULT_HEAD_SHA }}" in txt
    assert "if-no-files-found: error" in txt


def test_labo_hosted_job_publishes_the_fail_closed_ten_task_report():
    txt = _texte("labo-continu-ci.yml")
    assert "tools/verify_copy_vault_tasklist.py" in txt
    assert "--head-sha \"${COPY_VAULT_HEAD_SHA}\"" in txt
    assert "--evidence-dir /tmp/copy-vault-no-evidence" in txt
    assert "copy-vault-tasklist-closure-${{ github.run_id }}-${{ env.COPY_VAULT_HEAD_SHA }}" in txt


def test_labo_hosted_job_publishes_a_strict_exact_sha_receipt():
    txt = _texte("labo-continu-ci.yml")
    for required in (
        "COPY_VAULT_HEAD_SHA: ${{ github.event.pull_request.head.sha || github.sha }}",
        "ref: ${{ github.event.pull_request.head.sha || github.sha }}",
        "id: test-suite",
        "pytest_exit_code=$status",
        "id: publish-junit",
        "id: publish-closure",
        "tools/build_copy_vault_hosted_receipt.py",
        "--head-sha \"${COPY_VAULT_HEAD_SHA}\"",
        "--junit-artifact-digest",
        "--closure-artifact-digest",
        "copy-vault-hosted-receipt-${{ github.run_id }}-${{ env.COPY_VAULT_HEAD_SHA }}",
    ):
        assert required in txt, f"reçu hosted exact-SHA incomplet: {required}"


def test_local_l2_cancels_only_obsolete_same_ref_runs():
    txt = _texte("local-l2-certification-tests.yml")
    assert "group: local-l2-certification-tests-${{ github.ref }}" in txt
    assert "cancel-in-progress: true" in txt


def test_global_unique_backfill_persists_and_restores_its_durable_checkpoint():
    txt = _texte("backfill-global-unique-trade-counts.yml")
    assert "actions/cache/restore@5a3ec84eff668545956fd18022155c47e93e2684" in txt
    assert "actions/cache/save@5a3ec84eff668545956fd18022155c47e93e2684" in txt
    assert "path: runtime/reports/global-unique-trades" in txt
    assert "key: global-unique-trades-v4-${{ github.run_id }}" in txt
    assert "restore-keys:" in txt
    assert "global-unique-trades-v4-" in txt


def test_global_unique_backfill_triggers_when_its_v5_codec_changes():
    txt = _texte("backfill-global-unique-trade-counts.yml")
    push_paths = txt.split("  push:", 1)[1].split("  workflow_dispatch:", 1)[0]
    assert '"tools/global_unique_trade_patch.py"' in push_paths


def test_labo_continu_ci_execute_le_test_du_demarrage_ollama_fail_soft():
    txt = _texte("labo-continu-ci.yml")
    for test in ("tests/test_labo_ia_locale.py", "tests/test_labo_ia_banc.py"):
        assert test in txt, f"AI runtime/bank regression missing from CI: {test}"
