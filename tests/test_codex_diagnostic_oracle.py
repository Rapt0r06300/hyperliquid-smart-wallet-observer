from codex_diagnostic_oracle import classe_proximite, oracle_local_valide


def test_proximite_ne_utilise_pas_une_observation_future():
    assert classe_proximite([1001, 2001], 1000) == "SANS_OBSERVATION_ANTERIEURE"
    assert classe_proximite([1000, 2001], 2000) == "MOINS_OU_EGAL_1S"
    assert classe_proximite([1000], 2001) == "MOINS_OU_EGAL_5S"
    assert classe_proximite([1000], 1000) == "HORODATAGE_LOCAL_IDENTIQUE"
    assert classe_proximite([1000], 61_001) == "PLUS_DE_60S"


def test_oracle_local_refuse_valeurs_inconnues_et_execution():
    ligne = {"source": "metaAndAssetCtxs", "read_only": True, "real_execution": False, "ts_ms": 1000, "oracle": 12}
    assert oracle_local_valide(ligne)
    for valeur in (None, float("nan"), 0, True):
        assert not oracle_local_valide({**ligne, "oracle": valeur})
    assert not oracle_local_valide({**ligne, "real_execution": True})
