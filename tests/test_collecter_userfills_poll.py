"""Orchestration du collecteur poll-forward (sans réseau, poster factice).

Vérifie que la boucle applique la discipline causale : 1re passe = amorçage
(aucun causal), passes suivantes = seuls les nouveaux fills, tagués LIVE_POLL
avec observed_at = instant du poll, et que le high-water persiste.
"""
from __future__ import annotations

import json
from pathlib import Path

from hl_observer.collection.forward_poll_fills import LeaderCooldown
from tools.collecter_userfills_poll import (
    OUT_FILLS,
    POLL_SOURCE_ID,
    STATE_PATH,
    _ecrire_page_sante,
    _load_state,
    _save_state,
    _fetch_all_fills,
    poll_once,
)


def _fill(time_ms: int, tid: int) -> dict:
    return {"time": time_ms, "tid": tid, "coin": "BTC", "px": 100.0, "sz": 1.0, "side": "B",
            "fee": "0.01", "startPosition": "0", "closedPnl": "0", "dir": "Open Long"}


def test_bootstrap_then_only_new_fills_are_causal(tmp_path: Path) -> None:
    calls = {"n": 0}

    def poster(_vault: str, _start: int, _end: int):
        calls["n"] += 1
        if calls["n"] == 1:
            return [_fill(1_000, 1), _fill(2_000, 2)]      # préexistants
        return [_fill(2_000, 2), _fill(3_000, 9)]          # 9 est nouveau

    state: dict = {}
    n1 = poll_once(tmp_path, ["0xLEAD"], state, poster=poster, now_ms=5_000)
    assert n1 == 0                                         # amorçage : rien de causal
    assert state["0xLEAD"].high_water_ms == 2_000

    n2 = poll_once(tmp_path, ["0xLEAD"], state, poster=poster, now_ms=8_000)
    assert n2 == 1                                         # seul tid 9

    lines = (tmp_path / OUT_FILLS).read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["source"] == "LIVE_POLL"
    assert row["source_id"] == POLL_SOURCE_ID
    assert row["isSnapshot"] is False
    assert row["observed_at_ms"] == 8_000                  # instant du poll
    assert row["tid"] == 9
    assert row["vault"] == "0xLEAD"
    assert row["poll_pagination_complete"] is True
    assert row["poll_window_start_ms"] <= row["time"] <= row["poll_window_end_ms"]


def test_watermark_persists_across_restarts(tmp_path: Path) -> None:
    def poster(_v, _s, _e):
        return [_fill(4_000, 4)]

    state: dict = {}
    poll_once(tmp_path, ["0xV"], state, poster=poster, now_ms=10_000)  # bootstrap -> hw 4000
    _save_state(tmp_path / STATE_PATH, state)

    reloaded = _load_state(tmp_path / STATE_PATH)
    assert reloaded["0xV"].initialised is True
    assert reloaded["0xV"].high_water_ms == 4_000

    # Après redémarrage, un fill <= high-water ne redevient pas causal.
    n = poll_once(tmp_path, ["0xV"], reloaded, poster=lambda *_: [_fill(4_000, 4)], now_ms=11_000)
    assert n == 0


def test_network_error_is_fail_soft(tmp_path: Path) -> None:
    def poster(*_a):
        raise TimeoutError("réseau")

    state: dict = {}
    n = poll_once(tmp_path, ["0xV"], state, poster=poster, now_ms=10_000)
    assert n == 0  # pas de crash, pas de fill


def test_poll_once_skips_leader_in_backoff_and_penalizes_on_error(tmp_path: Path) -> None:
    # #3 : un leader déjà en backoff n'est PAS interrogé ; un leader qui erreur
    # est mis en backoff (les autres continuent).
    appeles: list[str] = []

    def poster(vault, _s, _e):
        appeles.append(vault)
        if vault == "0xBAD":
            raise RuntimeError("boom")
        return [_fill(1_000, 1)]

    cd = LeaderCooldown(base_ms=10_000.0)
    cd.penalize("0xPAUSE", now_ms=0.0)  # déjà en pause
    state: dict = {}
    poll_once(tmp_path, ["0xPAUSE", "0xBAD", "0xOK"], state, poster=poster, now_ms=1_000, cooldown=cd)
    assert "0xPAUSE" not in appeles        # sauté (backoff)
    assert "0xBAD" in appeles and "0xOK" in appeles
    assert cd.due("0xBAD", now_ms=1_000) is False   # pénalisé après erreur
    assert cd.due("0xOK", now_ms=1_000) is True      # succès -> pas de pause


def test_health_page_is_written_with_verdicts(tmp_path: Path) -> None:
    # #5/#10 : la page de santé est produite (HTML + JSON) et classe les flux.
    import json as _json

    (tmp_path / "runtime" / "data").mkdir(parents=True)
    (tmp_path / "runtime" / "data" / "vault_fills_poll.jsonl").write_text("{}\n", encoding="utf-8")
    now = __import__("time").time() * 1000.0
    _ecrire_page_sante(tmp_path, now, {
        "leaders": 5, "polles": 3, "fills_emis": 42, "en_backoff": 1,
        "poll_complets": 2, "poll_incomplets": 1, "poll_pages": 9,
        "poll_limite_pages": 1, "poll_echecs": 0,
    })

    page = (tmp_path / "runtime" / "data" / "collecteurs_sante.html").read_text(encoding="utf-8")
    assert "Santé des collecteurs" in page and "42" in page
    snap = _json.loads((tmp_path / "runtime" / "data" / "collecteurs_sante.json").read_text(encoding="utf-8"))
    assert snap["resume_poll"]["fills_emis"] == 42
    assert snap["resume_poll"]["poll_incomplets"] == 1
    assert "watermark conservé" in page
    assert "9" in page and "polls incomplets" in page
    poll_stream = [f for f in snap["flux"] if "poll" in f["fichier"]][0]
    assert poll_stream["verdict"] == "FRESH"       # écrit à l'instant


def test_pagination_captures_all_forward_fills_beyond_the_response_cap(tmp_path: Path) -> None:
    # Solution #1 : sur une passe FORWARD, si une page atteint le cap, on pagine
    # jusqu'à tout capturer. (L'amorçage, lui, ne prend qu'une page.)
    from hl_observer.collection.forward_poll_fills import RESPONSE_PAGE_CAP

    full_page = [_fill(2_000 + i, 2_000 + i) for i in range(RESPONSE_PAGE_CAP)]  # pleine
    tail_page = [_fill(90_000, 99_999)]                                         # reliquat
    calls = {"n": 0}

    def poster(_v, _start, _end):
        calls["n"] += 1
        if calls["n"] == 1:
            return [_fill(1_000, 1)]            # amorçage (1 page)
        if calls["n"] == 2:
            return full_page                    # forward, page pleine -> paginer
        return tail_page                        # page suivante

    state: dict = {}
    poll_once(tmp_path, ["0xV"], state, poster=poster, now_ms=20_000)   # amorçage
    assert state["0xV"].high_water_ms == 1_000
    poll_once(tmp_path, ["0xV"], state, poster=poster, now_ms=100_000)  # forward paginé
    assert calls["n"] >= 3                       # amorçage + >=2 pages forward
    assert state["0xV"].high_water_ms == 90_000  # a vu le fill au-delà du cap


def test_max_pages_does_not_advance_watermark_or_emit_partial_batch(tmp_path: Path) -> None:
    from hl_observer.collection.forward_poll_fills import RESPONSE_PAGE_CAP, LeaderCooldown, LeaderWatermark

    state = {"0xV": LeaderWatermark(initialised=True, high_water_ms=1_000)}
    start_watermark = state["0xV"].to_state()
    calls = {"n": 0}

    def poster(_vault, cursor, _end):
        calls["n"] += 1
        return [_fill(cursor + i + 1, cursor + i + 1) for i in range(RESPONSE_PAGE_CAP)]

    cooldown = LeaderCooldown(base_ms=100.0, max_ms=1_000.0)
    audit: list[dict] = []
    emitted = poll_once(
        tmp_path, ["0xV"], state, poster=poster, now_ms=20_000,
        cooldown=cooldown, poll_audit=audit,
    )

    assert calls["n"] == 8
    assert emitted == 0
    assert state["0xV"].to_state() == start_watermark
    assert not (tmp_path / OUT_FILLS).exists()
    assert len(audit) == 1
    assert {key: audit[0][key] for key in ("vault", "status", "pages", "fills", "reason", "invalid_rows")} == {
        "vault": "0xV", "status": "INCOMPLETE", "pages": 8,
        "fills": 8 * RESPONSE_PAGE_CAP, "reason": "MAX_PAGES_REACHED", "invalid_rows": 0,
    }
    assert audit[0]["coverage_eligible"] is False
    assert audit[0]["window_start_ms"] == 1_000
    assert audit[0]["window_end_ms"] == 20_000
    assert cooldown.due("0xV", now_ms=20_000) is False


def test_incomplete_bootstrap_seeds_only_the_time_boundary(tmp_path: Path) -> None:
    from hl_observer.collection.forward_poll_fills import RESPONSE_PAGE_CAP

    state: dict = {}
    audit: list[dict] = []

    def poster(_vault, cursor, _end):
        return [_fill(cursor + i + 1, cursor + i + 1) for i in range(RESPONSE_PAGE_CAP)]

    observed_at_ms = 20_000_000
    emitted = poll_once(tmp_path, ["0xV"], state, poster=poster, now_ms=observed_at_ms, poll_audit=audit)

    assert emitted == 0
    assert state["0xV"].initialised is True
    assert state["0xV"].high_water_ms > 0
    assert state["0xV"].high_water_ms < observed_at_ms
    assert audit[0]["status"] == "INCOMPLETE"
    assert audit[0]["watermark_seeded"] is True
    assert not (tmp_path / OUT_FILLS).exists()


def test_pagination_reports_bad_rows_as_incomplete(tmp_path: Path) -> None:
    from hl_observer.collection.forward_poll_fills import LeaderWatermark

    state = {"0xV": LeaderWatermark(initialised=True, high_water_ms=1_000)}
    audit: list[dict] = []
    emitted = poll_once(
        tmp_path, ["0xV"], state,
        poster=lambda *_: [_fill(2_000, 2), {"time": 2_100, "coin": "BTC"}],
        now_ms=3_000, poll_audit=audit,
    )

    assert emitted == 0
    assert state["0xV"].high_water_ms == 1_000
    assert not (tmp_path / OUT_FILLS).exists()
    assert audit[0]["status"] == "INCOMPLETE"
    assert audit[0]["reason"] == "INVALID_FILL_ROW"
    assert audit[0]["invalid_rows"] == 1


def test_delayed_response_never_advances_watermark_beyond_queried_interval(tmp_path: Path) -> None:
    from hl_observer.collection.forward_poll_fills import LeaderWatermark
    state = {"0xV": LeaderWatermark(initialised=True, high_water_ms=900_000)}
    audit = []
    poll_once(tmp_path, ["0xV"], state, poster=lambda *_: [_fill(950_000, 1)],
              now_ms=1_000_000, observation_clock=lambda: 1_200_000, poll_audit=audit)
    assert state["0xV"].high_water_ms == 950_000
    assert audit[0]["observed_at_ms"] == 1_200_000
    assert audit[0]["window_end_ms"] == 1_000_000
    assert json.loads((tmp_path / OUT_FILLS).read_text(encoding="utf-8"))["observed_at_ms"] == 1_200_000


def test_short_rest_page_outside_requested_inclusive_bounds_is_incomplete() -> None:
    for ts in (999, 2_001):
        result = _fetch_all_fills(
            lambda *_args, stamp=ts: [_fill(stamp, stamp)],
            "0xLEAD", 1_000, 2_000, max_pages=1,
        )
        assert result.complete is False
        assert result.reason == "FILL_OUTSIDE_QUERY_WINDOW"
        assert result.invalid_rows == 1


def test_rest_page_refuses_contradictory_leader_but_accepts_case_variation() -> None:
    mismatch = _fetch_all_fills(
        lambda *_: [{**_fill(1_500, 7), "vault": "0xOTHER"}],
        "0xLEAD", 1_000, 2_000, max_pages=1,
    )
    matching = _fetch_all_fills(
        lambda *_: [{**_fill(1_500, 7), "vault": "0xlead"}],
        "0xLEAD", 1_000, 2_000, max_pages=1,
    )
    assert (mismatch.complete, mismatch.reason) == (False, "VAULT_IDENTITY_MISMATCH")
    assert matching.complete is True


def test_poll_audit_distinguishes_empty_window_from_rows_filtered_as_too_late(tmp_path: Path) -> None:
    from hl_observer.collection.forward_poll_fills import LeaderWatermark

    empty_audit: list[dict] = []
    poll_once(
        tmp_path / "empty", ["0xLEAD"],
        {"0xLEAD": LeaderWatermark(initialised=True, high_water_ms=1_000)},
        poster=lambda *_: [], now_ms=1_000_000, poll_audit=empty_audit,
    )
    late_audit: list[dict] = []
    poll_once(
        tmp_path / "late", ["0xLEAD"],
        {"0xLEAD": LeaderWatermark(initialised=True, high_water_ms=1_000)},
        poster=lambda *_: [_fill(2_000, 2)], now_ms=1_000_000, poll_audit=late_audit,
    )
    empty, late = empty_audit[0], late_audit[0]
    assert empty["activity_status"] == "EMPTY_RESPONSE"
    assert empty["raw_fill_count"] == 0 and empty["causal_fill_count"] == 0
    assert late["activity_status"] == "READ_BUT_NOT_FORWARD_CAUSAL"
    assert late["raw_fill_count"] == 1 and late["causal_fill_count"] == 0
    assert late["too_late_fill_count"] == 1 and late["filtered_fill_count"] == 1
