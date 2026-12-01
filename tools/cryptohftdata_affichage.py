r"""Affichage commun des outils CryptoHFTData (1/12/2026) : ligne de progression vivante, temps restant lisible.

Sorti de ``telecharger_cryptohftdata_max.py`` pour que le compacteur montre la meme ligne (regle #13 du depot : pas
de fichier de plus de 800 lignes). Remarque de Florent le 1/12 : « on ne sait pas ce qu'il se passe, pas d'ETA ».
"""
from __future__ import annotations

import json
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from cryptohftdata_reseau import Regulateur


def duree_lisible(secondes: float | None) -> str:
    """« 45 s », « 12 min », « 3 h 05 », « 2 j 4 h » ; « ? » tant qu'on ne peut pas estimer."""
    if secondes is None or secondes != secondes or secondes < 0:
        return "?"
    s = int(secondes)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min"
    if s < 86400:
        return f"{s // 3600} h {s % 3600 // 60:02d}"
    return f"{s // 86400} j {s % 86400 // 3600} h"


def barre(fraction: float, largeur: int = 24) -> str:
    plein = int(max(0.0, min(1.0, fraction)) * largeur)
    return "[" + "#" * plein + "-" * (largeur - plein) + "]"


def nombre(n: int) -> str:
    return f"{n:,}".replace(",", " ")


class Progression:
    """Suivi d'une etape : fait / total, debit glissant (2 dernieres minutes), temps restant, ligne vivante.

    Dans une console, la ligne se met a jour sur place chaque seconde (meme pendant une pause du site, ``demarrer``),
    sans jamais depasser la largeur de la fenetre (1/12 : la 1re version debordait et l'ecran defilait) ; sinon une
    ligne toutes les 15 s. L'etat est aussi ecrit dans ``ETAT_TELECHARGEMENT.json`` (lisible sans voir la fenetre)."""

    def __init__(self, etape: str, total: int, unite: str, *, etat: Path | None = None, disque: Path | None = None,
                 horloge: Callable[[], float] = time.time, sortie=None, en_direct: bool | None = None,
                 regulateur: Regulateur | None = None) -> None:
        self.etape, self.total, self.unite, self.etat, self.disque = etape, max(0, int(total)), unite, etat, disque
        self.horloge, self.sortie, self.regulateur = horloge, (sortie or sys.stdout), regulateur
        self.en_direct = (self.sortie.isatty() if hasattr(self.sortie, "isatty") else False) if en_direct is None else en_direct
        self.fait = self.octets = self.absents = self.erreurs = 0
        self.debut = self.horloge()
        self.points: list[tuple[float, int]] = [(self.debut, 0)]
        self.dernier_affichage = 0.0
        self.detail = ""
        self._verrou = threading.RLock()
        self._arret = threading.Event()
        self._veille: threading.Thread | None = None

    def demarrer(self) -> Progression:
        """Affiche tout de suite, puis rafraichit seul (chaque seconde en console, 15 s sinon) : jamais d'ecran muet."""
        self.montrer()
        if self._veille is None:
            periode = 1.0 if self.en_direct else 15.0

            def veiller() -> None:
                while not self._arret.wait(periode):
                    self.montrer()

            self._veille = threading.Thread(target=veiller, daemon=True, name="affichage")
            self._veille.start()
        return self

    def avancer(self, n: int = 1, *, octets: int = 0, absent: bool = False, erreur: bool = False, detail: str | None = None) -> None:
        with self._verrou:
            self.fait += n
            self.octets += octets
            self.absents += int(absent)
            self.erreurs += int(erreur)
            if detail is not None:
                self.detail = detail
            maintenant = self.horloge()
            self.points.append((maintenant, self.fait))
            while len(self.points) > 2 and maintenant - self.points[0][0] > 120:
                self.points.pop(0)
            if maintenant - self.dernier_affichage >= (1.0 if self.en_direct else 15.0):
                self.montrer()

    def debit(self) -> float | None:
        (t0, f0), (t1, f1) = self.points[0], self.points[-1]
        return (f1 - f0) / (t1 - t0) if t1 - t0 >= 3 and f1 > f0 else None

    def restant_s(self) -> float | None:
        d = self.debit()
        return max(0.0, self.total - self.fait) / d if d and self.total else None

    def ligne(self) -> str:
        """Le plus important d'abord (si la fenetre est etroite, c'est la fin qui est coupee) : etape, barre, %, pause
        eventuelle, temps restant, compte, erreurs, ce qui passe, volume, debit, parallelisme, disque libre."""
        frac = self.fait / self.total if self.total else 0.0
        reste = self.restant_s()
        morceaux = [f"{self.etape} {barre(frac, 20)} {100 * frac:5.1f} %"]
        r = self.regulateur.etat() if self.regulateur is not None else None
        if r and r["pause_s"] > 0:
            morceaux.append(f"PAUSE {r['pause_s']:.0f} s : {r['raison']}")
        morceaux.append(f"reste ~ {duree_lisible(reste)}" if reste is not None else "reste : en calcul")
        morceaux.append(f"{nombre(self.fait)}/{nombre(self.total)} {self.unite}")
        if self.erreurs:
            morceaux.append(f"{self.erreurs} en erreur")
        if self.detail:
            morceaux.append(self.detail)
        if self.octets:
            morceaux.append(f"{self.octets / 1e9:.2f} Go")
        d = self.debit()
        if d:
            morceaux.append(f"{d:.1f}/s")
        if r:
            morceaux.append(f"{r['limite']} en parallele")
        if self.disque is not None:
            try:
                morceaux.append(f"disque libre {shutil.disk_usage(self.disque).free / 1e9:.0f} Go")
            except OSError:
                pass
        return " | ".join(morceaux)

    def _largeur(self) -> int:
        return max(40, shutil.get_terminal_size((120, 30)).columns - 1)

    def montrer(self, *, fin: bool = False) -> None:
        with self._verrou:
            self.dernier_affichage = self.horloge()
            texte = self.ligne()
            if self.en_direct:
                largeur = self._largeur()
                self.sortie.write("\r" + texte[:largeur].ljust(largeur) + ("\n" if fin else ""))
            else:
                self.sortie.write(texte + "\n")
            self.sortie.flush()
            if self.etat is not None:
                try:
                    self.etat.write_bytes(json.dumps({
                        "etape": self.etape, "fait": self.fait, "total": self.total, "unite": self.unite,
                        "pourcentage": round(100 * self.fait / self.total, 2) if self.total else None,
                        "octets": self.octets, "debit_par_s": self.debit(), "reste_s": self.restant_s(),
                        "reste_lisible": duree_lisible(self.restant_s()), "erreurs": self.erreurs, "detail": self.detail,
                        "reseau": self.regulateur.etat() if self.regulateur is not None else None,
                        "mis_a_jour": self.horloge()}, ensure_ascii=False, indent=1).encode("utf-8"))
                except OSError:
                    pass

    def annoncer(self, texte: str) -> None:
        """Une ligne permanente (debut d'un type...) au-dessus de la ligne vivante."""
        with self._verrou:
            if self.en_direct:
                self.sortie.write("\r" + " " * self._largeur() + "\r")
            self.sortie.write(texte + "\n")
            self.sortie.flush()
            self.montrer()

    def terminer(self) -> None:
        self._arret.set()
        if self._veille is not None:
            self._veille.join(timeout=5)
        self.montrer(fin=True)
