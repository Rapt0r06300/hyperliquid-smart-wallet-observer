from codex_ablation_liquidite import decisions


def test_ablation_isole_chaque_critere_et_conserve_le_temoin():
    choix = decisions({"age_ms": 1500, "spread_bps": 4, "profondeur_entree": True})
    assert len(choix) == 8
    assert choix["temoin"] and choix["spread+profondeur"]
    assert not choix["age"] and not choix["age+spread+profondeur"]


def test_absence_de_mesure_ne_devient_pas_un_succes():
    choix = decisions(None)
    assert choix["temoin"]
    assert not any(v for k, v in choix.items() if k != "temoin")
