import pytest

from tools.codex_synthese_markout import synthetiser


def test_synthese_pondere_et_retire_une_tranche():
    rapport = {"protocole": {"frais_aller_retour_pb": 2}, "tranches": [
        {"tranche": "a", "par_case": {"case": {"300": {"n": 2, "mouvement_moyen_pb": 10, "ecart_moyen_pb": 1}}}},
        {"tranche": "b", "par_case": {"case": {"300": {"n": 1, "mouvement_moyen_pb": 1, "ecart_moyen_pb": 1}}}},
    ]}
    bloc = synthetiser(rapport)["case"]["300"]
    assert bloc["n"] == 3 and bloc["net_indicatif_pb"] == pytest.approx(4)
    assert bloc["tranches_net_positif"] == 1 and bloc["minimum_sans_une_tranche_pb"] == pytest.approx(-2)


def test_mesure_non_finie_refusee():
    rapport = {"protocole": {"frais_aller_retour_pb": 2}, "tranches": [
        {"tranche": "a", "par_case": {"case": {"300": {"n": 1, "mouvement_moyen_pb": float("nan"), "ecart_moyen_pb": 1}}}}]}
    with pytest.raises(ValueError, match="mesure"):
        synthetiser(rapport)
