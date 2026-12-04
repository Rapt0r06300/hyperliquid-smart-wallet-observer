"""Estimation honnête du temps restant d'un passage du Certificateur (4/12/2026, n° 294).

Défaut mesuré (2/12) : « reste ~38 min » affiché pour ~3 jours de travail. Les fichiers déjà certifiés et inchangés
sont passés en un instant ; leurs octets comptaient pourtant comme du travail fait, et la vitesse apparente était
gonflée d'un facteur ~100. Ici :
  * avant la boucle, chaque fichier est classé « probablement sauté » (taille et date égales au registre des sources)
    ou « à travailler » — sans rien lire ;
  * la vitesse de chaque sorte se mesure sur les fichiers FINIS (temps entre deux débuts de fichier) ;
  * le reste = octets à travailler restants / vitesse du travail + octets à sauter restants / vitesse des sauts ;
  * tant qu'aucun fichier à travailler n'est fini, AUCUN chiffre (``None``) : jamais une estimation inventée.
Affichage seulement : rien ici ne décide de ce qui est scellé.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping


class EstimateurReste:
    def __init__(self, tailles: Mapping[str, int], *, probablement_sautes: Iterable[str]) -> None:
        self._tailles = {str(k): max(0, int(v)) for k, v in tailles.items()}
        self._sautes = {str(k) for k in probablement_sautes}
        self._prevu = {"saut": 0, "travail": 0}
        for cle, taille in self._tailles.items():
            self._prevu[self._sorte(cle)] += taille
        self._fait = {"saut": 0, "travail": 0}
        self._duree = {"saut": 0.0, "travail": 0.0}
        self._en_cours: tuple[str, float] | None = None

    def _sorte(self, cle: str) -> str:
        return "saut" if cle in self._sautes else "travail"

    def _clore(self, ecoule_s: float) -> None:
        if self._en_cours is None:
            return
        cle, debut = self._en_cours
        if cle in self._tailles:
            sorte = self._sorte(cle)
            self._fait[sorte] += self._tailles[cle]
            self._duree[sorte] += max(0.0, float(ecoule_s) - debut)
        self._en_cours = None

    def fichier_commence(self, cle: str, *, ecoule_s: float) -> None:
        """Le fichier précédent est fini ; ``cle`` commence à ``ecoule_s`` secondes du début du passage."""
        self._clore(ecoule_s)
        self._en_cours = (str(cle), float(ecoule_s))

    def termine(self, *, ecoule_s: float) -> None:
        self._clore(ecoule_s)

    def reste_s(self, *, ecoule_s: float) -> float | None:
        """Secondes restantes estimées ; ``None`` tant que la vitesse du vrai travail n'est pas mesurée."""
        del ecoule_s
        reste = 0.0
        for sorte in ("travail", "saut"):
            a_faire = max(0, self._prevu[sorte] - self._fait[sorte])
            if not a_faire:
                continue
            if self._fait[sorte] <= 0 or self._duree[sorte] <= 0.0:
                if sorte == "travail":
                    return None
                continue                      # sauts pas encore mesurés : quasi instantanés, comptés pour rien
            reste += a_faire * self._duree[sorte] / self._fait[sorte]
        return reste


__all__ = ["EstimateurReste"]
