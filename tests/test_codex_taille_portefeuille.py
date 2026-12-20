"""Tests de l'étude de taille, sans données ni processus actifs."""
import pytest

from tools import codex_etude_taille_portefeuille as etude


@pytest.mark.parametrize("taille,delai,horizon", [(0, 0, 1), (float("nan"), 0, 1),
    (float("inf"), 0, 1), (True, 0, 1), (51, 0, 1), (10, -1, 1), (10, 0, 0)])
def test_parametres_invalides_refuses(taille, delai, horizon):
    with pytest.raises(ValueError):
        etude.rejouer([], {}, taille=taille, delai=delai, horizon=horizon)


def test_taille_transmise_au_moteur_et_patch_restaure(monkeypatch):
    appels = []
    def execution(*args, **kwargs):
        appels.append(kwargs)
        return None, "NO_OBSERVED_BOOK_FOR_COIN"

    monkeypatch.setattr(etude.replay, "execute_metaorder", execution)
    def rejeu(ordres, livres, **kwargs):
        assert kwargs["require_causal_observation"] is True
        assert kwargs["economic_mode"] == "EXPLORATORY"
        etude.replay.execute_metaorder({}, [])
        return [], {"metaorders_considered": 1, "completed_positions": 0,
                    "NO_OBSERVED_BOOK_FOR_COIN": 1}

    monkeypatch.setattr(etude.replay, "replay_metaorders", rejeu)
    resultat = etude.rejouer([{}], {}, taille=25, delai=250, horizon=300_000)
    assert appels == [{"notional_usd": 25, "copy_delay_ms": 250}]
    assert etude.replay.execute_metaorder is execution
    assert resultat["couverture"]["status"] == "UNPROVEN"
    assert resultat["pnl_paper_exploratoire_exact_usd"] is None
    assert resultat["preuve_economique"] is False


def test_reference_modifiee_refusee_avant_rejeu(tmp_path, monkeypatch):
    import hashlib
    import json
    import sys

    reference = tmp_path / "reference.json"
    reference.write_text('{"tranches": []}', encoding="utf-8")
    pre = tmp_path / "pre.json"
    pre.write_text(json.dumps({"mode": "EXPLORATORY_EXTERNAL", "tranche": "t001",
                               "sources": {}, "reference_sha256": "0" * 64}), encoding="utf-8")
    sortie = tmp_path / "resultat.json"
    monkeypatch.setattr(etude, "sources", lambda: {})
    monkeypatch.setattr(etude, "etudier", lambda *_: pytest.fail("rejeu interdit"))
    monkeypatch.setattr(sys, "argv", ["etude", str(tmp_path / "t001"), "--predeclaration", str(pre),
                                     "--reference", str(reference), "--sortie", str(sortie)])
    with pytest.raises(ValueError, match="preengagement|préengagement"):
        etude.main()
    assert not sortie.exists()
    assert hashlib.sha256(reference.read_bytes()).hexdigest() != "0" * 64


def test_reference_sans_tranche_refusee(tmp_path, monkeypatch):
    import hashlib
    import json
    import sys

    reference = tmp_path / "reference.json"
    reference.write_text('{"tranches": []}', encoding="utf-8")
    pre = tmp_path / "pre.json"
    pre.write_text(json.dumps({"mode": "EXPLORATORY_EXTERNAL", "tranche": "t001", "sources": {},
                               "reference_sha256": hashlib.sha256(reference.read_bytes()).hexdigest()}),
                   encoding="utf-8")
    sortie = tmp_path / "resultat.json"
    monkeypatch.setattr(etude, "sources", lambda: {})
    monkeypatch.setattr(etude, "etudier", lambda *_: pytest.fail("rejeu interdit"))
    monkeypatch.setattr(sys, "argv", ["etude", str(tmp_path / "t001"), "--predeclaration", str(pre),
                                     "--reference", str(reference), "--sortie", str(sortie)])
    with pytest.raises(ValueError, match="référence"):
        etude.main()
    assert not sortie.exists()
