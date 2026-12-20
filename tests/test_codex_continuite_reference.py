from tools import codex_continuite_reference as experience


def carnet(t, connexion, epoque):
    return {"ts_ms": t, "received_at_ms": t, "exchange_ts_ms": t - 1,
            "connection_id": connexion, "l2_gap_epoch": epoque, "causal_observation": True,
            "data_origin": "REAL_OBSERVED", "source": "HYPERLIQUID_L2_WS"}


def test_reference_selectionnee_sans_connaissance_de_la_sortie():
    rows = [carnet(t, c, 0) for t, c in ((990, "a"), (1100, "b"), (1300, "b"))]
    groupes = experience.indexer_identites(rows)
    selection = experience.livres_de_reference({"signal_ts_ms": 1000}, rows, groupes)
    assert selection == [rows[0]]
    # Une meilleure couverture ultérieure d'une autre connexion ne change pas le choix.
    rows.extend(carnet(t, "b", 0) for t in (1400, 1500))
    assert experience.livres_de_reference({"signal_ts_ms": 1000}, rows,
                                         experience.indexer_identites(rows)) == [rows[0]]


def test_epoque_distincte_ne_fusionne_pas_les_observations():
    rows = [carnet(t, "a", e) for t, e in ((990, 0), (1100, 1), (1300, 1))]
    selection = experience.livres_de_reference({"signal_ts_ms": 1000}, rows,
                                              experience.indexer_identites(rows))
    assert selection == [rows[0]]


def test_reference_recue_apres_signal_refusee():
    rows = [{**carnet(990, "a", 0), "received_at_ms": 1001}]
    assert experience.livres_de_reference({"signal_ts_ms": 1000}, rows,
                                         experience.indexer_identites(rows)) is None


def test_absence_de_reception_ne_devient_pas_un_horodatage_observe():
    ligne = carnet(990, "a", 0)
    del ligne["received_at_ms"]
    rows = [ligne]
    assert experience.livres_de_reference({"signal_ts_ms": 1000}, rows,
                                          experience.indexer_identites(rows)) is None
