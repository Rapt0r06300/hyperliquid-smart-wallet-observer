"""Le talent d'un leader persiste-t-il ? La question de fond de Copy-Vault, posee sans strategie.

MESURE DU 2/12/2026 : en moyenne, sur 92 317 signaux, le prix ne bouge pas apres l'entree d'un suiveur. Une moyenne
nulle peut cacher des leaders dont les signaux portent, et d'autres dont ils coutent : c'est l'idee meme de la copie.
Elle se teste en deux temps, ecrits d'avance : (1) le mouvement moyen d'un leader sur les premiers jours predit-il
son mouvement sur les jours suivants (correlation de rang) ? (2) en ne suivant, chaque jour, que les leaders dont le
net etait positif sur les jours D'AVANT, gagne-t-on apres couts ?

Ce qui est verifie ici : le choix d'un leader ne lit que le passe ; un leader vu trois fois n'est pas « bon » ; la
correlation de rang et la difference de moyennes sont celles qu'on calcule a la main.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import talent_des_leaders as outil  # noqa: E402

H = 300_000


def _ligne(vault: str, jour: str, fenetre: int, net: float, *, coin: str = "BTC", mouvement: float | None = None) -> dict:
    return {"vault": vault, "jour": jour, "coin": coin, "entree_ms": fenetre * H + 1, "net_suivi_pb": net,
            "net_inverse_pb": -net - 26.0, "mouvement_pb": net + 13.0 if mouvement is None else mouvement}


def test_un_leader_est_choisi_si_son_net_passe_est_positif_sur_assez_de_grappes() -> None:
    lignes = ([_ligne("bon", "2026-11-19", k, +5.0) for k in range(3)]
              + [_ligne("mauvais", "2026-11-19", k, -5.0) for k in range(3)]
              + [_ligne("chanceux", "2026-11-19", 0, +50.0)])               # une seule grappe : pas assez
    assert outil.choisir_les_leaders(lignes, horizon_ms=H, sens="suivi", grappes_min=3) == {"bon"}
    assert outil.choisir_les_leaders(lignes, horizon_ms=H, sens="inverse", grappes_min=3) == set(), (
        "inverser « mauvais » rapporte -(-5) - 26 = -21 : le cout se paie dans les deux sens")


def test_dix_signaux_dans_la_meme_fenetre_ne_font_qu_une_grappe_pour_le_leader() -> None:
    lignes = [_ligne("serre", "2026-11-19", 0, +5.0) for _ in range(10)]
    assert outil.choisir_les_leaders(lignes, horizon_ms=H, sens="suivi", grappes_min=3) == set()


def test_la_marche_en_avant_ne_choisit_qu_avec_les_jours_d_avant() -> None:
    """« tardif » est excellent le 21 : il ne peut pas etre suivi le 21, seulement le 22."""
    lignes = ([_ligne("ancien", "2026-11-19", k, +5.0) for k in range(3)]
              + [_ligne("ancien", "2026-11-21", 10 + k, -40.0) for k in range(2)]
              + [_ligne("tardif", "2026-11-21", 20 + k, +30.0) for k in range(3)]
              + [_ligne("tardif", "2026-11-22", 30 + k, +7.0) for k in range(2)]
              + [_ligne("ancien", "2026-11-22", 40 + k, -3.0) for k in range(2)])
    suivis, autres, journal = outil.marche_en_avant(
        lignes, horizon_ms=H, sens="suivi", jours_de_test=["2026-11-21", "2026-11-22"], grappes_min=3)

    assert sorted((ligne["vault"], ligne["jour"]) for ligne in suivis) == [("ancien", "2026-11-21")] * 2 + [("tardif", "2026-11-22")] * 2
    assert sorted((ligne["vault"], ligne["jour"]) for ligne in autres) == [("ancien", "2026-11-22")] * 2, (
        "le 22, « ancien » a assez d'historique mais son net passe est devenu negatif : il sert de temoin")
    assert journal["2026-11-21"] == {"leaders_avec_historique": 1, "leaders_suivis": 1}
    assert journal["2026-11-22"] == {"leaders_avec_historique": 2, "leaders_suivis": 1}


def test_un_leader_sans_historique_n_est_ni_suivi_ni_temoin() -> None:
    lignes = [_ligne("nouveau", "2026-11-22", k, +9.0) for k in range(5)]
    suivis, autres, journal = outil.marche_en_avant(lignes, horizon_ms=H, sens="suivi",
                                                    jours_de_test=["2026-11-22"], grappes_min=3)
    assert suivis == [] and autres == [] and journal["2026-11-22"]["leaders_avec_historique"] == 0


def test_la_correlation_de_rang_est_celle_qu_on_calcule_a_la_main() -> None:
    assert outil.correlation_de_rang([1.0, 2.0, 3.0, 4.0], [10.0, 20.0, 30.0, 40.0]) == pytest.approx(1.0)
    assert outil.correlation_de_rang([1.0, 2.0, 3.0, 4.0], [4.0, 3.0, 2.0, 1.0]) == pytest.approx(-1.0)
    # rangs 1,2,3,4 contre 2,1,4,3 : somme des d2 = 4 -> 1 - 6*4/(4*15) = 0,6
    assert outil.correlation_de_rang([1.0, 2.0, 3.0, 4.0], [20.0, 10.0, 40.0, 30.0]) == pytest.approx(0.6)
    assert outil.correlation_de_rang([1.0, 1.0, 2.0], [5.0, 5.0, 9.0]) == pytest.approx(1.0), "ex aequo : rangs moyens"
    assert outil.correlation_de_rang([1.0, 2.0], [3.0, 4.0]) is None, "moins de trois leaders : pas de correlation"


def test_la_persistance_compare_les_memes_leaders_sur_les_deux_periodes() -> None:
    premiers, seconds = ["2026-11-19"], ["2026-11-25"]
    lignes = []
    for rang, vault in enumerate(("a", "b", "c", "d")):
        lignes += [_ligne(vault, "2026-11-19", 10 * rang + k, 0.0, mouvement=float(rang)) for k in range(3)]
        lignes += [_ligne(vault, "2026-11-25", 100 + 10 * rang + k, 0.0, mouvement=float(10 * rang)) for k in range(3)]
    lignes += [_ligne("absent_ensuite", "2026-11-19", 90 + k, 0.0, mouvement=99.0) for k in range(3)]
    p = outil.persistance(lignes, horizon_ms=H, premiers_jours=premiers, seconds_jours=seconds, grappes_min=3,
                          tirages=200, graine=1)
    assert p["leaders"] == 4, "un leader absent d'une des deux periodes ne compte pas"
    assert p["correlation"] == pytest.approx(1.0)


def test_la_difference_de_moyennes_est_reproductible_et_signee() -> None:
    a, b = [10.0 + (i % 5) for i in range(200)], [(i % 5) for i in range(200)]
    d = outil.difference(a, b, tirages=300, graine=3)
    assert d == outil.difference(a, b, tirages=300, graine=3)
    assert d["difference"] == pytest.approx(10.0) and d["bas"] > 0.0
    assert outil.difference([], b)["difference"] is None


def test_le_protocole_est_ecrit_d_avance() -> None:
    p = outil.PROTOCOLE
    assert p["horizons_s"] == [300, 900, 1800, 3600] and p["grappes_min_par_leader"] == 20
    assert p["jours_de_test"] == ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-28"]
    assert p["regle"]["niveau"] == 0.99 and p["regle"]["grappes_min"] == 100


def test_la_variante_courte_a_son_propre_protocole_et_ses_propres_fichiers() -> None:
    """Indice du 2/12/2026 a 5 minutes (leaders choisis - temoins : +16,3 pb) : on regarde plus court, dans une
    mesure A PART, pour ne pas reecrire apres coup le protocole de la premiere."""
    court = outil.PROTOCOLES["courte"]
    assert court["horizons_s"] == [60, 120, 180]
    assert {k: v for k, v in court.items() if k != "horizons_s"} == {
        k: v for k, v in outil.PROTOCOLES["longue"].items() if k != "horizons_s"}, "seules les durees changent"
    assert outil.PROTOCOLES["longue"] is outil.PROTOCOLE
    assert outil.fichiers("longue") == ("TALENT_DES_LEADERS_PREENREGISTREMENT.json", "TALENT_DES_LEADERS_RESULTAT.json")
    assert outil.fichiers("courte") == ("TALENT_DES_LEADERS_COURT_PREENREGISTREMENT.json",
                                        "TALENT_DES_LEADERS_COURT_RESULTAT.json")


def test_le_test_en_avant_est_gele_sur_le_seul_couple_non_negatif_et_ne_lit_que_des_jours_neufs() -> None:
    """Le 2/12/2026 un seul couple avait un net non negatif : suivre, 5 minutes (+2,8 pb [-13,3 ; +17,8], 91
    grappes). Il se teste sur des jours qui n'existaient pas dans le corpus regarde : a partir du 29/11."""
    avant = outil.PROTOCOLES["en_avant"]
    assert avant["horizons_s"] == [300] and avant["sens"] == ["suivi"]
    assert avant["jours_de_test"] == {"a_partir_du": "2026-11-29", "au_plus": 14}
    assert avant["regle"] == outil.PROTOCOLE["regle"] and avant["grappes_min_par_leader"] == 20
    assert outil.fichiers("en_avant")[1] == "TALENT_DES_LEADERS_EN_AVANT_RESULTAT.json"

    lignes = [{"jour": jour} for jour in ("2026-11-27", "2026-11-28", "2026-11-29", "2026-11-30", "2026-12-01")]
    assert outil.jours_de_test_de(avant, lignes) == ["2026-11-29", "2026-11-30", "2026-12-01"]
    assert outil.jours_de_test_de(outil.PROTOCOLE, lignes) == outil.PROTOCOLE["jours_de_test"], "liste ecrite : telle quelle"
    beaucoup = [{"jour": f"2026-12-{j:02d}"} for j in range(1, 25)]
    assert len(outil.jours_de_test_de(avant, beaucoup)) == 14, "jamais plus que le nombre de jours ecrit d'avance"


def test_le_test_en_avant_refuse_de_regarder_trop_tot() -> None:
    """Le resultat s'ecrit une seule fois : le lancer sur trois jours neufs donnerait « trop peu de grappes » et
    brulerait le test. Garde ajoutee APRES le pre-enregistrement ; elle ne change pas la regle, elle empeche
    seulement un regard premature. Les deux autres variantes, deja mesurees, n'ont pas de minimum."""
    avant = outil.PROTOCOLES["en_avant"]
    trois = [{"jour": jour} for jour in ("2026-11-28", "2026-11-29", "2026-11-30", "2026-12-01")]
    dix = [{"jour": f"2026-12-{j:02d}"} for j in range(1, 11)]
    assert outil.JOURS_DE_TEST_MIN == {"en_avant": 10}
    assert outil.trop_tot("en_avant", avant, trois) is True
    assert outil.trop_tot("en_avant", avant, dix) is False
    assert outil.trop_tot("longue", outil.PROTOCOLE, trois) is False
