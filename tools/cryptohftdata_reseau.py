r"""Reseau CryptoHFTData (1/12/2026) : lecture d'un fichier horaire, regulation du parallelisme, erreurs.

Sorti de ``telecharger_cryptohftdata_max.py`` (regle #13 du depot : pas de fichier de plus de 800 lignes). Voir la
docstring de ce dernier pour la cause de l'arret du 30/11 (jeton recopie vers le stockage R2 : HTTP 400) et les mesures.
SOURCE EXTERNE, lecture seule : aucune ecriture ailleurs que dans le journal d'erreurs fourni par l'appelant.
"""
from __future__ import annotations

import collections
import datetime as dt
import email.utils
import json
import re
import threading
import time
from pathlib import Path
from typing import Callable

import requests

import collecter_cryptohftdata as C
from collecter_binance_funding import Refus

#: 1/12 : a 96 en parallele le site repondait toujours en ~1,0 s (89 fichiers/s, 0 erreur) : plafond releve a 160 ;
#: le regulateur freine seul si le site ralentit ou sature.
PARALLELE_DEPART, PARALLELE_MAX = 16, 160


class ErreurFichier(RuntimeError):
    """Un fichier n'a pas pu etre lu apres plusieurs essais (erreur passagere du site) : consigne, n'arrete rien."""


#: 30/11/2026 : la 1re version arretait TOUT le telechargement a la moindre erreur HTTP autre que 404. Seuls ces codes,
#: renvoyes par l'API, sont de vrais refus ; 401 = jeton expire, renouvele une fois.
REFUS_DEFINITIFS = {401, 403, 418}
#: resultats qui signalent un site sature : on ralentit tout le monde
SATURATION = {"429": "le site demande de ralentir (HTTP 429)", "5xx": "le site peine (erreur serveur)",
              "delai": "le site ne repond pas assez vite", "coupure": "connexion coupee"}


def _code_http(exc: Exception) -> int | None:
    m = re.search(r"HTTP (\d+)", str(exc))
    return int(m.group(1)) if m else None


def _est_un_delai(exc: BaseException) -> bool:
    return isinstance(exc, (TimeoutError, requests.Timeout)) or "timed out" in str(exc).lower()


def _entier(valeur) -> int | None:
    try:
        return int(float(valeur))
    except (TypeError, ValueError):
        return None


def _secondes(valeur) -> float | None:
    """En-tete Retry-After / RateLimit-Reset : un nombre de secondes ou une date HTTP."""
    if valeur is None:
        return None
    try:
        return max(0.0, float(valeur))
    except ValueError:
        pass
    try:
        return max(0.0, (email.utils.parsedate_to_datetime(str(valeur)) - dt.datetime.now(dt.UTC)).total_seconds())
    except (TypeError, ValueError, IndexError):
        return None


class Regulateur:
    """Nombre de requetes en parallele et pauses communes, ajustes tout seuls (a la maniere de TCP) :

    * depart prudent ; +1 apres ``limite`` reussites d'affilee, jusqu'a ``maximum``, tant que le site ne ralentit pas ;
    * saturation (429, 5xx, delai depasse, coupure) : limite divisee par 2 (au plus une fois toutes les 2 s) et PAUSE de
      tout le monde, de la duree demandee par le site (Retry-After) ou progressive (2, 4, 8... 60 s) ;
    * quota annonce par le site (RateLimit-Remaining) presque epuise : pause jusqu'a sa remise a zero ;
    * site plus lent (temps de reponse > 2,5 fois le meilleur mesure) : -1, et on ne monte plus tant que ca dure."""

    def __init__(self, depart: int = PARALLELE_DEPART, maximum: int = PARALLELE_MAX, minimum: int = 2, *,
                 horloge: Callable[[], float] = time.monotonic) -> None:
        self.maximum = max(1, int(maximum))
        self.minimum = max(1, min(int(minimum), self.maximum))
        self.limite = max(self.minimum, min(int(depart), self.maximum))
        self.en_vol = 0
        self.pause_jusqua = 0.0
        self.raison = ""
        self.compteurs: collections.Counter = collections.Counter()
        self._reussites = self._echecs_suite = self._mesures = 0
        self._dernier_freinage = -1e9
        self._latence: float | None = None
        self._latence_ref: float | None = None
        self._horloge = horloge
        self._cv = threading.Condition()

    def entrer(self) -> None:
        with self._cv:
            while True:
                attente = self.pause_jusqua - self._horloge()
                if attente <= 0 and self.en_vol < self.limite:
                    self.en_vol += 1
                    return
                self._cv.wait(timeout=min(max(attente, 0.05), 1.0) if attente > 0 else 1.0)

    def _pause(self, maintenant: float, duree: float, raison: str) -> None:
        if maintenant + duree > self.pause_jusqua:
            self.pause_jusqua, self.raison = maintenant + duree, raison

    def _freiner(self, maintenant: float, nouvelle: int) -> None:
        if maintenant - self._dernier_freinage >= 2.0:
            self.limite, self._dernier_freinage = max(self.minimum, nouvelle), maintenant
            self._reussites = 0

    def sortir(self, resultat: str, *, attente_s: float | None = None, latence_s: float | None = None) -> None:
        with self._cv:
            self.en_vol = max(0, self.en_vol - 1)
            self.compteurs[resultat] += 1
            maintenant = self._horloge()
            if resultat in ("ok", "absent"):
                self._echecs_suite = 0
                monter = True
                if resultat == "ok" and latence_s is not None:
                    self._mesures += 1
                    self._latence = latence_s if self._latence is None else 0.9 * self._latence + 0.1 * latence_s
                    if self._mesures >= 20:
                        self._latence_ref = self._latence if self._latence_ref is None else min(self._latence_ref, self._latence)
                        if self._latence > 2.5 * self._latence_ref and self.limite > self.minimum:
                            self._freiner(maintenant, self.limite - 1)
                        monter = self._latence <= 1.5 * self._latence_ref
                if monter:
                    self._reussites += 1
                    if self._reussites >= self.limite and self.limite < self.maximum:
                        self.limite, self._reussites = self.limite + 1, 0
            elif resultat in SATURATION:
                self._echecs_suite += 1
                self._freiner(maintenant, self.limite // 2)
                # Retry-After du site respecte a la lettre (0 = « reessaie tout de suite ») ; sans lui : 2, 4, 8... 60 s
                duree = attente_s if attente_s is not None and attente_s >= 0 else min(60.0, 2.0 ** min(self._echecs_suite, 6))
                self._pause(maintenant, duree, SATURATION[resultat])
            self._cv.notify_all()

    def noter_quota(self, restant: int | None, remise_s: float | None) -> None:
        """En-tetes RateLimit-Remaining / RateLimit-Reset : quota presque epuise -> pause commune jusqu'a la remise."""
        if restant is None or remise_s is None:
            return
        with self._cv:
            if restant <= self.en_vol:
                self._pause(self._horloge(), remise_s + 0.5, f"quota du site presque epuise, remise a zero dans {remise_s:.0f} s")
                self._cv.notify_all()

    def etat(self) -> dict:
        with self._cv:
            pause = max(0.0, self.pause_jusqua - self._horloge())
            return {"limite": self.limite, "en_vol": self.en_vol, "pause_s": round(pause, 1),
                    "raison": self.raison if pause > 0 else "",
                    "temps_reponse_s": round(self._latence, 3) if self._latence else None,
                    "compteurs": dict(self.compteurs)}


def lecteur_robuste(lire_brut: Callable[[str], object], *, acces=None, dormir: Callable[[float], None] = time.sleep,
                    essais: int = 4, regulateur: Regulateur | None = None,
                    noter: Callable[[str, int | None, str], None] | None = None) -> Callable[[str], object]:
    """``lire`` qui ne s'arrete que sur un vrai refus de l'API (401 apres un renouvellement du jeton, 403, 418).

    429, 5xx, delai, coupure : nouvel essai (avec ``regulateur`` : pause commune et parallelisme reduit ; sans : ce fil
    attend seul) ; autre erreur (400...) : ce fil attend un peu et reessaie. Apres ``essais`` : ``ErreurFichier`` (consignee
    par l'appelant). Aucune attente n'a lieu en tenant une reponse ouverte (1/12 : les connexions restaient pendantes)."""
    def lire(cle: str):
        jeton_renouvele = False
        derniere = "aucune tentative"
        for essai in range(essais):
            if regulateur is not None:
                regulateur.entrer()
            # par defaut « inattendu » : un bogue (pas le reseau) ne doit pas mettre tout le monde en pause
            resultat, attente, debut = "inattendu", None, time.monotonic()
            try:
                valeur = lire_brut(cle)
                resultat = "absent" if valeur is None else "ok"
                return valeur
            except Refus as exc:
                code, derniere = _code_http(exc), str(exc)
                attente = getattr(exc, "attente_s", None)
                if code == 401 and acces is not None and not jeton_renouvele:
                    resultat, jeton_renouvele = "jeton", True
                    acces._jeton = None                             # le prochain essai demande un jeton neuf
                    continue
                if code in REFUS_DEFINITIFS and not getattr(exc, "stockage", False):
                    resultat = "refus"
                    if noter is not None:
                        noter(cle, code, derniere)
                    raise
                resultat = "429" if code == 429 else ("5xx" if code is not None and code >= 500 else "http")
                if noter is not None:
                    noter(cle, code, derniere)
            except OSError as exc:                                  # requests.RequestException derive d'OSError
                derniere = f"{type(exc).__name__}: {str(exc)[:200]}"
                resultat = "delai" if _est_un_delai(exc) else "coupure"
                if noter is not None:
                    noter(cle, None, derniere)
            finally:
                if regulateur is not None:
                    regulateur.sortir(resultat, attente_s=attente, latence_s=time.monotonic() - debut)
            if regulateur is None:
                dormir(30.0 * (essai + 1) if resultat == "429" else 2.0 * (essai + 1))
            elif resultat == "http":
                dormir(min(30.0, 2.0 * (essai + 1)))
        raise ErreurFichier(f"{cle} : {derniere}")
    return lire


class ClientCHD:
    """Lit un fichier horaire en DEUX temps, connexions gardees ouvertes (une session par fil) :

    1) l'API, avec le jeton, repond 302 vers un lien signe du stockage (ou 404 : heure absente) ;
    2) le stockage est lu SANS le jeton : R2 refuse une double authentification (HTTP 400, cause de l'arret du 30/11).

    ``lire(cle)`` -> octets ou None ; ``taille(cle)`` -> taille en octets sans telecharger (1 octet demande) ou None.
    Chaque tentative passe par le ``Regulateur`` ; les erreurs sont notees dans ``journal`` (ndjson, 100 000 lignes au plus)."""

    def __init__(self, acces=None, *, regulateur: Regulateur | None = None, journal: Path | None = None, essais: int = 6,
                 delais: tuple[float, float] = (10.0, 60.0), session: Callable[[], object] | None = None,
                 dormir: Callable[[float], None] = time.sleep) -> None:
        self.acces = acces
        self.regulateur = regulateur or Regulateur()
        self.journal, self.delais = journal, delais
        self._fabrique = session or self._nouvelle_session
        self._local = threading.local()
        self._verrou_jeton = threading.Lock()
        self._verrou_journal = threading.Lock()
        self._lignes_journal = 0
        self.erreurs = 0
        self.lire = lecteur_robuste(self.lire_une_fois, acces=acces, dormir=dormir, essais=essais,
                                    regulateur=self.regulateur, noter=self._noter)
        self.taille = lecteur_robuste(self.taille_une_fois, acces=acces, dormir=dormir, essais=essais,
                                      regulateur=self.regulateur, noter=self._noter)

    @staticmethod
    def _nouvelle_session():
        s = requests.Session()
        adaptateur = requests.adapters.HTTPAdapter(pool_connections=2, pool_maxsize=2, max_retries=0)
        s.mount("https://", adaptateur)
        s.mount("http://", adaptateur)
        s.headers["User-Agent"] = "recherche-lecture-seule"
        return s

    def _session(self):
        s = getattr(self._local, "session", None)
        if s is None:
            s = self._local.session = self._fabrique()
        return s

    def _jeton(self) -> dict[str, str]:
        if self.acces is None:
            return {}
        with self._verrou_jeton:                                    # un seul renouvellement de jeton a la fois
            e = self.acces.entetes()
        return {"Authorization": e["Authorization"]} if "Authorization" in e else {}

    def _noter(self, cle: str, code: int | None, detail: str) -> None:
        with self._verrou_journal:
            self.erreurs += 1
            if self.journal is None or self._lignes_journal >= 100_000:
                return
            self._lignes_journal += 1
            try:
                with self.journal.open("a", encoding="utf-8", newline="\n") as h:
                    h.write(json.dumps({"t": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "fichier": cle,
                                        "code": code, "detail": detail[:300]}, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def _tentative(self, cle: str, plage: str | None):
        s = self._session()
        r = s.get(C.BASE, params={"file": cle}, headers=self._jeton(), allow_redirects=False, timeout=self.delais)
        try:
            self.regulateur.noter_quota(_entier(r.headers.get("RateLimit-Remaining")), _secondes(r.headers.get("RateLimit-Reset")))
            if r.status_code == 404:
                return None
            if r.status_code == 200:                                # au cas ou l'API servirait le fichier elle-meme
                return r.content if plage is None else len(r.content)
            lien = r.headers.get("Location") if 300 <= r.status_code < 400 else None
            if not lien:
                exc = Refus(f"HTTP {r.status_code} (API)")
                exc.attente_s = _secondes(r.headers.get("Retry-After"))
                raise exc
        finally:
            r.close()
        g = s.get(lien, headers={"Range": plage} if plage else None, timeout=self.delais)   # SANS jeton (voir plus haut)
        try:
            if g.status_code == 404:
                return None
            if g.status_code in (200, 206):
                if plage is None:
                    return g.content
                total = (g.headers.get("Content-Range") or "").rpartition("/")[2]
                return int(total) if total.isdigit() else len(g.content)
            exc = Refus(f"HTTP {g.status_code} (stockage)")
            exc.stockage = True                                     # jamais un refus definitif : nouveau lien au prochain essai
            exc.attente_s = _secondes(g.headers.get("Retry-After"))
            raise exc
        finally:
            g.close()

    def lire_une_fois(self, cle: str) -> bytes | None:
        return self._tentative(cle, None)

    def taille_une_fois(self, cle: str) -> int | None:
        return self._tentative(cle, "bytes=0-0")
