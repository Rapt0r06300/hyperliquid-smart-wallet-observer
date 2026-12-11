"""Le labo se DIMENSIONNE a la memoire libre : il ne l'attend plus.

FLORENT, LE 2/12/2026 : « Enleve la limite des 8 Go. Adapte-toi toujours a ma RAM. » Sa machine tourne entre 1,5 et
7 Go libres sur 34 ; le moteur, sur tout le corpus, depasse 4 Go avant son premier essai. Attendre 8 Go libres,
c'etait ne jamais tourner. Le labo compte donc d'abord, SANS RIEN CHARGER, ce que chaque taille de corpus peserait, et
garde la plus grande qui tient dans sa part de la memoire libre.

LE LEVIER, MESURE LE 2/12/2026 : le nombre de leaders ne sert a rien (les 8 plus actifs gardent 626 191 carnets sur
665 582) ; les jours gagnent 23 % ; le NOTIONNEL MINIMUM DU LEADER marche (410 450 carnets a 1 000 USD, 295 308 a
3 000 USD, 183 341 a 10 000 USD) et c'est le levier que le moteur porte deja.

Ce qui est verifie ici : le plan compte EXACTEMENT ce qu'un vrai chargement garderait ; la recherche prend le minimum
le plus bas qui tient, en peu de plans ; rien ne tient -> le plus haut, et c'est dit ; le choix est ecrit une fois par
campagne (en changer d'un lot a l'autre eparpillerait les essais entre plusieurs campagnes).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from hl_observer.backtesting import copy_vault_labo_budget as budget  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import (  # noqa: E402
    entrees_de_phase_2,
    preparer_tranche,
)

SIGNAL = 1_000_000


def _carnet(ts: int, connexion: str) -> dict:
    return {"ts_ms": ts, "bid": 100.0, "ask": 100.1, "source_line": f"l:{ts}:{connexion}", "connection_id": connexion,
            "bids5": [[100.0, 1.0]], "asks5": [[100.1, 1.0]]}


def _ordre(coin: str, leader: str, ts: int = SIGNAL, notionnel: float = 5_000.0) -> dict:
    return {"coin": coin, "signal_ts_ms": ts, "side": "long", "notional_usd": "40", "vault": leader,
            "causal_forward_eligible": True, "leader_notional_usd": notionnel, "metaorder_id": f"{leader}-{coin}-{ts}"}


def _corpus(racine: Path) -> None:
    """Trois leaders d'activite inegale, quatre coins, des ordres de tailles differentes, deux connexions sur un coin."""
    suite = lambda debut, fin, connexion: [_carnet(SIGNAL + t, connexion) for t in range(debut, fin + 1, 1_000)]  # noqa: E731
    preparer_tranche(
        metaordres=[_ordre("BTC", "0xa", notionnel=50_000.0), _ordre("BTC", "0xa", SIGNAL + 5_000),
                    _ordre("ETH", "0xa", SIGNAL + 2_000), _ordre("SOL", "0xb", notionnel=800.0),
                    _ordre("SOL", "0xb", SIGNAL + 4_000, notionnel=900.0), _ordre("XRP", "0xc", notionnel=200.0)],
        carnets={"BTC": suite(0, 40_000, "longue") + suite(500, 20_500, "relais"), "ETH": suite(0, 30_000, "e"),
                 "SOL": suite(0, 25_000, "s"), "XRP": suite(0, 10_000, "x")},
        sortie=racine / "t01", identite="t01", tranche=(0, SIGNAL + 100_999),
    )


@pytest.mark.parametrize("options", [{}, {"max_leaders": 2}, {"min_notionnel_leader": 1_000.0},
                                     {"min_notionnel_leader": 10_000.0}])
def test_le_plan_compte_exactement_ce_qu_un_vrai_chargement_garderait(tmp_path: Path, options: dict) -> None:
    _corpus(tmp_path)
    metaordres, carnets, _audit = entrees_de_phase_2(tmp_path, **options)
    rien_m, rien_c, audit = entrees_de_phase_2(tmp_path, plan_seulement=True, **options)
    assert rien_m == [] and rien_c == {}, "un plan ne charge rien"
    assert audit["plan"]["carnets"] == sum(len(v) for v in carnets.values()) > 0
    assert audit["plan"]["metaordres"] == len(metaordres)
    assert audit["plan"]["leaders"] == len({o["vault"] for o in metaordres})


def test_un_minimum_plus_haut_pese_moins(tmp_path: Path) -> None:
    _corpus(tmp_path)
    planifier = budget.planifier_sur(tmp_path)
    poids = [planifier(minimum)["carnets"] for minimum in (None, 500.0, 1_000.0, 10_000.0)]
    assert poids[0] > poids[1] > poids[2] > poids[3] > 0, poids


def test_avec_le_raccord_l2_le_plan_refuse_plutot_que_de_compter_faux(tmp_path: Path, monkeypatch) -> None:
    _corpus(tmp_path)
    monkeypatch.setenv("HL_LABO_RACCORDER_L2", "1")
    with pytest.raises(RuntimeError, match="PLAN"):
        entrees_de_phase_2(tmp_path, plan_seulement=True)


# ------------------------------------------------------------------------------------ le choix selon la memoire

#: Les plans MESURES le 2/12/2026 sur le corpus du 19 au 28/11 (120 leaders, 92 317 metaordres).
POIDS = {None: 665_582, 300.0: 487_961, 1_000.0: 410_450, 3_000.0: 295_308, 10_000.0: 183_341, 30_000.0: 112_011}


def _planifier(appels: list):
    def planifier(minimum: float | None) -> dict:
        appels.append(minimum)
        return {"leaders": 100, "metaordres": 1, "carnets": POIDS[minimum]}
    return planifier


def test_l_estimation_vient_de_la_mesure_du_2_decembre() -> None:
    """1,63 a 1,70 Go une fois charges 295 308 carnets : 5 700 octets par carnet, tout compris. (Les « 3,95 Go avant
    le premier essai » venaient d'ailleurs : le moteur chargeait 5,2 Go d'anciens registres pour les compter.)"""
    assert budget.memoire_estimee_go(295_308) == pytest.approx(1.68, abs=0.01)
    assert budget.memoire_estimee_go(665_582) == pytest.approx(3.79, abs=0.01)
    assert budget.budget_go(5.0) == pytest.approx(2.0), "le labo prend au plus 40 % de la memoire libre"
    assert budget.ECHELLE_DU_NOTIONNEL_MIN == (None, 300.0, 1_000.0, 3_000.0, 10_000.0, 30_000.0)


def test_le_labo_prend_le_minimum_le_plus_bas_qui_tient() -> None:
    appels: list = []
    choix = budget.choisir_la_taille(_planifier(appels), 2.2)            # 2,2 Go : 386 000 carnets au plus
    assert choix["min_notionnel_leader_usd"] == 3_000.0 and choix["tient"] is True
    assert choix["carnets"] == 295_308 and choix["memoire_estimee_go"] == pytest.approx(1.683) and choix["budget_go"] == 2.2
    assert len(appels) <= 4, f"peu de plans ({appels})"
    assert [essai["min_notionnel_leader_usd"] for essai in choix["essais"]] == appels


def test_quand_tout_tient_aucun_minimum_n_est_pose_et_un_seul_plan_suffit() -> None:
    appels: list = []
    choix = budget.choisir_la_taille(_planifier(appels), 10.0)
    assert choix["min_notionnel_leader_usd"] is None and choix["tient"] is True and appels == [None]


def test_quand_rien_ne_tient_le_minimum_le_plus_haut_est_pris_et_c_est_dit() -> None:
    choix = budget.choisir_la_taille(_planifier([]), 0.1)
    assert choix["min_notionnel_leader_usd"] == 30_000.0 and choix["tient"] is False


def test_la_memoire_libre_se_lit_plusieurs_fois_car_elle_oscille() -> None:
    lectures = iter([6.8, 2.5, 4.6, 4.7, 1.9])
    assert budget.mediane_de_la_memoire_libre(lambda: next(lectures), lectures=5, dormir=lambda _s: None) == 4.6


# ------------------------------------------------------------------------------------ une fois par campagne

def test_le_choix_est_ecrit_une_fois_par_campagne_et_repris_ensuite(tmp_path: Path) -> None:
    import labo_deux_phases as outil

    appels: list = []
    premier = outil.taille_selon_la_memoire(tmp_path, "2.2", planifier=_planifier(appels), memoire_libre=lambda: 9.9)
    fichier = tmp_path / outil.CHOIX_DE_LA_TAILLE
    ecrit = json.loads(fichier.read_text(encoding="utf-8"))
    assert premier == 3_000.0 and ecrit["min_notionnel_leader_usd"] == 3_000.0
    assert ecrit["budget_go"] == 2.2 and ecrit["memoire_libre_go"] == 9.9
    octets, nombre = fichier.read_bytes(), len(appels)
    # 11/12/2026 : contrat plus strict (9038149603cf, « lier le budget mémoire au corpus et à la RAM ») : le choix écrit
    # n'est repris que pour la MÊME demande et si la RAM actuelle le tient encore ; une autre demande ou une RAM trop
    # courte est refusée (tests de copy_vault_labo_budget). La reprise elle-même reste : ni plan ni réécriture.
    second = outil.taille_selon_la_memoire(tmp_path, "2.2", planifier=_planifier(appels), memoire_libre=lambda: 9.9)
    assert second == 3_000.0 and fichier.read_bytes() == octets and len(appels) == nombre, "deja choisi : ni plan ni reecriture"


def test_en_mode_auto_le_budget_suit_la_memoire_libre(tmp_path: Path) -> None:
    import labo_deux_phases as outil

    assert outil.taille_selon_la_memoire(tmp_path / "a", "auto", planifier=_planifier([]), memoire_libre=lambda: 5.5) == 3_000.0
    assert outil.taille_selon_la_memoire(tmp_path / "b", "auto", planifier=_planifier([]), memoire_libre=lambda: 30.0) is None
    assert outil.taille_selon_la_memoire(tmp_path / "c", "auto", planifier=_planifier([]), memoire_libre=lambda: 3.4) == 10_000.0, "budget 1,36 Go"
