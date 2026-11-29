from __future__ import annotations

import tools.exploratory_paper_tick as cli


def test_disabled_exploratory_tick_does_not_start(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("HYPERSMART_EXPLORATORY_PAPER", raising=False)
    monkeypatch.setattr(cli, "tick", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("tick called")))
    assert cli.main(["--root", str(tmp_path)]) == 0
    assert "DESACTIVE" in capsys.readouterr().out


def test_blocked_store_is_reported_without_formatting_missing_fields(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("HYPERSMART_EXPLORATORY_PAPER", "1")
    monkeypatch.setattr(
        cli,
        "tick",
        lambda *_args, **_kwargs: {
            "ouvertures": [],
            "fermetures": [],
            "refus_par_motif": {"STORE_CORRUPT": 1},
            "statut": {"tick_status": "BLOCKED_STORE_CORRUPT", "budget_total_usd": 100.0},
        },
    )
    assert cli.main(["--root", str(tmp_path)]) == 2
    output = capsys.readouterr().out
    assert "BLOQUÉ (BLOCKED_STORE_CORRUPT)" in output
    assert "STORE_CORRUPT" in output


def test_unknown_equity_is_printed_as_unknown(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("HYPERSMART_EXPLORATORY_PAPER", "1")
    monkeypatch.setattr(
        cli,
        "tick",
        lambda *_args, **_kwargs: {
            "ouvertures": [],
            "fermetures": [],
            "refus_par_motif": {},
            "statut": {
                "positions_ouvertes": 1,
                "equity_usd": None,
                "roi_cumulatif_pct": None,
                "n_coins_prelim_positifs": 0,
            },
        },
    )
    assert cli.main(["--root", str(tmp_path)]) == 0
    assert "equity=INCONNUE" in capsys.readouterr().out
