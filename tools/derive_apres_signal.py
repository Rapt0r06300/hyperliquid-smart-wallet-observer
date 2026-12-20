"""Mouvement du prix APRES un signal Copy-Vault, mesure sur TOUS les signaux d'un corpus prepare (2/12/2026).

POURQUOI. Les trois candidats du 19/11 sont refutes hors echantillon. Leur decomposition dit : sur 287 trades le prix ne
va nulle part apres l'entree (-2,7 pb) et la perte est faite des couts (12 a 16 pb d'aller-retour) ; sur 30 et 45
trades le prix semble revenir contre le leader. Quelques dizaines de trades ne tranchent rien. La question de fond
est plus simple que toute strategie : apres l'entree d'un suiveur (signal + 60 s), le prix bouge-t-il, dans un sens ou
dans l'autre, de PLUS que ce que coute un aller-retour ? Si non, aucune regle de sortie ne sauvera la famille au
preneur ; si oui, on sait dans quelle case chercher.

COMMENT. Aucune strategie n'est rejouee : pour chaque signal on lit trois carnets avec les regles de l'evaluateur --
reference au plus tard au signal (30 s au plus), entree au premier carnet apres le delai de copie (60 s, 30 s de retard
au plus), sortie au premier carnet apres la duree, MEME connexion de bout en bout -- et on mesure le mouvement du
milieu de fourchette entre l'entree et la sortie, dans le sens du leader. Le cout compte est le demi-ecart a l'entree
et a la sortie plus les frais du preneur ; ni glissement ni budget, donc une borne HAUTE de ce qu'un trade garderait.

DISCIPLINE. Les cases, les durees, le partage des jours (decouverte / confirmation) et la regle sont ecrits dans un
pre-enregistrement AVANT la mesure. Des signaux serres voient le meme mouvement : l'intervalle se calcule sur des
grappes (coin, fenetre de la duree), pas sur des lignes. Une case retenue n'est qu'une piste a tester sur des jours
neufs. Calcul leger : aucun carnet n'est garde en memoire, seulement sept nombres par carnet.
"""
from __future__ import annotations

import argparse
import bisect
import datetime as dt
import hashlib
import json
import math
import sys
import time
from array import array
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

from hl_observer.collection.forward_poll_fills import is_local_forward_source  # noqa: E402
from hl_observer.normalization.l2_book import normalize_l2_levels, validate_l2_book_sides  # noqa: E402

SCHEMA = "hypersmart.derive_apres_signal.v1"
PRE = "DERIVE_APRES_SIGNAL_PREENREGISTREMENT.json"
RESULTAT = "DERIVE_APRES_SIGNAL_RESULTAT.json"
JOUR_MS = 86_400_000

#: Tout ce qui pourrait se choisir apres coup. Verrouille par ``tests/test_derive_apres_signal.py``.
PROTOCOLE: dict[str, Any] = {
    "horizons_s": [300, 900, 1800, 3600],
    "delai_de_copie_ms": 60_000, "retard_max_reference_ms": 30_000, "retard_max_cible_ms": 30_000,
    "seuil_penche": 0.2, "seuil_notionnel_usd": 100.0, "majeurs": ["BTC", "ETH", "SOL", "HYPE"],
    "frais_aller_retour_pb": 9.0,
    "decouverte_jours_utc": ["2026-11-19", "2026-11-20", "2026-11-21", "2026-11-22", "2026-11-23", "2026-11-24"],
    "confirmation_jours_utc": ["2026-11-25", "2026-11-26", "2026-11-27", "2026-11-28"],
    "regle": {"niveau": 0.99, "tirages": 2000, "graine": 20261202,
              "grappes_min_decouverte": 100, "grappes_min_confirmation": 50},
    "lecture_de_la_regle": "Une case est retenue pour un sens (suivre ou inverser) si, sur les jours de decouverte, elle "
                           "compte assez de grappes et que la borne basse de l'intervalle du net moyen est positive ; "
                           "puis si, sur les jours de confirmation, le net moyen est positif. 52 cases x 2 sens sont "
                           "regardees : une case retenue reste une piste a tester sur des jours neufs.",
}


def _nombre(valeur: Any) -> float:
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return math.nan
    try:
        return float(valeur) if math.isfinite(valeur) else math.nan
    except OverflowError:
        return math.nan


def _penche(carnet: Mapping[str, Any]) -> float:
    """(USD a l'achat - USD a la vente) / total sur les niveaux lus, comme l'evaluateur ; NaN si illisible."""
    bids = normalize_l2_levels(carnet.get("bids5"), side="bid")
    asks = normalize_l2_levels(carnet.get("asks5"), side="ask")
    if bids is None or asks is None or ("bid" in carnet) != ("ask" in carnet):
        return math.nan
    if "bid" in carnet and validate_l2_book_sides(carnet.get("bids5"), carnet.get("asks5"), bid=carnet.get("bid"),
                                                  ask=carnet.get("ask"))[1] is not None:
        return math.nan
    bid_usd = sum(prix * quantite for prix, quantite in bids)
    ask_usd = sum(prix * quantite for prix, quantite in asks)
    if bid_usd + ask_usd <= 0.0 or min(bid_usd, ask_usd) <= 0.0:
        return math.nan
    return (bid_usd - ask_usd) / (bid_usd + ask_usd)


class CarnetsCompacts:
    """Les carnets d'UN coin reduits a sept nombres chacun : la mesure n'a besoin de rien d'autre."""

    _COLONNES = ("ts", "bid", "ask", "penche", "connexion", "epoque", "causal")

    def __init__(self) -> None:
        self.ts, self.bid, self.ask, self.penche = array("q"), array("d"), array("d"), array("d")
        self.connexion, self.epoque, self.causal = array("l"), array("q"), array("b")
        self._identites: dict[Any, int] = {}

    def __len__(self) -> int:
        return len(self.ts)

    def ajouter(self, carnet: Mapping[str, Any]) -> None:
        self.ts.append(int(carnet["ts_ms"]))
        self.bid.append(_nombre(carnet.get("bid")))
        self.ask.append(_nombre(carnet.get("ask")))
        self.penche.append(_penche(carnet))
        self.connexion.append(self._identites.setdefault(carnet.get("connection_id"), len(self._identites)))
        epoque = carnet.get("l2_gap_epoch")
        self.epoque.append(epoque if type(epoque) is int else -1)
        reception = carnet.get("received_at_ms")
        exchange = carnet.get("exchange_ts_ms")
        connexion = carnet.get("connection_id")
        preuve = (carnet.get("causal_observation") is True and type(reception) is int
                  and reception == carnet["ts_ms"] and type(exchange) is int and 0 < exchange <= reception
                  and isinstance(connexion, str) and bool(connexion) and type(epoque) is int and epoque >= 0)
        self.causal.append(1 if preuve else 0)

    def trier(self) -> None:
        ordre = sorted(range(len(self.ts)), key=self.ts.__getitem__)        # stable : l'ordre de lecture departage
        for nom in self._COLONNES:
            colonne = getattr(self, nom)
            setattr(self, nom, array(colonne.typecode, (colonne[i] for i in ordre)))

    def milieu(self, i: int) -> float | None:
        bid, ask = self.bid[i], self.ask[i]
        return (bid + ask) / 2.0 if bid > 0.0 and ask > bid else None        # NaN echoue aux deux comparaisons


def mesurer_un_signal(carnets: CarnetsCompacts, signal_ms: int, direction: int, *, horizons_ms: Sequence[int],
                      delai_ms: int = PROTOCOLE["delai_de_copie_ms"],
                      retard_reference_ms: int = PROTOCOLE["retard_max_reference_ms"],
                      retard_cible_ms: int = PROTOCOLE["retard_max_cible_ms"]) -> dict[str, Any]:
    """Reference, entree, sorties : rend les mouvements en points de base dans le sens du leader, ou ``refus``."""
    i = bisect.bisect_right(carnets.ts, signal_ms) - 1
    if i < 0 or signal_ms - carnets.ts[i] > retard_reference_ms:
        return {"refus": "REFERENCE_ABSENTE_OU_PERIMEE"}
    if not carnets.causal[i]:
        return {"refus": "REFERENCE_NON_CAUSALE"}
    milieu_reference = carnets.milieu(i)
    if milieu_reference is None or math.isnan(carnets.penche[i]):
        return {"refus": "REFERENCE_ILLISIBLE"}
    cible = signal_ms + delai_ms
    j = bisect.bisect_left(carnets.ts, cible)
    if j >= len(carnets) or carnets.ts[j] - cible > retard_cible_ms:
        return {"refus": "ENTREE_ABSENTE_OU_PERIMEE"}
    if carnets.connexion[j] != carnets.connexion[i] or carnets.epoque[j] != carnets.epoque[i]:
        return {"refus": "CONNEXION_CHANGEE_AVANT_L_ENTREE"}
    if not carnets.causal[j]:
        return {"refus": "ENTREE_NON_CAUSALE"}
    milieu_entree = carnets.milieu(j)
    if milieu_entree is None:
        return {"refus": "ENTREE_ILLISIBLE"}
    demi_ecart_entree = (carnets.ask[j] - carnets.bid[j]) / 2.0 / milieu_entree * 1e4
    horizons: dict[int, dict[str, float] | None] = {}
    for horizon in horizons_ms:
        sortie = carnets.ts[j] + int(horizon)
        k = bisect.bisect_left(carnets.ts, sortie)
        milieu_sortie = None
        if (k < len(carnets) and carnets.ts[k] - sortie <= retard_cible_ms
                and carnets.connexion[k] == carnets.connexion[j] and carnets.epoque[k] == carnets.epoque[j]
                and carnets.causal[k]):
            milieu_sortie = carnets.milieu(k)
        if milieu_sortie is None:
            horizons[int(horizon)] = None
            continue
        horizons[int(horizon)] = {
            "mouvement_pb": direction * (milieu_sortie - milieu_entree) / milieu_entree * 1e4,
            "ecart_pb": demi_ecart_entree + (carnets.ask[k] - carnets.bid[k]) / 2.0 / milieu_sortie * 1e4,
        }
    return {"penche": direction * carnets.penche[i], "entree_ms": int(carnets.ts[j]),
            "delai_pb": direction * (milieu_entree - milieu_reference) / milieu_reference * 1e4,
            "demi_ecart_entree_pb": demi_ecart_entree, "horizons": horizons}


def case_de(penche: float, coin: str, notionnel_usd: float) -> tuple[str, str, str]:
    seuil = PROTOCOLE["seuil_penche"]
    sens = "DANS_LE_SENS" if penche >= seuil else "CONTRE" if penche <= -seuil else "NEUTRE"
    taille = _nombre(notionnel_usd)
    classe = ("TAILLE_INCONNUE" if not math.isfinite(taille) or taille <= 0 else
              "GROS" if taille >= PROTOCOLE["seuil_notionnel_usd"] else "PETIT")
    return sens, "MAJEUR" if coin in PROTOCOLE["majeurs"] else "AUTRE", classe


def grappes(lignes: Sequence[Mapping[str, Any]], *, horizon_ms: int) -> tuple[list[float], list[float]]:
    """Une valeur par (coin, fenetre de la duree) : la moyenne des signaux qui y tombent. Suivi, puis inverse."""
    par_grappe: dict[tuple[str, int], list[float]] = {}
    for ligne in lignes:
        somme = par_grappe.setdefault((ligne["coin"], ligne["entree_ms"] // int(horizon_ms)), [0.0, 0.0, 0.0])
        somme[0] += ligne["net_suivi_pb"]
        somme[1] += ligne["net_inverse_pb"]
        somme[2] += 1.0
    return [s[0] / s[2] for s in par_grappe.values()], [s[1] / s[2] for s in par_grappe.values()]


def intervalle(valeurs: Sequence[float], *, niveau: float = PROTOCOLE["regle"]["niveau"],
               tirages: int = PROTOCOLE["regle"]["tirages"], graine: int = PROTOCOLE["regle"]["graine"]) -> dict[str, Any]:
    """Moyenne et intervalle par reechantillonnage des grappes (percentiles). Meme graine, meme resultat."""
    n = len(valeurs)
    if n == 0:
        return {"n": 0, "moyenne": None, "bas": None, "haut": None}
    import numpy as np

    donnees = np.asarray(valeurs, dtype=float)
    hasard = np.random.default_rng(int(graine))
    moyennes = np.empty(int(tirages))
    lot = max(1, min(int(tirages), 4_000_000 // n))            # borne la memoire d'un lot de tirages
    for debut in range(0, int(tirages), lot):
        fin = min(int(tirages), debut + lot)
        moyennes[debut:fin] = donnees[hasard.integers(0, n, size=(fin - debut, n))].mean(axis=1)
    queue = (1.0 - float(niveau)) / 2.0 * 100.0
    return {"n": n, "moyenne": float(donnees.mean()), "bas": float(np.percentile(moyennes, queue)),
            "haut": float(np.percentile(moyennes, 100.0 - queue))}


def juger_case(decouverte: Mapping[str, Any], confirmation: Mapping[str, Any]) -> str:
    regle = PROTOCOLE["regle"]
    if decouverte["n"] < regle["grappes_min_decouverte"]:
        return "TROP_PEU_DE_GRAPPES"
    if decouverte["bas"] is None or decouverte["bas"] <= 0.0:
        return "RIEN"
    if (confirmation["n"] >= regle["grappes_min_confirmation"] and confirmation["moyenne"] is not None
            and confirmation["moyenne"] > 0.0):
        return "A_TESTER_SUR_DES_JOURS_NEUFS"
    return "NON_CONFIRMEE"


def _empreinte(contenu: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(contenu, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _jour(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).strftime("%Y-%m-%d")


def taille_au_signal(ordre: Mapping[str, Any]) -> float:
    """Montant connu au signal, ou cumul d'un membre à réception locale prouvée. NaN si inconnu."""
    if "leader_notional_usd_at_signal" in ordre:
        return _nombre(ordre.get("leader_notional_usd_at_signal"))
    signal = ordre.get("signal_ts_ms")
    for membre in ordre.get("member_events") or ():
        if (isinstance(membre, Mapping) and type(signal) is int and signal > 0
                and membre.get("causal_forward_eligible") is True and is_local_forward_source(membre.get("source"))
                and type(membre.get("local_receipt_at_ms")) is int and membre["local_receipt_at_ms"] == signal
                and type(membre.get("ts_ms")) is int and 0 < membre["ts_ms"] <= signal):
            return _nombre(membre.get("cumulative_leader_notional_usd"))
    return math.nan


def _lire_les_signaux(corpus: Path) -> dict[str, tuple[str, int, int, float, str, str]]:
    """Les signaux causaux d'un corpus prepare, par identifiant : (coin, instant, sens, taille au signal, leader,
    source). Un passage qui ne retient aucun metaordre."""
    from hl_observer.backtesting.copy_vault_labo_deux_phases import charger_tranches_preparees

    signaux: dict[str, tuple[str, int, int, float, str, str]] = {}

    def voir_signal(ordre: Mapping[str, Any]) -> bool:
        if (ordre.get("causal_forward_eligible") is True and is_local_forward_source(ordre.get("signal_source"))
                and ordre.get("signal_time_basis") == "LOCAL_RECEIPT"
                and type(ordre.get("direction")) is int and ordre["direction"] in (-1, 1)
                and type(ordre.get("signal_ts_ms")) is int and ordre["signal_ts_ms"] > 0):
            identite = str(ordre["metaorder_id"])
            signal = (
                str(ordre["coin"]), int(ordre["signal_ts_ms"]), int(ordre["direction"]),
                taille_au_signal(ordre), str(ordre.get("vault") or ""), str(ordre.get("signal_source") or ""))
            if identite in signaux:
                precedent = signaux[identite]
                if precedent[:3] != signal[:3] or precedent[4:] != signal[4:] or not (
                    precedent[3] == signal[3] or math.isnan(precedent[3]) and math.isnan(signal[3])
                ):
                    raise ValueError("identité de signal contradictoire")
            else:
                signaux[identite] = signal
        return False

    charger_tranches_preparees(corpus, garder=voir_signal, sans_carnets=True)
    return signaux


def _lire_le_corpus(corpus: Path, dire) -> tuple[list[tuple[str, int, int, float, str]], dict[str, CarnetsCompacts]]:
    """Trois passages qui ne retiennent aucun enregistrement : signaux, choix des connexions, carnets compacts.

    Un signal = (coin, instant, sens, taille au signal, leader, source). Le leader et la source ne servent pas a cette
    mesure-ci ; ils servent a ``tools/talent_des_leaders.py`` et ``tools/cases_fines_apres_signal.py``, qui relisent
    le corpus par la meme porte.
    """
    from hl_observer.backtesting.copy_vault_labo_allegement import ReleveDesConnexions
    from hl_observer.backtesting.copy_vault_labo_deux_phases import charger_tranches_preparees

    signaux = _lire_les_signaux(corpus)
    dire(f"signaux causaux distincts : {len(signaux):,}")
    instants: dict[str, list[int]] = {}
    for coin, ts, *_reste in signaux.values():
        instants.setdefault(coin, []).append(ts)
    for liste in instants.values():
        liste.sort()
    filtres = {"coins_utiles": set(instants), "instants_par_coin": instants, "sans_metaordres": True}
    releve = ReleveDesConnexions()
    _, coins_lus, _ = charger_tranches_preparees(corpus, voir_carnet=releve.voir, **filtres)
    connexions, audit = releve.choisir(list(coins_lus))
    dire(f"connexions choisies comme le labo : {audit['carnets_gardes']:,} carnets utiles, "
         f"{audit['ecartes_connexion_minoritaire']:,} ecartes")
    compacts: dict[str, CarnetsCompacts] = {}

    def voir_carnet(coin: str, carnet: Mapping[str, Any]) -> bool:
        if coin not in connexions or carnet.get("connection_id") in connexions[coin]:
            compacts.setdefault(coin, CarnetsCompacts()).ajouter(carnet)
        return False

    charger_tranches_preparees(corpus, voir_carnet=voir_carnet, **filtres)
    for carnets in compacts.values():
        carnets.trier()
    dire(f"carnets compacts : {sum(len(c) for c in compacts.values()):,} sur {len(compacts)} coins")
    return sorted(signaux.values(), key=lambda s: (s[1], s[0])), compacts


def _mesurer_tout(signaux, compacts, horizons_s: Sequence[int] | None = None,
                  ) -> tuple[dict[int, list[dict[str, Any]]], Counter, list[float]]:
    horizons_ms = [int(h) * 1000 for h in (PROTOCOLE["horizons_s"] if horizons_s is None else horizons_s)]
    frais = float(PROTOCOLE["frais_aller_retour_pb"])
    lignes: dict[int, list[dict[str, Any]]] = {h: [] for h in horizons_ms}
    refus: Counter[str] = Counter()
    delais: list[float] = []
    vide = CarnetsCompacts()
    for coin, signal_ms, direction, notionnel, leader, *reste in signaux:
        mesure = mesurer_un_signal(compacts.get(coin, vide), signal_ms, direction, horizons_ms=horizons_ms)
        if "refus" in mesure:
            refus[mesure["refus"]] += 1
            continue
        refus["MESURE"] += 1
        delais.append(mesure["delai_pb"])
        case = case_de(mesure["penche"], coin, notionnel)
        if case[2] == "TAILLE_INCONNUE":
            refus["TAILLE_INCONNUE"] += 1
        for horizon, sortie in mesure["horizons"].items():
            if sortie is None:
                refus[f"SORTIE_ABSENTE_{horizon // 1000}S"] += 1
                continue
            cout = sortie["ecart_pb"] + frais
            lignes[horizon].append({
                "coin": coin, "vault": leader, "entree_ms": mesure["entree_ms"], "jour": _jour(mesure["entree_ms"]),
                "case": case, "signal_ms": signal_ms, "sens": direction,
                "notionnel_usd": notionnel if math.isfinite(_nombre(notionnel)) and notionnel > 0 else None,
                "source": reste[0] if reste else "", "delai_pb": mesure["delai_pb"],
                "demi_ecart_entree_pb": mesure["demi_ecart_entree_pb"],
                "mouvement_pb": sortie["mouvement_pb"], "ecart_pb": sortie["ecart_pb"],
                "net_suivi_pb": sortie["mouvement_pb"] - cout, "net_inverse_pb": -sortie["mouvement_pb"] - cout,
            })
    return lignes, refus, delais


def _resumer(lignes: list[dict[str, Any]], horizon_ms: int) -> dict[str, Any]:
    periodes = {"decouverte": set(PROTOCOLE["decouverte_jours_utc"]), "confirmation": set(PROTOCOLE["confirmation_jours_utc"])}
    sortie: dict[str, Any] = {}
    for nom, jours in periodes.items():
        choisies = [ligne for ligne in lignes if ligne["jour"] in jours]
        suivi, inverse = grappes(choisies, horizon_ms=horizon_ms)
        n = len(choisies)
        sortie[nom] = {
            "signaux": n, "jours": len({ligne["jour"] for ligne in choisies}),
            "mouvement_moyen_pb": sum(ligne["mouvement_pb"] for ligne in choisies) / n if n else None,
            "ecart_moyen_pb": sum(ligne["ecart_pb"] for ligne in choisies) / n if n else None,
            "suivi": intervalle(suivi), "inverse": intervalle(inverse),
        }
    sortie["verdict_suivi"] = juger_case(sortie["decouverte"]["suivi"], sortie["confirmation"]["suivi"])
    sortie["verdict_inverse"] = juger_case(sortie["decouverte"]["inverse"], sortie["confirmation"]["inverse"])
    return sortie


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Mouvement du prix apres un signal Copy-Vault. PAPER, lecture seule.")
    geste = ap.add_mutually_exclusive_group(required=True)
    geste.add_argument("--pre-enregistrer", action="store_true")
    geste.add_argument("--mesurer", action="store_true")
    ap.add_argument("--espace", type=Path, required=True, help="dossier du rejeu (pre-enregistrement, resultat)")
    ap.add_argument("--corpus", type=Path, default=None, help="corpus prepare (defaut : <espace>/phase1)")
    a = ap.parse_args(argv)
    espace = a.espace.resolve()
    corpus = (a.corpus or espace / "phase1").resolve()
    print("=== MOUVEMENT DU PRIX APRES UN SIGNAL - PAPER / LECTURE SEULE ===", flush=True)

    if a.pre_enregistrer:
        contenu = {"schema": SCHEMA, "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "corpus": str(corpus),
                   "protocole": PROTOCOLE, "paper_read_only": True, "real_execution": False}
        contenu["empreinte_sha256"] = _empreinte(contenu)
        with (espace / PRE).open("x", encoding="utf-8", newline="\n") as flux:      # « x » : ne se reecrit pas
            flux.write(json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        print(f"  pre-enregistrement ecrit a {contenu['ecrit_a']} : {espace / PRE}")
        return 0

    pre = json.loads((espace / PRE).read_text(encoding="utf-8"))
    if pre["protocole"] != PROTOCOLE:
        print("[REFUS] le protocole du code n'est plus celui du pre-enregistrement.")
        return 2
    sortie = espace / RESULTAT
    if sortie.exists():
        print(f"[DEJA FAIT] {sortie.name} existe : la mesure ne se refait pas.")
        return 0
    from hl_observer.backtesting import copy_vault_v21_frozen as evaluateur

    constantes = (evaluateur.FROZEN_COPY_DELAY_MS, evaluateur.FROZEN_MAX_REFERENCE_LAG_MS, evaluateur.FROZEN_MAX_TARGET_LAG_MS)
    if constantes != (PROTOCOLE["delai_de_copie_ms"], PROTOCOLE["retard_max_reference_ms"], PROTOCOLE["retard_max_cible_ms"]):
        print(f"[REFUS] les delais de l'evaluateur ont change : {constantes}")
        return 2
    debut = time.time()
    signaux, compacts = _lire_le_corpus(corpus, lambda message: print(f"  {message}", flush=True))
    lignes, refus, delais = _mesurer_tout(signaux, compacts)
    resultat: dict[str, Any] = {
        "schema": SCHEMA, "ecrit_a": None, "pre_enregistrement_sha256": pre["empreinte_sha256"],
        "signaux": len(signaux), "comptes": dict(refus),
        "mouvement_pendant_le_delai_pb": {"n": len(delais), "moyenne": sum(delais) / len(delais) if delais else None},
        "horizons": {}, "cases_retenues": [], "paper_read_only": True, "real_execution": False,
    }
    for horizon_ms, du_horizon in lignes.items():
        cases: dict[str, Any] = {"TOUS": _resumer(du_horizon, horizon_ms)}
        for case in sorted({ligne["case"] for ligne in du_horizon if ligne["case"][2] != "TAILLE_INCONNUE"}):
            cases["/".join(case)] = _resumer([ligne for ligne in du_horizon if ligne["case"] == case], horizon_ms)
        resultat["horizons"][str(horizon_ms // 1000)] = cases
        for nom, resume in cases.items():
            for sens in ("suivi", "inverse"):
                if resume[f"verdict_{sens}"] == "A_TESTER_SUR_DES_JOURS_NEUFS":
                    resultat["cases_retenues"].append({"duree_s": horizon_ms // 1000, "case": nom, "sens": sens})
    resultat["conclusion"] = "CASES_A_TESTER" if resultat["cases_retenues"] else "AUCUNE_CASE"
    resultat["ecrit_a"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    resultat["duree_s"] = round(time.time() - debut, 1)
    with sortie.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(resultat, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    print(f"  signaux {len(signaux):,} | comptes {dict(refus)}")
    for duree, cases in resultat["horizons"].items():
        for periode in ("decouverte", "confirmation"):
            r = cases["TOUS"][periode]
            if not r["signaux"]:
                continue
            s, i = r["suivi"], r["inverse"]
            print(f"  {int(duree) // 60:>3} min | {periode:<12} | {r['signaux']:>6} signaux, {s['n']:>5} grappes | mouvement "
                  f"{r['mouvement_moyen_pb']:+6.1f} pb | ecart {r['ecart_moyen_pb']:5.1f} pb | net suivi {s['moyenne']:+6.1f} "
                  f"[{s['bas']:+.1f} ; {s['haut']:+.1f}] | net inverse {i['moyenne']:+6.1f} [{i['bas']:+.1f} ; {i['haut']:+.1f}]")
    print(f"  conclusion : {resultat['conclusion']} {resultat['cases_retenues'] or ''}")
    print(f"  ecrit : {sortie}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
