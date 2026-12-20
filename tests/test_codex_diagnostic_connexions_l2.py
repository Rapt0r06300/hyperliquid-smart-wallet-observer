import pytest

from tools.codex_diagnostic_connexions_l2 import connexion_au_signal, groupes_par_identite, identite


def carnet(ts, connexion="native", epoch=1, **champs):
    return {"ts_ms": ts, "connection_id": connexion, "l2_gap_epoch": epoch,
            "causal_observation": True, "data_origin": "REAL_OBSERVED", **champs}


def test_connexion_fixee_au_signal_sans_lecture_du_futur():
    rows = [carnet(20_000), carnet(30_000), carnet(31_000, "autre")]
    assert connexion_au_signal(rows, 30_000) == ("native", 1)
    assert connexion_au_signal(rows[:2], 30_000) == ("native", 1)
    groupes = groupes_par_identite(rows)
    assert len(groupes[("native", 1)]) == 2
    with pytest.raises(TypeError):
        groupes[("native", 1)].append(carnet(40_000))


@pytest.mark.parametrize("champs", [
    {"connection_id": "chaine:synthetique"}, {"connection_id": None},
    {"connection_id_observee": "native"}, {"l2_gap_epoch": True},
    {"causal_observation": False}, {"data_origin": "BACKFILL"},
])
def test_identite_non_prouvee_refusee(champs):
    assert identite({**carnet(30_000), **champs}) is None
