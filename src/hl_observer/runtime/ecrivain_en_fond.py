"""Écrivain en fond : sort les petites écritures de fichiers du fil principal d'un collecteur.

13/12/2026. Mesure sur le collecteur BBO vivant (piles du fil principal relevées en lecture seule, 00:54-00:57) :
le lead-lag fantôme ouvrait, écrivait et fermait ses fichiers (journal de décisions, état, statut) directement dans
la boucle asyncio. Disque saturé : une seule ouverture du journal a tenu le fil principal 20 s d'affilée ; toute la
collecte s'arrêtait et la file brute débordait (30 à 54 % des lignes jetées par minute).

Contrat :
* UN seul fil, dans l'ordre de soumission ; l'appelant ne touche jamais le disque ;
* AJOUTS (journal) : jamais perdus tant que la file a de la place ; au-delà, refusés et COMPTÉS (`ajouts_perdus`),
  jamais en silence ; des ajouts consécutifs au même fichier partent en une seule écriture ;
* INSTANTANÉS (état, statut : fichier entier remplacé atomiquement) : seul le DERNIER compte ; il est écrit à la
  place de la DERNIÈRE soumission, donc après tous les ajouts soumis avant lui ; les plus anciens encore en file
  sont fusionnés (`instantanes_fusionnes`) ; le dernier est toujours écrit, même file pleine ;
* une erreur d'écriture est comptée (`erreurs`, `derniere_erreur`), rappelée à qui l'a demandé, et ne tue pas le fil.

Lecture seule vis-à-vis des marchés : aucun réseau, aucun ordre.
"""
from __future__ import annotations

import os
import threading
from collections import Counter, deque
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

#: Ajouts consécutifs au même fichier regroupés en une écriture (borne la taille d'un regroupement).
REGROUPEMENT_MAX = 10_000

Rappel = Callable[[BaseException | None], None]


class EcrivainEnFond:
    """File ordonnée d'écritures, vidée par un fil démon unique (démarré à la première soumission)."""

    def __init__(self, *, capacite: int = 50_000, nom: str = "ecrivain-en-fond") -> None:
        self.capacite = max(1, int(capacite))
        self.nom = nom
        self._cond = threading.Condition(threading.Lock())
        self._file: deque[tuple[str, Path, str]] = deque()
        self._instantanes: dict[Path, tuple[str, Rappel | None]] = {}
        self._en_file: Counter[Path] = Counter()
        self._dossiers_faits: set[Path] = set()
        self._occupe = False
        self._arret = False
        self._fil: threading.Thread | None = None
        self._compteurs = {"ajouts_ecrits": 0, "ajouts_perdus": 0, "instantanes_ecrits": 0,
                           "instantanes_fusionnes": 0, "erreurs": 0}
        self._derniere_erreur = ""

    # ------------------------------------------------------------------ côté appelant (jamais de disque)

    def ajouter(self, chemin: str | Path, texte: str) -> bool:
        """Ajoute `texte` à la fin de `chemin`. Faux (et compté) si la file est pleine."""
        with self._cond:
            if len(self._file) >= self.capacite:
                self._compteurs["ajouts_perdus"] += 1
                return False
            self._file.append(("A", Path(chemin), texte))
            self._demarrer()
            self._cond.notify_all()
        return True

    def instantane(self, chemin: str | Path, texte: str, *, rappel: Rappel | None = None) -> None:
        """Remplace atomiquement `chemin` par `texte` ; seul le dernier instantané d'un fichier est écrit."""
        cible = Path(chemin)
        with self._cond:
            self._instantanes[cible] = (texte, rappel)
            if self._en_file[cible] > 0 and (len(self._file) >= self.capacite
                                             or self._file[-1][:2] == ("I", cible)):
                return              # une soumission déjà en file (la dernière, ou file pleine) écrira ce texte
            self._file.append(("I", cible, ""))
            self._en_file[cible] += 1
            self._demarrer()
            self._cond.notify_all()

    def vider(self, delai_s: float = 30.0) -> bool:
        """Attend que tout ce qui a été soumis soit écrit. Vrai si c'est le cas avant `delai_s`."""
        with self._cond:
            return self._cond.wait_for(lambda: not self._file and not self._occupe, timeout=delai_s)

    def fermer(self, delai_s: float = 30.0) -> bool:
        """Écrit ce qui reste puis arrête le fil. Vrai si tout a été écrit."""
        vide = self.vider(delai_s)
        with self._cond:
            self._arret = True
            self._cond.notify_all()
            fil = self._fil
        if fil is not None:
            fil.join(timeout=max(0.1, delai_s))
        return vide

    def etat(self) -> dict[str, Any]:
        with self._cond:
            return {**self._compteurs, "en_attente": len(self._file), "capacite": self.capacite,
                    "derniere_erreur": self._derniere_erreur}

    # ------------------------------------------------------------------ côté fil d'écriture

    def _demarrer(self) -> None:
        if self._fil is None or not self._fil.is_alive():
            self._arret = False
            self._fil = threading.Thread(target=self._boucle, name=self.nom, daemon=True)
            self._fil.start()

    def _prendre(self) -> tuple[str, Path, str, Rappel | None, int] | None:
        """Sous le verrou : la prochaine écriture (ajouts consécutifs regroupés), ou None si arrêt demandé."""
        while not self._file:
            if self._arret:
                return None
            self._cond.wait()
        genre, chemin, texte = self._file.popleft()
        if genre == "A":
            # Les ajouts suivants au même fichier partent avec celui-ci, même si des instantanés sont intercalés
            # (journal, état, statut alternent) : les instantanés gardent leur place, l'ordre du journal est intact.
            morceaux, gardes, vus = [texte], [], 0
            while self._file and vus < REGROUPEMENT_MAX:
                g, c, x = self._file[0]
                if g == "A" and c == chemin:
                    morceaux.append(x)
                elif g == "I":
                    gardes.append(self._file[0])
                else:
                    break
                self._file.popleft()
                vus += 1
            self._file.extendleft(reversed(gardes))
            return "A", chemin, "".join(morceaux), None, len(morceaux)
        self._en_file[chemin] -= 1
        if self._en_file[chemin] > 0:          # une soumission plus récente est encore en file
            self._compteurs["instantanes_fusionnes"] += 1
            return "-", chemin, "", None, 0
        del self._en_file[chemin]
        texte, rappel = self._instantanes.pop(chemin)
        return "I", chemin, texte, rappel, 1

    def _boucle(self) -> None:
        while True:
            with self._cond:
                travail = self._prendre()
                if travail is None:
                    self._cond.notify_all()
                    return
                self._occupe = True
            genre, chemin, texte, rappel, n = travail
            erreur: BaseException | None = None
            if genre != "-":
                try:
                    if genre == "A":
                        self._ecrire_ajout(chemin, texte)
                    else:
                        self._ecrire_instantane(chemin, texte)
                except Exception as exc:        # noqa: BLE001 - une écriture ratée ne tue jamais le fil
                    erreur = exc
            with self._cond:
                if erreur is not None:
                    self._compteurs["erreurs"] += 1
                    self._derniere_erreur = f"{type(erreur).__name__}: {chemin.name}"[:200]
                elif genre == "A":
                    self._compteurs["ajouts_ecrits"] += n
                elif genre == "I":
                    self._compteurs["instantanes_ecrits"] += 1
                self._occupe = False
                self._cond.notify_all()
            if rappel is not None:
                with suppress(Exception):
                    rappel(erreur)

    def _dossier(self, chemin: Path) -> None:
        parent = chemin.parent
        if parent not in self._dossiers_faits:
            parent.mkdir(parents=True, exist_ok=True)
            self._dossiers_faits.add(parent)

    def _ecrire_ajout(self, chemin: Path, texte: str) -> None:
        self._dossier(chemin)
        try:
            flux = chemin.open("a", encoding="utf-8")       # même mode texte que l'écriture d'avant
        except FileNotFoundError:                         # dossier retiré entre-temps : on le refait une fois
            self._dossiers_faits.discard(chemin.parent)
            self._dossier(chemin)
            flux = chemin.open("a", encoding="utf-8")
        with flux:
            flux.write(texte)

    def _ecrire_instantane(self, chemin: Path, texte: str) -> None:
        self._dossier(chemin)
        if not chemin.parent.is_dir():                    # dossier retiré entre-temps : on le refait une fois
            self._dossiers_faits.discard(chemin.parent)
            self._dossier(chemin)
        temporaire = chemin.with_suffix(chemin.suffix + ".tmp")
        try:
            temporaire.write_text(texte, encoding="utf-8")
            os.replace(temporaire, chemin)
        except OSError:
            with suppress(OSError):
                temporaire.unlink(missing_ok=True)
            raise
