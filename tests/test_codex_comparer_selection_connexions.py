from hl_observer.backtesting.copy_vault_book_index import figer_carnets
from hl_observer.backtesting.copy_vault_coffre_vers_labo import une_seule_connexion_par_coin
from tools import codex_comparer_selection_connexions as etude
from tools.codex_diagnostic_connexions_l2 import connexion_au_signal


def carnet(ts, connexion):
    return {"ts_ms": ts, "connection_id": connexion, "l2_gap_epoch": 0,
            "causal_observation": True, "data_origin": "REAL_OBSERVED"}


def test_choix_causal_invariant_a_un_ajout_futur():
    prefixe = [carnet(100, "a"), carnet(110, "b"), carnet(120, "b"), carnet(200, "a")]
    prolongement = prefixe + [carnet(300, "b"), carnet(400, "b")]
    assert connexion_au_signal(figer_carnets(prefixe), 150) == ("b", 0)
    assert connexion_au_signal(figer_carnets(prolongement), 150) == ("b", 0)
    avant, _ = une_seule_connexion_par_coin({"BTC": prefixe}, copier=False)
    apres, _ = une_seule_connexion_par_coin({"BTC": prolongement}, copier=False)
    assert {r["connection_id"] for r in avant["BTC"]} == {"a"}
    assert {r["connection_id"] for r in apres["BTC"]} == {"b"}


def test_comparaison_route_uniquement_la_connexion_au_signal(monkeypatch):
    ordre = {"action": "ADD", "signal_ts_ms": 150, "signal_time_basis": "LOCAL_RECEIPT",
             "signal_source": "LIVE_WS", "causal_forward_eligible": True, "first_event_id": "e",
             "member_events": [{"event_id": "e", "source": "LIVE_WS", "ts_ms": 140,
                                "local_receipt_at_ms": 150, "causal_forward_eligible": True}]}
    livres = figer_carnets([carnet(100, "a"), carnet(120, "b"), carnet(200, "a")])
    vus = []

    def executer(_ordre, rows, **kwargs):
        vus.append(rows)
        assert kwargs["require_causal_books"] is True
        return None, "REFUS_TEST"

    monkeypatch.setattr(etude, "execute_metaorder", executer)
    assert etude.comparer(ordre, livres, [livres[0]], {("b", 0): [livres[1]]}) == {
        "global": "REFUS_TEST", "causal": "REFUS_TEST"}
    assert vus[1][0]["connection_id"] == "b"
