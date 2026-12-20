from tools import codex_portefeuille_connexion_au_signal as etude


def carnet(ts, connexion, **changes):
    return {"ts_ms": ts, "connection_id": connexion, "l2_gap_epoch": 0,
            "causal_observation": True, "data_origin": "REAL_OBSERVED", **changes}


def test_groupes_conservent_les_lignes_invalides_attribuables():
    rows = [carnet(100, "a"), carnet(110, "a", causal_observation=False),
            carnet(120, "chaine:x"), carnet(130, "b", connection_id_observee="a")]
    groupes = etude.groupes_complets(rows)
    assert set(groupes) == {("a", 0)}
    assert len(groupes[("a", 0)]) == 2
    assert groupes[("a", 0)][1]["causal_observation"] is False


def test_portefeuille_utilise_le_replay_et_restaure_lexecuteur(monkeypatch):
    rows = [carnet(100, "a"), carnet(120, "b"), carnet(200, "a"), carnet(300, "b")]
    calls = []

    def execute(ordre, livres, **kwargs):
        calls.append((ordre["signal_ts_ms"], [r["connection_id"] for r in livres], kwargs))
        return None, "TEST"

    def portefeuille(ordres, livres, **kwargs):
        assert kwargs == {"delai": 250, "horizon": 120_000}
        return etude.replay.execute_metaorder(ordres[0], livres["BTC"], horizon_ms=120_000)

    monkeypatch.setattr(etude.replay, "execute_metaorder", execute)
    monkeypatch.setattr(etude, "portefeuille", portefeuille)
    assert etude.portefeuille_causal([{"coin": "BTC", "signal_ts_ms": 150}], {"BTC": rows}) == (None, "TEST")
    assert calls[0][1] == ["b", "b"]
    assert etude.replay.execute_metaorder is execute
    assert etude.portefeuille_causal([{"coin": "BTC", "signal_ts_ms": 50}], {"BTC": rows}) == (
        None, "L2_CONNECTION_IDENTITY_INCOMPLETE")
