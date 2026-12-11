"""LES IDENTITÉS D'UN PASSAGE, EN MÉMOIRE BORNÉE : un ensemble qui répond comme un `set` et ne dépasse pas son budget.

POURQUOI CE MODULE EXISTE. Le 3/12/2026, après douze heures de passage, le certificateur du coffre occupait 25,4 Go : la
machine était à 0,6 Go de mémoire libre, le labo en pause, les collecteurs menacés. Deux listes anti-doublons grossissaient
sans jamais rien rendre. La plus lourde (310 millions d'empreintes de contenu dans un `set` Python, ≈ 22 Go) est traitée
par `empreintes_compactes.EnsembleDEntiers`. L'autre est celle-ci : l'ensemble des identités de TOUTES les lignes scellées
pendant le passage, qui sert à ne jamais déposer deux fois la même ligne venue de deux fichiers. C'était UN seul
`EnsembleDIdentites` : 16 octets par ligne (3,2 Go pour 214,9 millions de lignes), le double pendant chaque fusion, et
aucune limite — un passage plus long n'aurait tenu dans aucune machine.

CE QUI CHANGE, ET CE QUI NE CHANGE PAS.

* Les réponses sont **exactement** celles d'avant : une identité est connue si, et seulement si, elle a été ajoutée
  pendant le passage. Rien n'est oublié, rien n'est approché ; l'empreinte reste celle de 128 bits.
* Les identités sont rangées par **tranches** : une famille et une heure (les deux familles denses) ou un jour (les
  autres). Une ligne ne peut être le doublon que d'une ligne de même identité, donc de même tranche — la tranche est
  calculée À PARTIR DE L'IDENTITÉ SEULE (`tranche_d_une_identite`), jamais d'un autre champ de la ligne. Que la règle de
  tranche soit fine ou grossière ne change donc aucune réponse : seulement la mémoire et la vitesse.
* Les rubans se lisent dans l'ordre du temps : seules quelques tranches servent à un instant donné. Quand le budget est
  dépassé, les tranches **les moins récemment touchées** sont écrites dans un fichier de travail et sortent de la mémoire ;
  elles y reviennent, vérifiées, si une ligne en a de nouveau besoin.
* Les fusions ne recopient plus qu'UNE tranche (quelques Mo), plus jamais l'ensemble entier (des Go).

LES FICHIERS DE TRAVAIL. Un par tranche rangée, dans le dossier donné à la construction (créé au premier besoin). Chacun
porte le nombre d'empreintes et un condensé de son contenu : un fichier tronqué, rallongé ou modifié fait LEVER
`FichierDeTrancheAbime` — le certificateur s'arrête et reprendra à son dernier point sûr, plutôt que de laisser entrer un
doublon ou d'écarter une ligne neuve. `fermer` retire ces fichiers (les siens seulement) ; `retirer_les_restes` retire
ceux d'un passage tué avant d'avoir pu fermer.

Pur, sans réseau. Le coût du disque : 16 octets par identité rangée, le temps du passage.
"""
from __future__ import annotations

import contextlib
import hashlib
import math
import os
from array import array
from collections import OrderedDict
from collections.abc import Callable, Hashable
from pathlib import Path
from typing import Any

from hl_observer.datasets.empreintes_compactes import (
    OCTETS_PAR_PAIRE_EN_TAMPON,
    EnsembleDIdentites,
    empreinte,
)

HEURE_MS = 3_600_000
JOUR_MS = 24 * HEURE_MS
#: Tranche des identités où aucun instant n'a été reconnu (une par famille).
SANS_DATE = -1
#: LE PAS DES TRANCHES (mesuré sur le coffre le 3/12/2026, 1,32 milliard de lignes). Une HEURE pour les deux familles
#: denses — « bbo » 905 millions de lignes, « micro_bbo » 136 millions : un jour entier y pèserait des centaines de Mo.
#: Un JOUR pour toutes les autres : au plus quelques millions de lignes par jour, et les familles clairsemées (registre
#: des vaults : 138 lignes sur 68 heures différentes) feraient à l'heure des dizaines de milliers de tranches de deux
#: lignes, donc autant de petits fichiers de travail. Ce réglage ne change AUCUNE réponse, seulement mémoire et vitesse.
_FAMILLES_A_L_HEURE = frozenset({"bbo", "micro_bbo"})
#: Un nombre n'est pris pour un instant que s'il tombe entre le 1/01/2015 et le 1/01/2100 (aucune donnée du projet n'est
#: plus ancienne). Sans cette borne, un numéro de transaction serait pris pour une date.
_DEBUT_PLAUSIBLE_MS = 1_420_070_400_000
_FIN_PLAUSIBLE_MS = 4_102_444_800_000
#: OÙ SE TROUVE L'INSTANT dans chaque identité de `coffre_certifie.identite` (rang dans le tuple). Deviner ne suffit pas :
#: l'identité d'un « micro_trade » porte son numéro de transaction AVANT son instant, et ces numéros vont de quelques
#: milliards à 10^15 — mesuré le 3/12/2026 sur un vrai shard, 45 lignes sur 20 000 avaient un numéro qui se lit comme
#: des millisecondes d'une année plausible (de 2015 à 2098), chacune dans sa propre tranche. Une famille absente de ce
#: tableau est rangée en devinant (`_instant_devine`) ; `tests/test_identites_bornees.py` vérifie les familles du coffre.
_RANG_DE_L_INSTANT = {
    "vault_snapshot": 2, "explorer_tx": 4, "micro_bbo": 2, "micro_l2": 2, "micro_trade": 3, "vault_ledger": 3,
    "leader_orders": 3, "funding_history": 2, "vault_portfolio": 3, "fill": 3, "book": 2, "trade": 2, "candle": 3,
    "position": 3, "allmids": 1, "assetctx": 2, "liq": 2, "overshoot": 2, "venue": 2, "disp": 2,
    "twap": 4, "spot_ctx": 2, "position_rattrapee": 3,          # 8/12/2026 : familles ajoutées (« Répare tout »)
    "grappe_liquidation": 1,                                    # 9/12/2026 : carte des liquidations
    "issue_hip4": 1,                                            # 10/12/2026 : issues HIP-4 (réception, marché)
}
#: Les BBO rangent le leur dans un tuple imbriqué : ("bbo", (venue, coin, ts_ex, sequence)) — ou un texte, sans instant.
_RANG_DANS_UN_BBO = 2

BUDGET_PAR_DEFAUT = 512 * 1024 * 1024
#: Nombre total d'entrées laissées dans les tampons, toutes tranches confondues (≈ 90 Mo au pire).
TAMPONS_MAX = 400_000
#: Après un dépassement, la mémoire redescend à cette part du budget : on libère par paquets, pas à chaque ajout.
PART_GARDEE = 0.75
#: TRANCHES TOUJOURS GARDÉES EN MÉMOIRE, quel que soit le budget : les plus récemment touchées. Mesuré le 3/12/2026 :
#: avec une seule tranche gardée et un budget plus petit que les tranches en cours d'usage, chaque ligne faisait écrire
#: une tranche entière et en relire une autre — 600 000 identités n'étaient pas finies au bout de cinq minutes. Un ruban
#: touche sa tranche du moment, parfois la voisine (changement d'heure) et une plus ancienne (ligne en retard) : trois.
#: La mémoire peut donc dépasser le budget du poids de ces tranches-là ; `bilan` le montre.
TRANCHES_GARDEES = 3
#: Ce que l'on gagne à ranger une entrée du tampon dans les tableaux triés.
_GAIN_PAR_ENTREE_RANGEE = OCTETS_PAR_PAIRE_EN_TAMPON - 16

PREFIXE_DOSSIER = "identites_"
SUFFIXE = ".ids"
_PROVISOIRE = SUFFIXE + ".tmp"
_MAGIE = b"ALINA-IDENTITES-1\n"
_ENTETE = len(_MAGIE) + 8 + 16


class FichierDeTrancheAbime(RuntimeError):
    """Un fichier de travail ne contient pas ce qui y a été écrit : on s'arrête plutôt que de répondre faux."""


def _nombre(valeur: Any) -> int | None:
    if type(valeur) is int:
        return valeur
    if type(valeur) is float and math.isfinite(valeur):
        return int(valeur)
    return None                                       # ni texte, ni booléen, ni None


def _instant(valeur: Any) -> int | None:
    """Un instant en millisecondes (µs et ns ramenées en ms, comme le fait l'index du coffre), ou rien."""
    t = _nombre(valeur)
    if t is None:
        return None
    while t > 10 ** 13:
        t //= 1000
    return t if _DEBUT_PLAUSIBLE_MS <= t < _FIN_PLAUSIBLE_MS else None


def _instant_devine(valeurs: tuple) -> int | None:
    """L'instant d'une identité de famille INCONNUE : le premier nombre qui se lit comme un instant.

    D'ABORD des millisecondes telles quelles (entier ou flottant, y compris dans un tuple imbriqué) ; ENSUITE seulement
    un nombre qu'il faut diviser (µs, ns) — dans l'autre ordre, un numéro de transaction de quinze chiffres passerait
    pour des microsecondes (mesuré le 3/12/2026 : 20 000 lignes d'un vrai shard partaient dans 3 130 tranches).
    """
    nombres = []
    for valeur in valeurs:
        for interne in (valeur if type(valeur) is tuple else (valeur,)):
            t = _nombre(interne)
            if t is not None:
                if _DEBUT_PLAUSIBLE_MS <= t < _FIN_PLAUSIBLE_MS:
                    return t
                nombres.append(t)
    for t in nombres:
        while t > 10 ** 13:                           # µs / ns -> ms, comme le fait l'index du coffre
            t //= 1000
        if _DEBUT_PLAUSIBLE_MS <= t < _FIN_PLAUSIBLE_MS:
            return t
    return None


def tranche_d_une_identite(identite: Any) -> tuple[str, int]:
    """(famille, heure ou jour) d'une identité de `coffre_certifie.identite` — calculée sur l'identité SEULE.

    La famille est le premier élément du tuple ; le rang vient de l'instant trouvé ensuite. Deux identités égales
    donnent toujours la même tranche : c'est la seule propriété dont dépend l'exactitude. Une identité sans instant
    lisible va dans la tranche `SANS_DATE` de sa famille.
    """
    if type(identite) is not tuple or not identite:
        return ("?", SANS_DATE)
    etiquette = identite[0] if type(identite[0]) is str else "?"
    rang = _RANG_DE_L_INSTANT.get(etiquette)
    if rang is not None:
        instant = _instant(identite[rang]) if len(identite) > rang else None
    elif etiquette == "bbo":
        interne = identite[1] if len(identite) > 1 else None
        instant = (_instant(interne[_RANG_DANS_UN_BBO])
                   if type(interne) is tuple and len(interne) > _RANG_DANS_UN_BBO else None)
    else:
        instant = _instant_devine(identite[1:])
    if instant is None:
        return (etiquette, SANS_DATE)
    return (etiquette, instant // (HEURE_MS if etiquette in _FAMILLES_A_L_HEURE else JOUR_MS))


class IdentitesBornees:
    """L'ensemble des identités d'un passage : `in`, `add`, `len` comme un `set`, mémoire bornée par `budget_octets`.

    Les ``gardees`` tranches les plus récemment touchées restent toujours en mémoire, même si elles dépassent à elles
    seules le budget (on ne coupe pas une tranche, et on ne fait pas la navette avec le disque : les réponses resteraient
    exactes, mais chaque ligne relirait un fichier). `bilan` le rend visible.
    """

    def __init__(self, dossier: Path | str, *, budget_octets: int = BUDGET_PAR_DEFAUT,
                 tranche: Callable[[Any], Hashable] = tranche_d_une_identite, tampons_max: int = TAMPONS_MAX,
                 gardees: int = TRANCHES_GARDEES) -> None:
        self._dossier = Path(dossier)
        self._budget = max(1, int(budget_octets))
        self._tranche = tranche
        self._tampons_max = max(1, int(tampons_max))
        self._gardees = max(1, int(gardees))
        #: tranches en mémoire, de la moins récemment touchée à la plus récemment touchée
        self._vives: OrderedDict[Hashable, EnsembleDIdentites] = OrderedDict()
        self._tailles: dict[Hashable, int] = {}       # nombre d'identités de CHAQUE tranche, en mémoire ou non
        self._fichiers: dict[Hashable, Path] = {}     # tranche -> son fichier de travail, s'il existe
        self._poids: dict[Hashable, int] = {}         # tranche -> octets de ce fichier
        self._a_jour: set[Hashable] = set()           # tranches en mémoire IDENTIQUES à leur fichier
        self._total = 0
        self._octets = 0                              # estimation de la mémoire des tranches en mémoire
        self._en_tampon = 0
        self._numero = 0
        self._deversements = 0
        self._rechargements = 0
        self._ferme = False

    # ───────────────────────── l'interface d'un `set` ─────────────────────────

    def __contains__(self, identite: Any) -> bool:
        self._verifier_ouvert()
        return self.contient_precalcule(self._tranche(identite), empreinte(identite))

    def add(self, identite: Any) -> None:
        self._verifier_ouvert()
        self.ajouter_precalcule(self._tranche(identite), empreinte(identite))

    # 5/12/2026 — scellement sur plusieurs cœurs : la tranche et l'empreinte d'une identité sont calculées dans un
    # processus de travail (``tranche_d_une_identite`` et ``empreinte``, les mêmes fonctions) ; le processus principal
    # ne fait plus que vérifier et ajouter, dans l'ordre. `in` et `add` passent eux-mêmes par ici : une seule logique.
    def contient_precalcule(self, cle: Hashable, paire: tuple[int, int]) -> bool:
        self._verifier_ouvert()
        if cle not in self._tailles:
            return False                              # tranche jamais vue : rien à relire
        return self._vive(cle).contient_empreinte(paire)

    def ajouter_precalcule(self, cle: Hashable, paire: tuple[int, int]) -> None:
        self._verifier_ouvert()
        tranche = self._vive(cle, creer=True)
        octets_avant, tampon_avant = tranche.octets_estimes(), tranche.en_tampon
        if not tranche.ajouter_empreinte(paire):
            return
        self._tailles[cle] += 1
        self._total += 1
        self._a_jour.discard(cle)
        self._octets += tranche.octets_estimes() - octets_avant
        self._en_tampon += tranche.en_tampon - tampon_avant
        if self._en_tampon > self._tampons_max:
            self._ranger_les_tampons()
        if self._octets > self._budget:
            self._liberer()

    def __len__(self) -> int:
        return self._total

    # ───────────────────────── le budget ─────────────────────────

    @property
    def octets_en_memoire(self) -> int:
        """Estimation (jamais en dessous du réel) de la mémoire prise par les tranches en mémoire."""
        return self._octets

    @property
    def budget_octets(self) -> int:
        return self._budget

    def fixer_le_budget(self, octets: int) -> None:
        """Change le budget ; s'il baisse, la mémoire est rendue tout de suite. Le remonter ne recharge rien d'avance."""
        self._verifier_ouvert()
        self._budget = max(1, int(octets))
        if self._octets > self._budget:
            self._liberer()

    def bilan(self) -> dict[str, int]:
        """De quoi dire dans un journal ce que cet ensemble contient et ce qu'il a coûté. Ne modifie rien."""
        return {
            "identites": self._total,
            "tranches": len(self._tailles),
            "tranches_en_memoire": len(self._vives),
            "plus_grosse_tranche": max(self._tailles.values(), default=0),
            "octets_en_memoire": self._octets,
            "budget_octets": self._budget,
            "en_tampon": self._en_tampon,
            "octets_sur_disque": sum(self._poids.values()),
            "deversements": self._deversements,
            "rechargements": self._rechargements,
        }

    # ───────────────────────── la mécanique ─────────────────────────

    def _verifier_ouvert(self) -> None:
        if self._ferme:
            raise RuntimeError("cet ensemble d'identités est fermé : ses fichiers de travail ont été retirés")

    def _vive(self, cle: Hashable, *, creer: bool = False) -> EnsembleDIdentites:
        """La tranche, en mémoire et marquée « touchée à l'instant » ; relue de son fichier s'il le faut."""
        tranche = self._vives.get(cle)
        if tranche is not None:
            self._vives.move_to_end(cle)
            return tranche
        if cle in self._fichiers:
            tranche = self._recharger(cle)
            self._a_jour.add(cle)
        elif creer:
            tranche = EnsembleDIdentites()
            self._tailles.setdefault(cle, 0)
        else:  # pragma: no cover - une tranche connue est en mémoire ou a un fichier
            raise KeyError(cle)
        self._vives[cle] = tranche
        self._octets += tranche.octets_estimes()
        if self._octets > self._budget:
            self._liberer()
        return tranche

    def _ranger(self, tranche: EnsembleDIdentites) -> None:
        octets_avant, tampon_avant = tranche.octets_estimes(), tranche.en_tampon
        tranche.compacter()
        self._octets += tranche.octets_estimes() - octets_avant
        self._en_tampon -= tampon_avant

    def _ranger_les_tampons(self) -> None:
        """Ramène le total des tampons sous la moitié de sa limite, en commençant par les tranches les moins récentes."""
        for tranche in list(self._vives.values()):
            if self._en_tampon <= self._tampons_max // 2:
                break
            if tranche.en_tampon:
                self._ranger(tranche)

    def _liberer(self) -> None:
        """Ramène la mémoire sous le budget : d'abord ranger les tampons (dix fois plus chers que des entrées rangées),
        puis sortir de la mémoire les tranches les moins récemment touchées. Les `gardees` dernières restent toujours."""
        cible = int(self._budget * PART_GARDEE)
        if len(self._vives) > self._gardees:
            for tranche in list(self._vives.values()):
                if self._octets <= cible:
                    break
                if tranche.en_tampon:
                    self._ranger(tranche)
            while self._octets > cible and len(self._vives) > self._gardees:
                self._deverser(next(iter(self._vives)))
        if self._octets > self._budget and self._en_tampon * _GAIN_PAR_ENTREE_RANGEE * 4 >= self._budget:
            # Plus rien à sortir : les tranches gardées dépassent à elles seules le budget. On ne peut que ranger leurs
            # tampons — et seulement quand cela rend une part visible du budget, sinon chaque ajout déclencherait une
            # fusion de toute sa tranche (des Mo recopiés par ligne).
            for tranche in list(self._vives.values()):
                if tranche.en_tampon:
                    self._ranger(tranche)

    def _deverser(self, cle: Hashable) -> None:
        """Sort une tranche de la mémoire ; l'écrit d'abord si son fichier n'est pas à jour."""
        tranche = self._vives[cle]
        if tranche.en_tampon:
            self._ranger(tranche)
        if cle not in self._a_jour:
            self._ecrire(cle, tranche)                # lève si le disque refuse : la tranche reste alors en mémoire
        del self._vives[cle]
        self._a_jour.discard(cle)
        self._octets -= tranche.octets_estimes()

    def _ecrire(self, cle: Hashable, tranche: EnsembleDIdentites) -> None:
        hauts, bas = tranche.tableaux()
        chemin = self._fichiers.get(cle)
        if chemin is None:
            self._dossier.mkdir(parents=True, exist_ok=True)
            self._numero += 1
            chemin = self._dossier / f"t{self._numero:07d}{SUFFIXE}"
        condense = hashlib.blake2b(digest_size=16)
        condense.update(memoryview(hauts))
        condense.update(memoryview(bas))
        provisoire = chemin.with_name(chemin.name[:-len(SUFFIXE)] + _PROVISOIRE)
        try:
            with open(provisoire, "wb") as sortie:
                sortie.write(_MAGIE)
                sortie.write(len(hauts).to_bytes(8, "little"))
                sortie.write(condense.digest())
                hauts.tofile(sortie)
                bas.tofile(sortie)
            os.replace(provisoire, chemin)
        except BaseException:
            with contextlib.suppress(OSError):
                provisoire.unlink()
            raise
        self._fichiers[cle] = chemin
        self._poids[cle] = _ENTETE + 16 * len(hauts)
        self._deversements += 1

    def _recharger(self, cle: Hashable) -> EnsembleDIdentites:
        chemin = self._fichiers[cle]
        attendu = self._tailles[cle]
        hauts, bas = array("Q"), array("Q")
        try:
            with open(chemin, "rb") as entree:
                entete = entree.read(_ENTETE)
                if len(entete) != _ENTETE or entete[:len(_MAGIE)] != _MAGIE:
                    raise FichierDeTrancheAbime(f"en-tete inattendu : {chemin}")
                nombre = int.from_bytes(entete[len(_MAGIE):len(_MAGIE) + 8], "little")
                if nombre != attendu:
                    raise FichierDeTrancheAbime(f"{nombre} empreinte(s) annoncee(s), {attendu} attendue(s) : {chemin}")
                hauts.fromfile(entree, nombre)
                bas.fromfile(entree, nombre)
                if entree.read(1):
                    raise FichierDeTrancheAbime(f"fichier plus long que prevu : {chemin}")
        except EOFError as exc:
            raise FichierDeTrancheAbime(f"fichier tronque : {chemin}") from exc
        except OSError as exc:
            raise FichierDeTrancheAbime(f"fichier illisible ({exc}) : {chemin}") from exc
        condense = hashlib.blake2b(digest_size=16)
        condense.update(memoryview(hauts))
        condense.update(memoryview(bas))
        if condense.digest() != entete[len(_MAGIE) + 8:]:
            raise FichierDeTrancheAbime(f"contenu different de ce qui a ete ecrit : {chemin}")
        self._rechargements += 1
        return EnsembleDIdentites.depuis_tableaux(hauts, bas)

    # ───────────────────────── la fin du passage ─────────────────────────

    def fermer(self) -> None:
        """Retire les fichiers de travail de CET ensemble, puis son dossier s'il est vide. Sans effet la seconde fois."""
        if self._ferme:
            return
        self._ferme = True
        for chemin in self._fichiers.values():
            for cible in (chemin, chemin.with_name(chemin.name[:-len(SUFFIXE)] + _PROVISOIRE)):
                with contextlib.suppress(OSError):    # déjà absent, ou verrouillé : `retirer_les_restes` repassera
                    cible.unlink()
        with contextlib.suppress(OSError):            # jamais créé, ou un fichier étranger s'y trouve : on le laisse
            self._dossier.rmdir()
        self._vives.clear()
        self._fichiers.clear()
        self._poids.clear()
        self._a_jour.clear()

    def __enter__(self) -> IdentitesBornees:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.fermer()


def retirer_les_restes(racine: Path | str) -> dict[str, int]:
    """Retire les fichiers de travail laissés par un passage interrompu sous ``racine``.

    Ne touche QUE les fichiers ``*.ids`` (et leurs provisoires) rangés dans un sous-dossier direct dont le nom commence
    par ``identites_`` ; un tel dossier n'est retiré que s'il est vide ensuite. À appeler quand aucun autre passage ne
    tourne sur cette racine (le certificateur tient son verrou).
    """
    bilan = {"fichiers": 0, "octets": 0, "dossiers": 0}
    try:
        dossiers = [d for d in Path(racine).iterdir() if d.is_dir() and d.name.startswith(PREFIXE_DOSSIER)]
    except OSError:
        return bilan
    for dossier in dossiers:
        try:
            fichiers = [f for f in dossier.iterdir() if f.is_file() and f.name.endswith((SUFFIXE, _PROVISOIRE))]
        except OSError:
            continue
        for fichier in fichiers:
            try:
                taille = fichier.stat().st_size
                fichier.unlink()
            except OSError:
                continue
            bilan["fichiers"] += 1
            bilan["octets"] += taille
        with contextlib.suppress(OSError):            # pas vide : un fichier étranger s'y trouve, on le laisse
            dossier.rmdir()
            bilan["dossiers"] += 1
    return bilan


__all__ = ["BUDGET_PAR_DEFAUT", "HEURE_MS", "JOUR_MS", "PREFIXE_DOSSIER", "SANS_DATE", "SUFFIXE", "TAMPONS_MAX",
           "TRANCHES_GARDEES",
           "FichierDeTrancheAbime", "IdentitesBornees", "retirer_les_restes", "tranche_d_une_identite"]
