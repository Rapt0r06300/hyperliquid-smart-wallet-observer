"""Les marches a frais reduits d'Hyperliquid : un signal de leader y paie-t-il, aux VRAIS frais ? (2/12/2026). PAPER.

POURQUOI. Le rejeu du labo compte 4,5 points de base (pb) de frais par jambe sur TOUS les marches. Or le bareme
officiel (hyperliquid.gitbook.io, « Fees », relu le 2/12/2026) donne aux contrats deployes par des tiers (actions,
indices, matieres premieres : ``xyz:``, ``io:``, ``para:``...) un mode « growth » qui retire 90 % des frais : un compte
neuf y paie 0,9 pb par jambe au preneur. Nos fills le confirment : les leaders y paient exactement un cinquieme de
leur propre taux sur les cryptos. Les ecarts acheteur-vendeur y sont serres (SP500 0,2 pb, NVDA 0,8, TSLA 0,9). Un
aller-retour y coute donc 2 a 3 pb, contre 9 a 12 sur les cryptos. Les lois mesurees disent presque toutes
« l'information existe mais ne paie pas 9 a 12 pb » : la question se repose sur ces marches, que le moteur n'a jamais
vus (la famille ``position`` du coffre ne les couvre pas, donc aucun de leurs signaux n'etait classe).

CE QUE FAIT CET OUTIL, EN TROIS GESTES SEPARES.
  --lire             lit les fills des leaders dans le coffre, en flux et dans l'ordre ou NOUS les avons recus. Il en
                     tire (1) la TABLE DES FRAIS : pour chaque marche, le rapport entre ce que les leaders y paient et
                     ce que les memes leaders paient sur les cryptos, mesure sur les seuls jours de decouverte ; (2)
                     les SIGNAUX : le debut de chaque salve d'augmentations (dir « Open ... ») d'un leader sur un
                     contrat deploye par un tiers. Aucun prix de marche n'est lu.
  --pre-enregistrer  ecrit le protocole, l'empreinte de la table et celle des signaux. Une seule fois.
  --mesurer          lit les cotations (barres a la minute du magasin, vraies cotations acheteur et vendeur), entre
                     60 s apres le signal, sort apres 5, 15, 30 ou 60 minutes, retire l'ecart et les frais DU MARCHE,
                     et juge chaque case sur des grappes (marche, fenetre de la duree). Une seule fois.

CE QUE CA NE PROUVE PAS. Une case retenue n'est qu'un gel exploratoire : il lui faut ensuite un test en avant ecrit
d'avance sur des jours neufs, et un compte de 100 USD simule. Les fills de ces marches n'arrivent que par
l'interrogation periodique (retard median 2 a 3 minutes) : la mesure porte sur ce qu'un suiveur aurait VU, a
l'instant ou il l'aurait vu. Lecture seule : aucun ordre, aucune cle, aucune ecriture dans le coffre.
"""
from __future__ import annotations

import argparse
import calendar
import gzip
import hashlib
import heapq
import json
import math
import statistics
import sys
import time
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from hl_observer.datasets.flux_compresse import cle_d_origine, ouvrir_lecture

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import derive_apres_signal as base  # noqa: E402
from cases_fines_apres_signal import consensus_des_signaux  # noqa: E402

SCHEMA = "hypersmart.marches_frais_reduits.v1"
TABLE_DES_FRAIS = "TABLE_DES_FRAIS.json"
SIGNAUX = "SIGNAUX.jsonl.gz"  # zstd-ok: fichier de sortie de cet outil
PRE = "MARCHES_FRAIS_REDUITS_PREENREGISTREMENT.json"
RESULTAT = "MARCHES_FRAIS_REDUITS_RESULTAT.json"
LIGNES = "MARCHES_FRAIS_REDUITS_LIGNES.jsonl.gz"  # zstd-ok: fichier de sortie de cet outil
ESPACE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "marches_frais_reduits"
MAGASIN_BBO = Path("runtime") / "coffre_certifie" / "derives" / "magasin_barres" / "carnet_bbo"   # 4/12 : dans le coffre
MINUTE_MS = 60_000
JOUR_MS = 86_400_000
_STABLES = frozenset({"USDC", "USDH", "USDT0", "USDE"})
_COEUR = "\0coeur"

#: Tout ce qui pourrait se choisir apres coup. Verrouille par ``tests/test_marches_frais_reduits.py``.
PROTOCOLE: dict[str, Any] = {
    "population": "debuts de salves d'augmentation (dir Open Long / Open Short) des leaders suivis, sur les contrats "
                  "deployes par des tiers dont le multiplicateur de frais mesure est au plus 0,25 ; signal date de "
                  "NOTRE reception du premier fill de la salve",
    "ecart_des_salves_ms": 60_000, "tolerance_de_reception_ms": 1_000, "retard_max_de_reception_ms": 600_000,
    "delai_de_copie_ms": 60_000, "retard_max_des_cotations_ms": 120_000,
    "horizons_s": [300, 900, 1800, 3600],
    "frais_preneur_de_base_pb": 4.5, "multiplicateur_max": 0.25, "mesures_min_par_marche": 2,
    "fills_min_pour_le_taux_de_base": 5, "fills_min_pour_le_taux_du_marche": 3,
    "ecart_max_a_l_entree_pb": 3.0,
    "gros_ordre_usd": 10_000.0, "consensus": {"leaders": 3, "fenetre_ms": 60_000},
    "classes": ["TOUS", "GROS_ORDRE", "TROIS_LEADERS"],
    "coupes_descriptives": {"noms": ["PRENEUR", "PASSIF", "SEANCE_US", "HORS_SEANCE"],
                            "seance_us_utc": "du lundi au vendredi, de 14:30 a 21:00 UTC",
                            "role": "decrire seulement : aucune de ces coupes ne peut etre retenue ni gelee"},
    "decouverte_jours_utc": [f"2026-11-{jour:02d}" for jour in range(13, 22)],
    "confirmation_jours_utc": [f"2026-11-{jour:02d}" for jour in range(22, 30)],
    "regle": {"niveau_decouverte": 0.99, "niveau_confirmation": 0.95, "tirages": 2000, "graine": 20261202,
              "grappes_min_decouverte": 100, "grappes_min_confirmation": 50},
    "lecture_de_la_regle": "Trois classes x quatre durees x deux sens = 24 tests. Une case est retenue si, sur les "
                           "jours de decouverte, elle compte au moins 100 grappes (marche, fenetre de la duree) et que "
                           "la borne basse a 99 % du net moyen est positive, PUIS si, sur les jours de confirmation, "
                           "elle compte au moins 50 grappes et que la borne basse a 95 % est positive. Une case retenue "
                           "est un gel exploratoire : test en avant ecrit d'avance et compte de 100 USD simule ensuite.",
    "prix": "derniere cotation acheteur/vendeur de chaque minute (magasin de barres, famille bbo, place HL) : entree "
            "au prix vendeur (acheteur pour une vente) de la premiere cotation notee au moins 60 s apres le signal, "
            "sortie au prix oppose de la premiere cotation notee au moins la duree apres l'entree ; 120 s de retard "
            "au plus, sinon non mesurable",
    "frais": "compte neuf, preneur sur les deux jambes : 2 x 4,5 pb x multiplicateur du marche (table mesuree sur les "
             "jours de decouverte, gelee ensuite)",
}


def debut_du_jour_ms(jour: str) -> int:
    """00:00 UTC du jour ``AAAA-MM-JJ``, en millisecondes (jamais l'heure du PC)."""
    return calendar.timegm(time.strptime(jour, "%Y-%m-%d")) * 1000


# ------------------------------------------------------------------------------------------ marches et frais
def espace(coin: str) -> str:
    """``coeur`` (contrats operes par les validateurs), ``comptant``, ou le nom de la bourse deployee par un tiers."""
    coin = str(coin)
    if ":" in coin:
        return coin.split(":", 1)[0]
    return "comptant" if coin.startswith("@") or "/" in coin else "coeur"


def taux_de_frais_pb(fill: Mapping[str, Any]) -> float | None:
    """Frais payes / montant traite, en pb, pour un fill PRENEUR regle en dollars ; ``None`` sinon."""
    if fill.get("crossed") is not True or str(fill.get("feeToken") or "").upper() not in _STABLES:
        return None
    try:
        frais, prix, taille = float(fill["fee"]), float(fill["px"]), float(fill["sz"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (frais > 0.0 and prix > 0.0 and taille > 0.0):
        return None
    return frais / (prix * taille) * 1e4


def multiplicateurs(observations: Iterable[tuple[str, str, str, float]]) -> dict[str, dict[str, Any]]:
    """Par marche hors cryptos : le rapport median entre le taux qu'un leader y paie et le taux que LE MEME leader paie
    le meme jour sur les cryptos. Une observation = (leader, jour, marche, taux en pb)."""
    par_cle: dict[tuple[str, str, str], list[float]] = {}
    for vault, jour, coin, taux in observations:
        genre = espace(coin)
        if genre != "comptant":
            par_cle.setdefault((vault, jour, _COEUR if genre == "coeur" else coin), []).append(float(taux))
    bases = {(vault, jour): statistics.median(taux) for (vault, jour, coin), taux in par_cle.items()
             if coin == _COEUR and len(taux) >= PROTOCOLE["fills_min_pour_le_taux_de_base"]}
    rapports: dict[str, list[float]] = {}
    for (vault, jour, coin), taux in par_cle.items():
        reference = bases.get((vault, jour))
        if coin != _COEUR and reference and len(taux) >= PROTOCOLE["fills_min_pour_le_taux_du_marche"]:
            rapports.setdefault(coin, []).append(statistics.median(taux) / reference)
    table: dict[str, dict[str, Any]] = {}
    for coin, valeurs in sorted(rapports.items()):
        mediane = statistics.median(valeurs)
        table[coin] = {"multiplicateur": round(mediane, 6), "mesures": len(valeurs),
                       "reduit": bool(len(valeurs) >= PROTOCOLE["mesures_min_par_marche"]
                                      and mediane <= PROTOCOLE["multiplicateur_max"])}
    return table


def frais_aller_retour_pb(coin: str, table: Mapping[str, Mapping[str, Any]]) -> float | None:
    """Les frais d'un aller-retour au preneur pour un compte neuf sur ce marche, ou ``None`` hors de la population."""
    ligne = table.get(coin)
    if not ligne or ligne.get("reduit") is not True:
        return None
    return 2.0 * float(PROTOCOLE["frais_preneur_de_base_pb"]) * float(ligne["multiplicateur"])


# ------------------------------------------------------------------------------------------ les signaux
def debuts_de_salves(fills: Iterable[Sequence[Any]], etat: dict[tuple[str, str, int], list[Any]], *,
                     ecart_ms: int = PROTOCOLE["ecart_des_salves_ms"],
                     tolerance_ms: int = PROTOCOLE["tolerance_de_reception_ms"]) -> list[dict[str, Any]]:
    """Les debuts de salves, dans l'ordre de reception. Un fill = (recu, instant, leader, marche, sens, usd, preneur,
    identite). ``etat`` garde, par (leader, marche, sens), l'instant du dernier fill connu : il se transmet d'un lot au
    suivant. Un fill plus ancien que le dernier connu ne peut pas ouvrir de salve (il appartenait a une salve deja vue).
    La taille au signal ne compte que les fills recus avec le premier (a ``tolerance_ms`` pres), chacun une fois.
    Deux salves apprises au MEME instant (une interrogation en rapporte plusieurs d'un coup) font UN signal : le
    suiveur n'apprend qu'une chose ; ``dernier_debut_ms`` dit quand a commence la plus recente."""
    signaux: list[dict[str, Any]] = []
    for recu, instant, vault, coin, sens, usd, preneur, identite in fills:
        cle = (vault, coin, sens)
        connu = etat.get(cle)
        if connu is None or instant - connu[0] > ecart_ms:
            ouvert = connu[1] if connu is not None else None
            if ouvert is not None and recu - ouvert["signal_ms"] <= tolerance_ms:
                connu[0] = int(instant)
                ouvert["dernier_debut_ms"] = int(instant)
                if identite not in connu[2]:
                    connu[2].add(identite)
                    ouvert["usd"] += float(usd)
                    ouvert["fills"] += 1
                continue
            signal = {"coin": coin, "signal_ms": int(recu), "sens": int(sens), "usd": float(usd), "vault": vault,
                      "premier_fill_ms": int(instant), "dernier_debut_ms": int(instant), "preneur": bool(preneur),
                      "fills": 1}
            signaux.append(signal)
            etat[cle] = [int(instant), signal, {identite}]
            continue
        if instant > connu[0]:
            connu[0] = int(instant)
        signal = connu[1]
        if signal is None:
            continue
        if recu - signal["signal_ms"] > tolerance_ms:
            connu[1] = connu[2] = None                  # le signal est fige : plus rien ne s'y ajoute
        elif identite not in connu[2]:
            connu[2].add(identite)
            signal["usd"] += float(usd)
            signal["fills"] += 1
    return signaux


# ------------------------------------------------------------------------------------------ les cotations
def cotations(lignes: Iterable[tuple[str, int, float, float]]) -> dict[str, base.CarnetsCompacts]:
    """(marche, instant, acheteur, vendeur) -> cotations compactes par marche, une par minute (la plus recente)."""
    par_coin: dict[str, dict[int, tuple[int, float, float]]] = {}
    for coin, instant, bid, ask in lignes:
        minutes = par_coin.setdefault(coin, {})
        deja = minutes.get(int(instant) // MINUTE_MS)
        if deja is None or instant > deja[0]:
            minutes[int(instant) // MINUTE_MS] = (int(instant), float(bid), float(ask))
    compacts: dict[str, base.CarnetsCompacts] = {}
    for coin, minutes in par_coin.items():
        carnets = base.CarnetsCompacts()
        for minute in sorted(minutes):
            instant, bid, ask = minutes[minute]
            carnets.ts.append(instant)
            carnets.bid.append(bid)
            carnets.ask.append(ask)
            carnets.penche.append(0.0)                   # une barre ne porte pas la profondeur : neutre, jamais lu ici
            carnets.connexion.append(0)
            carnets.epoque.append(0)
            carnets.causal.append(1)                     # cotation recue en direct par nos collecteurs
        compacts[coin] = carnets
    return compacts


# ------------------------------------------------------------------------------------------ la mesure
def mesurer(signaux: Iterable[Mapping[str, Any]], compacts: Mapping[str, base.CarnetsCompacts],
            table: Mapping[str, Mapping[str, Any]]) -> tuple[dict[int, list[dict[str, Any]]], Counter]:
    """Une ligne par (signal, duree) mesurable : mouvement, ecart, frais du marche, net du suiveur et de l'inverse."""
    horizons_ms = [int(h) * 1000 for h in PROTOCOLE["horizons_s"]]
    retard = int(PROTOCOLE["retard_max_des_cotations_ms"])
    lignes: dict[int, list[dict[str, Any]]] = {h: [] for h in horizons_ms}
    comptes: Counter[str] = Counter()
    vide = base.CarnetsCompacts()
    for signal in signaux:
        frais = frais_aller_retour_pb(signal["coin"], table)
        if frais is None:
            comptes["MARCHE_HORS_FRAIS_REDUITS"] += 1
            continue
        retard_ms = int(signal["signal_ms"]) - int(signal.get("dernier_debut_ms", signal["premier_fill_ms"]))
        if retard_ms > PROTOCOLE["retard_max_de_reception_ms"]:
            comptes["RECU_TROP_TARD"] += 1
            continue
        mesure = base.mesurer_un_signal(
            compacts.get(signal["coin"], vide), int(signal["signal_ms"]), int(signal["sens"]), horizons_ms=horizons_ms,
            delai_ms=int(PROTOCOLE["delai_de_copie_ms"]), retard_reference_ms=retard, retard_cible_ms=retard)
        if "refus" in mesure:
            comptes[mesure["refus"]] += 1
            continue
        if 2.0 * mesure["demi_ecart_entree_pb"] > PROTOCOLE["ecart_max_a_l_entree_pb"]:
            comptes["ECART_TROP_LARGE_A_L_ENTREE"] += 1
            continue
        comptes["MESURE"] += 1
        for horizon, sortie in mesure["horizons"].items():
            if sortie is None:
                comptes[f"SORTIE_ABSENTE_{horizon // 1000}S"] += 1
                continue
            cout = sortie["ecart_pb"] + frais
            lignes[horizon].append({
                "coin": signal["coin"], "vault": signal["vault"], "signal_ms": int(signal["signal_ms"]),
                "sens": int(signal["sens"]), "usd": float(signal["usd"]), "preneur": bool(signal.get("preneur")),
                "consensus": int(signal.get("consensus", 1)),
                "retard_s": retard_ms / 1000.0,
                "entree_ms": mesure["entree_ms"], "jour": base._jour(mesure["entree_ms"]),
                "delai_pb": mesure["delai_pb"], "demi_ecart_entree_pb": mesure["demi_ecart_entree_pb"],
                "mouvement_pb": sortie["mouvement_pb"], "ecart_pb": sortie["ecart_pb"], "frais_pb": frais,
                "net_suivi_pb": sortie["mouvement_pb"] - cout, "net_inverse_pb": -sortie["mouvement_pb"] - cout,
            })
    return lignes, comptes


def classes(ligne: Mapping[str, Any]) -> list[str]:
    """Les classes du protocole auxquelles la ligne appartient (toujours ``TOUS``)."""
    sortie = ["TOUS"]
    if float(ligne["usd"]) >= PROTOCOLE["gros_ordre_usd"]:
        sortie.append("GROS_ORDRE")
    if int(ligne["consensus"]) >= PROTOCOLE["consensus"]["leaders"]:
        sortie.append("TROIS_LEADERS")
    return sortie


def juger(decouverte: Mapping[str, Any], confirmation: Mapping[str, Any]) -> str:
    regle = PROTOCOLE["regle"]
    if decouverte["n"] < regle["grappes_min_decouverte"]:
        return "TROP_PEU_DE_GRAPPES"
    if decouverte["bas"] is None or decouverte["bas"] <= 0.0:
        return "RIEN"
    if (confirmation["n"] >= regle["grappes_min_confirmation"] and confirmation["bas"] is not None
            and confirmation["bas"] > 0.0):
        return "A_GELER_POUR_UN_TEST_EN_AVANT"
    return "NON_CONFIRMEE"


def coupes(ligne: Mapping[str, Any]) -> list[str]:
    """Les coupes DESCRIPTIVES de la ligne (jamais decisionnelles) : premier fill preneur ou passif, seance americaine
    ou non."""
    instant = time.gmtime(int(ligne["entree_ms"]) / 1000)
    minutes = instant.tm_hour * 60 + instant.tm_min
    en_seance = instant.tm_wday < 5 and 14 * 60 + 30 <= minutes < 21 * 60
    return ["PRENEUR" if ligne.get("preneur") else "PASSIF", "SEANCE_US" if en_seance else "HORS_SEANCE"]


class Cumul:
    """Ce qu'il faut garder d'une case (classe, duree) pour la juger, sans garder ses lignes : une somme par grappe
    (marche, fenetre de la duree) et quelques totaux, pour chacune des deux periodes."""

    def __init__(self, horizon_ms: int) -> None:
        self.horizon_ms = int(horizon_ms)
        self._jours = {"decouverte": frozenset(PROTOCOLE["decouverte_jours_utc"]),
                       "confirmation": frozenset(PROTOCOLE["confirmation_jours_utc"])}
        self._periodes: dict[str, dict[str, Any]] = {
            nom: {"grappes": {}, "signaux": 0, "mouvement": 0.0, "ecart": 0.0, "frais": 0.0, "avec_frais": 0,
                  "jours": set(), "marches": set()} for nom in self._jours}

    def ajouter(self, ligne: Mapping[str, Any]) -> None:
        for nom, jours in self._jours.items():
            if ligne["jour"] not in jours:
                continue
            periode = self._periodes[nom]
            somme = periode["grappes"].setdefault((ligne["coin"], int(ligne["entree_ms"]) // self.horizon_ms), [0.0, 0.0, 0.0])
            somme[0] += ligne["net_suivi_pb"]
            somme[1] += ligne["net_inverse_pb"]
            somme[2] += 1.0
            periode["signaux"] += 1
            periode["mouvement"] += ligne["mouvement_pb"]
            periode["ecart"] += ligne["ecart_pb"]
            if "frais_pb" in ligne:
                periode["frais"] += ligne["frais_pb"]
                periode["avec_frais"] += 1
            periode["jours"].add(ligne["jour"])
            periode["marches"].add(ligne["coin"])
            return

    def resume(self) -> dict[str, Any]:
        regle = PROTOCOLE["regle"]
        niveaux = {"decouverte": regle["niveau_decouverte"], "confirmation": regle["niveau_confirmation"]}
        sortie: dict[str, Any] = {}
        for nom, periode in self._periodes.items():
            n = periode["signaux"]
            options = {"niveau": niveaux[nom], "tirages": regle["tirages"], "graine": regle["graine"]}
            sortie[nom] = {
                "signaux": n, "jours": len(periode["jours"]), "marches": len(periode["marches"]),
                "mouvement_moyen_pb": periode["mouvement"] / n if n else None,
                "ecart_moyen_pb": periode["ecart"] / n if n else None,
                "frais_moyens_pb": periode["frais"] / periode["avec_frais"] if periode["avec_frais"] else None,
                "suivi": base.intervalle([s[0] / s[2] for s in periode["grappes"].values()], **options),
                "inverse": base.intervalle([s[1] / s[2] for s in periode["grappes"].values()], **options),
            }
        sortie["verdict_suivi"] = juger(sortie["decouverte"]["suivi"], sortie["confirmation"]["suivi"])
        sortie["verdict_inverse"] = juger(sortie["decouverte"]["inverse"], sortie["confirmation"]["inverse"])
        return sortie


def resumer(lignes: Iterable[Mapping[str, Any]], horizon_ms: int) -> dict[str, Any]:
    """Decouverte et confirmation : signaux, mouvement, couts, net par grappe avec son intervalle, et les verdicts."""
    cumul = Cumul(horizon_ms)
    for ligne in lignes:
        cumul.ajouter(ligne)
    return cumul.resume()


# ------------------------------------------------------------------------------------------ lecture du coffre
def _charger_json():
    try:
        import orjson

        return orjson.loads
    except ImportError:                                            # pragma: no cover - orjson est dans tools/python
        return json.loads


def _index(racine: Path) -> list[dict[str, Any]]:
    index = json.loads((racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    return [s for s in index.get("shards", []) if "externe" not in str(s.get("shard")).lower()
            and "ironflow" not in str(s.get("shard")).lower()]


def _fills_d_un_shard(chemin: Path, comptes: Counter) -> Iterator[tuple[int, dict[str, Any]]]:
    """Les fills d'augmentation d'un ruban scelle, dans l'ordre du ruban (celui de notre reception)."""
    lire = _charger_json()
    with ouvrir_lecture(chemin, "rb") as flux:
        for brut in flux:
            if b"Open " not in brut:
                continue
            try:
                ligne = lire(brut)
                recu = int(ligne["received_at_ms"])
            except (ValueError, KeyError, TypeError):
                comptes["LIGNE_ILLISIBLE"] += 1
                continue
            yield recu, ligne


def fusionner_par_reception(rubans: Iterable[tuple[int, Any]]) -> Iterator[tuple[int, Any]]:
    """Fusionne des rubans deja ranges par instant de reception. Un ruban = (son premier instant, de quoi l'ouvrir) ;
    il n'est ouvert que lorsque la lecture atteint son premier instant (peu de fichiers ouverts a la fois, meme quand
    un ruban de trois jours en chevauche soixante de 35 minutes). A instant egal, le premier ouvert passe d'abord."""
    en_attente = sorted(enumerate(rubans), key=lambda couple: (couple[1][0], couple[0]))
    tas: list[tuple[int, int, Any, Iterator[tuple[int, Any]]]] = []
    suivant = rang = 0

    def ouvrir_le_suivant() -> None:
        nonlocal suivant, rang
        iterateur = iter(en_attente[suivant][1][1]())
        suivant += 1
        premier = next(iterateur, None)
        if premier is not None:
            heapq.heappush(tas, (premier[0], rang, premier[1], iterateur))
            rang += 1

    while tas or suivant < len(en_attente):
        if not tas:
            ouvrir_le_suivant()
            continue
        while suivant < len(en_attente) and en_attente[suivant][1][0] <= tas[0][0]:
            ouvrir_le_suivant()
        instant, _rang, contenu, iterateur = heapq.heappop(tas)
        prochain = next(iterateur, None)
        if prochain is not None:
            heapq.heappush(tas, (prochain[0], rang, prochain[1], iterateur))
            rang += 1
        yield instant, contenu


def lire_les_fills(racine: Path, debut_ms: int, fin_ms: int, comptes: Counter, dire) -> Iterator[dict[str, Any]]:
    """Tous les fills d'augmentation recus entre deux instants (un jour de marge avant), dans l'ordre EXACT de notre
    reception, tous rubans fusionnes (flux direct, interrogations ordinaires, interrogations de longue haleine)."""
    import functools

    rubans: list[tuple[int, Any]] = []
    for shard in sorted(_index(racine), key=lambda s: str(s.get("shard"))):
        if (shard.get("famille") != "fills_forward" or int(shard.get("ts_max_ms") or 0) < debut_ms - JOUR_MS
                or int(shard.get("ts_min_ms") or 0) > fin_ms):
            continue
        chemin = racine / shard["shard"]
        sonde = _fills_d_un_shard(chemin, Counter())
        premier = next(sonde, None)
        sonde.close()
        if premier is not None and premier[0] < fin_ms:
            rubans.append((premier[0], functools.partial(_fills_d_un_shard, chemin, comptes)))
    dire(f"rubans de fills a fusionner : {len(rubans)}")
    for lus, (recu, ligne) in enumerate(fusionner_par_reception(rubans), start=1):
        if recu >= fin_ms:
            break                                         # tout ce qui suit a ete recu apres la periode
        if lus % 2_000_000 == 0:
            dire(f"fills d'augmentation lus : {lus:,} (recus jusqu'au {base._jour(recu)})")
        if recu >= debut_ms - JOUR_MS:
            yield ligne


def _sens_de(ligne: Mapping[str, Any]) -> int:
    libelle = " ".join(str(ligne.get("dir") or "").strip().lower().split())
    return 1 if libelle == "open long" else -1 if libelle == "open short" else 0


def extraire(racine: Path, dire, ecrire) -> tuple[dict[str, dict[str, Any]], int, Counter]:
    """Un seul passage sur les fills : la table des frais (jours de decouverte) et les signaux (toute la periode),
    remis a ``ecrire`` au fil de la lecture des qu'ils ne peuvent plus changer (memoire bornee)."""
    jours = PROTOCOLE["decouverte_jours_utc"] + PROTOCOLE["confirmation_jours_utc"]
    debut_ms, fin_ms = debut_du_jour_ms(jours[0]), debut_du_jour_ms(jours[-1]) + JOUR_MS
    decouverte = set(PROTOCOLE["decouverte_jours_utc"])
    tolerance = int(PROTOCOLE["tolerance_de_reception_ms"])
    comptes: Counter[str] = Counter()
    echantillons: dict[tuple[str, str, str], list[float]] = {}
    etat: dict[tuple[str, str, int], list[Any]] = {}
    en_attente: list[dict[str, Any]] = []
    lot: list[tuple[Any, ...]] = []
    noms: dict[str, str] = {}

    def vider(*, fin: bool = False) -> None:
        en_attente.extend(debuts_de_salves(lot, etat))
        fige_avant = math.inf if fin else (lot[-1][0] - tolerance - 1 if lot else -math.inf)
        lot.clear()
        reste = []
        for signal in en_attente:
            if signal["signal_ms"] >= fige_avant:
                reste.append(signal)                     # un fill recu dans la seconde peut encore s'y ajouter
            elif debut_ms <= signal["signal_ms"] < fin_ms:
                ecrire(signal)
                comptes["SIGNAUX"] += 1
        en_attente[:] = reste

    for ligne in lire_les_fills(racine, debut_ms, fin_ms, comptes, dire):
        sens = _sens_de(ligne)
        coin, vault = str(ligne.get("coin") or ""), str(ligne.get("vault") or ligne.get("user") or "")
        genre = espace(coin)
        if not sens or not coin or not vault or genre == "comptant":
            comptes["HORS_SUJET"] += 1
            continue
        if ligne.get("is_snapshot") is True or ligne.get("isSnapshot") is True:
            comptes["IMAGE_INITIALE_NON_CAUSALE"] += 1
            continue
        recu = int(ligne["received_at_ms"])
        jour = base._jour(recu)
        taux = taux_de_frais_pb(ligne)
        if taux is not None and jour in decouverte:
            echantillon = echantillons.setdefault((vault, jour, _COEUR if genre == "coeur" else coin), [])
            if len(echantillon) < 60:
                echantillon.append(taux)
        if genre == "coeur":
            comptes["FILLS_CRYPTO"] += 1
            continue
        try:
            instant, prix, taille = int(ligne["ts_ms"]), float(ligne["px"]), float(ligne["sz"])
        except (KeyError, TypeError, ValueError):
            comptes["CHAMP_MANQUANT"] += 1
            continue
        if prix <= 0.0 or taille <= 0.0:
            comptes["CHAMP_MANQUANT"] += 1
            continue
        comptes["FILLS_HORS_CRYPTO"] += 1
        vault, coin = noms.setdefault(vault, vault), noms.setdefault(coin, coin)       # une seule copie de chaque nom
        lot.append((recu, instant, vault, coin, sens, prix * taille, ligne.get("crossed") is True,
                    hash((ligne.get("tid"), instant, prix, taille))))
        if len(lot) >= 200_000:
            vider()
    vider(fin=True)
    table = multiplicateurs((vault, jour, "BTC" if coin == _COEUR else coin, taux)
                            for (vault, jour, coin), liste in echantillons.items() for taux in liste)
    return table, comptes["SIGNAUX"], comptes


def lire_les_cotations(racine: Path, coins: set[str], debut_ms: int, fin_ms: int, dire) -> Iterator[tuple[str, int, float, float]]:
    """Les barres du magasin (famille bbo, place HL) des marches demandes : (marche, instant, acheteur, vendeur)."""
    import numpy as np

    shards = [s for s in _index(racine) if s.get("famille") == "bbo" and int(s.get("ts_max_ms") or 0) >= debut_ms
              and int(s.get("ts_min_ms") or 0) <= fin_ms]
    manquants = 0
    for rang, shard in enumerate(sorted(shards, key=lambda s: s["shard"]), start=1):
        fichier = racine / MAGASIN_BBO / f"{cle_d_origine(shard)}.npz"   # 4/12 : clé stable après zstd
        if not fichier.is_file():
            manquants += 1
            continue
        with np.load(fichier, allow_pickle=False) as z:
            if "q_minute" not in z.files or not z["q_minute"].size:
                continue
            places = z["q_places"].tolist()
            if "HL" not in places:
                continue
            noms = z["q_coins"].tolist()
            voulus = [i for i, nom in enumerate(noms) if nom in coins]
            if not voulus:
                continue
            garde = (z["q_place"] == places.index("HL")) & np.isin(z["q_coin"], voulus)
            for code, instant, bid, ask in zip(z["q_coin"][garde].tolist(), z["q_ts_fin"][garde].tolist(),
                                               z["q_bid_fin"][garde].tolist(), z["q_ask_fin"][garde].tolist(), strict=True):
                if debut_ms <= instant <= fin_ms and bid > 0.0 and ask > bid:
                    yield noms[code], int(instant), bid, ask
        if rang % 400 == 0 or rang == len(shards):
            dire(f"fichiers de barres lus : {rang}/{len(shards)} ({manquants} absents du magasin)")


# ------------------------------------------------------------------------------------------ les ecritures
def _ecrire_une_fois(chemin: Path, contenu: Mapping[str, Any]) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


def _sha_du_fichier(chemin: Path) -> str:
    empreinte = hashlib.sha256()
    with chemin.open("rb") as flux:
        for bloc in iter(lambda: flux.read(1 << 20), b""):
            empreinte.update(bloc)
    return empreinte.hexdigest()


def _signaux(chemin: Path) -> Iterator[dict[str, Any]]:
    """Les signaux ecrits par le geste --lire, un par un (jamais tous en memoire)."""
    lire = _charger_json()
    with ouvrir_lecture(chemin, "rb") as flux:
        for brut in flux:
            if brut.strip():
                yield lire(brut)


def _geste_lire(racine: Path, espace_de_travail: Path, dire) -> int:
    if (espace_de_travail / TABLE_DES_FRAIS).exists() or (espace_de_travail / SIGNAUX).exists():
        print("[REFUS] la table des frais ou les signaux existent deja : ils ne se reecrivent pas.")
        return 2
    debut = time.time()
    espace_de_travail.mkdir(parents=True, exist_ok=True)
    provisoire = espace_de_travail / (SIGNAUX + ".partial")
    with gzip.open(provisoire, "wt", encoding="utf-8", newline="\n") as flux:
        table, nombre, comptes = extraire(
            racine, dire, lambda signal: flux.write(json.dumps(signal, ensure_ascii=False, sort_keys=True) + "\n"))
    provisoire.replace(espace_de_travail / SIGNAUX)
    contenu = {"schema": SCHEMA, "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "table": table,
               "jours_de_mesure": PROTOCOLE["decouverte_jours_utc"], "comptes_de_lecture": dict(comptes),
               "paper_read_only": True, "real_execution": False}
    contenu["empreinte_sha256"] = base._empreinte(contenu)
    _ecrire_une_fois(espace_de_travail / TABLE_DES_FRAIS, contenu)
    reduits = sorted(coin for coin, ligne in table.items() if ligne["reduit"])
    print(f"  fills lus : {comptes['FILLS_HORS_CRYPTO']:,} hors cryptos, {comptes['FILLS_CRYPTO']:,} sur les cryptos "
          f"({round(time.time() - debut)} s)")
    print(f"  marches mesures : {len(table)} | a frais reduits : {len(reduits)} | signaux : {nombre:,}")
    par_espace = Counter(espace(coin) for coin in reduits)
    print(f"  marches a frais reduits par bourse : {dict(par_espace)}")
    chers = sorted((coin, ligne["multiplicateur"]) for coin, ligne in table.items()
                   if ligne["mesures"] >= PROTOCOLE["mesures_min_par_marche"] and not ligne["reduit"])
    print(f"  marches mesures NON reduits : {chers[:30]}")
    return 0


def _geste_pre_enregistrer(espace_de_travail: Path) -> int:
    table, signaux = espace_de_travail / TABLE_DES_FRAIS, espace_de_travail / SIGNAUX
    if not table.is_file() or not signaux.is_file():
        print("[REFUS] la table des frais et les signaux doivent exister avant le protocole (geste --lire).")
        return 2
    contenu = {"schema": SCHEMA, "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "protocole": PROTOCOLE,
               "table_des_frais_sha256": json.loads(table.read_text(encoding="utf-8"))["empreinte_sha256"],
               "signaux_sha256": _sha_du_fichier(signaux), "paper_read_only": True, "real_execution": False,
               "ce_qui_a_ete_vu_avant": "les frais payes par les leaders, les ecarts acheteur-vendeur de trois jours, "
                                        "le nombre de fills et leur retard de reception ; aucun mouvement de prix "
                                        "apres un signal sur ces marches"}
    contenu["empreinte_sha256"] = base._empreinte(contenu)
    try:
        _ecrire_une_fois(espace_de_travail / PRE, contenu)
    except FileExistsError:
        print(f"[REFUS] deja pre-enregistre : {espace_de_travail / PRE} (un protocole ne se reecrit jamais).")
        return 2
    print(f"  protocole ecrit a {contenu['ecrit_a']} | empreinte {contenu['empreinte_sha256']}")
    return 0


def _geste_mesurer(racine: Path, espace_de_travail: Path, dire) -> int:
    try:
        pre = json.loads((espace_de_travail / PRE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("[REFUS] pas de protocole ecrit d'avance (geste --pre-enregistrer).")
        return 2
    if pre["protocole"] != PROTOCOLE:
        print("[REFUS] le protocole du code n'est plus celui du pre-enregistrement.")
        return 2
    sortie = espace_de_travail / RESULTAT
    if sortie.exists():
        print(f"[DEJA FAIT] {sortie.name} existe : la mesure ne se refait pas.")
        return 0
    contenu_table = json.loads((espace_de_travail / TABLE_DES_FRAIS).read_text(encoding="utf-8"))
    if contenu_table["empreinte_sha256"] != pre["table_des_frais_sha256"] \
            or _sha_du_fichier(espace_de_travail / SIGNAUX) != pre["signaux_sha256"]:
        print("[REFUS] la table des frais ou les signaux ne sont plus ceux du pre-enregistrement.")
        return 2
    debut = time.time()
    table = contenu_table["table"]
    reduits = {coin for coin, ligne in table.items() if ligne["reduit"]}
    cles: list[tuple[str, int, int, float, str]] = []
    tous = 0
    for signal in _signaux(espace_de_travail / SIGNAUX):
        tous += 1
        if signal["coin"] in reduits:
            cles.append((signal["coin"], int(signal["signal_ms"]), int(signal["sens"]), float(signal["usd"]), signal["vault"]))
    dire(f"signaux : {tous:,} dont {len(cles):,} sur les {len(reduits)} marches a frais reduits")
    consensus = consensus_des_signaux(cles, fenetre_ms=PROTOCOLE["consensus"]["fenetre_ms"])
    debut_ms = min((cle[1] for cle in cles), default=0) - 10 * MINUTE_MS
    fin_ms = max((cle[1] for cle in cles), default=0) + (max(PROTOCOLE["horizons_s"]) + 600) * 1000
    del cles
    compacts = cotations(lire_les_cotations(racine, reduits, debut_ms, fin_ms, dire))
    dire(f"cotations : {sum(len(c) for c in compacts.values()):,} minutes sur {len(compacts)} marches")
    horizons_ms = [int(h) * 1000 for h in PROTOCOLE["horizons_s"]]
    noms_des_coupes = PROTOCOLE["coupes_descriptives"]["noms"]
    cumuls = {(h, nom): Cumul(h) for h in horizons_ms for nom in PROTOCOLE["classes"] + noms_des_coupes}
    comptes: Counter[str] = Counter({"MARCHE_HORS_FRAIS_REDUITS": tous - len(consensus)})

    def traiter(paquet: list[dict[str, Any]], flux) -> None:
        lignes, comptes_du_paquet = mesurer(paquet, compacts, table)
        comptes.update(comptes_du_paquet)
        for horizon_ms, du_horizon in lignes.items():
            for ligne in du_horizon:
                for nom in classes(ligne) + coupes(ligne):
                    cumuls[(horizon_ms, nom)].ajouter(ligne)
                flux.write(json.dumps({"duree_s": horizon_ms // 1000, **ligne}, ensure_ascii=False, sort_keys=True) + "\n")

    with gzip.open(espace_de_travail / (LIGNES + ".partial"), "wt", encoding="utf-8", newline="\n") as flux:
        paquet: list[dict[str, Any]] = []
        rang = 0
        for signal in _signaux(espace_de_travail / SIGNAUX):
            if signal["coin"] not in reduits:
                continue
            signal["consensus"] = consensus[rang]
            rang += 1
            paquet.append(signal)
            if len(paquet) >= 20_000:
                traiter(paquet, flux)
                paquet = []
        traiter(paquet, flux)
    if not comptes["MESURE"]:
        # Un resultat ne s'ecrit qu'une fois : un magasin absent ou un defaut de lecture ne doit pas consommer ce regard.
        (espace_de_travail / (LIGNES + ".partial")).unlink()
        print(f"[RIEN A MESURER] aucun signal n'a trouve ses cotations : rien n'est ecrit. Comptes : {dict(comptes)}")
        return 3
    (espace_de_travail / (LIGNES + ".partial")).replace(espace_de_travail / LIGNES)
    resultat: dict[str, Any] = {
        "schema": SCHEMA, "pre_enregistrement_sha256": pre["empreinte_sha256"], "signaux": tous,
        "signaux_sur_les_marches_a_frais_reduits": len(consensus), "marches_a_frais_reduits": len(reduits),
        "comptes": dict(comptes), "horizons": {}, "descriptif_non_decisionnel": {}, "cases_retenues": [], "tests": 0,
        "paper_read_only": True, "real_execution": False,
    }
    for horizon_ms in horizons_ms:
        bloc: dict[str, Any] = {}
        for nom in PROTOCOLE["classes"]:
            resume = cumuls[(horizon_ms, nom)].resume()
            bloc[nom] = resume
            for sens in ("suivi", "inverse"):
                resultat["tests"] += 1
                if resume[f"verdict_{sens}"] == "A_GELER_POUR_UN_TEST_EN_AVANT":
                    resultat["cases_retenues"].append({"duree_s": horizon_ms // 1000, "classe": nom, "sens": sens})
        resultat["horizons"][str(horizon_ms // 1000)] = bloc
        resultat["descriptif_non_decisionnel"][str(horizon_ms // 1000)] = {
            nom: {cle: valeur for cle, valeur in cumuls[(horizon_ms, nom)].resume().items() if not cle.startswith("verdict")}
            for nom in noms_des_coupes}
    resultat["conclusion"] = "CASES_A_GELER" if resultat["cases_retenues"] else "AUCUNE_CASE"
    resultat["ecrit_a"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    resultat["duree_s"] = round(time.time() - debut, 1)
    _ecrire_une_fois(sortie, resultat)
    print(f"  {len(consensus):,} signaux sur les marches a frais reduits | comptes : {dict(comptes.most_common(12))}")

    def dire_bloc(nom: str, r: Mapping[str, Any], verdicts: str) -> None:
        d, k = r["decouverte"], r["confirmation"]
        if not d["signaux"]:
            print(f"    {nom:<14} aucun signal mesurable")
            return
        s, i, ks, ki = d["suivi"], d["inverse"], k["suivi"], k["inverse"]
        suite = "-" if ks["moyenne"] is None else (
            f"suivre {ks['moyenne']:+.1f} [{ks['bas']:+.1f} ; {ks['haut']:+.1f}] / inverser {ki['moyenne']:+.1f} "
            f"[{ki['bas']:+.1f} ; {ki['haut']:+.1f}] ({ks['n']} grappes)")
        print(f"    {nom:<14} {s['n']:>5} grappes, {d['signaux']:>6} signaux | mouvement {d['mouvement_moyen_pb']:+5.1f} pb, "
              f"ecart {d['ecart_moyen_pb']:.1f}, frais {d['frais_moyens_pb']:.1f} | suivre {s['moyenne']:+5.1f} "
              f"[{s['bas']:+.1f} ; {s['haut']:+.1f}] | inverser {i['moyenne']:+5.1f} [{i['bas']:+.1f} ; {i['haut']:+.1f}] | "
              f"confirmation : {suite}{verdicts}")

    for duree, bloc in resultat["horizons"].items():
        print(f"  --- {int(duree) // 60} min ---")
        for nom, r in bloc.items():
            dire_bloc(nom, r, f" | {r['verdict_suivi']} / {r['verdict_inverse']}")
        for nom, r in resultat["descriptif_non_decisionnel"][duree].items():
            dire_bloc(f"({nom})", r, "")
    print(f"  conclusion : {resultat['conclusion']} {resultat['cases_retenues'] or ''} ({resultat['tests']} tests)")
    print(f"  ecrit : {sortie}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Marches a frais reduits d'Hyperliquid. PAPER, lecture seule.")
    geste = ap.add_mutually_exclusive_group(required=True)
    geste.add_argument("--lire", action="store_true", help="table des frais et signaux, depuis les fills du coffre")
    geste.add_argument("--pre-enregistrer", action="store_true")
    geste.add_argument("--mesurer", action="store_true")
    ap.add_argument("--root", type=Path, default=RACINE)
    ap.add_argument("--espace", type=Path, default=None, help="dossier des ecritures (defaut : rapports du labo)")
    a = ap.parse_args(argv)
    racine = a.root.resolve()
    espace_de_travail = (a.espace or racine / ESPACE).resolve()
    dire = lambda message: print(f"  {time.strftime('%H:%M:%S')} {message}", flush=True)   # noqa: E731
    print("=== MARCHES A FRAIS REDUITS - PAPER / LECTURE SEULE ===", flush=True)
    if a.lire:
        return _geste_lire(racine, espace_de_travail, dire)
    if a.pre_enregistrer:
        return _geste_pre_enregistrer(espace_de_travail)
    return _geste_mesurer(racine, espace_de_travail, dire)


if __name__ == "__main__":
    raise SystemExit(main())
