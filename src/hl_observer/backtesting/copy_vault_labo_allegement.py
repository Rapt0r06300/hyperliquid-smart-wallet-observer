"""Alleger la relecture du corpus de phase 2 SANS changer une valeur lue (2/12/2026).

POURQUOI. Mesure du 2/12/2026 sur le corpus du 19 au 29/11 : 4,31 Go de pic pour charger 871 170 carnets et les
metaordres, sur une machine qui oscille entre 3,5 et 8 Go libres a cote des collecteurs et du remplissage du coffre.
Le labo ne partait pas, ou il etait pagine. Trois gaspillages, tous sans effet sur les donnees :

  * un carnet relu du JSON pese 3 210 octets, dont 533 de chaines IDENTIQUES d'un carnet a l'autre (schema, source,
    connexion...) et des listes de niveaux reservees trop large par le decodeur (4 cases pour 2 valeurs, 8 pour 5) ;
  * 205 588 carnets etaient charges puis ecartes par la regle « une seule connexion par coin ». Elle ne lit pourtant
    que le premier instant, le dernier et l'ordre d'apparition de chaque connexion : un releve suffit a la faire
    tourner AVANT la lecture ;
  * la meme regle copiait chaque carnet garde alors que l'appelant jetait l'original (``copier=False`` cote regle).

Resultat mesure : 4,31 -> 2,6 Go, empreintes sha256 des metaordres, des carnets et de l'audit identiques avant et
apres. Ce module vit a part parce que ``copy_vault_labo_deux_phases`` est a son plafond de lignes.
"""
from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from typing import Any

from hl_observer.backtesting.copy_vault_coffre_vers_labo import une_seule_connexion_par_coin

# Champs dont la valeur se repete d'un enregistrement a l'autre. Les identifiants uniques (source_line,
# metaorder_id...) n'y sont pas : les partager ne gagnerait rien et gonflerait la table des chaines.
CHAINES_REPETEES_CARNET = ("coin", "connection_id", "instrument_identity_schema", "schema_version",
                           "reconciliation_status", "source", "data_origin", "_famille_coffre", "tier")
CHAINES_REPETEES_METAORDRE = ("coin", "vault", "action", "side", "leader_notional_semantics", "signal_source",
                              "signal_time_basis", "source_evidence_status", "source_safe_evidence_status")
CHAINES_REPETEES_EVENEMENT = ("action", "source")


def _partager(enregistrement: dict[str, Any], cles: Sequence[str]) -> None:
    for cle in cles:
        valeur = enregistrement.get(cle)
        if type(valeur) is str:
            enregistrement[cle] = sys.intern(valeur)


def alleger_carnet(carnet: dict[str, Any]) -> dict[str, Any]:
    """Le MEME carnet : chaines repetees en un seul exemplaire, listes de niveaux a la taille de leur contenu."""
    _partager(carnet, CHAINES_REPETEES_CARNET)
    for cote in ("bids5", "asks5"):
        niveaux = carnet.get(cote)
        if type(niveaux) is list:
            carnet[cote] = [list(niveau) if type(niveau) is list else niveau for niveau in niveaux][:]
    return carnet


def alleger_metaordre(ordre: dict[str, Any]) -> dict[str, Any]:
    """Le MEME metaordre : chaines repetees partagees, et un identifiant ecrit trois fois n'existe qu'une fois."""
    _partager(ordre, CHAINES_REPETEES_METAORDRE)
    evenements = ordre.get("member_events")
    if type(evenements) is not list:
        return ordre
    identifiants: dict[str, str] = {}
    for evenement in evenements:
        if type(evenement) is dict:
            _partager(evenement, CHAINES_REPETEES_EVENEMENT)
            if type(evenement.get("event_id")) is str:
                identifiants.setdefault(evenement["event_id"], evenement["event_id"])
    if type(ordre.get("member_event_ids")) is list:
        ordre["member_event_ids"] = [identifiants.get(x, x) if type(x) is str else x
                                     for x in ordre["member_event_ids"]][:]
    if type(ordre.get("first_event_id")) is str:
        ordre["first_event_id"] = identifiants.get(ordre["first_event_id"], ordre["first_event_id"])
    return ordre


class ReleveDesConnexions:
    """Ce que ``une_seule_connexion_par_coin`` garderait, SANS garder un carnet.

    ``voir`` se branche sur la lecture (``voir_carnet``) et rend toujours faux : rien n'entre en memoire. Par coin et
    par connexion il ne retient que quatre nombres -- premier instant, rang de lecture de ce premier carnet (c'est lui
    qui departage deux connexions de meme etendue, comme l'ordre d'apparition dans la liste triee), dernier instant,
    nombre de carnets. ``choisir`` ne recopie pas la regle : il la fait tourner sur un squelette de deux carnets par
    connexion, qui porte les memes bornes dans le meme ordre.
    """

    def __init__(self) -> None:
        self._vues: dict[str, dict[Any, list[int]]] = {}
        self._rang = 0

    def voir(self, coin: str, carnet: Mapping[str, Any]) -> bool:
        self._rang += 1
        ts = int(carnet["ts_ms"])
        identite = carnet.get("connection_id")
        fiche = self._vues.setdefault(coin, {}).get(identite)
        if fiche is None:
            self._vues[coin][identite] = [ts, self._rang, ts, 1]
            return False
        if ts < fiche[0]:
            fiche[0], fiche[1] = ts, self._rang
        if ts > fiche[2]:
            fiche[2] = ts
        fiche[3] += 1
        return False

    def choisir(self, coins: Sequence[str]) -> tuple[dict[str, set[Any]], dict[str, Any]]:
        """Rend, pour les seuls coins ou la regle ecarte quelque chose, les connexions a garder ; et l'audit EXACT
        de la regle. ``coins`` : ceux de la lecture, dans son ordre (un coin sans carnet retenu compte aussi)."""
        squelette = {
            coin: [{"ts_ms": ts, "connection_id": identite}
                   for identite, fiche in sorted(self._vues.get(coin, {}).items(), key=lambda kv: (kv[1][0], kv[1][1]))
                   for ts in (fiche[0], fiche[2])]
            for coin in coins
        }
        gardes, audit = une_seule_connexion_par_coin(squelette, copier=False)
        a_garder: dict[str, set[Any]] = {}
        gardes_total = ecartes = 0
        for coin, fiches in self._vues.items():
            retenues = {carnet["connection_id"] for carnet in gardes[coin]}
            gardes_total += sum(fiche[3] for identite, fiche in fiches.items() if identite in retenues)
            ecartes += sum(fiche[3] for identite, fiche in fiches.items() if identite not in retenues)
            if len(retenues) < len(fiches):
                a_garder[coin] = retenues
        return a_garder, dict(audit, carnets_gardes=gardes_total, ecartes_connexion_minoritaire=ecartes)
