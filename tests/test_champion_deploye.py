"""Étape 1 du cliquet labo->moteur : écriture du champion gelé (additif, fail-soft)."""
from __future__ import annotations

import json
import math

import pytest

from hl_observer.alerts.durability import SingleWriterFileLock
from hl_observer.backtesting import copy_vault_champion_deploye as deploy_module
from hl_observer.backtesting.copy_vault_local_lab import (
    CHEMIN_CHAMPION_DEPLOYE,
    _ecrire_champion_deploye,
    charger_champion_deploye,
    seuil_overshoot_champion,
)
from hl_observer.copy_mode.wallet_mirror_runtime import (
    MirrorRuntimeConfig,
    mirror_candidate_from_delta,
)
from hl_observer.position_lifecycle.reconstructor import LifecycleAction
from hl_observer.signals.leader_delta import LeaderDelta


def _best():
    return {
        "candidate_id": "cand-123",
        "candidate": {"overshoot_seuil_bps": 100.0, "daily_profit_lock_usd": 500.0},
        "score_usd_per_active_day": "12.5",
        "train": {"daily_mean_net_pnl_usd": 7.25},
        "trial_number": 42,
    }


def test_candidat_train_ne_peut_pas_ecrire_un_champion_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    cible = _ecrire_champion_deploye(
        tmp_path, _best(), extra={"engine_source_sha256": "abc"}
    )
    assert cible is None
    assert not tmp_path.joinpath(*CHEMIN_CHAMPION_DEPLOYE).exists()
    assert charger_champion_deploye(tmp_path) is None
    assert seuil_overshoot_champion(tmp_path) is None


def test_fail_soft_si_best_invalide(tmp_path):
    assert _ecrire_champion_deploye(tmp_path, {"candidate_id": "x"}) is None  # pas de candidate
    assert _ecrire_champion_deploye(tmp_path, "pas un mapping") is None
    # aucun fichier écrit
    assert not tmp_path.joinpath(*CHEMIN_CHAMPION_DEPLOYE).exists()


def test_loader_respecte_opt_in(tmp_path, monkeypatch):
    assert _ecrire_champion_deploye(tmp_path, _best()) is None
    # sans opt-in -> rien (garde-fou : pas d'application sans décision humaine)
    monkeypatch.delenv("HL_APPLY_CHAMPION", raising=False)
    assert charger_champion_deploye(tmp_path) is None
    assert seuil_overshoot_champion(tmp_path) is None
    # L'opt-in utilisateur ne remplace pas les preuves économiques manquantes.
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    assert charger_champion_deploye(tmp_path) is None
    assert seuil_overshoot_champion(tmp_path) is None


def test_loader_rejette_les_anciens_fichiers_v1_meme_avec_opt_in(tmp_path, monkeypatch):
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    cible = tmp_path.joinpath(*CHEMIN_CHAMPION_DEPLOYE)
    cible.parent.mkdir(parents=True)
    cible.write_text(json.dumps({
        "schema_version": "hypersmart.copy_vault_champion_deploy.v1",
        "candidate_id": "train-only",
        "params": {"overshoot_seuil_bps": 10.0},
        "overshoot_seuil_bps": 10.0,
    }), encoding="utf-8")
    assert charger_champion_deploye(tmp_path) is None
    assert seuil_overshoot_champion(tmp_path) is None


def test_seuil_off_quand_valeur_grande(tmp_path, monkeypatch):
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    best = _best()
    best["candidate"]["overshoot_seuil_bps"] = 1_000_000.0  # valeur « off »
    assert _ecrire_champion_deploye(tmp_path, best) is None
    assert seuil_overshoot_champion(tmp_path) is None


@pytest.mark.parametrize("seuil", [math.nan, math.inf, -0.1, 1 << 10000])
def test_seuil_invalide_garde_la_porte_fermee(tmp_path, monkeypatch, seuil):
    monkeypatch.setattr(
        "hl_observer.backtesting.copy_vault_local_lab.charger_champion_deploye",
        lambda *_args, **_kwargs: {"overshoot_seuil_bps": seuil},
    )
    assert seuil_overshoot_champion(tmp_path, respecter_opt_in=False) is None


def _delta_entree():
    return LeaderDelta(
        delta_id="d1", wallet="0xABC", coin="BTC", action=LifecycleAction.OPEN_LONG,
        previous_size=0.0, current_size=1.0, delta_size=1.0, observed_at_ms=2000,
        leader_event_time_ms=2000, source="test", confidence=0.9,
    )


def test_porte_overshoot_bloque_la_copie():
    cfg = MirrorRuntimeConfig(min_wallet_score=0.0, min_copyability_score=0.0, overshoot_seuil_bps=100.0)
    base = dict(delta=_delta_entree(), leader_price=100.0, observed_time_ms=2000,
                wallet_score=1.0, copyability_score=1.0, config=cfg)
    # overshoot 150 >= seuil 100 -> bloqué
    bloque = mirror_candidate_from_delta(**base, overshoot_bps=150.0)
    assert "MIRROR_OVERSHOOT_BLOCKED" in bloque.reason_codes
    # overshoot 40 < seuil -> pas bloqué ; overshoot absent -> pas bloqué
    assert "MIRROR_OVERSHOOT_BLOCKED" not in mirror_candidate_from_delta(**base, overshoot_bps=40.0).reason_codes
    assert "MIRROR_OVERSHOOT_BLOCKED" not in mirror_candidate_from_delta(**base).reason_codes
    # seuil None (porte off) -> jamais bloqué même avec gros overshoot
    cfg_off = MirrorRuntimeConfig(min_wallet_score=0.0, min_copyability_score=0.0)
    sans = mirror_candidate_from_delta(delta=_delta_entree(), leader_price=100.0, observed_time_ms=2000,
                                       wallet_score=1.0, copyability_score=1.0, config=cfg_off, overshoot_bps=999.0)
    assert "MIRROR_OVERSHOOT_BLOCKED" not in sans.reason_codes


def test_candidat_train_ne_cree_aucun_fichier_runtime(tmp_path):
    # Un candidat TRAIN ne crée ni fichier runtime ni temporaire à remplacer.
    assert _ecrire_champion_deploye(tmp_path, _best()) is None
    runtime = tmp_path / "runtime"
    assert not runtime.exists()


def test_ecriture_champion_ne_remplace_pas_un_temporaire_preexistant(tmp_path, monkeypatch):
    monkeypatch.setattr(
        deploy_module,
        "_record_proves_current_champion_unlocked",
        lambda *_args, **_kwargs: True,
    )
    root = tmp_path / "repo"
    runtime = root / "runtime"
    runtime.mkdir(parents=True)
    registry = root / "runtime/codex_research/copy_vault_improvements"
    registry.mkdir(parents=True)
    (registry / "CURRENT_CHAMPION.json").write_text("{}", encoding="utf-8")
    (registry / "HISTORY.jsonl").write_text("{}\n", encoding="utf-8")
    predictable_temp = runtime / "champion_deploye.json.tmp"
    predictable_temp.write_text("pre-existing-temp-content", encoding="utf-8")

    written = deploy_module._ecrire_champion_deploye(
        root, _best(), verification={}
    )

    assert written == runtime / "champion_deploye.json"
    assert written.is_file()
    assert predictable_temp.read_text(encoding="utf-8") == "pre-existing-temp-content"


def test_ecriture_champion_refuse_un_dossier_runtime_symlinke(tmp_path, monkeypatch):
    monkeypatch.setattr(
        deploy_module,
        "_record_proves_current_champion_unlocked",
        lambda *_args, **_kwargs: True,
    )
    root = tmp_path / "repo"
    runtime = root / "runtime"
    runtime.mkdir(parents=True)
    registry = root / "runtime/codex_research/copy_vault_improvements"
    registry.mkdir(parents=True)
    (registry / "CURRENT_CHAMPION.json").write_text("{}", encoding="utf-8")
    (registry / "HISTORY.jsonl").write_text("{}\n", encoding="utf-8")
    path_type = type(runtime)
    monkeypatch.setattr(path_type, "is_symlink", lambda self: self == runtime)

    written = deploy_module._ecrire_champion_deploye(
        root, _best(), verification={}
    )

    assert written is None
    assert not (runtime / "champion_deploye.json").exists()


def test_publication_reste_sous_le_verrou_du_registre(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    runtime = root / "runtime"
    runtime.mkdir(parents=True)
    registry = root / "runtime/codex_research/copy_vault_improvements"
    registry.mkdir(parents=True)
    (registry / "CURRENT_CHAMPION.json").write_text("{}", encoding="utf-8")
    (registry / "HISTORY.jsonl").write_text("{}\n", encoding="utf-8")

    lock_active = False

    class ObservedLock:
        def __init__(self, path):
            assert path == registry / ".HISTORY.lock"

        def __enter__(self):
            nonlocal lock_active
            assert not lock_active
            lock_active = True

        def __exit__(self, *_exc):
            nonlocal lock_active
            lock_active = False

    def validate_while_locked(*_args):
        assert lock_active
        return True

    original_replace = deploy_module.os.replace

    def replace_while_locked(source, destination):
        assert lock_active
        return original_replace(source, destination)

    monkeypatch.setattr(deploy_module, "SingleWriterFileLock", ObservedLock)
    monkeypatch.setattr(
        deploy_module, "_record_proves_current_champion_unlocked", validate_while_locked
    )
    monkeypatch.setattr(deploy_module.os, "replace", replace_while_locked)

    written = deploy_module._ecrire_champion_deploye(root, _best(), verification={})

    assert written == runtime / "champion_deploye.json"
    assert written.is_file()
    assert not lock_active


def test_publication_refuse_si_registre_courant_absent(tmp_path, monkeypatch):
    monkeypatch.setattr(
        deploy_module,
        "_record_proves_current_champion_unlocked",
        lambda *_args, **_kwargs: True,
    )
    root = tmp_path / "repo"
    (root / "runtime").mkdir(parents=True)

    assert deploy_module._ecrire_champion_deploye(root, _best(), verification={}) is None
    assert not (root / "runtime/champion_deploye.json").exists()


def test_publication_refuse_si_une_promotion_detient_le_verrou(tmp_path, monkeypatch):
    monkeypatch.setattr(
        deploy_module,
        "_record_proves_current_champion_unlocked",
        lambda *_args, **_kwargs: True,
    )
    root = tmp_path / "repo"
    runtime = root / "runtime"
    registry = runtime / "codex_research/copy_vault_improvements"
    registry.mkdir(parents=True)
    (registry / "CURRENT_CHAMPION.json").write_text("{}", encoding="utf-8")
    (registry / "HISTORY.jsonl").write_text("{}\n", encoding="utf-8")

    with SingleWriterFileLock(registry / ".HISTORY.lock"):
        written = deploy_module._ecrire_champion_deploye(root, _best(), verification={})

    assert written is None
    assert not (runtime / "champion_deploye.json").exists()
