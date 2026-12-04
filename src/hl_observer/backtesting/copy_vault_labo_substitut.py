"""Modèle substitut du cerveau du labo : un processus gaussien sur les réglages (4/12/2026, n° 328). PAPER, pur.

DEMANDE DE FLORENT, le 4/12/2026 : « Il faut améliorer l'ia, elle doit être ultra intelligente pour le labo ».

MESURE QUI DÉCIDE (banc chronologique sur 704 vrais essais du corpus du 19/11 au 01/12, 8 blocs de 64 ; chaque méthode
n'apprend que sur les essais d'AVANT le bloc ; toutes jugées sur la note à MISE ÉGALE, l'objectif du cerveau) :
  * hasard : −0,02 ; 25 % de son meilleur quart dans le vrai meilleur quart ;
  * cerveau d'avant (penchants additifs à mise égale) : corrélation de rang +0,13 ; 28 % ;
  * ce module, appris sur les notes à mise égale : +0,24 ; 29 % — meilleur dans 7 blocs sur 8.
  Gain RÉEL mais MODESTE. ⚠ Une première mesure (+0,09 contre +0,46) comparait mal : le substitut apprenait et
  était jugé sur la note BRUTE, que les réglages de mise faussent ; appris sur le brut, il retombe à 24 % du
  meilleur quart (le hasard fait 25 %). D'où ``essais_a_mise_egale`` : il apprend toujours à mise égale.
Raison : additionner un penchant par réglage ne voit pas les INTERACTIONS (un réglage bon seulement avec un autre).

CE QUE FAIT LE MODULE. Chaque réglage est ramené à [0, 1] (rang dans son domaine) ; distance carrée pour un réglage
ordonné, 0/1 pour un réglage sans ordre ; noyau gaussien. La longueur du noyau et le bruit sont choisis par la
vraisemblance marginale sur une petite grille (aucun réglage à la main d'après les résultats). Le choix d'un lot prend
les points de plus grand « prévu + incertitude » (on explore ce qu'on connaît mal), un par un, et chaque point pris
réduit l'incertitude de ses voisins (krigeage « croyant ») : le lot ne s'agglutine pas sur un seul coin.

CE QU'IL NE FAIT PAS. Il ne crée pas de gain : il classe des réglages DANS la famille que le moteur sait jouer. Si toute
la famille perd après frais, il trouve plus vite ce qui perd le moins — ce que le carnet du labo dit sans détour.
Ses choix sont des choix « d'après les résultats » : ils restent exclus du juge de l'hypothèse écrite d'avance.
"""
from __future__ import annotations

import math
import random
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np

from hl_observer.backtesting import copy_vault_labo_apprenant as A

#: En dessous, le substitut refuse de s'ajuster : le cerveau garde ses penchants additifs.
NOTES_MIN = 30
LONGUEURS = (0.5, 1.0, 2.0, 4.0)
BRUITS = (0.3, 1.0, 3.0)
#: Poids de l'incertitude dans le choix (« prévu + KAPPA × incertitude »), en écarts-types des notes.
KAPPA = 1.0


def essais_a_mise_egale(essais: Sequence[Mapping[str, Any]], strates: Sequence[str]) -> list[dict[str, Any]]:
    """Les essais avec leur note ramenée à une même taille de mise (``notes_a_echelle_egale``) : l'objectif du cerveau."""
    egales = A.notes_a_echelle_egale(essais, strates)
    return [{**essai, "note": note} for essai, note in zip(essais, egales, strict=True)]


def _finie(valeur: Any) -> bool:
    return isinstance(valeur, (int, float)) and not isinstance(valeur, bool) and math.isfinite(float(valeur))


class Substitut:
    """Processus gaussien des notes (résultat par trade) en fonction des réglages."""

    def __init__(self, domaines: Mapping[str, Sequence[Any]]) -> None:
        self.noms = list(domaines)
        self.domaines = {nom: list(domaine) for nom, domaine in domaines.items()}
        self._ordonnes = np.array([A._ordonne(self.domaines[nom]) and len(self.domaines[nom]) > 2 for nom in self.noms],
                                  dtype=bool)
        self.pret = False
        self.reglage: dict[str, float] = {}

    def vecteurs(self, liste: Sequence[Mapping[str, Any]]) -> np.ndarray:
        sortie = np.zeros((len(liste), len(self.noms)))
        for i, reglages in enumerate(liste):
            for j, nom in enumerate(self.noms):
                domaine, valeur = self.domaines[nom], reglages.get(nom)
                sortie[i, j] = domaine.index(valeur) / max(1, len(domaine) - 1) if valeur in domaine else 0.0
        return sortie

    def _distances(self, xa: np.ndarray, xb: np.ndarray) -> np.ndarray:
        total = np.zeros((len(xa), len(xb)))
        for j in range(len(self.noms)):                 # réglage par réglage : mémoire bornée (bassin × essais)
            ecart = xa[:, j][:, None] - xb[:, j][None, :]
            total += ecart * ecart if self._ordonnes[j] else (np.abs(ecart) > 1e-9)
        return total

    def ajuster(self, essais: Iterable[Mapping[str, Any]]) -> bool:
        """Apprend sur les essais notés ; faux (et rien d'appris) s'il y en a moins de ``NOTES_MIN``."""
        lus = [(e["parameters"], float(e["note"])) for e in essais
               if isinstance(e.get("parameters"), Mapping) and _finie(e.get("note"))]
        self.pret = False
        if len(lus) < NOTES_MIN:
            return False
        x = self.vecteurs([reglages for reglages, _note in lus])
        y = np.array([note for _reglages, note in lus])
        moyenne, echelle = float(y.mean()), float(y.std()) or 1.0
        yn = (y - moyenne) / echelle
        distances = self._distances(x, x)
        meilleur: tuple[float, float, float, np.ndarray, np.ndarray] | None = None
        for longueur in LONGUEURS:
            base = np.exp(-distances / (2.0 * longueur))
            for bruit in BRUITS:
                try:
                    triangle = np.linalg.cholesky(base + bruit * np.eye(len(y)))
                except np.linalg.LinAlgError:
                    continue
                alpha = np.linalg.solve(triangle.T, np.linalg.solve(triangle, yn))
                vraisemblance = float(-0.5 * yn @ alpha - np.log(np.diag(triangle)).sum())
                if meilleur is None or vraisemblance > meilleur[0]:
                    meilleur = (vraisemblance, longueur, bruit, triangle, alpha)
        if meilleur is None:
            return False
        vraisemblance, longueur, bruit, self._triangle, self._alpha = meilleur
        self._x, self._moyenne, self._echelle = x, moyenne, echelle
        self.reglage = {"notes": float(len(y)), "longueur": longueur, "bruit": bruit, "vraisemblance": round(vraisemblance, 3)}
        self.pret = True
        return True

    def _posterieur(self, liste: Sequence[Mapping[str, Any]]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        xt = self.vecteurs(liste)
        croise = np.exp(-self._distances(xt, self._x) / (2.0 * self.reglage["longueur"]))
        moyennes = croise @ self._alpha
        v = np.linalg.solve(self._triangle, croise.T)
        variances = np.clip(1.0 - (v * v).sum(axis=0), 0.0, None)
        return moyennes, variances, v, xt

    def prevoir(self, liste: Sequence[Mapping[str, Any]]) -> tuple[np.ndarray, np.ndarray]:
        """(notes prévues, incertitudes), dans l'unité des notes."""
        if not self.pret:
            raise RuntimeError("substitut non ajusté")
        if not liste:
            return np.zeros(0), np.zeros(0)
        moyennes, variances, _v, _x = self._posterieur(liste)
        return moyennes * self._echelle + self._moyenne, np.sqrt(variances) * self._echelle


def choisir_avec_le_substitut(candidats: Iterable[tuple[int, Mapping[str, Any]]], modele: Substitut, *, combien: int,
                              part_du_hasard: float, graine: int, deja_essayes: Iterable[str] = (),
                              kappa: float = KAPPA) -> list[dict[str, Any]]:
    """Même contrat que ``choisir_les_indices`` : ``combien`` points, jamais un réglage déjà essayé ni deux fois le même,
    dans l'ordre de la suite. La part « statistique » suit « prévu + kappa × incertitude », un point à la fois ; la part
    « hasard » est tirée parmi les autres."""
    vus = set(deja_essayes)
    bassin: list[tuple[int, Mapping[str, Any]]] = []
    for indice, reglages in candidats:
        cle = A.cle_des_reglages(reglages)
        if cle in vus:
            continue
        vus.add(cle)
        bassin.append((int(indice), reglages))
    combien = min(int(combien), len(bassin))
    if combien <= 0:
        return []
    au_hasard = min(combien, round(combien * float(part_du_hasard)))
    moyennes, variances, v, xt = modele._posterieur([reglages for _indice, reglages in bassin])
    bruit, longueur = modele.reglage["bruit"], modele.reglage["longueur"]
    pris: list[int] = []
    covariances = np.zeros((len(bassin), 0))
    for _ in range(combien - au_hasard):
        if pris:
            bloc = covariances[pris, :] + bruit * np.eye(len(pris))
            reduction = (covariances * np.linalg.solve(bloc, covariances.T).T).sum(axis=1)
            conditionnelles = np.clip(variances - reduction, 0.0, None)
        else:
            conditionnelles = variances
        score = moyennes + float(kappa) * np.sqrt(conditionnelles)
        score[pris] = -np.inf
        j = int(np.argmax(score))
        pris.append(j)
        colonne = np.exp(-modele._distances(xt, xt[j:j + 1])[:, 0] / (2.0 * longueur)) - v.T @ v[:, j]
        covariances = np.hstack([covariances, colonne[:, None]])
    restants = [k for k in range(len(bassin)) if k not in set(pris)]
    tires = random.Random(int(graine)).sample(restants, au_hasard) if au_hasard else []
    prevues = moyennes * modele._echelle + modele._moyenne
    ecarts = np.sqrt(variances) * modele._echelle
    choix = [{"indice": bassin[k][0], "note": round(float(prevues[k]), 4), "incertitude": round(float(ecarts[k]), 4),
              "source": "statistique"} for k in pris]
    choix += [{"indice": bassin[k][0], "note": round(float(prevues[k]), 4), "incertitude": round(float(ecarts[k]), 4),
               "source": "hasard"} for k in tires]
    return sorted(choix, key=lambda c: c["indice"])


__all__ = ["BRUITS", "KAPPA", "LONGUEURS", "NOTES_MIN", "Substitut", "choisir_avec_le_substitut", "essais_a_mise_egale"]
