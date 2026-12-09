"""9/12/2026 — Florent devant SUIVI COFFRE, douze heures après la fin du passage : « c'est pour un test ? Car c'est pas
fini encore ». L'écran montrait « Avancement 0,0 % », « Suite prévue : le scellement continue », « Dernière mise à jour du
rattrapage il y a 19 h 43 » et « Couverture : rapport incomplet ou incohérent », alors que le passage était TERMINÉ (code
0) depuis 04:00. Deux défauts d'écran (« Aucun écran ne doit bug ») : (1) la fenêtre suit la CONSOLE du Certificateur,
restée ouverte sur son « Appuyez sur une touche » : elle croyait le passage en cours et empilait des restes ; (2) un
rapport de couverture sans aucun fichier « à prouver » n'a plus cette rubrique : l'écran prenait l'absence pour une
incohérence."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import suivi_coffre as S  # noqa: E402

MAINTENANT = 1_796_829_000_000
H = 3_600_000


def _rapport(**totaux) -> dict:
    return {"schema": "hypersmart.recensement_donnees.v2", "fichiers_de_donnees": 113_395, "couverture_pct": 99.9956,
            "totaux": totaux, "preuves_non_relues": 6_845, "magasins_non_verifies": {}, "genere_ms": MAINTENANT - H}


def test_un_rapport_sans_aucun_fichier_a_prouver_n_est_pas_incoherent() -> None:
    lignes = "\n".join(S.lignes_couverture(_rapport(OK={"fichiers": 10}), MAINTENANT))
    assert "incohérent" not in lignes, lignes
    assert "incohérent" in "\n".join(S.lignes_couverture(_rapport(A_PROUVER={"fichiers": -1}), MAINTENANT))


def _ecran(*, passage_fini: bool) -> str:
    st = {"termine": True, "stage": "TERMINE", "code": 0, "updated_ms": MAINTENANT - 12 * H, "pct": 0.0,
          "fichier_octets_lus": 0, "resume": {"deposes": 508_498_631, "quarantaine": 570, "doublons": 82_925}}
    rattrapage = {"active": False, "stage": "RATTRAPAGE_TROUS", "suite": "SCELLEMENT_DANS_CE_LANCEMENT",
                  "updated_ms": MAINTENANT - 19 * H, "started_ms": MAINTENANT - 22 * H, "taches_terminees": 5}
    return "\n".join(S.rendre(st, maintenant_ms=MAINTENANT, certificateur_actif=False, etape_en_cours=None,
                              rattrapage_progression=rattrapage, couverture=_rapport(), passage_fini=passage_fini))


def test_un_passage_fini_le_dit_et_ne_montre_aucun_reste() -> None:
    ecran = _ecran(passage_fini=True)
    assert "PASSAGE TERMINÉ" in ecran and "fermée" in ecran, ecran
    assert "508498631" in ecran.replace(" ", "") or "508 498 631" in ecran, "le bilan reste affiché"
    for reste in ("Avancement", "Fichier courant lu", "Suite prévue", "DERNIER ÉTAT DU RATTRAPAGE"):
        assert reste not in ecran, f"reste périmé affiché : {reste}"


def test_la_fenetre_ne_conclut_qu_apres_une_minute_sans_aucune_etape() -> None:
    st = {"termine": True}
    calme = 0
    for _ in range(59):
        calme = S.compter_calme(calme, st=st, certificateur_actif=False, etape=None)
    assert not S.passage_fini_pour_la_fenetre(calme, intervalle=1.0), "59 s : peut-être un simple temps entre étapes"
    calme = S.compter_calme(calme, st=st, certificateur_actif=False, etape=None)
    assert S.passage_fini_pour_la_fenetre(calme, intervalle=1.0)
    assert S.compter_calme(calme, st=st, certificateur_actif=False, etape={"script": "x.py"}) == 0, "une étape repart"
    assert S.compter_calme(calme, st=st, certificateur_actif=True, etape=None) == 0
    assert S.compter_calme(calme, st={"termine": False}, certificateur_actif=False, etape=None) == 0
