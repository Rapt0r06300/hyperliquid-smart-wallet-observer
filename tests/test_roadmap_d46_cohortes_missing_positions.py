from pathlib import Path

import pytest

from hl_observer.experimental import cohortes as CO


def test_missing_positions_with_existing_ledger_cannot_reset_paper_equity(tmp_path):
    ledger = CO._p(CO.ALPHA, tmp_path, "ledger.jsonl")
    ledger.parent.mkdir(parents=True)
    ledger.write_text(
        '{"evt":"CLOSE","realise_net_usd":-5}\n' * 10,
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="positions_absentes_avec_ledger_existant"):
        CO.charger_store(CO.ALPHA, tmp_path)


def test_missing_positions_and_missing_ledger_still_allow_a_first_paper_run(tmp_path):
    store = CO.charger_store(CO.ALPHA, tmp_path)

    assert store["cash"] == CO.ALPHA.budget_usd
    assert store["ouvertes"] == {}
    assert store["realise_total_usd"] == 0.0


@pytest.mark.parametrize(
    ("payload", "expected_reason"),
    [
        ('{"evt":"CLOSE","notional_usd":10}\n' * 10, "realized_usd_absent_ou_invalide"),
        ('{"evt":"CLOSE","realized_usd":true}\n' * 10, "realized_usd_absent_ou_invalide"),
        ('{"evt":"CLOSE","realized_usd":NaN}\n' * 10, "realized_usd_absent_ou_invalide"),
        ('{"evt":"CLOSE","realized_usd":-1}\n' * 10 + "{truncated", "json_ledger_invalide"),
        ("\xff", "lecture_ledger_impossible"),
    ],
)
def test_unverifiable_ledger_blocks_new_entries(tmp_path, payload, expected_reason):
    ledger = CO._p(CO.ALPHA, tmp_path, "ledger.jsonl")
    ledger.parent.mkdir(parents=True)
    if payload == "\xff":
        ledger.write_bytes(payload.encode("latin-1"))
    else:
        ledger.write_text(payload, encoding="utf-8")

    expectancy = CO._expectancy(CO.ALPHA, tmp_path)

    assert expectancy["etat"] == "UNMEASURABLE"
    assert expectancy["motif"] == expected_reason
    assert CO.cohorte_active(CO.ALPHA, tmp_path) is False


def test_unreadable_ledger_blocks_new_entries(tmp_path, monkeypatch):
    ledger = CO._p(CO.ALPHA, tmp_path, "ledger.jsonl")
    ledger.parent.mkdir(parents=True)
    ledger.write_text('{"evt":"CLOSE","realized_usd":-1}\n', encoding="utf-8")
    original_read_text = Path.read_text

    def deny_ledger_read(path, *args, **kwargs):
        if path == ledger:
            raise PermissionError(13, "Access is denied", str(ledger))
        return original_read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", deny_ledger_read)

    assert CO._expectancy(CO.ALPHA, tmp_path)["etat"] == "UNMEASURABLE"
    assert CO.cohorte_active(CO.ALPHA, tmp_path) is False


def test_missing_ledger_with_existing_positions_blocks_new_entries(tmp_path):
    positions = CO._p(CO.ALPHA, tmp_path, "positions.json")
    positions.parent.mkdir(parents=True)
    positions.write_text('{"cash":90,"ouvertes":{"SOL":{}}}', encoding="utf-8")

    expectancy = CO._expectancy(CO.ALPHA, tmp_path)

    assert expectancy["etat"] == "UNMEASURABLE"
    assert expectancy["motif"] == "ledger_absent_avec_positions_existantes"
    assert CO.cohorte_active(CO.ALPHA, tmp_path) is False


def test_unmeasurable_ledger_does_not_block_paper_close_path(tmp_path, monkeypatch):
    from hl_observer.experimental import carry_deux_jambes

    ledger = CO._p(CO.ALPHA, tmp_path, "ledger.jsonl")
    ledger.parent.mkdir(parents=True)
    ledger.write_text("{truncated", encoding="utf-8")
    store = {"ouvertes": {"SOL": {"meta": {"vault": "0xvault"}}}}
    state = {"token": "test-token", "vus": set(), "store": store, "run_id": "close-test"}
    now_ms = 1_000_000_000_000
    fill = {
        "isSnapshot": False,
        "hash": "close-fill-1",
        "coin": "SOL",
        "vault": "0xvault",
        "signe": -1,
        "dir": "close",
        "ts_ms": now_ms,
        "start_position": None,
        "sz": 1,
        "px": 100,
    }
    monkeypatch.setattr(CO, "_l2_pour_coin", lambda *args, **kwargs: {"bid": 99, "ask": 101})
    monkeypatch.setattr(CO, "_snapshots_bbo", lambda *args, **kwargs: {})
    monkeypatch.setattr(CO, "_carnet_l2_frais", lambda *args, **kwargs: {})
    monkeypatch.setattr(CO, "canonical_execution_truth", lambda *args, **kwargs: object())
    monkeypatch.setattr(CO, "_paper_engine", lambda *args, **kwargs: object())
    monkeypatch.setattr(CO, "_sortir", lambda *args, **kwargs: {"raison": "LEADER_A_CLOS"})
    monkeypatch.setattr(carry_deux_jambes, "frais_venues", lambda *args, **kwargs: (0.0, 0.0))
    monkeypatch.setattr(CO, "cohorte_active", lambda *args, **kwargs: pytest.fail("close reached entry gate"))

    result = CO.traiter_fill(CO.ALPHA, state, fill, tmp_path, now_ms=now_ms, table={}, token="test-token")

    assert result == {"fermeture": {"raison": "LEADER_A_CLOS"}}
