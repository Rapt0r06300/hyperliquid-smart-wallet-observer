from tools.consulter_memoire import _lister, _statut_preuve
from hl_observer.agent.dead_zones_hypersmart import registre_officiel


def test_ancien_edge_copy_est_affiche_comme_non_reconcilie(capsys):
    zone = next(z for z in registre_officiel().zones if z.id == "COPY_TRADING_NO_EDGE")

    assert _statut_preuve(zone) == (
        "ANCIEN REPÈRE NON RÉCONCILIÉ — rapport historique disponible; reçu machine et "
        "identité du corpus non retrouvés dans cette vérification locale"
    )

    assert _lister() == 0
    output = capsys.readouterr().out
    assert "ANCIEN REPÈRE NON RÉCONCILIÉ" in output
    assert "-7.97 bps" in output


def test_autres_zones_ne_recoivent_pas_un_statut_de_preuve_invente():
    zones = registre_officiel().zones
    autres = [z for z in zones if z.id != "COPY_TRADING_NO_EDGE"]

    assert autres
    assert all(_statut_preuve(zone) is None for zone in autres)
