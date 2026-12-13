"""Modèle substitut du cerveau du labo : processus gaussien sur les réglages (4/12/2026, n° 328).

DEMANDE DE FLORENT, le 4/12/2026 : « Il faut améliorer l'ia, elle doit être ultra intelligente pour le labo ».
Mesure qui décide (banc chronologique, 704 vrais essais, 8 blocs de 64, chaque méthode n'apprenant que sur le passé,
toutes jugées sur la note à MISE ÉGALE) : penchants additifs +0,13 (28 % du vrai meilleur quart) ; processus gaussien
appris à mise égale +0,24 (29 %), meilleur dans 7 blocs sur 8. Gain modeste mais constant : les penchants additifs
ne voient pas les INTERACTIONS entre réglages. ⚠ Une première mesure (+0,46 contre +0,09) jugeait sur la note brute :
comparaison inéquitable, corrigée le 4/12.
"""
from __future__ import annotations

import random

import numpy as np

from hl_observer.backtesting import copy_vault_labo_apprenant as A
from hl_observer.backtesting import copy_vault_labo_substitut as S

DOMAINES = {"a": list(range(10)), "b": list(range(10)), "muet": ["x", "y", "z"]}


def _note_avec_interaction(r) -> float:
    # Le résultat dépend de l'ACCORD entre a et b (interaction), pas de a ou de b pris seuls.
    return 10.0 - 3.0 * abs(r["a"] - r["b"])


def _essais(n: int, graine: int) -> list[dict]:
    rng = random.Random(graine)
    sortie = []
    for i in range(n):
        r = {"a": rng.randrange(10), "b": rng.randrange(10), "muet": rng.choice("xyz")}
        sortie.append({"sequence_index": i, "parameters": r, "note": _note_avec_interaction(r) + rng.gauss(0, 1.0)})
    return sortie


def _rang(x):
    return np.argsort(np.argsort(np.asarray(x)))


def _spearman(a, b) -> float:
    return float(np.corrcoef(_rang(a), _rang(b))[0, 1])


def test_le_substitut_voit_une_interaction_que_les_penchants_additifs_ne_voient_pas() -> None:
    passe, avenir = _essais(150, 1), _essais(80, 2)
    modele = S.Substitut(DOMAINES)
    assert modele.ajuster(passe)
    moyennes, _ecarts = modele.prevoir([e["parameters"] for e in avenir])
    vrai = [e["note"] for e in avenir]
    profil = A.profil_des_reglages([(passe, 1.0)], DOMAINES)
    additif = [A.noter(e["parameters"], profil, DOMAINES) for e in avenir]
    assert _spearman(moyennes, vrai) > 0.8
    assert _spearman(moyennes, vrai) > _spearman(additif, vrai) + 0.3


def test_l_incertitude_est_plus_faible_pres_des_essais_que_loin() -> None:
    essais = [{"parameters": {"a": a, "b": a, "muet": "x"}, "note": float(a)} for a in range(10) for _ in range(4)]
    modele = S.Substitut(DOMAINES)
    assert modele.ajuster(essais)
    _m, ecarts = modele.prevoir([{"a": 5, "b": 5, "muet": "x"}, {"a": 0, "b": 9, "muet": "z"}])
    assert ecarts[0] < ecarts[1]


def test_trop_peu_d_essais_notes_le_substitut_refuse_de_s_ajuster() -> None:
    modele = S.Substitut(DOMAINES)
    assert not modele.ajuster(_essais(S.NOTES_MIN - 1, 3))
    assert not modele.ajuster([{"parameters": {"a": 1, "b": 1, "muet": "x"}, "note": None}] * 100)


def test_le_choix_suit_le_substitut_evite_le_deja_essaye_et_reste_varie() -> None:
    passe = _essais(150, 4)
    modele = S.Substitut(DOMAINES)
    assert modele.ajuster(passe)
    rng = random.Random(5)
    candidats = [(100 + i, {"a": rng.randrange(10), "b": rng.randrange(10), "muet": rng.choice("xyz")}) for i in range(400)]
    deja = {A.cle_des_reglages(candidats[0][1])}
    choix = S.choisir_avec_le_substitut(candidats, modele, combien=20, part_du_hasard=0.25, graine=7, deja_essayes=deja)
    assert len(choix) == 20 and len({c["indice"] for c in choix}) == 20
    assert [c["indice"] for c in choix] == sorted(c["indice"] for c in choix)
    assert candidats[0][0] not in {c["indice"] for c in choix}
    assert sum(c["source"] == "hasard" for c in choix) == 5 and sum(c["source"] == "statistique" for c in choix) == 15
    par_indice = dict(candidats)
    stats = [par_indice[c["indice"]] for c in choix if c["source"] == "statistique"]
    assert np.mean([_note_avec_interaction(r) for r in stats]) > np.mean([_note_avec_interaction(r) for _, r in candidats]) + 3
    assert len({(r["a"], r["b"]) for r in stats}) >= 6, "pas quinze fois le même coin : l'incertitude pousse à varier"


def test_meme_entree_meme_choix() -> None:
    passe = _essais(120, 6)
    candidats = [(i, r) for i, r in enumerate(e["parameters"] for e in _essais(300, 8))]
    un, deux = S.Substitut(DOMAINES), S.Substitut(DOMAINES)
    un.ajuster(passe)
    deux.ajuster(passe)
    assert S.choisir_avec_le_substitut(candidats, un, combien=12, part_du_hasard=0.2, graine=3) == \
        S.choisir_avec_le_substitut(candidats, deux, combien=12, part_du_hasard=0.2, graine=3)


def test_les_reglages_absents_hors_domaine_ou_bool_ne_deviennent_pas_la_premiere_valeur() -> None:
    hors_domaine = [{"parameters": {"a": 99, "b": i, "muet": "x"}, "note": 10.0} for i in range(15)]
    support_valide = [{"parameters": {"a": i % 10, "b": i // 10, "muet": "y"}, "note": -10.0}
                      for i in range(15)]
    manquant = {"parameters": {"a": 1, "b": 2}, "note": 100.0}
    booleen = {"parameters": {"a": True, "b": 2, "muet": "z"}, "note": 100.0}
    modele = S.Substitut(DOMAINES)

    assert not modele.ajuster(hors_domaine + support_valide + [manquant, booleen])
    assert modele.motif_refus == "NOTES_VALIDES_INSUFFISANTES"
    assert modele.rejets["VALEUR_HORS_DOMAINE:a"] == 15
    assert modele.rejets["AXE_ABSENT:muet"] == 1
    assert modele.rejets["TYPE_INVALIDE:a"] == 1
    assert modele.support["notes_valides"] < S.NOTES_MIN


def test_reglages_valides_et_support_effectif_autorisent_l_ajustement() -> None:
    essais = [{"parameters": {"a": i % 10, "b": (i // 10) % 10, "muet": "xyz"[i % 3]},
               "note": float((i % 10) - abs((i % 10) - ((i // 10) % 10)))} for i in range(S.NOTES_MIN)]
    modele = S.Substitut(DOMAINES)

    assert modele.ajuster(essais)
    assert modele.support["notes_valides"] == S.NOTES_MIN
    assert modele.support["reglages_projetes_uniques"] >= S.CONFIGURATIONS_UNIQUES_MIN
    assert np.isfinite(modele.prevoir([essais[0]["parameters"]])[0]).all()


def test_repetitions_seules_ne_suffisent_pas_a_apprendre_la_surface() -> None:
    params = {"a": 4, "b": 4, "muet": "x"}
    modele = S.Substitut(DOMAINES)

    assert not modele.ajuster([{"parameters": params, "note": float(i)} for i in range(S.NOTES_MIN)])
    assert modele.motif_refus == "DIVERSITE_PROJETEE_INSUFFISANTE"
    assert modele.support["repetitions"] == S.NOTES_MIN - 1


def test_un_seul_axe_variable_ne_suffit_pas_a_apprendre_les_interactions() -> None:
    essais = [{"parameters": {"a": 4, "b": 4, "muet": "xyz"[i % 3]}, "note": float(i)}
              for i in range(S.NOTES_MIN)]
    modele = S.Substitut(DOMAINES)

    assert not modele.ajuster(essais)
    assert modele.support["reglages_projetes_uniques"] == 3
    assert modele.support["axes_actifs"] == 1
    assert modele.motif_refus == "DIVERSITE_PROJETEE_INSUFFISANTE"


def test_notes_extremes_restent_finies_ou_font_refuser_le_modele() -> None:
    essais = [{"parameters": {"a": i % 10, "b": (i // 10) % 10, "muet": "x"}, "note": 1e308}
              for i in range(S.NOTES_MIN)]
    modele = S.Substitut(DOMAINES)

    if modele.ajuster(essais):
        prevues, ecarts = modele.prevoir([e["parameters"] for e in essais[:3]])
        assert np.isfinite(prevues).all() and np.isfinite(ecarts).all()
    else:
        assert modele.motif_refus
        assert not modele.pret


def test_amelioration_attendue_prend_en_compte_gain_et_incertitude():
    valeurs = S._amelioration_attendue(np.array([2., 0., 0., -2.]), np.array([0., 0., 2., 0.]), 0.)
    assert np.allclose(valeurs, [2., 0., 2. / np.sqrt(2. * np.pi), 0.])
