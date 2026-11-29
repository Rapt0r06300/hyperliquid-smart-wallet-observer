"""Le runtime Carry historique est conservé, mais désactivé par le scope Copy-Vault officiel."""
from __future__ import annotations

import pytest

from hl_observer.funding import carry_paper_runtime as runtime


def test_les_flags_env_ne_peuvent_pas_reactiver_carry(monkeypatch):
    monkeypatch.setenv(runtime.ENV_ENABLED, "1")
    monkeypatch.setenv(runtime.ENV_ETAPE2, "1")

    assert runtime.enabled() is False
    assert runtime.etape2_active() is False


def test_evaluer_et_journaliser_refuse_avant_lecture_ou_ecriture(tmp_path, monkeypatch):
    monkeypatch.setenv(runtime.ENV_ENABLED, "1")
    monkeypatch.setenv(runtime.ENV_ETAPE2, "1")

    def lecture_interdite(*args, **kwargs):
        pytest.fail("un runtime Carry désactivé ne doit lire aucun input économique")

    monkeypatch.setattr(runtime, "charger_inputs", lecture_interdite)
    result = runtime.evaluer_et_journaliser(tmp_path, now_ms=100_000)

    assert result["statut"] == "DISABLED_BY_SCOPE"
    assert result["decision"]["viable"] is False
    assert result["etape2"] is None
    assert result["paper_only"] is True and result["real_execution"] is False
    assert result["fail_closed"] is True
    assert not (tmp_path / "runtime").exists()


def test_le_refus_preserve_les_positions_et_journaux_historiques(tmp_path, monkeypatch):
    monkeypatch.setenv(runtime.ENV_ENABLED, "1")
    monkeypatch.setenv(runtime.ENV_ETAPE2, "1")
    fichiers = {
        tmp_path / runtime.JOURNAL_RELPATH: b"historique-carry\n",
        tmp_path / "runtime/data/carry_paper_positions.json": b"positions-existantes",
        tmp_path / "runtime/data/carry_paper_ledger.jsonl": b"ledger-existant\n",
    }
    for path, contenu in fichiers.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contenu)

    result = runtime.evaluer_et_journaliser(tmp_path)

    assert result["statut"] == "DISABLED_BY_SCOPE"
    assert {path: path.read_bytes() for path in fichiers} == fichiers


def test_main_annonce_le_refus_sans_demarrer_le_runtime(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(runtime.ENV_ENABLED, "1")
    monkeypatch.setenv(runtime.ENV_ETAPE2, "1")

    assert runtime.main(["--root", str(tmp_path)]) == 0
    assert "DISABLED_BY_SCOPE" in capsys.readouterr().out
    assert not (tmp_path / "runtime").exists()
