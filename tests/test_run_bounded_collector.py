from __future__ import annotations

import os
from pathlib import Path

from tools.run_bounded_collector import _data_heartbeat_summary, _next_restart_backoff


def test_restart_backoff_is_zero_after_success() -> None:
    assert _next_restart_backoff(16.0, 0) == 0.0


def test_restart_backoff_grows_after_failure_and_is_capped() -> None:
    assert _next_restart_backoff(0.0, 1) == 1.0
    assert _next_restart_backoff(1.0, 1) == 2.0
    assert _next_restart_backoff(60.0, 1) == 60.0


def test_restart_backoff_never_uses_negative_limits() -> None:
    assert _next_restart_backoff(0.0, 1, initial_s=-2.0, maximum_s=0.0) == 0.0


def test_wrapper_summary_reports_data_heartbeat_without_touching_worker(tmp_path: Path) -> None:
    now_s = 1_800_000_000.0
    heartbeat = tmp_path / "runtime/data/bbo_heartbeat.json"
    heartbeat.parent.mkdir(parents=True)
    heartbeat.write_text("not parsed by the wrapper", encoding="utf-8")
    os.utime(heartbeat, (now_s - 600, now_s - 600))

    stale = _data_heartbeat_summary(tmp_path, "bbo-collector", now_s=now_s)
    assert "data_heartbeat=STALE" in stale
    assert "age_s=600.0" in stale
    assert "threshold_s=120.0" in stale

    os.utime(heartbeat, (now_s - 5, now_s - 5))
    fresh = _data_heartbeat_summary(tmp_path, "bbo-collector", now_s=now_s)
    assert "data_heartbeat=FRESH" in fresh


def test_wrapper_marks_unconfigured_heartbeat_without_guessing() -> None:
    assert _data_heartbeat_summary(Path("."), "unknown-collector") == (
        "data_heartbeat=NOT_MONITORED"
    )


# 16/12/2026 19:02 — le natif, sain depuis 17:37, a été arrêté sur UNE lecture ratée du bail
# (« [bounded-stop-worker] COLLECTOR_LEASE_UNREADABLE »), au moment où la mémoire manquait. La relance a coûté un trou
# sur les 4 places et ~89 000 ticks bitget jetés (relecture de ~1 000 partitions). Illisible n'est pas révoqué : le
# lanceur relit chaque seconde jusqu'à l'échéance de la DERNIÈRE lecture valide. L'arrêt volontaire SUPPRIME le
# fichier : là, arrêt immédiat comme avant.
def _lanceur_sous_faux_bail(tmp_path: Path, monkeypatch, decider, *, duree_enfant_s: float, expire_dans_s: float = 120):
    import time

    import tools.run_bounded_collector as RBC

    bail = tmp_path / "bail.json"
    bail.write_text("{}", encoding="utf-8")
    fini = tmp_path / "fini"
    script = tmp_path / "faux_collecteur.py"
    script.write_text(f"import time, pathlib\ntime.sleep({duree_enfant_s})\npathlib.Path({str(fini)!r}).write_text('1')\n",
                      encoding="utf-8")
    payload = {"lease_id": "lease-test", "expires_at_ms": int((time.time() + expire_dans_s) * 1000)}
    appels = []

    def faux_bail(_fichier, _jeton, _racine):
        appels.append(time.monotonic())
        if fini.exists():
            return False, "COLLECTOR_LEASE_EXPIRED", None
        return decider(len(appels), bail, payload)

    monkeypatch.setattr(RBC, "validate_lease", faux_bail)
    code = RBC.run(root=tmp_path, name="essai", script=script, interval_s=0.0, lease_file=bail, lease_token="x",
                   script_args=[])
    journal = (tmp_path / "runtime" / "logs" / "economic-essai.log").read_text(encoding="utf-8")
    return code, fini.exists(), journal


def test_une_lecture_ratee_du_bail_n_arrete_plus_un_collecteur_sain(tmp_path: Path, monkeypatch) -> None:
    def decider(n, _bail, payload):
        return (False, "COLLECTOR_LEASE_UNREADABLE", None) if n in (3, 4) else (True, "", payload)

    code, enfant_fini, journal = _lanceur_sous_faux_bail(tmp_path, monkeypatch, decider, duree_enfant_s=4)
    assert code == 0
    assert enfant_fini, journal
    assert "[bounded-stop-worker] COLLECTOR_LEASE_UNREADABLE" not in journal
    assert "[bail-illisible-tolere]" in journal and "[bail-relu]" in journal


def test_l_arret_volontaire_supprime_le_bail_et_arrete_tout_de_suite(tmp_path: Path, monkeypatch) -> None:
    def decider(n, bail, payload):
        if n >= 3:
            bail.unlink(missing_ok=True)           # ce que fait « --stop » (arreter_campagne_immediatement)
            return False, "COLLECTOR_LEASE_UNREADABLE", None
        return True, "", payload

    code, enfant_fini, journal = _lanceur_sous_faux_bail(tmp_path, monkeypatch, decider, duree_enfant_s=6)
    assert code == 0 and not enfant_fini
    assert "[bounded-stop-worker] COLLECTOR_LEASE_UNREADABLE" in journal


def test_un_bail_qui_reste_illisible_arrete_a_l_echeance_de_la_derniere_lecture_valide(tmp_path: Path,
                                                                                        monkeypatch) -> None:
    def decider(n, _bail, payload):
        return (True, "", payload) if n <= 2 else (False, "COLLECTOR_LEASE_UNREADABLE", None)

    code, enfant_fini, journal = _lanceur_sous_faux_bail(tmp_path, monkeypatch, decider, duree_enfant_s=8,
                                                         expire_dans_s=3)
    assert code == 0 and not enfant_fini, "jamais au-delà de ce que le bail promettait"
    assert "[bounded-stop-worker] COLLECTOR_LEASE_UNREADABLE" in journal


def test_un_bail_expire_ou_remplace_arrete_toujours_tout_de_suite(tmp_path: Path, monkeypatch) -> None:
    def decider(n, _bail, payload):
        return (False, "COLLECTOR_LEASE_REPLACED", None) if n >= 3 else (True, "", payload)

    code, enfant_fini, journal = _lanceur_sous_faux_bail(tmp_path, monkeypatch, decider, duree_enfant_s=6)
    assert code == 0 and not enfant_fini
    assert "[bounded-stop-worker] COLLECTOR_LEASE_REPLACED" in journal


def test_l_echeance_toleree_suit_les_renouvellements_du_bail(tmp_path: Path, monkeypatch) -> None:
    """Le bail dure 120 s et le gardien le prolonge : l'échéance retenue est celle de la DERNIÈRE lecture valide, pas
    celle du départ (sinon la tolérance s'éteindrait deux minutes après le lancement)."""
    import time

    def decider(n, _bail, payload):
        if n == 1:
            return True, "", {**payload, "expires_at_ms": int((time.time() + 1.5) * 1000)}   # départ : échéance courte
        if n in (4, 5):
            return False, "COLLECTOR_LEASE_UNREADABLE", None                                 # après l'échéance de départ
        return True, "", {**payload, "expires_at_ms": int((time.time() + 120) * 1000)}       # bail prolongé

    code, enfant_fini, journal = _lanceur_sous_faux_bail(tmp_path, monkeypatch, decider, duree_enfant_s=5)
    assert code == 0
    assert enfant_fini, journal
    assert "[bounded-stop-worker] COLLECTOR_LEASE_UNREADABLE" not in journal
