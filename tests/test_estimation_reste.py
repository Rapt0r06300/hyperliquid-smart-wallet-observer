"""Estimation « reste ~X min » du Certificateur (4/12/2026, n° 294).

Défaut mesuré : le Certificateur affichait « reste ~38 min » pour ~3 jours de travail. Les fichiers DÉJÀ certifiés
(inchangés) sont passés en un instant, mais leurs octets comptaient comme du travail fait : la vitesse apparente était
gonflée d'un facteur ~100. L'estimation sépare désormais les fichiers probablement inchangés (taille et date égales à
celles du registre des sources) des fichiers à travailler, mesure la vitesse de CHAQUE sorte sur les fichiers finis,
et ne donne aucun chiffre tant qu'aucun vrai travail n'a été mesuré.
"""
from __future__ import annotations

from hl_observer.datasets.estimation_reste import EstimateurReste


def test_les_fichiers_sautes_ne_gonflent_plus_la_vitesse() -> None:
    tailles = {f"vieux{i}": 100 for i in range(9)} | {"neuf0": 100, "neuf1": 100, "neuf2": 100}
    est = EstimateurReste(tailles, probablement_sautes={f"vieux{i}" for i in range(9)})
    for i in range(9):
        est.fichier_commence(f"vieux{i}", ecoule_s=i * 0.1)      # 9 sautés en 0,9 s
    est.fichier_commence("neuf0", ecoule_s=1.0)
    assert est.reste_s(ecoule_s=1.0) is None, "aucun vrai travail mesuré : pas de chiffre inventé"
    est.fichier_commence("neuf1", ecoule_s=61.0)                 # neuf0 travaillé en 60 s
    assert est.reste_s(ecoule_s=61.0) == 120.0, "deux fichiers neufs restent, 60 s chacun"


def test_l_ancienne_formule_se_serait_trompee_d_un_facteur_proche_de_100() -> None:
    tailles = {f"vieux{i}": 100 for i in range(99)} | {"neuf0": 100, "neuf1": 100}
    est = EstimateurReste(tailles, probablement_sautes={f"vieux{i}" for i in range(99)})
    for i in range(99):
        est.fichier_commence(f"vieux{i}", ecoule_s=i * 0.01)
    est.fichier_commence("neuf0", ecoule_s=1.0)
    est.fichier_commence("neuf1", ecoule_s=61.0)
    ancienne = 61.0 * (200 * 100 - 100 * 100) / (100 * 100)      # ecoulé × restant / fait, octets sautés compris
    assert ancienne < 62.0 and est.reste_s(ecoule_s=61.0) == 60.0


def test_les_sautes_restants_comptent_a_leur_propre_vitesse() -> None:
    est = EstimateurReste({"s1": 100, "t1": 100, "s2": 100, "t2": 100}, probablement_sautes={"s1", "s2"})
    est.fichier_commence("s1", ecoule_s=0.0)
    est.fichier_commence("t1", ecoule_s=2.0)                     # saut : 100 octets en 2 s
    est.fichier_commence("s2", ecoule_s=22.0)                    # travail : 100 octets en 20 s
    assert est.reste_s(ecoule_s=22.0) == 2.0 + 20.0


def test_sans_fichier_saute_on_retrouve_l_extrapolation_simple() -> None:
    est = EstimateurReste({"a": 50, "b": 50, "c": 100}, probablement_sautes=set())
    est.fichier_commence("a", ecoule_s=0.0)
    est.fichier_commence("b", ecoule_s=10.0)
    assert est.reste_s(ecoule_s=10.0) == 30.0, "50 octets en 10 s ; 150 restent"


def test_tout_est_fait_reste_zero_et_un_fichier_inconnu_ne_casse_rien() -> None:
    est = EstimateurReste({"a": 10}, probablement_sautes=set())
    est.fichier_commence("a", ecoule_s=0.0)
    est.fichier_commence("inattendu", ecoule_s=1.0)
    est.termine(ecoule_s=2.0)
    assert est.reste_s(ecoule_s=2.0) == 0.0
