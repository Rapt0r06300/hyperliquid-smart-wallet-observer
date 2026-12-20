import pytest

from tools import codex_portefeuille_delai as etude


def test_le_delai_est_transmis_au_replay_et_le_grand_livre_reste_canonique(monkeypatch):
    appels = []

    def executer(*_args, **options):
        appels.append(options["copy_delay_ms"])

    def replay(ordres, livres, **options):
        assert options["require_causal_observation"] and options["require_local_forward_source"]
        etude.replay.execute_metaorder(ordres, livres)
        return [{"financeable_under_paper_policy": True,
                 "paper_portfolio_final_equity_usd_exact_decimal": "100.125"}], {
                     "metaorders_considered": 1, "completed_positions": 1}

    monkeypatch.setattr(etude.replay, "execute_metaorder", executer)
    monkeypatch.setattr(etude.replay, "replay_metaorders", replay)
    resultat = etude.portefeuille([], {}, delai=65000, horizon=120000)
    assert appels == [65000] and resultat["pnl_paper_partiel_usd"] == "0.125"
    assert etude.replay.execute_metaorder is executer


def test_aucun_pnl_si_le_grand_livre_refuse(monkeypatch):
    monkeypatch.setattr(etude.replay, "replay_metaorders", lambda *_a, **_k: (
        [{"financeable_under_paper_policy": False}], {"capital_accounting_unmeasurable": 1}))
    resultat = etude.portefeuille([], {}, delai=60000, horizon=120000)
    assert resultat["pnl_paper_partiel_usd"] is None and not resultat["portefeuille_reconciliable"]


def test_les_empreintes_couvrent_les_calculs_et_la_provenance():
    empreintes = etude._sources()
    for chemin in ("copy_vault_execution_math.py", "copy_vault_replay_coverage.py",
                   "economics/numeric.py", "config/frais_venues.py", "collection/forward_poll_fills.py",
                   "simulation/economic_objective.py"):
        assert len(empreintes[chemin]) == 64
    assert len(empreintes["runtime:identite_etude.v1"]) == 64


def test_une_erreur_libere_les_index_de_letude(monkeypatch, tmp_path):
    (tmp_path / "metaordres.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "carnets.jsonl").write_text("", encoding="utf-8")
    monkeypatch.setattr(etude, "verifier_tranche_preparee", lambda _p: {})
    nettoyages = []
    monkeypatch.setattr(etude, "oublier_les_index", lambda: nettoyages.append(True))

    def echec(*_a, **_kw):
        raise ValueError("replay interrompu")

    monkeypatch.setattr(etude, "portefeuille", echec)
    with pytest.raises(ValueError, match="replay interrompu"):
        etude.etudier(tmp_path, {"delays_ms": [100], "holding_ms_after_entry": 1000})
    assert nettoyages == [True]


@pytest.mark.parametrize("compte", [
    {"metaorders_considered": 2, "completed_positions": 1, "EXIT_BOOK_MISSING": 1},
    {"metaorders_considered": 2, "completed_positions": 1},
    {"metaorders_considered": 2, "completed_positions": 2},
    {"completed_positions": 1},
])
def test_une_sortie_inconnue_ou_un_decompte_incoherent_interdit_le_pnl(monkeypatch, compte):
    trade = {"financeable_under_paper_policy": True,
             "paper_portfolio_final_equity_usd_exact_decimal": "100.125"}
    monkeypatch.setattr(etude.replay, "replay_metaorders", lambda *_a, **_k: ([trade], compte))
    resultat = etude.portefeuille([], {}, delai=60000, horizon=120000)
    assert resultat["pnl_paper_partiel_usd"] is None
    assert resultat["pnl_exploratoire_censure_usd"] == "0.125"
    assert resultat["couverture"]["status"] == "UNPROVEN"
    assert not resultat["portefeuille_reconciliable"]


def test_un_refus_de_capacite_compte_comme_resolu(monkeypatch):
    trade = {"financeable_under_paper_policy": True,
             "paper_portfolio_final_equity_usd_exact_decimal": "99.75"}
    compte = {"metaorders_considered": 2, "completed_positions": 1, "portfolio_capacity_rejected": 1}
    monkeypatch.setattr(etude.replay, "replay_metaorders", lambda *_a, **_k: ([trade], compte))
    resultat = etude.portefeuille([], {}, delai=60000, horizon=120000)
    assert resultat["portefeuille_reconciliable"] and resultat["pnl_paper_partiel_usd"] == "-0.25"
    assert resultat["pnl_exploratoire_censure_usd"] is None


@pytest.mark.parametrize("equity", [None, "NaN", "Infinity", "inconnu"])
def test_equity_non_finie_ou_inconnue_ne_produit_pas_de_pnl(monkeypatch, equity):
    trade = {"financeable_under_paper_policy": True,
             "paper_portfolio_final_equity_usd_exact_decimal": equity}
    monkeypatch.setattr(etude.replay, "replay_metaorders", lambda *_a, **_k: (
        [trade], {"metaorders_considered": 1, "completed_positions": 1}))
    resultat = etude.portefeuille([], {}, delai=60000, horizon=120000)
    assert resultat["pnl_paper_partiel_usd"] is None and not resultat["portefeuille_reconciliable"]
