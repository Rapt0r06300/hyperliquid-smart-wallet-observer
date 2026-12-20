from codex_portefeuille_fenetre_funding import DELAI_MS, HORIZON_MS, MAX_TARGET_LAG_MS, garder


def test_fenetre_refuse_tout_reglement_possible_et_frontiere():
    heure = 3_600_000
    duree = DELAI_MS + 2 * MAX_TARGET_LAG_MS + HORIZON_MS
    assert garder(heure - duree - 1)
    assert not garder(heure - duree)
    assert not garder(heure)
    assert garder(heure + 1)
    for valeur in (None, True, 0, -1, 1.5):
        assert not garder(valeur)
