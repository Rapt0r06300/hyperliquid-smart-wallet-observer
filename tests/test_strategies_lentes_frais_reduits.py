"""9/12/2026 — stratégies LENTES (horizon quotidien) sur les marchés à frais réduits ``xyz:`` : la mesure n'a le droit
d'être juste qu'une fois. Verrouille, avant le code :
- une bougie quotidienne pas encore close quand elle a été reçue n'entre jamais (sa « clôture » serait un prix du jour) ;
- les poids du jour D ne dépendent QUE des clôtures jusqu'à D (changer D+1 ne les change pas) ;
- le portefeuille en coupe est neutre en dollars, de taille brute 1, long sur le tiers du haut ;
- le net d'un jour = brut − funding payé − coût de rotation, au point de base près ;
- un jour dont un marché tenu n'a pas sa clôture ou son funding du lendemain est écarté, jamais complété ;
- la borne basse d'une série constante est sa moyenne ;
- pas de mesure sans pré-enregistrement, et une seule.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import strategies_lentes_frais_reduits as S  # noqa: E402

J = S.JOUR_MS
J0 = 20_000                                     # un jour quelconque (index de jour)


def _bougie(coin: str, jour: int, close: float, recu_apres_ms: int = 60_000) -> dict:
    return {"coin": coin, "interval": "1d", "open_ts_ms": jour * J, "close": close,
            "recv_ms": (jour + 1) * J + recu_apres_ms}


def test_une_bougie_pas_close_a_la_reception_n_entre_jamais() -> None:
    lignes = [_bougie("xyz:A", J0, 100.0), {**_bougie("xyz:A", J0 + 1, 105.0), "recv_ms": (J0 + 1) * J + 3_600_000}]
    closes = S.clotures(lignes)
    assert closes == {"xyz:A": {J0: 100.0}}


def test_une_bougie_reçue_deux_fois_garde_la_derniere_version_close() -> None:
    lignes = [_bougie("xyz:A", J0, 100.0, 60_000), _bougie("xyz:A", J0, 101.0, 120_000), _bougie("xyz:B", J0, 7.0)]
    assert S.clotures(lignes) == {"xyz:A": {J0: 101.0}, "xyz:B": {J0: 7.0}}


def _marches(n: int, jours: int, graine: int = 1) -> dict[str, dict[int, float]]:
    import random

    hasard = random.Random(graine)
    sortie = {}
    for i in range(n):
        prix, serie = 100.0, {}
        for d in range(J0, J0 + jours):
            prix *= 1 + hasard.gauss(0, 0.02)
            serie[d] = prix
        sortie[f"xyz:M{i}"] = serie
    return sortie


@pytest.mark.parametrize("cellule", list(S.PROTOCOLE["cellules"]))
def test_les_poids_du_jour_ne_regardent_jamais_le_lendemain(cellule: str) -> None:
    closes = _marches(15, 90)
    d = J0 + 75
    avant = S.poids_du_jour(cellule, closes, d)
    assert avant, "le jour doit être éligible"
    for i, serie in enumerate(closes.values()):              # un facteur PAR marché : le classement du futur change
        for futur in range(d + 1, J0 + 90):
            serie[futur] *= 0.4 + 0.3 * ((i * 7) % 11)
    assert S.poids_du_jour(cellule, closes, d) == avant


@pytest.mark.parametrize("cellule", [c for c, r in S.PROTOCOLE["cellules"].items() if r["type"] == "coupe"])
def test_le_portefeuille_en_coupe_est_neutre_brut_1_et_long_sur_le_haut(cellule: str) -> None:
    closes = _marches(12, 90, graine=7)
    d = J0 + 80
    w = S.poids_du_jour(cellule, closes, d)
    assert abs(sum(w.values())) < 1e-12
    assert abs(sum(abs(x) for x in w.values()) - 1.0) < 1e-12
    scores = {c: S.score(cellule, s, d) for c, s in closes.items()}
    haut = max(scores, key=scores.get)
    bas = min(scores, key=scores.get)
    assert w[haut] > 0 > w[bas]


def test_moins_de_marches_que_le_minimum_ne_donne_aucun_portefeuille() -> None:
    closes = _marches(S.PROTOCOLE["min_marches_par_jour"] - 1, 90)
    assert S.poids_du_jour("retour_1j", closes, J0 + 80) == {}


def test_le_net_compte_le_brut_le_funding_et_la_rotation_au_point_de_base() -> None:
    closes = {"xyz:A": {J0: 100.0, J0 + 1: 102.0}, "xyz:B": {J0: 50.0, J0 + 1: 49.0}}
    funding = {"xyz:A": {J0 + 1: 0.0005}, "xyz:B": {J0 + 1: -0.0002}}
    w = {"xyz:A": 0.5, "xyz:B": -0.5}
    jour = S.journee(w, {}, closes, funding, J0, cout_jambe_pb=1.35)
    brut = (0.5 * 0.02 + -0.5 * -0.02) * 1e4                    # +200 pb
    paye = (0.5 * 0.0005 + -0.5 * -0.0002) * 1e4                # long paie +, court reçoit −… ici le court paie
    cout = 1.35 * 1.0                                           # rotation : 0 → 0,5 et 0 → −0,5
    assert jour["brut_pb"] == pytest.approx(brut)
    assert jour["funding_pb"] == pytest.approx(paye)
    assert jour["cout_pb"] == pytest.approx(cout)
    assert jour["net_pb"] == pytest.approx(brut - paye - cout)


def test_un_jour_sans_la_cloture_ou_le_funding_d_un_marche_tenu_est_ecarte() -> None:
    closes = {"xyz:A": {J0: 100.0, J0 + 1: 102.0}, "xyz:B": {J0: 50.0}}
    funding = {"xyz:A": {J0 + 1: 0.0}, "xyz:B": {J0 + 1: 0.0}}
    assert S.journee({"xyz:A": 0.5, "xyz:B": -0.5}, {}, closes, funding, J0, cout_jambe_pb=1.35) is None
    closes["xyz:B"][J0 + 1] = 49.0
    del funding["xyz:B"]
    assert S.journee({"xyz:A": 0.5, "xyz:B": -0.5}, {}, closes, funding, J0, cout_jambe_pb=1.35) is None


def test_la_borne_basse_d_une_serie_constante_est_sa_moyenne() -> None:
    moyenne, erreur, borne = S.borne_basse([3.0] * 50, z=2.326)
    assert (moyenne, erreur, borne) == (3.0, 0.0, 3.0)


def test_pas_de_mesure_sans_pre_enregistrement_et_une_seule(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(S, "RACINE", tmp_path)
    assert S.main(["--mesurer"]) == 2
    monkeypatch.setattr(S, "mesurer", lambda racine, dire: {"factice": True})
    assert S.main(["--preenregistrer"]) == 0
    assert S.main(["--preenregistrer"]) == 2
    assert S.main(["--mesurer"]) == 0
    res = json.loads((tmp_path / S.SORTIE / S.RESULTAT).read_text(encoding="utf-8"))
    assert res["resultats"] == {"factice": True}
    assert S.main(["--mesurer"]) == 2




# ------------------------------------------------------------------ 9/12/2026 : le suivi EN AVANT de la règle gelée
def _tenus(nets: list[float], debut: int = J0) -> list[dict]:
    return [{"jour": debut + k, "net_pb": v, "brut_pb": v, "funding_pb": 0.0, "cout_pb": 0.0, "n": 20, "expo_nette": 0.0}
            for k, v in enumerate(nets)]


def test_le_suivi_ne_compte_que_les_jours_tenus_apres_la_confirmation() -> None:
    """Le suivi juge la règle gelée (retour à 1 jour) sur les SEULS jours jamais regardés : tenus après le 7/12/2026."""
    debut = S._jour_de(S.SUIVI_REGLE["premier_jour_tenu"])
    assert S.SUIVI_REGLE["premier_jour_tenu"] > S.PROTOCOLE["confirmation"][1]
    tenus = _tenus([500.0] * 10, debut - 10) + _tenus([1.0, 2.0, 3.0], debut)
    resume = S.resume_en_avant(tenus)
    assert resume["jours"] == 3 and resume["net_moyen_pb"] == 2.0 and resume["du"] == S.SUIVI_REGLE["premier_jour_tenu"]


def test_le_verdict_en_avant_attend_son_minimum_de_jours_et_ne_juge_que_ceux_la() -> None:
    debut = S._jour_de(S.SUIVI_REGLE["premier_jour_tenu"])
    n = S.SUIVI_REGLE["jours_minimum"]
    assert S.resume_en_avant(_tenus([30.0] * (n - 1), debut))["verdict"] == "TROP_TOT"
    assert S.resume_en_avant(_tenus([30.0 + (k % 2) for k in range(n)], debut))["verdict"] == "PROUVE"
    perdant = S.resume_en_avant(_tenus([-1.0 + (k % 2) for k in range(n)] + [500.0] * 50, debut))
    assert perdant["verdict"] == "REFUTE", "le verdict est rendu sur les premiers jours prévus, jamais sur une rallonge"
    assert perdant["jours"] == n + 50 and perdant["verdict_sur_jours"] == n


def test_pas_de_suivi_sans_sa_regle_gelee_et_le_suivi_se_refait_chaque_jour(tmp_path: Path,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(S, "RACINE", tmp_path)
    monkeypatch.setattr(S, "suivre", lambda racine, dire: {"factice": True})
    assert S.main(["--preenregistrer-suivi"]) == 2, "sans le protocole d'origine gelé, pas de suivi"
    assert S.main(["--preenregistrer"]) == 0
    assert S.main(["--suivre"]) == 2, "sans règle de suivi gelée, rien n'est calculé"
    assert S.main(["--preenregistrer-suivi"]) == 0
    assert S.main(["--preenregistrer-suivi"]) == 2
    assert S.main(["--suivre"]) == 0 and S.main(["--suivre"]) == 0, "le suivi se refait à chaque jour neuf"
    suivi = json.loads((tmp_path / S.SORTIE / S.SUIVI).read_text(encoding="utf-8"))
    assert suivi["resultats"] == {"factice": True} and suivi["paper_read_only"] is True
    gele = tmp_path / S.SORTIE / S.SUIVI_PREENREGISTREMENT
    regle = json.loads(gele.read_text(encoding="utf-8"))
    gele.write_text(json.dumps({**regle, "empreinte": "autre"}), encoding="utf-8")
    assert S.main(["--suivre"]) == 2, "une règle de suivi modifiée après coup refuse tout"
