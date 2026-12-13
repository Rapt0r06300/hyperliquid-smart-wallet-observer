"""ORDRE POSÉ AVEC LA FILE D'ATTENTE OBSERVÉE (12/12/2026) : simulateur pur, PAPER, aucun ordre, rien n'est lu ni écrit.

POURQUOI. Cinq lois du registre (``docs/LOIS_MESUREES.md``) ne se rouvrent qu'avec « un coût d'aller-retour passif
MESURÉ (exécution passive observée, pas supposée) », sous 2 ou 5 pb. Les épreuves passives d'avant SUPPOSAIENT la
place dans la file (fin de file « niveau entier consommé ») ; celle-ci la LIT dans le carnet à 5 niveaux de la collecte.

RÈGLES (prudentes, écrites avant toute mesure) :
  * Le prix de l'ordre est le meilleur prix de son côté au moment de la DÉCISION (dernier carnet ≤ décision, d'au plus
    ``age_max_ms``) : acheteur pour un achat, vendeur pour une vente. Rien d'après la décision ne le choisit.
  * L'ordre arrive ``latence_ms`` plus tard. S'il croiserait alors le carnet (achat au prix vendeur ou au-delà), il est
    refusé (ordre « posé seulement ») et pris au preneur tout de suite, au carnet de l'arrivée.
  * À l'arrivée il se place en FIN de file : devant lui, la taille affichée à son prix. Prix vide dans le carnet (entre
    deux niveaux, ou meilleur que le meilleur) : il est en tête. Prix sorti des 5 niveaux visibles : file inconnue, il
    n'est servi qu'À TRAVERS (une transaction au-delà de son prix).
  * Seules des transactions RÉELLES le font avancer : pour un achat, les vendeurs au preneur à son prix mangent la file
    puis le servent ; une vente au preneur SOUS son prix le sert entièrement. Une annulation devant lui ne le fait JAMAIS
    avancer (borne prudente : en vrai il avancerait aussi par les annulations).
  * Il vit de son arrivée (exclue) à ``décision + attente + latence`` (incluse) : l'annulation met une latence à arriver.
    Le reste est pris au preneur une latence plus tard, ``décision + attente + 2 × latence``, en remontant les niveaux.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np

NIVEAUX = 5
#: Deux prix « égaux » : même écriture décimale relue en flottant ; la tolérance ne couvre que l'arrondi binaire.
_TOLERANCE_RELATIVE = 1e-9


class Carnet:
    """Instantanés du carnet d'UN marché : instant d'échange (ms) et 5 niveaux par côté (prix, taille en unités du
    marché ; NaN quand le niveau manque), triés par instant. ``indice`` ne regarde jamais après l'instant demandé."""

    def __init__(self, t: np.ndarray, bid_px: np.ndarray, bid_sz: np.ndarray, ask_px: np.ndarray, ask_sz: np.ndarray):
        self.t = np.asarray(t, dtype=np.int64)
        self.bid_px, self.bid_sz = np.asarray(bid_px, dtype=np.float64), np.asarray(bid_sz, dtype=np.float64)
        self.ask_px, self.ask_sz = np.asarray(ask_px, dtype=np.float64), np.asarray(ask_sz, dtype=np.float64)

    @classmethod
    def depuis(cls, instantanes: Iterable[tuple[int, Sequence[Sequence[float]], Sequence[Sequence[float]]]]) -> Carnet:
        lignes = sorted(instantanes, key=lambda x: int(x[0]))
        n = len(lignes)
        t = np.zeros(n, dtype=np.int64)
        tableaux = [np.full((n, NIVEAUX), np.nan) for _ in range(4)]
        for k, (instant, bids, asks) in enumerate(lignes):
            t[k] = int(instant)
            for niveaux, prix, tailles in ((bids, tableaux[0], tableaux[1]), (asks, tableaux[2], tableaux[3])):
                for n_niveau, (px, sz) in enumerate(list(niveaux)[:NIVEAUX]):
                    prix[k, n_niveau], tailles[k, n_niveau] = float(px), float(sz)
        return cls(t, *tableaux)

    def __len__(self) -> int:
        return int(self.t.shape[0])

    def indice(self, instant_ms: int, age_max_ms: int) -> int | None:
        i = int(np.searchsorted(self.t, int(instant_ms), side="right")) - 1
        if i < 0 or int(instant_ms) - int(self.t[i]) > age_max_ms:
            return None
        return i

    def milieu(self, i: int) -> float:
        return (float(self.bid_px[i, 0]) + float(self.ask_px[i, 0])) / 2.0


class Transactions:
    """Transactions d'UN marché : instant d'échange (ms), prix, taille (unités du marché), côté du preneur (+1 achat,
    −1 vente), triées par instant (ordre d'arrivée conservé à instant égal)."""

    def __init__(self, t: np.ndarray, px: np.ndarray, sz: np.ndarray, cote: np.ndarray):
        self.t = np.asarray(t, dtype=np.int64)
        self.px, self.sz = np.asarray(px, dtype=np.float64), np.asarray(sz, dtype=np.float64)
        self.cote = np.asarray(cote, dtype=np.int8)

    @classmethod
    def depuis(cls, lignes: Iterable[Sequence[float]]) -> Transactions:
        tri = sorted(lignes, key=lambda x: int(x[0]))
        return cls(np.array([int(x[0]) for x in tri], dtype=np.int64), np.array([float(x[1]) for x in tri]),
                   np.array([float(x[2]) for x in tri]), np.array([int(x[3]) for x in tri], dtype=np.int8))

    def __len__(self) -> int:
        return int(self.t.shape[0])


@dataclass(frozen=True)
class Jambe:
    prix_moyen: float
    part_passive: float     # part de la quantité servie à notre prix posé (le reste au preneur)
    fin_ms: int


@dataclass(frozen=True)
class AllerRetour:
    cout_pb: float          # écart payé à l'entrée et à la sortie (contre le milieu des décisions) + frais
    net_pb: float           # ce que l'aller-retour rapporte, frais compris
    mouvement_pb: float     # mouvement du milieu entre les deux décisions, dans le sens de l'entrée
    part_passive: float     # moyenne des deux jambes
    ecart_pb: float         # écart acheteur-vendeur à la décision d'entrée


def _egaux(a: float, b: float) -> bool:
    return abs(a - b) <= _TOLERANCE_RELATIVE * max(abs(a), abs(b))


def prendre(carnet: Carnet, i: int, sens: int, quantite: float) -> float | None:
    """Prix moyen d'un ordre au preneur de ``quantite`` sur le carnet ``i`` (achat : niveaux vendeurs), ou ``None`` si
    les 5 niveaux visibles ne suffisent pas."""
    px, sz = (carnet.ask_px[i], carnet.ask_sz[i]) if sens > 0 else (carnet.bid_px[i], carnet.bid_sz[i])
    reste, montant = float(quantite), 0.0
    for p, s in zip(px, sz, strict=True):
        if not (math.isfinite(p) and math.isfinite(s)) or p <= 0 or s <= 0:
            break
        pris = min(reste, float(s))
        montant += pris * float(p)
        reste -= pris
        if reste <= 0:
            return montant / float(quantite)
    return None


def _file_devant(carnet: Carnet, i: int, sens: int, prix: float) -> float:
    px, sz = (carnet.bid_px[i], carnet.bid_sz[i]) if sens > 0 else (carnet.ask_px[i], carnet.ask_sz[i])
    visibles = [(float(p), float(s)) for p, s in zip(px, sz, strict=True) if math.isfinite(p) and math.isfinite(s)]
    if not visibles:
        return math.inf
    for p, s in visibles:
        if _egaux(p, prix):
            return s
    meilleur, dernier = visibles[0][0], visibles[-1][0]
    if (prix > meilleur) if sens > 0 else (prix < meilleur):
        return 0.0                              # meilleur que le meilleur : en tête
    if (prix < dernier) if sens > 0 else (prix > dernier):
        return math.inf                         # sorti des niveaux visibles : servi seulement à travers
    return 0.0                                  # niveau vide entre deux niveaux visibles : en tête


def jambe_preneur(carnet: Carnet, debut_ms: int, sens: int, quantite: float, *, latence_ms: int,
                  age_max_ms: int) -> Jambe | None:
    arrivee = int(debut_ms) + int(latence_ms)
    i = carnet.indice(arrivee, age_max_ms)
    if i is None:
        return None
    p = prendre(carnet, i, sens, quantite)
    return None if p is None else Jambe(p, 0.0, arrivee)


def jambe_passive(carnet: Carnet, transactions: Transactions, debut_ms: int, sens: int, quantite: float, *,
                  latence_ms: int, attente_ms: int, age_max_ms: int) -> Jambe | None:
    """Un ordre posé au meilleur prix de son côté à la décision ``debut_ms`` (règles du module)."""
    i0 = carnet.indice(debut_ms, age_max_ms)
    if i0 is None:
        return None
    prix = float(carnet.bid_px[i0, 0] if sens > 0 else carnet.ask_px[i0, 0])
    if not math.isfinite(prix) or prix <= 0:
        return None
    arrivee = int(debut_ms) + int(latence_ms)
    i1 = carnet.indice(arrivee, age_max_ms)
    if i1 is None:
        return None
    oppose = float(carnet.ask_px[i1, 0] if sens > 0 else carnet.bid_px[i1, 0])
    if math.isfinite(oppose) and ((oppose <= prix or _egaux(oppose, prix)) if sens > 0
                                  else (oppose >= prix or _egaux(oppose, prix))):
        p = prendre(carnet, i1, sens, quantite)
        return None if p is None else Jambe(p, 0.0, arrivee)
    devant = _file_devant(carnet, i1, sens, prix)
    fin_de_vie = int(debut_ms) + int(attente_ms) + int(latence_ms)
    a = int(np.searchsorted(transactions.t, arrivee, side="right"))
    b = int(np.searchsorted(transactions.t, fin_de_vie, side="right"))
    servi = 0.0
    for k in range(a, b):
        if int(transactions.cote[k]) != -sens:
            continue
        px = float(transactions.px[k])
        if not _egaux(px, prix):
            if (px < prix) if sens > 0 else (px > prix):
                return Jambe(prix, 1.0, int(transactions.t[k]))
            continue
        volume = float(transactions.sz[k])
        if devant > 0:
            mange = min(devant, volume)
            devant -= mange
            volume -= mange
        if volume > 0:
            servi = min(float(quantite), servi + volume)
            if servi >= float(quantite):
                return Jambe(prix, 1.0, int(transactions.t[k]))
    reste = float(quantite) - servi
    au_preneur = int(debut_ms) + int(attente_ms) + 2 * int(latence_ms)
    i2 = carnet.indice(au_preneur, age_max_ms)
    if i2 is None:
        return None
    p = prendre(carnet, i2, sens, reste)
    if p is None:
        return None
    return Jambe((servi * prix + reste * p) / float(quantite), servi / float(quantite), au_preneur)


def aller_retour(carnet: Carnet, transactions: Transactions, t_ms: int, sens: int, *, taille_usd: float, tenue_ms: int,
                 passif: bool, attente_ms: int, latence_ms: int, age_max_ms: int, frais_passif_pb: float,
                 frais_preneur_pb: float) -> AllerRetour | None:
    """Entrée décidée à ``t_ms`` dans le sens ``sens``, sortie décidée à ``t_ms + tenue_ms`` ; les deux jambes posées
    (``passif``) ou au preneur. Le coût se mesure contre le milieu de chaque décision, frais compris."""
    if tenue_ms < attente_ms + 2 * latence_ms:
        raise ValueError("la tenue doit laisser l'entrée finir (attente + 2 latences)")
    i0, i1 = carnet.indice(t_ms, age_max_ms), carnet.indice(t_ms + tenue_ms, age_max_ms)
    if i0 is None or i1 is None:
        return None
    m0, m1 = carnet.milieu(i0), carnet.milieu(i1)
    if not (math.isfinite(m0) and math.isfinite(m1)) or m0 <= 0 or m1 <= 0:
        return None
    quantite = float(taille_usd) / m0
    if passif:
        regles = {"latence_ms": latence_ms, "attente_ms": attente_ms, "age_max_ms": age_max_ms}
        entree = jambe_passive(carnet, transactions, t_ms, sens, quantite, **regles)
        sortie = jambe_passive(carnet, transactions, t_ms + tenue_ms, -sens, quantite, **regles)
    else:
        entree = jambe_preneur(carnet, t_ms, sens, quantite, latence_ms=latence_ms, age_max_ms=age_max_ms)
        sortie = jambe_preneur(carnet, t_ms + tenue_ms, -sens, quantite, latence_ms=latence_ms, age_max_ms=age_max_ms)
    if entree is None or sortie is None:
        return None
    frais = sum(j.part_passive * frais_passif_pb + (1.0 - j.part_passive) * frais_preneur_pb for j in (entree, sortie))
    paye_entree = sens * (entree.prix_moyen - m0) / m0 * 1e4
    paye_sortie = sens * (m1 - sortie.prix_moyen) / m1 * 1e4
    return AllerRetour(
        cout_pb=paye_entree + paye_sortie + frais,
        net_pb=sens * (sortie.prix_moyen - entree.prix_moyen) / entree.prix_moyen * 1e4 - frais,
        mouvement_pb=sens * (m1 - m0) / m0 * 1e4,
        part_passive=(entree.part_passive + sortie.part_passive) / 2.0,
        ecart_pb=(float(carnet.ask_px[i0, 0]) - float(carnet.bid_px[i0, 0])) / m0 * 1e4,
    )
