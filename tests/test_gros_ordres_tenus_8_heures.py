"""La piste « gros ordres tenus 8 heures » : ce qu'il fallait ajouter le 2/12/2026, avant le premier jour de test.

TROIS CONSTATS DU 2/12/2026 (05 h) :

1. Mon calcul de tete du gain annuel etait FAUX d'un facteur dix : j'ai ecrit « +0,06 USD par jour, +20 USD par an »
   alors que six trades de 50 USD a +21 pb font 0,63 USD par jour. Le compte de 100 USD se SIMULE, il ne se calcule
   plus de tete (et un gain de cette taille est lui-meme une raison de douter).
2. Le test en avant gele a 04:47:39 n'a que 40 % de chances de voir un effet de +21 pb a 28 jours (64 % a 45).
   Un second et dernier regard a 90 jours s'ecrit AVANT que le premier jour de test existe, risque total borne.
3. Les etudes publiques sur 14 mois de donnees Hyperliquid ne voient rien 4 heures apres les ordres des meilleurs
   comptes. Avant d'y croire : les leaders apportent-ils autre chose que ce que le prix passe disait deja ?
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import derive_longue_apres_signal as longue  # noqa: E402
import gros_ordres_tenus_8_heures as outil  # noqa: E402

HUIT_HEURES = 28_800_000
T0 = 1_795_046_400_000          # 19/11/2026 00:00 UTC


# ------------------------------------------------------------------------------------ la puissance, le second regard

def test_la_puissance_du_premier_regard_est_faible_et_celle_du_second_suffit() -> None:
    """Approximation normale : une grappe de 8 heures a un ecart-type d'environ 308 pb (mesure sur 495 grappes)."""
    mesure = {"ecart_type_pb": 308.0}
    assert outil.puissance(21.4, grappes=1120, niveau=0.99, **mesure) == pytest.approx(0.40, abs=0.01)      # 28 jours
    assert outil.puissance(21.4, grappes=1800, niveau=0.99, **mesure) == pytest.approx(0.645, abs=0.01)     # 45 jours
    assert outil.puissance(21.4, grappes=3600, niveau=0.96, **mesure) == pytest.approx(0.983, abs=0.005)    # 90 jours
    assert outil.puissance(10.0, grappes=3600, niveau=0.96, **mesure) == pytest.approx(0.46, abs=0.02)
    assert outil.puissance(0.0, grappes=1120, niveau=0.99, **mesure) == pytest.approx(0.005, abs=1e-4), "sans effet : le risque"
    assert outil.puissance(0.0, grappes=3600, niveau=0.96, **mesure) == pytest.approx(0.02, abs=1e-4)


def test_le_risque_total_des_deux_regards_reste_sous_deux_et_demi_pour_cent() -> None:
    """Deux regards sur des donnees qui se recouvrent : les risques s'ADDITIONNENT (borne valable quelle que soit leur
    dependance). Le premier garde son niveau gele (0,99) ; le second prend ce qui reste."""
    premier, second = longue.PROTOCOLE_EN_AVANT["niveau"], outil.PROTOCOLE_SECOND_REGARD["niveau"]
    assert (premier, second) == (0.99, 0.96)
    assert outil.risque_unilateral(premier) == pytest.approx(0.005) and outil.risque_unilateral(second) == pytest.approx(0.02)
    assert outil.risque_unilateral(premier) + outil.risque_unilateral(second) <= 0.025 + 1e-12
    assert outil.PROTOCOLE_SECOND_REGARD["risque_unilateral"] == {
        "premier_regard": 0.005, "second_regard": 0.02, "total_au_plus": 0.025}


def test_le_second_regard_reprend_la_regle_gelee_sur_quatre_vingt_dix_jours_exactement() -> None:
    second, premier = outil.PROTOCOLE_SECOND_REGARD, longue.PROTOCOLE_EN_AVANT
    for cle in ("duree_s", "taille_min_usd", "sens", "cout_aller_retour_pb", "tirages", "graine", "delai_de_copie_ms",
                "retard_max_entree_ms", "prix"):
        assert second[cle] == premier[cle], cle
    assert second["jours_de_test"] == {"a_partir_du": "2026-12-03", "exactement": 90} and second["grappes_min"] == 2000

    import datetime as dt

    debut = dt.date(2026, 12, 3)
    jours = [(debut + dt.timedelta(days=k)).isoformat() for k in range(120)]
    lignes = [{"jour": "2026-11-28"}, {"jour": "2026-12-02"}] + [{"jour": j} for j in jours]
    assert outil.trop_tot_pour_le_second_regard(lignes[:2 + 89]) is True, "89 jours posterieurs au gel : on n'ouvre pas"
    assert outil.trop_tot_pour_le_second_regard(lignes[:2 + 90]) is False
    assert outil.jours_du_second_regard(lignes) == jours[:90], "jamais plus que les 90 premiers, jamais un jour d'avant le gel"


def test_le_second_regard_ne_s_ecrit_qu_avant_le_premier_jour_de_test() -> None:
    """Ecrit apres le debut des jours de test, il ne serait plus « ecrit d'avance » : l'outil refuse."""
    import datetime as dt

    minuit = dt.datetime(2026, 12, 3, tzinfo=dt.timezone.utc).timestamp()
    assert outil.avant_le_premier_jour_de_test(minuit - 1.0) is True
    assert outil.avant_le_premier_jour_de_test(minuit) is False


def test_le_jugement_du_second_regard() -> None:
    assez = outil.PROTOCOLE_SECOND_REGARD["grappes_min"]
    assert outil.juger_le_second_regard({"n": assez, "moyenne": 9.0, "bas": 0.1, "haut": 18.0}) == "CANDIDAT_A_REJOUER_SUR_DE_VRAIS_CARNETS"
    assert outil.juger_le_second_regard({"n": assez, "moyenne": 9.0, "bas": -0.1, "haut": 18.0}) == "RIEN_A_90_JOURS"
    assert outil.juger_le_second_regard({"n": assez - 1, "moyenne": 40.0, "bas": 5.0, "haut": 80.0}) == "TROP_PEU_DE_GRAPPES"
    assert outil.juger_le_second_regard({"n": 0, "moyenne": None, "bas": None, "haut": None}) == "TROP_PEU_DE_GRAPPES"


# ------------------------------------------------------------------------------------ le compte de 100 USD

def _ligne(coin: str, entree_ms: int, mouvement_pb: float, signal_ms: int | None = None) -> dict:
    return {"coin": coin, "entree_ms": entree_ms, "signal_ms": entree_ms - 60_000 if signal_ms is None else signal_ms,
            "mouvement_pb": mouvement_pb}


def test_six_trades_de_cinquante_dollars_a_vingt_et_un_points_font_soixante_trois_cents() -> None:
    """L'ERREUR DU 2/12 : j'avais ecrit 0,06 USD. Deux emplacements, trois periodes de 8 heures : 6 x 50 x 0,0021."""
    lignes = [_ligne(coin, T0 + k * HUIT_HEURES, 32.0) for k in range(3) for coin in ("ETH", "HYPE")]
    compte = outil.simuler_le_compte(lignes, duree_ms=HUIT_HEURES, cout_pb=11.0, emplacements=2)
    assert compte["trades"] == 6
    assert 0.62 < compte["gain_usd"] < 0.64, compte["gain_usd"]


def test_le_compte_respecte_les_emplacements_le_coin_deja_tenu_et_l_absence_de_levier() -> None:
    lignes = [_ligne(coin, T0, 111.0, signal_ms=T0 - 60_000 + rang) for rang, coin in enumerate("ABCDEF")]
    lignes.append(_ligne("A", T0 + 300_000, 500.0))                      # A est deja tenu : ignore
    lignes.append(_ligne("G", T0 + HUIT_HEURES, 111.0))                  # les cinq premiers sont soldes : la place est libre
    compte = outil.simuler_le_compte(lignes, duree_ms=HUIT_HEURES, cout_pb=11.0)
    assert compte["trades"] == 6 and compte["refus"] == {"PLUS_D_EMPLACEMENT": 1, "COIN_DEJA_TENU": 1}
    cinq_premiers = 5 * 20.0 * 0.01                                      # 5 x 20 USD x (111 - 11) pb = 1 USD
    assert compte["gain_usd"] == pytest.approx(cinq_premiers + (100.0 + cinq_premiers) / 5 * 0.01), "la mise suit le capital"
    assert compte["engagement_max_sur_capital"] <= 1.0 + 1e-12, "jamais plus que le capital : pas de levier"


def test_le_compte_dit_sa_plus_forte_baisse_et_son_pire_jour() -> None:
    jour = 86_400_000
    lignes = [_ligne("A", T0, -489.0), _ligne("B", T0 + jour, 511.0), _ligne("C", T0 + 2 * jour, -239.0)]
    compte = outil.simuler_le_compte(lignes, duree_ms=HUIT_HEURES, cout_pb=11.0, emplacements=1)
    assert compte["par_jour_usd"]["2026-11-19"] == pytest.approx(-5.0)                 # 100 x -500 pb
    assert compte["par_jour_usd"]["2026-11-20"] == pytest.approx(95.0 * 0.05)          # 95 x +500 pb
    assert compte["pire_jour_usd"] == pytest.approx(-5.0) and compte["jours_positifs"] == 1 and compte["jours"] == 3
    apres_deux = 95.0 * 1.05
    assert compte["plus_forte_baisse_usd"] == pytest.approx(5.0), "du sommet de 100 au creux de 95 (99,75 puis 97,26 ensuite)"
    assert compte["gain_usd"] == pytest.approx(apres_deux * (1 - 0.025) - 100.0)


def test_les_sorties_d_un_meme_instant_comptent_ensemble_dans_la_baisse() -> None:
    """Deux trades soldes au meme instant, l'un perd ce que l'autre gagne : le compte n'a jamais baisse."""
    lignes = [_ligne("A", T0, -489.0), _ligne("B", T0, 511.0)]
    compte = outil.simuler_le_compte(lignes, duree_ms=HUIT_HEURES, cout_pb=11.0, emplacements=2)
    assert compte["gain_usd"] == pytest.approx(0.0) and compte["plus_forte_baisse_usd"] == pytest.approx(0.0)


def test_sous_l_ordre_minimal_le_compte_ne_trade_plus() -> None:
    compte = outil.simuler_le_compte([_ligne("A", T0, 100.0)], duree_ms=HUIT_HEURES, cout_pb=11.0, capital=40.0)
    assert compte["trades"] == 0 and compte["refus"] == {"SOUS_L_ORDRE_MINIMAL": 1}, "40 / 5 = 8 USD < 10 USD"


# ------------------------------------------------------------------------------------ le mecanisme

def _vue(coin: str, sens: int, passe: float | None, relatif: float | None, entree_ms: int = T0) -> dict:
    return {"coin": coin, "entree_ms": entree_ms, "sens": sens, "passe_relatif_pb": passe, "relatif_au_btc_pb": relatif}


def test_la_decomposition_par_le_passe_separe_les_leaders_de_la_regle_naive() -> None:
    """La regle naive ne regarde QUE le prix : elle parie sur le retour du mouvement relatif au BTC des 8 heures
    precedentes. Quand le leader va contre ce mouvement, elle fait comme lui ; sinon elle fait l'inverse."""
    lignes = [
        _vue("ETH", +1, -50.0, +30.0),            # le coin a baisse, le leader achete : contre le passe, la naive aussi
        _vue("SOL", +1, +40.0, +10.0),            # le coin a monte, le leader achete : avec le passe, la naive vend
        _vue("HYPE", -1, -20.0, -6.0),            # le coin a baisse, le leader vend : avec le passe, la naive achete
        _vue("BTC", +1, 0.0, 0.0),                # le BTC n'a pas de mouvement relatif au BTC
        _vue("ZEC", +1, None, +99.0), _vue("ZEC", +1, 10.0, None), _vue("ZEC", +1, 0.0, 5.0),
    ]
    series = outil.valeurs_du_mecanisme(lignes)
    lire = lambda nom: [ligne["net_suivi_pb"] for ligne in series[nom]]  # noqa: E731
    assert lire("leaders") == [30.0, 10.0, -6.0]
    assert lire("leaders_contre_le_passe") == [30.0] and lire("leaders_avec_le_passe") == [10.0, -6.0]
    assert lire("regle_naive") == [30.0, -10.0, 6.0]
    assert lire("leaders_moins_regle_naive") == [0.0, 20.0, -12.0]
    assert all(set(ligne) >= {"coin", "entree_ms", "net_suivi_pb", "net_inverse_pb"} for ligne in series["leaders"])


def test_le_jugement_du_mecanisme_est_ecrit_d_avance() -> None:
    assert outil.juger_le_mecanisme(30.0, 25.0) == "LE_PASSE_DES_PRIX_SUFFIT"          # la naive refait 83 % du mouvement
    assert outil.juger_le_mecanisme(30.0, 22.5) == "LE_PASSE_DES_PRIX_SUFFIT"          # 75 % : le seuil compte
    assert outil.juger_le_mecanisme(30.0, 15.0) == "MELANGE"
    assert outil.juger_le_mecanisme(30.0, 7.5) == "PROPRE_AUX_LEADERS"                 # 25 % ou moins
    assert outil.juger_le_mecanisme(30.0, -12.0) == "PROPRE_AUX_LEADERS"
    assert outil.juger_le_mecanisme(0.0, 12.0) == "PAS_D_EFFET_A_EXPLIQUER"
    assert outil.juger_le_mecanisme(None, None) == "PAS_D_EFFET_A_EXPLIQUER"


def test_les_trois_periodes_sont_celles_deja_mesurees() -> None:
    assert list(outil.PERIODES) == ["13-18/11", "19-24/11", "25-28/11"]
    assert outil.PERIODES["19-24/11"] == longue.base.PROTOCOLE["decouverte_jours_utc"]
    assert outil.PERIODES["25-28/11"] == longue.base.PROTOCOLE["confirmation_jours_utc"]
    assert outil.PERIODES["13-18/11"] == [f"2026-11-{j}" for j in range(13, 19)]


# ------------------------------------------------------------------------------------ la regle naive, partout

CINQ_MIN = 300_000


def _serie(prix_par_instant: dict[int, float]) -> longue.Bougies:
    bougies = longue.Bougies()
    for instant, prix in prix_par_instant.items():
        bougies.ajouter(instant, prix, recu_ms=1)
    bougies.trier()
    return bougies


def test_la_regle_naive_parie_sur_le_retour_du_mouvement_relatif_au_btc() -> None:
    """MESURE DU 2/12/2026 (05:18) : aux instants des gros ordres, une regle qui ne regarde que le prix fait autant
    que les leaders (+30,4 contre +31,0 pb relatifs au BTC). Reste a savoir si ce retour existe PARTOUT : toutes les
    fenetres de 8 heures, tous les coins. Le passe s'arrete une bougie avant l'entree."""
    avant, veille = T0 - HUIT_HEURES - CINQ_MIN, T0 - CINQ_MIN
    bougies = {
        "BTC": _serie({avant: 100.0, veille: 100.0, T0: 100.0, T0 + HUIT_HEURES: 100.5}),          # +50 pb ensuite
        "X": _serie({avant: 100.0, veille: 102.0, T0: 102.0, T0 + HUIT_HEURES: 101.49}),           # a monte : vendu ; -50 pb
        "Y": _serie({avant: 100.0, veille: 99.0, T0: 99.0, T0 + HUIT_HEURES: 98.505}),             # a baisse : achete ; -50 pb
        "Z": _serie({veille: 50.0, T0: 50.0, T0 + HUIT_HEURES: 60.0}),                             # pas de passe : ecarte
        "W": _serie({avant: 100.0, veille: 100.0, T0: 100.0, T0 + HUIT_HEURES: 101.0}),            # comme le BTC avant : ecarte
    }
    lignes = outil.lignes_de_la_regle_naive(bougies, debut_ms=T0 - 1, fin_ms=T0 + HUIT_HEURES, duree_ms=HUIT_HEURES)
    par_coin = {ligne["coin"]: ligne for ligne in lignes}
    assert set(par_coin) == {"X", "Y"}, "une seule fenetre mesurable (la suivante n'a pas de sortie), deux coins"
    x, y = par_coin["X"], par_coin["Y"]
    assert (x["sens"], y["sens"]) == (-1, +1)
    assert x["absolu_pb"] == pytest.approx(50.0) and x["relatif_pb"] == pytest.approx(100.0), "vendu : -50 pb pour lui, +50 pour le BTC"
    assert y["absolu_pb"] == pytest.approx(-50.0) and y["relatif_pb"] == pytest.approx(-100.0)
    assert x["entree_ms"] == T0 and x["jour"] == "2026-11-19" and x["passe_relatif_pb"] == pytest.approx(200.0)


def test_une_valeur_par_fenetre_la_moyenne_de_ses_coins() -> None:
    """Les coins d'une meme fenetre bougent ensemble : c'est la FENETRE qui se reechantillonne, pas le coin."""
    lignes = [{"entree_ms": T0 + HUIT_HEURES, "relatif_pb": -5.0}, {"entree_ms": T0, "relatif_pb": 10.0},
              {"entree_ms": T0, "relatif_pb": 30.0}]
    assert outil.par_fenetre(lignes, "relatif_pb") == [20.0, -5.0]


def test_la_regle_naive_se_juge_sur_des_jours_jamais_regardes() -> None:
    p = outil.PROTOCOLE_REGLE_NAIVE
    deja = {jour for liste in outil.PERIODES.values() for jour in liste}
    assert not deja & set(p["jours_neufs"]) and len(p["jours_neufs"]) == 17
    assert (p["jours_neufs"][0], p["jours_neufs"][13], p["jours_neufs"][-1]) == ("2026-10-30", "2026-11-12", "2026-12-01")
    assert sorted(deja) == p["jours_deja_vus"]
    assert p["duree_s"] == 28800 and p["niveau"] == 0.99 and p["fenetres_min"] == 30 and p["seuil_d_exclusion_pb"] == 15.0
    assert p["majeurs"] == ["ETH", "SOL", "HYPE"] and p["cout_aller_retour_pb"] == 11.0


def test_le_jugement_de_la_regle_naive() -> None:
    assez = outil.PROTOCOLE_REGLE_NAIVE["fenetres_min"]
    juger = outil.juger_la_regle_naive
    assert juger({"n": assez, "moyenne": 25.0, "bas": 3.0, "haut": 50.0}) == "RETOURNEMENT_GENERAL_A_8_HEURES"
    assert juger({"n": assez, "moyenne": 2.0, "bas": -9.0, "haut": 14.9}) == "PAS_DE_RETOURNEMENT_GENERAL"
    assert juger({"n": assez, "moyenne": 8.0, "bas": -6.0, "haut": 22.0}) == "INDECIS"
    assert juger({"n": assez - 1, "moyenne": 40.0, "bas": 5.0, "haut": 80.0}) == "TROP_PEU_DE_FENETRES"
    assert juger({"n": 0, "moyenne": None, "bas": None, "haut": None}) == "TROP_PEU_DE_FENETRES"
