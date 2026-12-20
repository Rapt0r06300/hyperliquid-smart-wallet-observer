"""Meilleur prix (bbo) reconstruit depuis un fichier carnet CryptoHFTData (``<SYMBOLE>_orderbook.parquet``).

Tâche AG (16/12/2026, Grok Bot) : PROPOSITION, lecture seule, PAPER. Aucun réseau ici : le fichier est déjà sur le disque.

Règles (vérifiées sur BTCUSDT 2026-12-12 12h UTC, un fichier par place) :
* un MESSAGE = lignes consécutives de même (event_type, final_update_id) ; il est appliqué en entier, puis UN état
  (meilleur achat, sa taille, meilleure vente, sa taille) est rendu. Jamais d'état inventé entre deux messages ;
* photo (``snapshot``) : le carnet est remplacé, son numéro L = ``last_update_id`` (binance) ou ``final_update_id``
  (bybit, bitget : chez bybit ``last_update_id`` est le cross-sequence, pas le numéro de la chaîne) ;
* chaîne, selon la place :
    - ``binance_futures`` : messages de numéro <= L ignorés ; ensuite ``prev_final_update_id`` == numéro précédent
      (le premier après la photo est aussi accepté si ``first_update_id <= L <= final_update_id``, règle Binance USD-M) ;
    - ``bitget_futures`` : ``prev_final_update_id`` == numéro précédent (seq/pseq de Bitget) ;
    - ``bybit`` : ``final_update_id`` == numéro précédent + 1 (le « u » de Bybit se suit de 1 en 1) ;
* chaîne cassée : on compte UN trou, le carnet est jeté, on attend la photo suivante (messages comptés « en attente ») ;
* quantité 0 : le niveau disparaît. Prix et quantités lus depuis leur texte (pas d'arrondi ajouté).
"""
from __future__ import annotations

import heapq
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from typing import Any

COLONNES = ("event_type", "first_update_id", "final_update_id", "prev_final_update_id", "last_update_id", "side",
            "price", "quantity", "event_time", "transaction_time")
PLACES = ("binance_futures", "bitget_futures", "bybit")


@dataclass(frozen=True)
class Message:
    photo: bool
    numero: int                         # L pour une photo, final_update_id pour une mise à jour
    premier: int | None
    precedent: int | None
    event_time: int
    transaction_time: int | None
    niveaux: tuple[tuple[bool, str, str], ...]          # (achat ?, prix, quantité), dans l'ordre du fichier


@dataclass(frozen=True)
class Etat:
    numero: int
    event_time: int
    transaction_time: int | None
    achat: Decimal
    taille_achat: Decimal
    vente: Decimal
    taille_vente: Decimal
    croise: bool                        # achat >= vente : rendu tel quel, signalé


@dataclass
class Bilan:
    messages: int = 0
    photos: int = 0
    appliques: int = 0
    etats: int = 0
    trous: int = 0                      # chaînes cassées
    en_attente: int = 0                 # messages reçus sans carnet valable (avant photo ou après un trou)
    anciens: int = 0                    # numéro <= carnet tenu : ignorés
    croises: int = 0
    un_cote_vide: int = 0               # carnet tenu mais un côté vide : pas d'état
    details_trous: list[dict[str, Any]] = field(default_factory=list)


def _numero_photo(place: str, ligne: dict[str, Any]) -> int:
    return int(ligne["last_update_id"] if place == "binance_futures" else ligne["final_update_id"])


def messages_du_fichier(chemin: Path, place: str, *, taille_lot: int = 65_536) -> Iterator[Message]:
    """Les messages du fichier, dans l'ordre des lignes, sans tout charger (lots de ``taille_lot`` lignes)."""
    import pyarrow.parquet as pq

    if place not in PLACES:
        raise ValueError(f"place inconnue : {place!r} (connues : {', '.join(PLACES)})")
    lots = pq.ParquetFile(chemin).iter_batches(batch_size=taille_lot, columns=list(COLONNES))
    yield from _messages_des_lignes((ligne for lot in lots for ligne in lot.to_pylist()), place)


class _Regroupeur:
    """Les lignes d'UN symbole, une à une, regroupées en messages (lignes consécutives de même clé)."""

    def __init__(self, place: str) -> None:
        if place not in PLACES:
            raise ValueError(f"place inconnue : {place!r} (connues : {', '.join(PLACES)})")
        self.place = place
        self._en_cours: dict[str, Any] | None = None
        self._niveaux: list[tuple[bool, str, str]] = []

    def ligne(self, ligne: dict[str, Any]) -> Message | None:
        """Ajoute la ligne ; rend le message PRÉCÉDENT s'il vient de se fermer."""
        return self.valeurs(*(ligne[c] for c in COLONNES))

    def valeurs(self, event_type: str, first_update_id: Any, final_update_id: Any, prev_final_update_id: Any,
                last_update_id: Any, side: str, price: str, quantity: str, event_time: Any,
                transaction_time: Any) -> Message | None:
        """La même ligne, colonne par colonne (ordre de ``COLONNES``) : un jour compacté se lit par colonnes, sans
        fabriquer un dictionnaire par ligne (17/12/2026 : c'était les deux tiers du temps). Le dictionnaire n'est
        construit qu'au début d'un message, pour sa fermeture."""
        photo = event_type == "snapshot"
        if not photo and event_type != "update":
            raise ValueError(f"event_type inattendu : {event_type!r}")
        if side != "bid" and side != "ask":
            raise ValueError(f"side inattendu : {side!r}")
        cle = (photo, final_update_id, last_update_id if photo else None)
        ferme = None
        if self._en_cours is None or cle != self._en_cours["cle"]:
            if self._en_cours is not None:
                ferme = _fermer(self._en_cours, self._niveaux, self.place)
            self._en_cours = {"cle": cle, "ligne": {
                "event_type": event_type, "first_update_id": first_update_id, "final_update_id": final_update_id,
                "prev_final_update_id": prev_final_update_id, "last_update_id": last_update_id,
                "event_time": event_time, "transaction_time": transaction_time}}
            self._niveaux = []
        self._niveaux.append((side == "bid", price, quantity))
        return ferme

    def finir(self) -> Message | None:
        if self._en_cours is None:
            return None
        ferme = _fermer(self._en_cours, self._niveaux, self.place)
        self._en_cours, self._niveaux = None, []
        return ferme


def _messages_des_lignes(lignes: Iterable[dict[str, Any]], place: str) -> Iterator[Message]:
    regroupeur = _Regroupeur(place)
    for ligne in lignes:
        if (m := regroupeur.ligne(ligne)) is not None:
            yield m
    if (m := regroupeur.finir()) is not None:
        yield m


def _fermer(en_cours: dict[str, Any], niveaux: list[tuple[bool, str, str]], place: str) -> Message:
    ligne, photo = en_cours["ligne"], en_cours["cle"][0]
    return Message(photo=photo, numero=_numero_photo(place, ligne) if photo else int(ligne["final_update_id"]),
                   premier=ligne["first_update_id"], precedent=ligne["prev_final_update_id"],
                   event_time=int(ligne["event_time"]), transaction_time=ligne["transaction_time"],
                   niveaux=tuple(niveaux))


class _Cote:
    """Un côté du carnet : niveaux exacts (Decimal) et meilleur prix en O(log n) (tas, suppressions paresseuses)."""

    def __init__(self, achat: bool) -> None:
        self.achat, self.niveaux, self._tas = achat, {}, []

    def poser(self, prix: Decimal, qte: Decimal) -> None:
        if qte == 0:
            self.niveaux.pop(prix, None)
            return
        if prix not in self.niveaux:
            heapq.heappush(self._tas, -prix if self.achat else prix)
            # 17/12/2026 : sur une journée entière (et non plus une heure), un niveau qui part et revient sans cesse
            # remplissait le tas d'entrées périmées (des millions pour BTC). Refait depuis les niveaux tenus : même
            # meilleur prix, mémoire bornée.
            if len(self._tas) > 4 * len(self.niveaux) + 1024:
                self._tas = [-p if self.achat else p for p in self.niveaux]
                self._tas.append(-prix if self.achat else prix)
                heapq.heapify(self._tas)
        self.niveaux[prix] = qte

    def meilleur(self) -> Decimal | None:
        while self._tas:
            p = -self._tas[0] if self.achat else self._tas[0]
            if p in self.niveaux:
                return p
            heapq.heappop(self._tas)
        return None


def _suit(place: str, m: Message, tenu: int, depuis_photo: bool) -> bool:
    """Le message prolonge-t-il la chaîne du carnet tenu (numéro ``tenu``) ?"""
    if place == "bybit":
        return m.numero == tenu + 1
    if m.precedent is not None and m.precedent == tenu:
        return True
    return (place == "binance_futures" and depuis_photo and m.premier is not None
            and m.premier <= tenu <= m.numero)


class Reconstructeur:
    """Le carnet d'UN symbole, tenu message après message (17/12/2026). Deux façons de le nourrir, mêmes règles :
    ``appliquer(message)`` (``etats_meilleur_prix``) ou ``ligne(ligne)`` puis ``finir()`` (un jour compacté où les
    symboles sont entremêlés : un reconstructeur par symbole, une seule lecture du fichier)."""

    def __init__(self, place: str, bilan: Bilan | None = None) -> None:
        if place not in PLACES:
            raise ValueError(f"place inconnue : {place!r} (connues : {', '.join(PLACES)})")
        self.place = place
        self.bilan = bilan if bilan is not None else Bilan()
        self._achats: _Cote | None = None
        self._ventes: _Cote | None = None
        self._tenu: int | None = None
        self._depuis_photo = False
        self._regroupeur = _Regroupeur(place)

    def ligne(self, ligne: dict[str, Any]) -> list[Etat]:
        m = self._regroupeur.ligne(ligne)
        e = None if m is None else self.appliquer(m)
        return [] if e is None else [e]

    def valeurs(self, *colonnes: Any) -> Etat | None:
        """Une ligne donnée colonne par colonne (ordre de ``COLONNES``) ; l'état qui suit si un message s'est fermé."""
        m = self._regroupeur.valeurs(*colonnes)
        return None if m is None else self.appliquer(m)

    def finir(self) -> list[Etat]:
        m = self._regroupeur.finir()
        e = None if m is None else self.appliquer(m)
        return [] if e is None else [e]

    def appliquer(self, m: Message) -> Etat | None:
        """Applique un message ; l'état qui suit s'il existe (deux côtés), sinon None."""
        b = self.bilan
        b.messages += 1
        if m.photo:
            b.photos += 1
            if self._tenu is not None and m.numero < self._tenu:
                b.anciens += 1                       # photo plus vieille que le carnet tenu : ignorée
                return None
            self._achats, self._ventes = _Cote(True), _Cote(False)
            for achat, prix, qte in m.niveaux:
                (self._achats if achat else self._ventes).poser(Decimal(prix), Decimal(qte))
            self._tenu, self._depuis_photo = m.numero, True
        else:
            if self._tenu is None:
                b.en_attente += 1
                return None
            if m.numero <= self._tenu:
                b.anciens += 1
                return None
            if not _suit(self.place, m, self._tenu, self._depuis_photo):
                b.trous += 1
                if len(b.details_trous) < 50:
                    b.details_trous.append({"tenu": self._tenu, "numero": m.numero, "precedent": m.precedent,
                                            "premier": m.premier, "event_time": m.event_time})
                self._achats = self._ventes = None
                self._tenu, self._depuis_photo = None, False
                b.en_attente += 1
                return None
            for achat, prix, qte in m.niveaux:
                (self._achats if achat else self._ventes).poser(Decimal(prix), Decimal(qte))
            self._tenu, self._depuis_photo = m.numero, False
        b.appliques += 1
        meilleur_achat, meilleure_vente = self._achats.meilleur(), self._ventes.meilleur()
        if meilleur_achat is None or meilleure_vente is None:
            b.un_cote_vide += 1
            return None
        croise = meilleur_achat >= meilleure_vente
        b.croises += croise
        b.etats += 1
        return Etat(self._tenu, m.event_time, m.transaction_time, meilleur_achat,
                    self._achats.niveaux[meilleur_achat], meilleure_vente, self._ventes.niveaux[meilleure_vente], croise)


def etats_meilleur_prix(messages: Iterable[Message], place: str, bilan: Bilan | None = None) -> Iterator[Etat]:
    """Applique les messages ; rend un état après chaque message appliqué dont les deux côtés existent."""
    reconstructeur = Reconstructeur(place, bilan)
    for m in messages:
        if (e := reconstructeur.appliquer(m)) is not None:
            yield e


# ------------------------------------------------------------------------------------------------ 4 classes
@dataclass(frozen=True)
class Reference:
    """Un relevé bbo à nous (bookTicker Binance : ``u`` -> numero). ``session`` change à chaque reconnexion."""
    numero: int
    achat: Decimal
    taille_achat: Decimal
    vente: Decimal
    taille_vente: Decimal
    session: Any = None


def classer(etats: Iterable[Etat], references: list[Reference]) -> dict[str, int]:
    """Classe chaque état du carnet contre notre dernier relevé de numéro <= celui de l'état :
    ``egal`` (prix ET tailles), ``ecart``, ``non_comparable`` (état croisé, ou reconnexion de notre relevé entre ce
    relevé et le suivant), ``absent`` (aucun relevé à nous avant l'état, ou état après notre dernier relevé).
    ``references`` : triées par numéro (vérifié). Rien n'est interpolé."""
    import bisect

    numeros = [r.numero for r in references]
    if any(a >= b for a, b in pairwise(numeros)):
        raise ValueError("relevés non triés ou numéro en double")
    classes = {"egal": 0, "ecart": 0, "non_comparable": 0, "absent": 0}
    for e in etats:
        x = bisect.bisect_right(numeros, e.numero) - 1
        if x < 0 or e.numero > numeros[-1]:
            classes["absent"] += 1
            continue
        r = references[x]
        suivant = references[x + 1] if x + 1 < len(references) else None
        if e.croise or (suivant is not None and suivant.session != r.session):
            classes["non_comparable"] += 1
        elif (r.achat, r.taille_achat, r.vente, r.taille_vente) == (e.achat, e.taille_achat, e.vente, e.taille_vente):
            classes["egal"] += 1
        else:
            classes["ecart"] += 1
    return classes
