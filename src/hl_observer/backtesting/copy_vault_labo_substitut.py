"""Modèle substitut du cerveau du labo : un processus gaussien sur les réglages (4/12/2026, n° 328). PAPER, pur.

Le modèle ne se règle que sur des paramètres complets, typés et présents dans le domaine. Les observations répétées
peuvent estimer le bruit, mais ne remplacent pas un support minimal de configurations distinctes. Toute erreur
numérique fait refuser l'ajustement ou la prédiction : l'appelant peut alors mesurer son repli additif.
"""
from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np

from hl_observer.backtesting import copy_vault_labo_apprenant as A

#: Sous ce seuil, le cerveau conserve son sélecteur additif.
NOTES_MIN = 30
#: Borne du noyau dense, dont la mémoire croît au carré et le calcul au cube.
NOTES_MAX = 384
#: Assez de points distincts pour apprendre une surface locale; les répétitions servent à estimer le bruit seulement.
CONFIGURATIONS_UNIQUES_MIN = 6
LONGUEURS = (0.5, 1.0, 2.0, 4.0)
BRUITS = (0.3, 1.0, 3.0)
#: Poids de l'incertitude dans le choix (prévision + KAPPA × incertitude).
KAPPA = 1.0


def essais_a_mise_egale(essais: Sequence[Mapping[str, Any]], strates: Sequence[str]) -> list[dict[str, Any]]:
    """Retourne les notes à mise égale sans modifier les lignes source."""
    egales = A.notes_a_echelle_egale(essais, strates)
    return [{**essai, "note": note} for essai, note in zip(essais, egales, strict=True)]


def _finie(valeur: Any) -> bool:
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return False
    try:
        return math.isfinite(float(valeur))
    except (OverflowError, TypeError, ValueError):
        return False


def _meme_valeur_de_domaine(valeur: Any, option: Any) -> bool:
    """Comparaison sans l'équivalence Python bool/int; les int et float numériques restent compatibles."""
    if isinstance(option, bool):
        return isinstance(valeur, bool) and valeur is option
    if isinstance(option, (int, float)) and not isinstance(option, bool):
        if not _finie(valeur):
            return False
        try:
            return float(valeur) == float(option)
        except (OverflowError, TypeError, ValueError):
            return False
    return type(valeur) is type(option) and valeur == option


class Substitut:
    """Processus gaussien des notes (résultat par trade) en fonction des réglages."""

    def __init__(self, domaines: Mapping[str, Sequence[Any]]) -> None:
        if not isinstance(domaines, Mapping) or not domaines:
            raise ValueError("le domaine de réglages doit être un mapping non vide")
        self.noms = list(domaines)
        self.domaines = {nom: list(domaine) for nom, domaine in domaines.items()}
        if any(not isinstance(nom, str) or not nom or not domaine for nom, domaine in self.domaines.items()):
            raise ValueError("chaque axe doit avoir un nom et un domaine non vide")
        self._ordonnes = np.array([A._ordonne(self.domaines[nom]) and len(self.domaines[nom]) > 2
                                   for nom in self.noms], dtype=bool)
        self.pret = False
        self.motif_refus: str | None = None
        self.rejets: dict[str, int] = {}
        self.support: dict[str, Any] = {"notes_valides": 0, "reglages_projetes_uniques": 0,
                                        "repetitions": 0, "axes_actifs": 0,
                                        "niveaux_distincts_par_axe": {}}
        self.reglage: dict[str, float] = {}

    def _index_valeur(self, nom: str, valeur: Any) -> int | None:
        for i, option in enumerate(self.domaines[nom]):
            if _meme_valeur_de_domaine(valeur, option):
                return i
        return None

    def _valider_reglages(self, reglages: Any) -> str | None:
        if not isinstance(reglages, Mapping):
            return "PARAMETRES_ABSENTS"
        for nom in self.noms:
            if nom not in reglages:
                return f"AXE_ABSENT:{nom}"
            if self._index_valeur(nom, reglages[nom]) is None:
                if isinstance(reglages[nom], bool) and any(
                        isinstance(option, (int, float)) and not isinstance(option, bool)
                        for option in self.domaines[nom]):
                    return f"TYPE_INVALIDE:{nom}"
                return f"VALEUR_HORS_DOMAINE:{nom}"
        return None

    def vecteurs(self, liste: Sequence[Mapping[str, Any]]) -> np.ndarray:
        """Projection des réglages validés; aucune valeur invalide n'est rabattue sur le premier niveau."""
        sortie = np.empty((len(liste), len(self.noms)), dtype=float)
        for i, reglages in enumerate(liste):
            motif = self._valider_reglages(reglages)
            if motif is not None:
                raise ValueError(f"réglage non projetable: {motif}")
            for j, nom in enumerate(self.noms):
                index = self._index_valeur(nom, reglages[nom])
                assert index is not None  # établi par _valider_reglages
                sortie[i, j] = index / max(1, len(self.domaines[nom]) - 1)
        return sortie

    def _distances(self, xa: np.ndarray, xb: np.ndarray) -> np.ndarray:
        total = np.zeros((len(xa), len(xb)), dtype=float)
        for j in range(len(self.noms)):
            ecart = xa[:, j][:, None] - xb[:, j][None, :]
            total += ecart * ecart if self._ordonnes[j] else (np.abs(ecart) > 1e-9)
        return total

    def _nettoyer_modele(self) -> None:
        for nom in ("_triangle", "_alpha", "_x", "_moyenne", "_echelle"):
            if hasattr(self, nom):
                delattr(self, nom)
        self.pret = False
        self.reglage = {}

    def _refuser(self, motif: str) -> None:
        self._nettoyer_modele()
        self.motif_refus = motif

    def ajuster(self, essais: Iterable[Mapping[str, Any]]) -> bool:
        """Ajuste le modèle si notes et diversité projetée sont suffisantes; sinon refuse sans garder d'ancien fit."""
        self._nettoyer_modele()
        self.motif_refus = None
        self.support = {"notes_valides": 0, "reglages_projetes_uniques": 0,
                        "repetitions": 0, "axes_actifs": 0, "niveaux_distincts_par_axe": {}}
        rejets: Counter[str] = Counter()
        lus: list[tuple[Mapping[str, Any], float]] = []
        for essai in essais:
            if not isinstance(essai, Mapping):
                rejets["ESSAI_INVALIDE"] += 1
                continue
            reglages = essai.get("parameters")
            motif = self._valider_reglages(reglages)
            if motif is not None:
                rejets[motif] += 1
                continue
            note = essai.get("note")
            if not _finie(note):
                rejets["NOTE_ABSENTE_OU_NON_FINIE"] += 1
                continue
            lus.append((reglages, float(note)))
        self.rejets = dict(sorted(rejets.items()))
        self.support["notes_valides"] = len(lus)
        if len(lus) < NOTES_MIN:
            self._refuser("NOTES_VALIDES_INSUFFISANTES")
            return False

        # Les observations restent dans le journal. Le modèle dense utilise un
        # échantillon temporel déterministe, réparti sur tout le préfixe reçu.
        total_disponible = len(lus)
        if total_disponible > NOTES_MAX:
            indices = [i * (total_disponible - 1) // (NOTES_MAX - 1) for i in range(NOTES_MAX)]
            lus = [lus[i] for i in indices]
        self.support["notes_utilisees"] = len(lus)
        self.support["notes_disponibles"] = total_disponible
        self.support["echantillonnage"] = "TEMPOREL_REGULIER" if total_disponible > NOTES_MAX else "COMPLET"

        x = self.vecteurs([reglages for reglages, _ in lus])
        uniques = {tuple(float(v) for v in ligne) for ligne in x}
        actifs = sum(bool(np.any(x[:, i] != x[0, i])) for i in range(x.shape[1]))
        niveaux = {nom: len(set(x[:, i].tolist())) for i, nom in enumerate(self.noms)}
        axes_possibles = sum(len(self.domaines[nom]) > 1 for nom in self.noms)
        axes_min = min(2, axes_possibles)
        self.support.update({"reglages_projetes_uniques": len(uniques), "repetitions": len(lus) - len(uniques),
                             "axes_actifs": actifs, "niveaux_distincts_par_axe": niveaux})
        if len(uniques) < CONFIGURATIONS_UNIQUES_MIN or actifs < axes_min:
            self._refuser("DIVERSITE_PROJETEE_INSUFFISANTE")
            return False

        y = np.asarray([note for _, note in lus], dtype=float)
        try:
            with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
                echelle_brute = float(np.max(np.abs(y)))
                if not math.isfinite(echelle_brute):
                    raise FloatingPointError("échelle des notes non finie")
                y_reduit = y / echelle_brute if echelle_brute else np.zeros_like(y)
                moyenne_reduite = float(np.mean(y_reduit))
                centre = y_reduit - moyenne_reduite
                dispersion_reduite = float(np.sqrt(np.mean(centre * centre)))
                normalisateur = dispersion_reduite if dispersion_reduite > 0 else 1.0
                yn = centre / normalisateur
                moyenne = echelle_brute * moyenne_reduite
                echelle = echelle_brute * dispersion_reduite
                if not np.isfinite(yn).all() or not math.isfinite(moyenne) or not math.isfinite(echelle):
                    raise FloatingPointError("normalisation des notes non finie")

                distances = self._distances(x, x)
                if not np.isfinite(distances).all():
                    raise FloatingPointError("distances non finies")
                meilleur: tuple[float, float, float, np.ndarray, np.ndarray] | None = None
                for longueur in LONGUEURS:
                    base = np.exp(-distances / (2.0 * longueur))
                    for bruit in BRUITS:
                        try:
                            triangle = np.linalg.cholesky(base + bruit * np.eye(len(y)))
                            alpha = np.linalg.solve(triangle.T, np.linalg.solve(triangle, yn))
                            diag = np.diag(triangle)
                            vraisemblance = float(-0.5 * (yn @ alpha) - np.log(diag).sum())
                        except np.linalg.LinAlgError:
                            continue
                        if (not np.isfinite(triangle).all() or not np.isfinite(alpha).all()
                                or not np.isfinite(diag).all() or np.any(diag <= 0)
                                or not math.isfinite(vraisemblance)):
                            continue
                        if meilleur is None or vraisemblance > meilleur[0]:
                            meilleur = (vraisemblance, longueur, bruit, triangle, alpha)
                if meilleur is None:
                    self._refuser("AJUSTEMENT_NUMERIQUE_NON_FINI")
                    return False
                vraisemblance, longueur, bruit, triangle, alpha = meilleur
                self._triangle, self._alpha, self._x = triangle, alpha, x
                self._moyenne, self._echelle = moyenne, echelle
                self.reglage = {"notes": float(len(y)), "notes_disponibles": float(total_disponible),
                                "longueur": longueur, "bruit": bruit,
                                "vraisemblance": round(vraisemblance, 3),
                                "configurations_uniques": float(len(uniques)), "axes_actifs": float(actifs)}
                self.motif_refus = None
                self.pret = True
                return True
        except (FloatingPointError, OverflowError, ValueError):
            self._refuser("AJUSTEMENT_NUMERIQUE_NON_FINI")
            return False

    def _posterieur(self, liste: Sequence[Mapping[str, Any]]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        if not self.pret:
            raise RuntimeError("substitut non ajusté")
        xt = self.vecteurs(liste)
        try:
            with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
                croise = np.exp(-self._distances(xt, self._x) / (2.0 * self.reglage["longueur"]))
                moyennes = croise @ self._alpha
                v = np.linalg.solve(self._triangle, croise.T)
                variances = np.clip(1.0 - (v * v).sum(axis=0), 0.0, None)
                if not all(np.isfinite(arr).all() for arr in (croise, moyennes, v, variances, xt)):
                    raise FloatingPointError("posterior non fini")
                return moyennes, variances, v, xt
        except (FloatingPointError, OverflowError, np.linalg.LinAlgError) as exc:
            self._refuser("PREDICTION_NUMERIQUE_NON_FINIE")
            raise ValueError("prédiction du substitut refusée: résultat numérique non fini") from exc

    def prevoir(self, liste: Sequence[Mapping[str, Any]]) -> tuple[np.ndarray, np.ndarray]:
        """Retourne prévisions et incertitudes finies; tout défaut invalide le modèle et force le repli appelant."""
        if not self.pret:
            raise RuntimeError("substitut non ajusté")
        if not liste:
            return np.zeros(0), np.zeros(0)
        moyennes, variances, _v, _x = self._posterieur(liste)
        try:
            with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
                prevues = moyennes * self._echelle + self._moyenne
                ecarts = np.sqrt(variances) * self._echelle
                if not np.isfinite(prevues).all() or not np.isfinite(ecarts).all():
                    raise FloatingPointError("prévision non finie")
                return prevues, ecarts
        except (FloatingPointError, OverflowError) as exc:
            self._refuser("PREDICTION_NUMERIQUE_NON_FINIE")
            raise ValueError("prédiction du substitut refusée: résultat numérique non fini") from exc


def _amelioration_attendue(mu: np.ndarray, sigma: np.ndarray, seuil: float) -> np.ndarray:
    """E[max(X - seuil, 0)] pour un posterior gaussien, y compris sigma nul."""
    marge = mu - seuil
    resultats = np.maximum(marge, 0.0)
    incertains = sigma > 1e-12
    s = sigma[incertains]
    delta = marge[incertains]
    # En dehors de douze ecarts-types, les queues sont sous la precision utile.
    with np.errstate(over="ignore", under="ignore"):
        z = np.clip(delta / s, -12.0, 12.0)
        cdf = np.fromiter((0.5 * math.erfc(-float(x) / math.sqrt(2.0)) for x in z),
                          dtype=float, count=len(z))
        densite = np.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)
        resultats[incertains] = np.maximum(delta * cdf + s * densite, 0.0)
    return resultats


def choisir_avec_le_substitut(candidats: Iterable[tuple[int, Mapping[str, Any]]], modele: Substitut, *, combien: int,
                              part_du_hasard: float, graine: int, deja_essayes: Iterable[str] = (),
                              kappa: float = KAPPA, seuil_ei_pb: float | None = None) -> list[dict[str, Any]]:
    """Sélection déterministe, avec validation stricte des points projetés et sans doublon de réglage."""
    vus = set(deja_essayes)
    bassin: list[tuple[int, Mapping[str, Any]]] = []
    for indice, reglages in candidats:
        motif = modele._valider_reglages(reglages)
        if motif is not None:
            continue
        cle = A.cle_des_reglages(reglages)
        if cle in vus:
            continue
        vus.add(cle)
        bassin.append((int(indice), reglages))
    combien = min(int(combien), len(bassin))
    if combien <= 0:
        return []
    if not modele.pret:
        raise RuntimeError("sélection avec substitut refusée: modèle non ajusté")
    au_hasard = min(combien, round(combien * float(part_du_hasard)))
    moyennes, variances, v, xt = modele._posterieur([reglages for _indice, reglages in bassin])
    bruit, longueur = modele.reglage["bruit"], modele.reglage["longueur"]
    if seuil_ei_pb is not None and not _finie(seuil_ei_pb):
        raise ValueError("seuil d'acquisition non fini")
    seuil = (float(seuil_ei_pb) - modele._moyenne) / modele._echelle if seuil_ei_pb is not None else None
    pris: list[int] = []
    covariances = np.zeros((len(bassin), 0))
    for _ in range(combien - au_hasard):
        if pris:
            bloc = covariances[pris, :] + bruit * np.eye(len(pris))
            reduction = (covariances * np.linalg.solve(bloc, covariances.T).T).sum(axis=1)
            conditionnelles = np.clip(variances - reduction, 0.0, None)
        else:
            conditionnelles = variances
        sigma = np.sqrt(conditionnelles)
        # Garde une faible part de recherche d'information lorsque le meilleur gain predit stagne.
        score = (moyennes + float(kappa) * sigma if seuil is None else
                 _amelioration_attendue(moyennes, sigma, seuil) + 0.15 * sigma)
        score[pris] = -np.inf
        j = int(np.argmax(score))
        pris.append(j)
        colonne = np.exp(-modele._distances(xt, xt[j:j + 1])[:, 0] / (2.0 * longueur)) - v.T @ v[:, j]
        covariances = np.hstack([covariances, colonne[:, None]])
    restants = [k for k in range(len(bassin)) if k not in set(pris)]
    tires = random.Random(int(graine)).sample(restants, au_hasard) if au_hasard else []
    prevues = moyennes * modele._echelle + modele._moyenne
    ecarts = np.sqrt(variances) * modele._echelle
    if not np.isfinite(prevues).all() or not np.isfinite(ecarts).all():
        modele._refuser("PREDICTION_NUMERIQUE_NON_FINIE")
        raise ValueError("sélection du substitut refusée: résultat numérique non fini")
    choix = [{"indice": bassin[k][0], "note": round(float(prevues[k]), 4), "incertitude": round(float(ecarts[k]), 4),
              "source": "statistique"} for k in pris]
    choix += [{"indice": bassin[k][0], "note": round(float(prevues[k]), 4), "incertitude": round(float(ecarts[k]), 4),
               "source": "hasard"} for k in tires]
    return sorted(choix, key=lambda c: c["indice"])


__all__ = ["BRUITS", "CONFIGURATIONS_UNIQUES_MIN", "KAPPA", "LONGUEURS", "NOTES_MIN", "Substitut",
           "choisir_avec_le_substitut", "essais_a_mise_egale"]
