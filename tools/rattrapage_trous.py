#!/usr/bin/env python3
"""REBOUCHER LES TROUS DU COFFRE, À LA SECONDE, AVEC LA VRAIE SOURCE (5/12/2026).

Florent, le 5/12/2026 : « il faut vraiment chercher comme reproduire les données à la seconde, d'où le nom
rattrapage il doit faire en sorte que tout le coffre fort n'ai aucun trou dans aucune donnée ! »

ENTRÉE : la carte des trous (`carte_des_trous.py`), lue dans le contenu RÉEL du coffre.
POUR CHAQUE TROU, la source qui sait reproduire CETTE donnée, à l'identique — jamais une estimation :
* funding horaire    -> API Hyperliquid `fundingHistory`, fenêtre exacte du trou ;
* bougies            -> API Hyperliquid `candleSnapshot`, fenêtre exacte, dans la profondeur que l'API garde ;
* trades du marché   -> tiroir EXTERNE CryptoHFTData déjà au coffre (identifiant de trade et milliseconde de
                        Hyperliquid), seulement dans les minutes où le coffre n'a AUCUN trade de ce coin.
Les lignes vont dans des fichiers que le Certificateur scelle lui-même (étape 2/5), avec leur provenance.

STATUT DE CHAQUE TROU, jamais deviné :
* COMBLE              — la source avait la donnée : N lignes déposées pour scellement ;
* SOURCE_VIDE         — la source n'a rien non plus sur cette fenêtre : ce n'était pas une donnée perdue
                        (coin sans trade ces minutes-là, marché fermé, coin pas encore coté) ;
* HORS_PORTEE         — la source ne remonte pas si loin (ex. : l'API ne garde que 5 000 bougies par série) ;
* PARTIEL_SOURCE      — au moins un pas fixe attendu manque : aucune ligne de cette fenêtre n'est déclarée complète ;
* PARTIEL_ARCHIVE     — des jours d'archive valides sont déposés, mais au moins un jour requis reste absent/illisible ;
* PARTIEL_OI          — les marques sont conservées, mais la couverture OI exacte est incomplète ;
* HORS_PORTEE_PARTIELLE — suffixe accessible déposé, préfixe ancien explicitement laissé ouvert ;
* ECHEC               — réseau ou débit : retenté au passage suivant.
Les familles SANS source gratuite (carnets, meilleurs prix…) sont dites telles quelles dans le bilan.

PAPER / LECTURE SEULE : endpoints publics `fundingHistory` et `candleSnapshot` ; fichiers externes déjà présents.
Aucune clé, aucun ordre, aucune signature. Le débit est partagé avec les collecteurs : ils passent d'abord.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import stat
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

ETAT = Path("runtime") / "data" / "rattrapage_trous_etat.json"
INVENTAIRE = Path("runtime") / "data" / "rattrapage_inventaire.json"
SORTIE_FUNDING = Path("runtime") / "history" / "funding_1h.jsonl"
SORTIES_BOUGIES = {i: Path("runtime") / "history" / f"candles_{i}.jsonl" for i in ("5m", "1h", "4h", "1d")}
#: les bougies du comptant ont leur propre fichier et leur propre famille (`rattrapage_comptant.py`)
SORTIE_BOUGIES_COMPTANT = Path("runtime") / "history" / "candles_comptant_1h.jsonl"
#: comme les autres sources externes du coffre (`coffre_donnees_externes.py`) : dans runtime/history, source
#: « EXTERNE_… », jamais une heure de réception (ce n'est pas une observation d'Alina), jamais causal
SORTIE_TRADES = Path("runtime") / "history" / "externe_cryptohftdata_trades.jsonl"
SOURCE_TRADES = "EXTERNE_CRYPTOHFTDATA"
SORTIE_CONTEXTES = Path("runtime") / "history" / "externe_cryptohftdata_asset_ctx.jsonl"
PROVENANCE = {"data_origin": "EXTERNAL_HISTORICAL", "causal_observation": False, "causal_forward_eligible": False}
#: l'API ne rend que les 5 000 dernières bougies d'une série
PROFONDEUR_BOUGIES = 5000
MINUTE_MS, HEURE_MS = 60_000, 3_600_000

#: CE QUE CHAQUE FAMILLE PEUT RETROUVER. Écrit une fois, affiché à chaque passage : aucune famille n'est oubliée.
REGISTRE: dict[str, dict[str, str]] = {
    "funding_history": {"etat": "REBOUCHEE", "source": "API Hyperliquid fundingHistory", "exactitude": "exacte"},
    "candle": {"etat": "REBOUCHEE", "source": "API Hyperliquid candleSnapshot (5m, 1h, 4h, 1d)",
               "exactitude": "exacte, dans les 5 000 dernières bougies de chaque série"},
    "trades_marche": {"etat": "REBOUCHEE", "source": "tiroir externe CryptoHFTData (au coffre)",
                      "exactitude": "exacte : identifiant de trade et milliseconde Hyperliquid (sans hash)"},
    "candle_comptant": {"etat": "REBOUCHEE", "source": "API Hyperliquid candleSnapshot (comptant, 1h)",
                        "exactitude": "exacte, dans les 5 000 dernières bougies (≈ 208 jours)"},
    "fills_forward": {"etat": "VERIFIEE_A_LA_SOURCE", "source": "API userFillsByTime, vault par vault (verifier_fills.py)",
                      "exactitude": "exacte à la ms ; seuls les fills absents sont ajoutés (famille fills_backfill) ; "
                                    "l'API ne rend que les 10 000 derniers fills d'une adresse"},
    "fills_backfill": {"etat": "VERIFIEE_A_LA_SOURCE", "source": "API userFillsByTime (verifier_fills.py)",
                       "exactitude": "exacte à la ms, dans les 10 000 derniers fills de chaque adresse"},
    "liquidation": {"etat": "VERIFIEE_A_LA_SOURCE", "source": "fills des vaults suivis (verifier_fills.py)",
                    "exactitude": "une liquidation d'un vault suivi est un de ses fills : retrouvée avec eux"},
    "vault_ledger": {"etat": "VERIFIEE_A_LA_SOURCE", "source": "API userNonFundingLedgerUpdates, vault par vault "
                     "(verifier_fills.py)", "exactitude": "exacte à la ms ; seuls les mouvements absents sont ajoutés"},
    "asset_ctx": {"etat": "REBOUCHEE", "source": "tiroir externe CryptoHFTData : mark, oracle (index), funding, OI",
                  "exactitude": "chaque champ présent est celui de la source (≈ toutes les 30 s) ; prix d'impact, "
                                "volume 24 h et prime : absents à la source, laissés VIDES (jamais inventés) ; "
                                "compté à part par le labo comme les contextes Ironflow"},
    "micro_trades": {"etat": "NON_REPRODUCTIBLE", "source": "famille de NOTRE réception (heure de réception, somme "
                     "de contrôle) : aucune source ne la reproduit",
                     "exactitude": "les mêmes trades sont rebouchés dans trades_marche"},
    "bbo": {"etat": "TELECHARGEE_EXTERNE", "source": "carnets CryptoHFTData des heures où la collecte était coupée, "
            "sans clé (carnets_externes.py), tiroir EXTERNE", "exactitude": "photo du carnet toutes les ~12 s, 20 niveaux, "
            "milliseconde Hyperliquid ; depuis le 29/09/2025 ; jamais versée comme observation d'Alina"},
    "book_l2": {"etat": "TELECHARGEE_EXTERNE", "source": "carnets CryptoHFTData (carnets_externes.py), tiroir EXTERNE",
                "exactitude": "photo toutes les ~12 s, 20 niveaux ; notre délai de réception, lui, ne se reproduit pas"},
    "explorer_tx": {"etat": "NON_PRATICABLE", "source": "explorateur public, bloc par bloc",
                    "exactitude": "un trou d'un jour = des centaines de milliers de blocs à relire"},
    "vault_portfolio": {"etat": "PARTIELLE", "source": "API vaultDetails : seulement la courbe actuelle, à pas grossier",
                        "exactitude": "—"},
}
for _f in ("micro_bbo", "micro_l2"):
    REGISTRE[_f] = {"etat": "TELECHARGEE_EXTERNE", "source": "carnets CryptoHFTData des heures coupées (tiroir EXTERNE)",
                    "exactitude": "le carnet oui ; NOTRE heure de réception et la somme de contrôle, non"}
for _f in ("venue_book", "venue_dispersion", "overshoot", "allmids"):
    REGISTRE[_f] = {"etat": "SANS_SOURCE_GRATUITE", "source": "aucune : photos prises en direct, pas d'historique",
                    "exactitude": "—"}
for _f in ("snapshot", "position", "leader_orders"):
    REGISTRE[_f] = {"etat": "NON_REPRODUCTIBLE", "source": "photo prise par Alina ; l'API ne rend que l'état présent",
                    "exactitude": "les positions se recalculent depuis les fills, mais ce serait une donnée dérivée"}


# ----------------------------------------------------------------------------- plan (pur, testé)

def plan(carte: dict[str, Any]) -> list[dict[str, Any]]:
    """Les trous de la carte, une tâche par (famille, série/coin, trou), avec la fenêtre EXACTE en millisecondes."""
    from carte_des_trous import PAS_MS

    taches = []
    incompletes = set(carte.get("familles_incompletes") or ())
    for famille, f in carte.get("familles", {}).items():
        etat = REGISTRE.get(famille, {}).get("etat")
        if etat != "REBOUCHEE" or famille in incompletes:    # carte partielle : de faux trous, jamais rebouchés
            continue
        for cle, trous in sorted(f.get("trous_coins_min", {}).items()):
            if famille in ("funding_history", "candle", "candle_comptant"):
                coin, _, intervalle = cle.rpartition("|")
                pas = PAS_MS.get(intervalle)
                if not coin or pas is None or (famille == "candle" and intervalle not in SORTIES_BOUGIES) \
                        or (famille in {"candle_comptant", "funding_history"} and intervalle != "1h"):
                    continue
            else:
                coin, intervalle, pas = cle, "", MINUTE_MS
            if not isinstance(trous, (list, tuple)):
                raise ValueError(f"carte des trous : intervalles invalides pour {famille}/{cle}")
            serie: dict[str, dict[str, Any]] = {}
            for bornes in trous:
                if not isinstance(bornes, (list, tuple)) or len(bornes) != 2:
                    raise ValueError(f"carte des trous : intervalle incomplet pour {famille}/{cle}")
                a, b = bornes
                if type(a) is not int or type(b) is not int or not 0 <= a <= b:
                    raise ValueError(f"carte des trous : bornes invalides pour {famille}/{cle}")
                identifiant = f"{famille}|{cle}|{a}|{b}"
                serie[identifiant] = {"famille": famille, "coin": coin, "intervalle": intervalle,
                                      "debut_ms": a * pas, "fin_ms": (b + 1) * pas - 1,
                                      "cle": identifiant}
            taches.extend(serie.values())
    # l'ordre logique : les PRIX d'abord (bougies des contrats, puis du comptant), le funding ensuite (il se lit contre
    # un prix), puis le contexte de marché, puis les trades ; dans chaque famille, du plus ancien au plus récent
    ordre = {"candle": 0, "candle_comptant": 1, "funding_history": 2, "asset_ctx": 3, "trades_marche": 4}
    return sorted(taches, key=lambda t: (ordre.get(t["famille"], 9), t["debut_ms"]))


# ----------------------------------------------------------------------------- exécution

class _Paquets:
    """6/12/2026 (Florent : « ultra rapide », « Il ne faut pas baisser la qualité du certificateur ! ») : chaque tâche
    ouvrait et fermait DEUX fichiers (ses lignes, puis le journal : 1,2 ms mesurées, ≈ 28 min sur le plan), et 1,4
    million de petits ajouts morcellent un fichier (WinError 665 du 1/12). Pendant ``executer``, les lignes et le journal
    sont retenus en mémoire (au plus ``TAILLE_MAX`` octets ou ``DELAI_MAX_S`` secondes) puis écrits : les LIGNES
    D'ABORD, le journal ENSUITE, et toujours avant l'état — une tâche notée faite a ses lignes sur le disque. Un arrêt
    brutal entre les deux ne perd rien (les tâches sans journal sont refaites) ; leurs lignes déjà écrites sont des
    doublons EXACTS, que le scellement retire."""

    TAILLE_MAX = 4 * 2**20
    DELAI_MAX_S = 2.0

    def __init__(self) -> None:
        self.actif = False
        self.sorties: dict[Path, list[str]] = {}
        self.journal: list[str] = []
        self.taille = 0
        self.dernier = time.monotonic()

    def a_vider(self) -> bool:
        return self.taille >= self.TAILLE_MAX or time.monotonic() - self.dernier >= self.DELAI_MAX_S


_PAQUETS = _Paquets()

#: 6/12/2026, mesuré : 21 Go de contextes rebouchés pour 55 000 trous (838 lignes par trou) ; 1,36 million restent,
#: soit 230 à 480 Go, pour 249 Go libres. Accéléré, le rattrapage remplirait le disque en une journée, et les
#: collecteurs ne pourraient plus écrire. Sous cette réserve, il s'arrête comme à la fin de son budget (rien de perdu) ;
#: le scellement et la compression du même passage libèrent la place, la suite vient au passage suivant.
RESERVE_DISQUE_OCTETS = 120 * 2**30


def _espace_libre(root: Path) -> int:
    import shutil

    chemin = Path(root)
    while not chemin.exists() and chemin != chemin.parent:
        chemin = chemin.parent
    return int(shutil.disk_usage(chemin).free)


def _vider_paquets(root: Path) -> None:
    """Les lignes d'abord (chaque fichier en une écriture, en mode texte comme avant : mêmes octets), le journal
    ensuite."""
    sorties, lignes_journal = _PAQUETS.sorties, _PAQUETS.journal
    _PAQUETS.sorties, _PAQUETS.journal, _PAQUETS.taille = {}, [], 0
    _PAQUETS.dernier = time.monotonic()
    for chemin, morceaux in sorties.items():
        chemin.parent.mkdir(parents=True, exist_ok=True)
        with chemin.open("a", encoding="utf-8") as sortie:
            sortie.write("".join(morceaux))
    if lignes_journal:
        from hl_observer.collection.collecte_fiable import ajouter_atomique

        ajouter_atomique(Path(root) / JOURNAL_ETAT, "".join(lignes_journal), fins_texte=False)


def _ajouter_texte(chemin: Path, texte: str) -> None:
    """Des lignes DÉJÀ écrites en texte (``rattrapage_lignes``) : mêmes paquets, même mode texte que ``_ajouter``."""
    if _PAQUETS.actif:
        _PAQUETS.sorties.setdefault(Path(chemin), []).append(texte)
        _PAQUETS.taille += len(texte)
        return
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("a", encoding="utf-8") as sortie:
        sortie.write(texte)


def _ajouter(chemin: Path, lignes: list[dict[str, Any]]) -> None:
    if _PAQUETS.actif:                              # 6/12/2026 : retenu, écrit par paquets (lignes avant journal)
        texte = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lignes)
        _PAQUETS.sorties.setdefault(Path(chemin), []).append(texte)
        _PAQUETS.taille += len(texte)
        return
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("a", encoding="utf-8") as sortie:
        for x in lignes:
            sortie.write(json.dumps(x, ensure_ascii=False) + "\n")


def _telecharger_pas_fixes(debut_ms: int, fin_ms: int, pas_ms: int, capacite: int, tirer: Callable,
                            horodatage: str, *, timestamp_par_pas: bool = False
                            ) -> tuple[list[dict[str, Any]], str, str | None]:
    """Télécharge une fenêtre alignée et n'en publie aucune partie si un pas attendu manque.

    Les fenêtres sont bornées sous le plafond documenté de la source. Cela évite de confondre une réponse plafonnée
    avec une période complète, tout en conservant la frontière UTC et un résultat reproductible.
    """
    if any(type(x) is not int for x in (debut_ms, fin_ms, pas_ms, capacite)) or pas_ms <= 0 or capacite <= 1:
        return [], "ECHEC", "FENETRE_OU_CAPACITE_INVALIDE"
    premier = ((debut_ms + pas_ms - 1) // pas_ms) * pas_ms
    dernier = (fin_ms // pas_ms) * pas_ms
    if premier > dernier:
        return [], "SOURCE_VIDE", None
    attendus = list(range(premier, dernier + 1, pas_ms))
    resultat: dict[int, dict[str, Any]] = {}
    taille_page = capacite - 1
    for offset in range(0, len(attendus), taille_page):
        page_attendue = attendus[offset:offset + taille_page]
        a = page_attendue[0]
        b = page_attendue[-1] + (pas_ms - 1 if timestamp_par_pas else 0)
        lignes, pleine, erreur = tirer(a, b)
        if erreur:
            return [], "ECHEC", str(erreur)[:240]
        if not isinstance(lignes, list):
            return [], "ECHEC", "REPONSE_SOURCE_NON_LISTE"
        par_instant: dict[int, dict[str, Any]] = {}
        for ligne in lignes:
            if not isinstance(ligne, dict) or type(ligne.get(horodatage)) is not int:
                return [], "ECHEC", "LIGNE_SOURCE_SANS_HORODATAGE_VALIDE"
            instant = ligne[horodatage]
            if instant < a or instant > b:
                continue                                  # la source peut inclure les frontières adjacentes
            cle_pas = (instant // pas_ms) * pas_ms if timestamp_par_pas else instant
            if cle_pas not in page_attendue:
                return [], "ECHEC", "LIGNE_SOURCE_HORS_PAS_ATTENDU"
            precedent = par_instant.get(cle_pas)
            if precedent is not None and precedent != ligne:
                return [], "ECHEC", "LIGNES_SOURCE_CONTRADICTOIRES"
            par_instant[cle_pas] = ligne
        manquants = [ts for ts in page_attendue if ts not in par_instant]
        if manquants:
            detail = f"PAS_ATTENDUS_ABSENTS={len(manquants)};premier={manquants[0]}"
            if pleine:
                detail += ";REPONSE_PLEINE"
            return [], "PARTIEL_SOURCE", detail
        resultat.update(par_instant)
    return [resultat[ts] for ts in attendus], "COMPLET", None


def reboucher_funding(t: dict[str, Any], root: Path, *, tirer=None, now_ms: int) -> tuple[str, int]:
    if tirer is None:
        import backfill_candles_vaults as BCV

        tirer = BCV.tirer_funding
    import backfill_candles_vaults as BCV
    from carte_des_trous import PAS_MS

    pas = PAS_MS[t.get("intervalle", "1h")]
    points, statut, diagnostic = _telecharger_pas_fixes(
        t["debut_ms"], t["fin_ms"], pas, BCV.PAGE_FUNDING,
        lambda a, b: tirer(t["coin"], a, b), "ts_ms", timestamp_par_pas=True)
    if statut != "COMPLET":
        if diagnostic:
            t["_diagnostic_rattrapage"] = diagnostic
        return statut, 0
    _ajouter(root / SORTIE_FUNDING, [{**p, "recv_ms": now_ms, "rattrapage_trou": True} for p in points])
    return "COMBLE", len(points)


def _tirer_bougies_verifiees(coin: str, intervalle: str, a: int, b: int, *, now_ms: int):
    """Check native identity and complete OHLCV before the backfill normalizer."""
    import backfill_candles_vaults as BCV
    from candle_coverage_dot import HYPERLIQUID_INFO, empreinte_native, valider_page_officielle

    natives = {}

    def poster_verifie(coin_demande, intervalle_demande, debut, fin):
        page = BCV._post_candles(coin_demande, intervalle_demande, debut, fin)
        recu_ms = time.time_ns() // 1_000_000
        if recu_ms < now_ms:
            raise ValueError("horloge de réception antérieure au début de la requête")
        valider_page_officielle(page, market=coin_demande, interval=intervalle_demande,
                                begin_ms=debut, end_ms=fin, as_of_ms=now_ms)
        for row in page:
            natives[row["t"]] = {
                "source_native": row,
                "source_native_sha256": empreinte_native(row),
                "source_native_encoding": "CANONICAL_JSON_UTF8_V1",
                "source_native_endpoint": HYPERLIQUID_INFO,
                "fetched_at_ms": recu_ms,
            }
        return page

    lignes, pleine, erreur = BCV.tirer(coin, intervalle, a, b, poster=poster_verifie, now_ms=now_ms)
    return [{**ligne, **natives[ligne["t_ms"]]} for ligne in lignes], pleine, erreur


def _bougies_historiques(lignes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Historical retrieval is not a live Alina reception.
    recu_ms = time.time_ns() // 1_000_000
    return [{**{k: v for k, v in x.items() if k != "recv_ms"}, **PROVENANCE,
             "fetched_at_ms": x.get("fetched_at_ms", recu_ms),
             "rattrapage_trou": True} for x in lignes]


def reboucher_bougies(t: dict[str, Any], root: Path, *, tirer=None, now_ms: int) -> tuple[str, int]:
    from carte_des_trous import PAS_MS

    pas = PAS_MS[t["intervalle"]]
    if tirer is None:
        import backfill_candles_vaults as BCV

        tirer = _tirer_bougies_verifiees
    import backfill_candles_vaults as BCV

    dernier_clos = (now_ms // pas) * pas - pas
    plus_ancien = dernier_clos - (PROFONDEUR_BOUGIES - 1) * pas
    premier = ((t["debut_ms"] + pas - 1) // pas) * pas
    dernier = min((t["fin_ms"] // pas) * pas, dernier_clos)
    attendus = list(range(premier, dernier + 1, pas)) if premier <= dernier else []
    accessibles = [ts for ts in attendus if ts >= plus_ancien]
    if not accessibles:
        return "HORS_PORTEE", 0                    # la fenêtre entière précède les 5 000 bougies accessibles
    tronque = bool(attendus and len(accessibles) < len(attendus))
    lignes, statut, diagnostic = _telecharger_pas_fixes(
        accessibles[0], accessibles[-1], pas, BCV.CAP_CANDLES,
        lambda a, b: tirer(t["coin"], t["intervalle"], a, b, now_ms=now_ms), "t_ms")
    if statut != "COMPLET":
        if diagnostic:
            t["_diagnostic_rattrapage"] = diagnostic
        return statut, 0
    _ajouter(root / SORTIES_BOUGIES[t["intervalle"]], _bougies_historiques(lignes))
    if tronque:
        t["_diagnostic_rattrapage"] = f"PREFIXE_HORS_PORTEE={len(attendus) - len(accessibles)}"
        return "HORS_PORTEE_PARTIELLE", len(lignes)
    return "COMBLE", len(lignes)


def reboucher_bougies_comptant(t: dict[str, Any], root: Path, *, tirer=None, paires=None,
                               now_ms: int) -> tuple[str, int]:
    """Comme les bougies des contrats, au format de `rattrapage_comptant.py` (source, paire du contrat, marché)."""
    from carte_des_trous import PAS_MS

    pas = PAS_MS["1h"]
    if tirer is None:
        import backfill_candles_vaults as BCV

        tirer = _tirer_bougies_verifiees
    if paires is None:
        import rattrapage_comptant as RCO

        paires = dict(RCO.paires(root))
    import backfill_candles_vaults as BCV

    dernier_clos = (now_ms // pas) * pas - pas
    plus_ancien = dernier_clos - (PROFONDEUR_BOUGIES - 1) * pas
    premier = ((t["debut_ms"] + pas - 1) // pas) * pas
    dernier = min((t["fin_ms"] // pas) * pas, dernier_clos)
    attendus = list(range(premier, dernier + 1, pas)) if premier <= dernier else []
    accessibles = [ts for ts in attendus if ts >= plus_ancien]
    if not accessibles:
        return "HORS_PORTEE", 0
    tronque = bool(attendus and len(accessibles) < len(attendus))
    lignes, statut, diagnostic = _telecharger_pas_fixes(
        accessibles[0], accessibles[-1], pas, BCV.CAP_CANDLES,
        lambda a, b: tirer(t["coin"], "1h", a, b, now_ms=now_ms), "t_ms")
    if statut != "COMPLET":
        if diagnostic:
            t["_diagnostic_rattrapage"] = diagnostic
        return statut, 0
    contrat = paires.get(t["coin"])
    _ajouter(root / SORTIE_BOUGIES_COMPTANT,
             [{**x, "source": "REST_BACKFILL_COMPTANT_1H", **({"paire_contrat": contrat} if contrat else {}),
               "marche": "comptant"} for x in _bougies_historiques(lignes)])
    if tronque:
        t["_diagnostic_rattrapage"] = f"PREFIXE_HORS_PORTEE={len(attendus) - len(accessibles)}"
        return "HORS_PORTEE_PARTIELLE", len(lignes)
    return "COMBLE", len(lignes)


@__import__("functools").lru_cache(maxsize=1024)
def _charger_garde(root: str, marche: str, jeu: str, jour: str, symboles: tuple[str, ...],
                   colonnes: tuple[str, ...]) -> Any:
    """6/12/2026 (Florent : « Oui fait tout ») : la passe aurait duré 3 à 4 semaines — chaque petit trou relisait le
    fichier du jour entier du tiroir externe (≈ 1,5 s). Les MÊMES appels sont gardés pour ce processus (au plus 1 024 :
    jeu, jour, coin, colonnes) ; le résultat n'est jamais modifié par les appelants (lecture seule). Les fichiers du
    tiroir ne changent pas pendant un rattrapage (le compactage est une étape plus tardive du Certificateur).
    Depuis le 6/12 au soir, c'est le chemin de SECOURS : le magasin des jours (ci-dessous) sert les fichiers compactés."""
    import cryptohftdata_compacteur as CH

    return CH.charger(Path(root), marche, jeu, debut=jour, fin=jour, symboles=list(symboles), colonnes=list(colonnes))


def _charger_par_defaut(root: Path, marche: str, jeu: str, *, debut: str, fin: str, symboles: list[str],
                        colonnes: list[str]) -> Any:
    if debut != fin:                                # un seul jour à la fois ici ; sinon, l'appel d'avant, tel quel
        import cryptohftdata_compacteur as CH

        return CH.charger(root, marche, jeu, debut=debut, fin=fin, symboles=symboles, colonnes=colonnes)
    return _charger_garde(str(root), marche, jeu, debut, tuple(symboles), tuple(colonnes))


# ----------------------------------------------------------------------------- magasin des jours externes
# 6/12/2026 (Florent : « Améliore la vitesse ! Il faut que ce soit ultra rapide ! », « Il ne faut pas baisser la
# qualité du certificateur ! »). Mesuré sur 150 vraies tâches : 816 ms par trou avec le lecteur d'origine — ≈ 13 JOURS
# pour les 1,42 million de trous de contexte restants. Pour CHAQUE coin et CHAQUE trou, le lecteur relisait la liste
# des jours, la colonne des symboles du jour ENTIER (jusqu'à 16 millions de lignes), puis tout le fichier filtré ; et
# chaque trou reconvertissait toute la journée de son coin pour n'en garder que quelques minutes.
# Ici : le fichier compacté d'un (jeu, jour) est lu UNE fois ; ses horodatages sont convertis d'un coup par
# ``en_millisecondes`` (la règle d'unité s'applique valeur par valeur : le même nombre qu'une à une) ; les lignes de
# chaque coin sont repérées par un tri STABLE (l'ordre du fichier) ; un trou ne lit que les lignes de sa fenêtre.
# Mémoire : rien n'est recopié par coin ; les jours anciens sont relâchés au-delà d'un budget en octets qui suit la
# mémoire libre (6 Go laissés aux collecteurs) ; le dernier jour de chaque jeu reste (un trou de contexte lit
# mark_price ET open_interest du même jour). Aucune règle de qualité n'est touchée : en cas de doute (pas de fichier
# compacté, symbole ou horodatage d'un type inattendu, horodatage vide), le chemin d'avant, inchangé.

JEUX_LUS_UNE_FOIS_PAR_JOUR = ("mark_price", "open_interest", "trades")
#: 6/12/2026, mesuré : à 2 Go, le banc a culminé à 4,5 Go (plusieurs jours gardés) ; les trous avancent dans l'ordre
#: du temps, un jour fini ne resert presque jamais : 512 Mo, le jour en cours de chaque jeu toujours gardé.
BUDGET_MAGASIN_MAX_OCTETS = 512 * 2**20
RESERVE_COLLECTEURS_OCTETS = 6 * 2**30
COLONNES_TRADES = ("symbol", "trade_id", "price", "quantity", "trade_time", "is_buyer_maker")
COLONNES_MARQUES = ("symbol", "event_time", "mark_price", "index_price", "funding_rate")
COLONNES_OI = ("symbol", "timestamp", "sum_open_interest")


def _budget_magasin() -> int:
    try:
        import psutil

        libre = int(psutil.virtual_memory().available)
    except Exception:  # noqa: BLE001 - sans mesure : le plancher (le dernier jour de chaque jeu)
        return 0
    return max(0, min(BUDGET_MAGASIN_MAX_OCTETS, libre - RESERVE_COLLECTEURS_OCTETS))


@__import__("functools").lru_cache(maxsize=64)
def _jours_du_tiroir(root: str, marche: str, jeu: str) -> frozenset[str] | None:
    """Les jours disponibles (même règle que ``CH.jours_disponibles``), lus une fois par passage ; None si le dossier
    compacté n'existe pas (alors le lecteur d'avant décide, inchangé)."""
    import cryptohftdata_compacteur as CH

    if not (Path(root) / CH.CERTIFIE / marche / jeu).is_dir():
        return None
    return frozenset(CH.jours_disponibles(Path(root), marche, jeu))


class _MagasinDesJours:
    """(jeu, jour) -> fichier compacté lu une fois, lignes de chaque coin repérées, sous un budget en octets."""

    def __init__(self) -> None:
        from collections import OrderedDict

        self._jours: OrderedDict[tuple, dict[str, Any]] = OrderedDict()
        self.octets = 0
        self.lectures = 0

    def vider(self) -> None:
        self._jours.clear()
        self.octets = 0

    def jour(self, root: str, marche: str, jeu: str, jour: str, colonnes: tuple[str, ...],
             colonne_ts: str) -> dict[str, Any] | None:
        cle = (root, marche, jeu, jour, colonnes, colonne_ts)
        if cle in self._jours:
            self._jours.move_to_end(cle)
            return self._jours[cle]
        budget = _budget_magasin()
        # 6/12/2026, mesuré : 3,5 Go sur les gros jours d'avril, deux jours à la fois au passage. Si le budget ne tient
        # pas un jour de plus (estimé à la taille du dernier de ce jeu), les jours de CE jeu sont relâchés AVANT la
        # lecture ; un jour relâché se relit au besoin (mêmes lignes).
        meme_jeu = [k for k in self._jours if k[2] == jeu]
        if meme_jeu:
            octets = sum(e["octets"] for e in self._jours.values())
            attendu = self._jours[meme_jeu[-1]]["octets"]
            for vieille in meme_jeu:
                if octets + attendu <= budget:
                    break
                octets -= self._jours.pop(vieille)["octets"]
        entree = self._lire(root, marche, jeu, jour, colonnes, colonne_ts)
        if entree is None:
            return None
        self._jours[cle] = entree
        cles = list(self._jours)
        self.octets = sum(e["octets"] for e in self._jours.values())
        for i, vieille in enumerate(cles):
            if self.octets <= budget:
                break
            if any(k[2] == vieille[2] for k in cles[i + 1:]):        # un jour plus récent du même jeu reste
                self.octets -= self._jours.pop(vieille)["octets"]
        return entree

    def _lire(self, root: str, marche: str, jeu: str, jour: str, colonnes: tuple[str, ...],
              colonne_ts: str) -> dict[str, Any] | None:
        import cryptohftdata_compacteur as CH
        import numpy as np
        import pyarrow as pa
        import pyarrow.compute as pc
        import pyarrow.parquet as pq

        chemin = CH.chemin_compacte(Path(root), marche, jeu, jour)
        if "symbol" not in colonnes or colonne_ts not in colonnes or not chemin.is_file():
            return None
        table = pq.read_table(chemin, columns=list(colonnes))
        self.lectures += 1
        symbole, horodatage = table.column("symbol"), table.column(colonne_ts)
        if not (pa.types.is_string(symbole.type) or pa.types.is_large_string(symbole.type)):
            return None
        if horodatage.null_count or not pa.types.is_integer(horodatage.type):
            return None
        code = symbole.combine_chunks().dictionary_encode()
        valeurs = code.dictionary.to_pylist()
        codes = np.asarray(pc.fill_null(code.indices, -1).to_numpy(zero_copy_only=False), dtype=np.int64)
        ordre = np.argsort(codes, kind="stable")                   # stable : l'ordre du fichier dans chaque coin
        bornes = np.searchsorted(codes[ordre], np.arange(len(valeurs) + 1), "left")
        del codes
        morceaux: dict[str, list[Any]] = {}
        for k, brut in enumerate(valeurs):
            if brut is not None:                                   # symbole vide : écarté, comme le lecteur
                morceaux.setdefault(str(brut).lower(), []).append(ordre[bornes[k]:bornes[k + 1]])
        rangs = {bas: (r[0] if len(r) == 1 else np.sort(np.concatenate(r))) for bas, r in morceaux.items()}
        ts = np.asarray(CH.en_millisecondes(horodatage), dtype=np.int64)
        # 6/12/2026, PROFIL : lue en ~44 morceaux par colonne, la table recopiait toute la colonne à chaque fenêtre
        # (`take` 28,4 ms) ; regroupée UNE fois ici (46 ms par jour), `take` prend 0,15 ms — même résultat.
        valeurs_table = table.drop_columns(["symbol", colonne_ts]).combine_chunks()
        octets = int(valeurs_table.nbytes) + int(ts.nbytes) + int(ordre.nbytes)
        return {"table": valeurs_table, "ts": ts, "rangs": rangs, "coins": {}, "octets": octets}

    @staticmethod
    def coin(entree: dict[str, Any], coin: str) -> tuple[Any, Any, bool] | None:
        """(rangs du coin dans le fichier, leurs horodatages en ms, triés ?) ; None : coin absent ce jour-là."""
        import numpy as np

        bas = str(coin).lower()
        if bas not in entree["coins"]:
            rangs = entree["rangs"].get(bas)
            if rangs is None:
                entree["coins"][bas] = None
            else:
                ts = entree["ts"][rangs]
                entree["coins"][bas] = (rangs, ts, len(ts) < 2 or bool(np.all(ts[1:] >= ts[:-1])))
                entree["octets"] += int(ts.nbytes)
        return entree["coins"][bas]


_MAGASIN = _MagasinDesJours()


def _fenetre_du_coin(entree: dict[str, Any], du_coin: tuple[Any, Any, bool], debut_ms: int,
                     fin_ms: int) -> tuple[list[dict[str, Any]], list[int]]:
    """Les lignes du coin dans [debut_ms, fin_ms], dans l'ORDRE du fichier, avec leur horodatage en ms."""

    choisis, temps = _selection(du_coin, debut_ms, fin_ms)
    if len(choisis) == 0:
        return [], []
    return entree["table"].take(choisis).to_pylist(), temps.tolist()


def _selection(du_coin: tuple[Any, Any, bool], debut_ms: int, fin_ms: int) -> tuple[Any, Any]:
    """(rangs dans le fichier, horodatages) des lignes du coin dans [debut_ms, fin_ms], dans l'ORDRE du fichier."""
    import numpy as np

    rangs, ts, trie = du_coin
    if trie:                                       # lignes contiguës : une découpe, sans rien parcourir
        i = int(np.searchsorted(ts, debut_ms, "left"))
        j = int(np.searchsorted(ts, fin_ms, "right"))
        return rangs[i:j], ts[i:j]
    garde = np.nonzero((ts >= debut_ms) & (ts <= fin_ms))[0]      # non trié : la même sélection, le même ordre
    return rangs[garde], ts[garde]


def _jour_du_magasin(root: Path, jeu: str, jour: str, colonnes: tuple[str, ...], colonne_ts: str) -> Any:
    """L'entrée du magasin ; None : jour ABSENT du tiroir (même réponse que le lecteur) ; False : chemin d'avant."""
    jours = _jours_du_tiroir(str(root), "hyperliquid_futures", jeu)
    if jours is None:
        return False
    if jour not in jours:
        return None
    entree = _MAGASIN.jour(str(root), "hyperliquid_futures", jeu, jour, colonnes, colonne_ts)
    return False if entree is None else entree


def _oi_du_coin(root: Path, jour: str, coin: str) -> Any:
    """{instant en ms : open interest} du coin pour ce jour, calculé UNE fois : la même boucle que le code d'avant
    (lignes dans l'ordre du fichier, le DERNIER gagne pour un même instant, ``_nombre`` sur chaque valeur — le fichier
    les stocke en TEXTE), avec les horodatages déjà convertis. None : le chemin d'avant décide."""
    entree = _jour_du_magasin(root, "open_interest", jour, COLONNES_OI, "timestamp")
    if entree is None:
        return {}                                  # jour absent : aucune valeur, comme avant
    if entree is False:
        # 6/12/2026, mesuré : en avril 2026 l'open interest n'existe qu'en ZIP brut ; tout le trou repartait par le
        # lecteur d'origine (≈ 600 ms). Seul l'open interest de ce jour passe par lui — même appel, même boucle.
        return _oi_par_le_lecteur(str(root), jour, coin)
    du_coin = _MagasinDesJours.coin(entree, coin)
    if du_coin is None:
        return {}                                  # coin absent ce jour-là : aucune valeur, comme avant
    cle = ("oi", str(coin).lower())
    if cle not in entree:
        # 6/12/2026, PROFIL : bâtir le dictionnaire de TOUT l'open interest du jour du coin coûtait ~25 % du temps ;
        # seuls les instants de la fenêtre servent. Ici : ses instants triés (tri STABLE) et, pour chacun, la ligne du
        # fichier de sa DERNIÈRE occurrence — la règle « le dernier gagne » de la boucle d'avant ; ``_valeurs_oi``
        # ne convertit que les valeurs demandées.
        import numpy as np

        rangs, ts, _ = du_coin
        ordre = np.argsort(ts, kind="stable")
        tries = ts[ordre]
        dernier = np.ones(len(tries), dtype=bool)
        if len(tries) > 1:
            dernier[:-1] = tries[1:] != tries[:-1]
        entree[cle] = (tries[dernier], rangs[ordre[dernier]], entree["table"].column("sum_open_interest"))
        entree["octets"] += int(tries.nbytes) * 2
    return entree[cle]


def _valeurs_oi(recherche: Any, temps: Sequence[int]) -> list[float | None]:
    """L'open interest de chaque instant demandé (None s'il n'y en a pas) : par le dictionnaire du lecteur d'origine,
    ou par les instants triés du magasin (seules les valeurs trouvées sont converties, par ``_nombre``)."""
    if isinstance(recherche, Mapping):
        return [recherche.get(ts) for ts in temps]
    import numpy as np

    instants, lignes, colonne = recherche
    sortie: list[float | None] = [None] * len(temps)
    if not len(temps) or not len(instants):
        return sortie
    voulus = np.asarray(temps, dtype=np.int64)
    k = np.searchsorted(instants, voulus)
    trouves = np.nonzero((k < len(instants)) & (instants[np.minimum(k, len(instants) - 1)] == voulus))[0]
    if len(trouves):
        for i, v in zip(trouves.tolist(), colonne.take(lignes[k[trouves]]).to_pylist(), strict=True):
            sortie[i] = _nombre(v)
    return sortie


def _horodatages_oi(recherche: Any, temps: Sequence[int]) -> list[int | None]:
    """Retourne l'horloge OI exacte de chaque valeur associée ; aucune jointure avec une observation future."""
    if isinstance(recherche, Mapping):
        return [int(ts) if ts in recherche else None for ts in temps]
    import numpy as np

    instants, _lignes, _colonne = recherche
    sortie: list[int | None] = [None] * len(temps)
    if not len(temps) or not len(instants):
        return sortie
    voulus = np.asarray(temps, dtype=np.int64)
    positions = np.searchsorted(instants, voulus)
    valides = np.nonzero((positions < len(instants))
                         & (instants[np.minimum(positions, len(instants) - 1)] == voulus))[0]
    for i in valides.tolist():
        sortie[i] = int(instants[positions[i]])
    return sortie


@__import__("functools").lru_cache(maxsize=400)
def _oi_par_le_lecteur(root: str, jour: str, coin: str) -> dict[int, float | None]:
    """L'open interest d'un coin et d'un jour NON compacté, par le lecteur d'origine (gardé par ``_charger_garde``)
    et EXACTEMENT la boucle du code d'avant ; une fois par coin et par jour."""
    import cryptohftdata_compacteur as CH

    # le lecteur lui-même (pas sa garde) : la table ne sert qu'à bâtir ce dictionnaire, gardé, lui
    oi = CH.charger(Path(root), "hyperliquid_futures", "open_interest", debut=jour, fin=jour, symboles=[coin],
                    colonnes=list(COLONNES_OI))
    par_instant: dict[int, float | None] = {}
    for r in (oi.to_pylist() if oi is not None and hasattr(oi, "to_pylist") else (oi or [])):
        if str(r["symbol"]).lower() == coin.lower():
            par_instant[_en_ms(r["timestamp"])] = _nombre(r.get("sum_open_interest"))
    return par_instant


def _valeur_oi(recherche: Any, ts: int) -> float | None:
    return _valeurs_oi(recherche, [ts])[0]


def _trades_prepares(root: Path, coin: str, debut_ms: int, fin_ms: int) -> list[dict[str, Any]] | None | bool:
    lignes: list[dict[str, Any]] = []
    for jour in _jours(debut_ms, fin_ms):
        entree = _jour_du_magasin(root, "trades", jour, COLONNES_TRADES, "trade_time")
        if entree is None or entree is False:
            return entree
        du_coin = _MagasinDesJours.coin(entree, coin)
        if du_coin is None:
            return None                                # coin absent du jour : comme le lecteur (aucune table)
        for r, ts in zip(*_fenetre_du_coin(entree, du_coin, debut_ms, fin_ms), strict=True):
            lignes.append({"schema_version": "hypersmart.copy_vault_trades.v1", "coin": coin, "exchange_ts_ms": ts,
                           "price": float(r["price"]), "size": float(r["quantity"]),
                           "aggressor_side": "SELL" if r["is_buyer_maker"] else "BUY", "tid": int(r["trade_id"]),
                           "source": SOURCE_TRADES, **PROVENANCE, "rattrapage_trou": True,
                           "fichier_source": f"externe/cryptohftdata/hyperliquid_futures/trades/{jour}.parquet"})
    return lignes


def _contextes_prepares(root: Path, coin: str, debut_ms: int, fin_ms: int) -> list[dict[str, Any]] | None | bool:
    lignes: list[dict[str, Any]] = []
    for jour in _jours(debut_ms, fin_ms):
        entree = _jour_du_magasin(root, "mark_price", jour, COLONNES_MARQUES, "event_time")
        if entree is None or entree is False:
            return entree
        du_coin = _MagasinDesJours.coin(entree, coin)
        if du_coin is None:
            return None                                # coin absent du jour : comme le lecteur (aucune table)
        oi = _oi_du_coin(root, jour, coin)
        if oi is None:
            return False
        rangees, temps = _fenetre_du_coin(entree, du_coin, debut_ms, fin_ms)
        oi_values = _valeurs_oi(oi, temps)
        oi_times = _horodatages_oi(oi, temps)
        for r, ts, valeur_oi, ts_oi in zip(rangees, temps, oi_values, oi_times, strict=True):
            mark, oracle = _nombre(r.get("mark_price")), _nombre(r.get("index_price"))
            if not ((mark or 0) > 0 or (oracle or 0) > 0):
                continue                               # ni mark ni oracle : rien à dater, jamais réparé
            lignes.append({"coin": coin, "ts_ms": ts, "mark": mark, "oracle": oracle,
                           "funding": _nombre(r.get("funding_rate")), "oi": valeur_oi,
                           "open_interest": valeur_oi, "oi_ts_ms": ts_oi, "premium_bps": None, "vol24h": None,
                           "impact_bid": None, "impact_ask": None, "source": SOURCE_TRADES, **PROVENANCE,
                           "rattrapage_trou": True,
                           "fichier_source": f"externe/cryptohftdata/hyperliquid_futures/mark_price/{jour}.parquet"})
    return lignes


def _jours(debut_ms: int, fin_ms: int) -> list[str]:
    j, sortie = debut_ms - debut_ms % 86_400_000, []
    while j <= fin_ms:
        sortie.append(time.strftime("%Y-%m-%d", time.gmtime(j / 1000)))
        j += 86_400_000
    return sortie


def _en_ms(valeur: Any) -> int:
    """La conversion du lecteur externe lui-même (s, ms, µs, ns reconnus à l'ordre de grandeur)."""
    import cryptohftdata_compacteur as CH

    return int(CH.en_millisecondes([int(valeur)])[0])


def trades_externes(root: Path, coin: str, debut_ms: int, fin_ms: int, *, charger=None,
                    details: bool = False) -> list[dict[str, Any]] | None | dict[str, Any]:
    """Trades du tiroir externe ; ``details`` conserve les jours absents sans jeter les jours valides."""
    if charger is None:
        prepares = _trades_prepares(root, coin, debut_ms, fin_ms)     # 6/12/2026 : jour préparé une fois
        if prepares is not False:
            return prepares
        charger = _charger_par_defaut                  # 6/12/2026 : chaque jour externe lu une fois par passage
    lignes: list[dict[str, Any]] = []
    jours_absents: list[str] = []
    for jour in _jours(debut_ms, fin_ms):
        table = charger(root, "hyperliquid_futures", "trades", debut=jour, fin=jour, symboles=[coin],
                        colonnes=["symbol", "trade_id", "price", "quantity", "trade_time", "is_buyer_maker"])
        if table is None:
            jours_absents.append(jour)
            continue
        for r in (table.to_pylist() if hasattr(table, "to_pylist") else table):
            ts = _en_ms(r["trade_time"])            # le site a changé d'unité en octobre 2026 : toujours en ms
            if not debut_ms <= ts <= fin_ms or str(r["symbol"]).lower() != coin.lower():
                continue
            lignes.append({"schema_version": "hypersmart.copy_vault_trades.v1", "coin": coin, "exchange_ts_ms": ts,
                           "price": float(r["price"]), "size": float(r["quantity"]),
                           "aggressor_side": "SELL" if r["is_buyer_maker"] else "BUY", "tid": int(r["trade_id"]),
                           "source": SOURCE_TRADES, **PROVENANCE, "rattrapage_trou": True,
                           "fichier_source": f"externe/cryptohftdata/hyperliquid_futures/trades/{jour}.parquet"})
    if details:
        return {"lignes": lignes, "jours_absents": jours_absents}
    return lignes if lignes or not jours_absents else None


def contextes_externes(root: Path, coin: str, debut_ms: int, fin_ms: int, *, charger=None,
                       details: bool = False) -> list[dict] | None | dict[str, Any]:
    """mark / index (= oracle Hyperliquid) / funding du jeu `mark_price`, OI du jeu `open_interest` au même instant ;
    une ligne par instant de la source dans la fenêtre. None : aucun jour externe."""
    if charger is None:
        prepares = _contextes_prepares(root, coin, debut_ms, fin_ms)  # 6/12/2026 : jour préparé une fois
        if prepares is not False:
            return prepares
        charger = _charger_par_defaut                  # 6/12/2026 : chaque jour externe lu une fois par passage
    lignes: list[dict[str, Any]] = []
    jours_absents: list[str] = []
    oi_absents = oi_ts_absents = oi_valeurs_absentes = oi_total = 0
    for jour in _jours(debut_ms, fin_ms):
        marques = charger(root, "hyperliquid_futures", "mark_price", debut=jour, fin=jour, symboles=[coin],
                          colonnes=["symbol", "event_time", "mark_price", "index_price", "funding_rate"])
        if marques is None:
            jours_absents.append(f"mark_price:{jour}")
            continue
        oi = charger(root, "hyperliquid_futures", "open_interest", debut=jour, fin=jour, symboles=[coin],
                     colonnes=["symbol", "timestamp", "sum_open_interest"])
        oi_par_instant = {}
        for r in (oi.to_pylist() if oi is not None and hasattr(oi, "to_pylist") else (oi or [])):
            if str(r["symbol"]).lower() == coin.lower():
                oi_par_instant[_en_ms(r["timestamp"])] = _nombre(r.get("sum_open_interest"))
        for r in (marques.to_pylist() if hasattr(marques, "to_pylist") else marques):
            ts = _en_ms(r["event_time"])
            if not debut_ms <= ts <= fin_ms or str(r["symbol"]).lower() != coin.lower():
                continue
            mark, oracle = _nombre(r.get("mark_price")), _nombre(r.get("index_price"))
            if not ((mark or 0) > 0 or (oracle or 0) > 0):
                continue                               # ni mark ni oracle : rien à dater, jamais réparé
            valeur_oi = oi_par_instant.get(ts)
            oi_total += 1
            if ts not in oi_par_instant:
                oi_ts_absents += 1
            if valeur_oi is None:
                oi_valeurs_absentes += 1
            if ts not in oi_par_instant or valeur_oi is None:
                oi_absents += 1
            lignes.append({"coin": coin, "ts_ms": ts, "mark": mark, "oracle": oracle,
                           "funding": _nombre(r.get("funding_rate")), "oi": valeur_oi,
                           "open_interest": valeur_oi, "oi_ts_ms": ts if ts in oi_par_instant else None,
                           "premium_bps": None, "vol24h": None,
                           "impact_bid": None, "impact_ask": None, "source": SOURCE_TRADES, **PROVENANCE,
                           "rattrapage_trou": True,
                           "fichier_source": f"externe/cryptohftdata/hyperliquid_futures/mark_price/{jour}.parquet"})
    if details:
        return {"lignes": lignes, "jours_absents": jours_absents,
                "oi_absents": oi_absents, "oi_total": oi_total,
                "oi_ts_absents": oi_ts_absents, "oi_valeurs_absentes": oi_valeurs_absentes}
    return lignes if lignes or not jours_absents else None


def _nombre(valeur: Any) -> float | None:
    try:
        x = float(valeur)
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


def _tous_les_jours_absents(t: dict[str, Any], jours_absents: Sequence[Any]) -> bool:
    return bool(jours_absents) and len(jours_absents) == len(_jours(int(t["debut_ms"]), int(t["fin_ms"])))


def reboucher_contextes(t: dict[str, Any], root: Path, *, charger=None, now_ms: int) -> tuple[str, int]:
    del now_ms                                     # pas d'heure de réception : ce n'est pas une observation d'Alina
    if charger is None:                            # 6/12/2026 : lignes écrites en texte, mêmes octets (rattrapage_lignes)
        import rattrapage_lignes as RL

        resultat = RL.contextes_texte_details(
            root, t["coin"], t["debut_ms"], t["fin_ms"],
            signatures_precedentes=t.get("_source_signatures_precedentes"),
        )
        if resultat is not False:
            if resultat is None:
                return "HORS_PORTEE", 0
            texte, nombre, details = resultat
            t["_source_signatures"] = details.get("source_signatures", {})
            manquants = details.get("jours_absents", [])
            modifies = details.get("jours_modifies", [])
            illisibles = details.get("jours_illisibles", [])
            oi_absents, oi_total = int(details.get("oi_absents", 0)), int(details.get("oi_total", 0))
            oi_ts_absents = int(details.get("oi_ts_absents", oi_absents))
            oi_valeurs_absentes = int(details.get("oi_valeurs_absentes", oi_absents))
            diagnostic = []
            if manquants:
                diagnostic.append("JOURS_ABSENTS=" + ",".join(manquants[:8]))
            if modifies:
                diagnostic.append("JOURS_MODIFIES=" + ",".join(modifies[:8]))
            if illisibles:
                diagnostic.append("JOURS_ILLISIBLES=" + ",".join(illisibles[:8]))
            if oi_absents:
                diagnostic.append(f"OI_TS_EXACT_ABSENT={oi_ts_absents}/{oi_total}")
                diagnostic.append(f"OI_VALEUR_ABSENTE={oi_valeurs_absentes}/{oi_total}")
            if diagnostic:
                t["_diagnostic_rattrapage"] = ";".join(diagnostic)[:240]
            if nombre:
                _ajouter_texte(root / SORTIE_CONTEXTES, texte)
            if _tous_les_jours_absents(t, manquants) and not modifies and not illisibles:
                return "HORS_PORTEE", 0
            oi_modifies = any(x.startswith("open_interest:") for x in modifies)
            mark_modifies = any(x.startswith("mark_price:") for x in modifies)
            if manquants or mark_modifies or illisibles:
                return "PARTIEL_ARCHIVE", nombre
            if oi_absents or oi_modifies:
                return "PARTIEL_OI", nombre
            return ("COMBLE", nombre) if nombre else ("SOURCE_VIDE", 0)
    # Le chemin texte peut refuser une archive illisible. Le lecteur historique reste le recours,
    # mais ses absences sont explicites et le statut partiel est conservé.
    lecteur = charger if charger is not None else _charger_par_defaut
    resultats = contextes_externes(root, t["coin"], t["debut_ms"], t["fin_ms"], charger=lecteur, details=True)
    if resultats is None:
        return "HORS_PORTEE", 0
    lignes = resultats.get("lignes", [])
    absents = resultats.get("jours_absents", [])
    oi_absents, oi_total = int(resultats.get("oi_absents", 0)), int(resultats.get("oi_total", 0))
    oi_ts_absents = int(resultats.get("oi_ts_absents", oi_absents))
    oi_valeurs_absentes = int(resultats.get("oi_valeurs_absentes", oi_absents))
    if lignes:
        _ajouter(root / SORTIE_CONTEXTES, lignes)
    if _tous_les_jours_absents(t, absents):
        return "HORS_PORTEE", 0
    if absents:
        t["_diagnostic_rattrapage"] = "JOURS_ABSENTS=" + ",".join(absents[:8])
        return "PARTIEL_ARCHIVE", len(lignes)
    if oi_absents:
        t["_diagnostic_rattrapage"] = (
            f"OI_TS_EXACT_ABSENT={oi_ts_absents}/{oi_total};"
            f"OI_VALEUR_ABSENTE={oi_valeurs_absentes}/{oi_total}"
        )
        return "PARTIEL_OI", len(lignes)
    return ("COMBLE", len(lignes)) if lignes else ("SOURCE_VIDE", 0)


def reboucher_trades(t: dict[str, Any], root: Path, *, charger=None, now_ms: int) -> tuple[str, int]:
    if charger is None:                            # 6/12/2026 : lignes écrites en texte, mêmes octets (rattrapage_lignes)
        import rattrapage_lignes as RL

        resultat = RL.trades_texte_details(
            root, t["coin"], t["debut_ms"], t["fin_ms"],
            signatures_precedentes=t.get("_source_signatures_precedentes"),
        )
        if resultat is not False:
            if resultat is None:
                return "HORS_PORTEE", 0
            texte, nombre, details = resultat
            t["_source_signatures"] = details.get("source_signatures", {})
            manquants = details.get("jours_absents", [])
            modifies = details.get("jours_modifies", [])
            illisibles = details.get("jours_illisibles", [])
            diagnostic = []
            if manquants:
                diagnostic.append("JOURS_ABSENTS=" + ",".join(manquants[:8]))
            if modifies:
                diagnostic.append("JOURS_MODIFIES=" + ",".join(modifies[:8]))
            if illisibles:
                diagnostic.append("JOURS_ILLISIBLES=" + ",".join(illisibles[:8]))
            if diagnostic:
                t["_diagnostic_rattrapage"] = ";".join(diagnostic)[:240]
            if nombre:
                _ajouter_texte(root / SORTIE_TRADES, texte)
            if _tous_les_jours_absents(t, manquants) and not modifies and not illisibles:
                return "HORS_PORTEE", 0
            if manquants or modifies or illisibles:
                return "PARTIEL_ARCHIVE", nombre
            return ("COMBLE", nombre) if nombre else ("SOURCE_VIDE", 0)
    lecteur = charger if charger is not None else _charger_par_defaut
    resultats = trades_externes(root, t["coin"], t["debut_ms"], t["fin_ms"], charger=lecteur, details=True)
    if resultats is None:
        return "HORS_PORTEE", 0                    # aucun jour externe sur cette fenêtre
    lignes = resultats.get("lignes", [])
    absents = resultats.get("jours_absents", [])
    if lignes:
        _ajouter(root / SORTIE_TRADES, lignes)
    if _tous_les_jours_absents(t, absents):
        return "HORS_PORTEE", 0
    if absents:
        t["_diagnostic_rattrapage"] = "JOURS_ABSENTS=" + ",".join(absents[:8])
        return "PARTIEL_ARCHIVE", len(lignes)
    del now_ms                                     # pas d'heure de réception : ce n'est pas une observation d'Alina
    return ("COMBLE", len(lignes)) if lignes else ("SOURCE_VIDE", 0)


#: 6/12/2026 (« Améliore le à bloc pour la vitesse sans dégrader les données ») : l'état entier (1,7 Mo à 55 000 tâches,
#: ~45 Mo à la fin d'un plan de 1,5 million) était réécrit après CHAQUE tâche : un coût qui grandit avec le plan. Chaque
#: résultat va désormais dans ce JOURNAL (une ligne, aussitôt) ; l'état complet est réécrit au plus une fois par minute et
#: à la fin ; ``charger_etat`` relit l'état PUIS le journal : rien de fait n'est perdu, rien n'est refait.
JOURNAL_ETAT = Path("runtime") / "data" / "rattrapage_trous_etat.journal.jsonl"
INTERVALLE_SAUVEGARDE_S = 60.0


def charger_etat(root: Path) -> dict[str, Any]:
    etat: dict[str, Any] = {"taches": {}}
    with contextlib.suppress(FileNotFoundError, ValueError):
        lu = json.loads((root / ETAT).read_text(encoding="utf-8"))
        if isinstance(lu, dict) and isinstance(lu.get("taches"), dict):
            etat = lu
    taches = {cle: r for cle, r in etat["taches"].items() if isinstance(r, dict)}
    with contextlib.suppress(FileNotFoundError), (root / JOURNAL_ETAT).open("rb") as f:
        for ligne in f:
            if not ligne.endswith(b"\n"):
                break
            try:
                x = json.loads(ligne)
            except ValueError:
                continue
            if isinstance(x, dict) and isinstance(x.get("cle"), str) and isinstance(x.get("resultat"), dict):
                taches[x["cle"]] = x["resultat"]
    etat["taches"] = taches
    return etat


def noter_resultat(root: Path, cle: str, resultat: dict[str, Any]) -> None:
    """Une ligne au journal, aussitôt la tâche finie (écriture en fin de fichier, sûre à plusieurs écrivains)."""
    from hl_observer.collection.collecte_fiable import ajouter_atomique

    ligne = json.dumps({"cle": cle, "resultat": resultat}, ensure_ascii=False, separators=(",", ":")) + "\n"
    if _PAQUETS.actif:                              # 6/12/2026 : écrit avec son paquet, APRÈS les lignes de la tâche
        _PAQUETS.journal.append(ligne)
        return
    ajouter_atomique(root / JOURNAL_ETAT, ligne, fins_texte=False)


def sauver_etat(root: Path, etat: dict[str, Any]) -> None:
    from hl_observer.ops import remplacement_patient

    chemin = root / ETAT
    chemin.parent.mkdir(parents=True, exist_ok=True)
    provisoire = chemin.with_name(chemin.name + f".{os.getpid()}.tmp")
    provisoire.write_text(json.dumps(etat, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    remplacement_patient.remplacer(provisoire, chemin)
    # l'état écrit contient tout ce que le journal contenait : le journal repart de zéro
    with contextlib.suppress(FileNotFoundError):
        (root / JOURNAL_ETAT).unlink()


def _types_source_externe(famille: str) -> tuple[str, ...]:
    """Jeux CryptoHFTData dont l'arrivée peut changer un ancien résultat négatif."""
    return {
        "asset_ctx": ("mark_price", "open_interest"),
        "trades_marche": ("trades",),
    }.get(famille, ())


def _empreinte_source_externe(root: Path, tache: dict[str, Any]) -> tuple[str, int] | None:
    """Identité locale des archives utiles, utilisée uniquement pour invalider un cache négatif.

    Ce relevé de métadonnées n'est ni un contrôle d'intégrité ni une preuve SAFE : le certificateur
    reste seul responsable des hashes et de l'admission. Il permet seulement de relancer une fenêtre
    `SOURCE_VIDE`/`HORS_PORTEE` si les fichiers sources de cette fenêtre apparaissent ou changent.
    """
    types = _types_source_externe(str(tache.get("famille") or ""))
    if not types:
        return None
    import cryptohftdata_compacteur as CH

    debut = datetime.fromtimestamp(int(tache["debut_ms"]) / 1000, UTC).date()
    fin = datetime.fromtimestamp(int(tache["fin_ms"]) / 1000, UTC).date()
    jours: list[str] = []
    while debut <= fin:
        jours.append(debut.isoformat())
        debut += timedelta(days=1)

    fichiers: list[tuple[str, int, int, int, int]] = []
    derniere_modification_ns = 0
    for type_source in types:
        for jour in jours:
            for chemin in (
                CH.chemin_compacte(root, "hyperliquid_futures", type_source, jour),
                CH.chemin_brut(root, "hyperliquid_futures", type_source, jour),
            ):
                try:
                    info = chemin.lstat()
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                # st_mtime peut être conservé lors d'une copie d'archive. Le ctime (création sur
                # Windows, changement de métadonnées sur POSIX) évite alors de traiter comme
                # préexistante une source matérialisée après le résultat négatif.
                derniere_modification_ns = max(
                    derniere_modification_ns, info.st_mtime_ns, info.st_ctime_ns
                )
                fichiers.append((chemin.as_posix(), info.st_size, info.st_mtime_ns,
                                 info.st_ctime_ns, info.st_ino))
    contenu = json.dumps(fichiers, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(contenu).hexdigest(), derniere_modification_ns


def executer(root: Path, taches: list[dict[str, Any]], **options: Any) -> dict[str, Any]:
    """Les tâches, lignes et journal écrits par paquets (``_Paquets``) ; à la fin comme sur un arrêt, ce qui est
    retenu est écrit (lignes d'abord), puis plus rien n'est retenu."""
    _PAQUETS.actif = True
    try:
        return _executer_taches(root, taches, **options)
    finally:
        try:
            _vider_paquets(root)
        finally:
            _PAQUETS.actif = False


def _executer_taches(root: Path, taches: list[dict[str, Any]], *, budget_s: float,
                     journal: Callable[[str], Any] = print, fonctions: dict[str, Callable] | None = None,
                     pause: Callable[[], Any] | None = None, maintenant: Callable[[], float] = time.time,
                     progression_callback: Callable[[dict[str, Any]], Any] | None = None) -> dict[str, Any]:
    """Une tâche après l'autre, dans le budget ; l'état est sauvé après chaque tâche (reprise au passage suivant).
    Une tâche COMBLE est acquise. Un résultat négatif externe n'est réévalué que si ses fichiers source changent ;
    les ECHEC sont retentés."""
    fonctions = fonctions or {"funding_history": reboucher_funding, "candle": reboucher_bougies,
                              "candle_comptant": reboucher_bougies_comptant, "trades_marche": reboucher_trades,
                              "asset_ctx": reboucher_contextes}
    etat = charger_etat(root)
    faites = etat.setdefault("taches", {})
    debut = maintenant()
    bilan: dict[str, dict[str, int]] = {}
    famille_en_cours = None
    identites_sources: dict[tuple[str, str, str], tuple[str, int]] = {}
    derniere_sauvegarde = time.monotonic()
    prochain_controle_disque = 0.0

    progression_indisponible = False

    def publier_progression(etape: str, rang: int, tache: dict[str, Any], **details: Any) -> None:
        nonlocal progression_indisponible
        if progression_callback is None or progression_indisponible:
            return
        evenement = {
            "active": True,
            "stage": etape,
            "rang": rang,
            "total": len(taches),
            "tache": tache.get("cle"),
            "famille": tache.get("famille"),
            "coin": tache.get("coin"),
            **details,
        }
        try:
            progression_callback(evenement)
        except Exception as exc:  # noqa: BLE001 — un indicateur ne doit pas interrompre le rattrapage
            progression_indisponible = True
            with contextlib.suppress(Exception):
                journal(f"  [trous] progression SUIVI_COFFRE indisponible ({type(exc).__name__})")

    for rang_tache, t in enumerate(taches, start=1):
        publier_progression("TACHE_RATTRAPAGE", rang_tache, t)
        if t["famille"] != famille_en_cours:
            famille_en_cours = t["famille"]
            journal(f"  [trous] -> {famille_en_cours}")
        precedente = faites.get(t["cle"], {})
        statut_precedent = precedente.get("statut")
        if statut_precedent == "COMBLE":
            publier_progression("TACHE_TERMINEE", rang_tache, t, statut="DEJA_COMBLE",
                                lignes=precedente.get("lignes", 0))
            continue
        if statut_precedent == "HORS_PORTEE_PARTIELLE":
            publier_progression("TACHE_TERMINEE", rang_tache, t, statut=statut_precedent,
                                lignes=precedente.get("lignes", 0),
                                diagnostic=precedente.get("diagnostic"))
            continue
        empreinte_tache: str | None = None
        types = _types_source_externe(str(t.get("famille") or ""))
        identite: tuple[str, int] | None = None
        cle_identite: tuple[str, str, str] | None = None
        if types:
            debut_jour = datetime.fromtimestamp(int(t["debut_ms"]) / 1000, UTC).date().isoformat()
            fin_jour = datetime.fromtimestamp(int(t["fin_ms"]) / 1000, UTC).date().isoformat()
            cle_identite = (str(t.get("famille") or ""), debut_jour, fin_jour)
            identite = identites_sources.get(cle_identite)
            if identite is None:
                identite = _empreinte_source_externe(root, t)
                if identite is None:
                    publier_progression("TACHE_TERMINEE", rang_tache, t, statut="SOURCE_NON_DISPONIBLE")
                    continue
                identites_sources[cle_identite] = identite
            empreinte_tache, derniere_modification_ns = identite
        statuts_rejouables = ("SOURCE_VIDE", "HORS_PORTEE", "PARTIEL_ARCHIVE", "PARTIEL_OI")
        if statut_precedent in statuts_rejouables:
            if not types:
                publier_progression("TACHE_TERMINEE", rang_tache, t, statut="SOURCE_NON_RATTRAPABLE")
                continue
            precedente_empreinte = precedente.get("empreinte_source_externe")
            if precedente_empreinte is not None:
                if precedente_empreinte == empreinte_tache:
                    publier_progression("TACHE_TERMINEE", rang_tache, t, statut="SOURCE_INCHANGEE")
                    continue
            else:
                # Migration sans rejeu massif : une archive présente avant le constat négatif n'est pas
                # présumée nouvelle. Un fichier réellement arrivé depuis ce constat provoque un rejeu.
                statut_ms = precedente.get("ms")
                if type(statut_ms) is int and derniere_modification_ns <= statut_ms * 1_000_000:
                    precedente["empreinte_source_externe"] = empreinte_tache
                    publier_progression("TACHE_TERMINEE", rang_tache, t, statut="RESULTAT_HISTORIQUE_CONSERVE")
                    continue
        if maintenant() - debut >= budget_s:
            journal(f"  [trous] budget de {budget_s / 60:.0f} min atteint : la suite au passage suivant")
            publier_progression("BUDGET_ECOULE", rang_tache, t)
            break
        if time.monotonic() >= prochain_controle_disque:
            prochain_controle_disque = time.monotonic() + _PAQUETS.DELAI_MAX_S
            if _espace_libre(root) - _PAQUETS.taille < RESERVE_DISQUE_OCTETS:
                journal(f"  [trous] disque : moins de {RESERVE_DISQUE_OCTETS / 2**30:.0f} Go libres ; arrêt propre, "
                        "la suite au passage suivant (après le scellement et la compression)")
                publier_progression("DISQUE_RESERVE_ATTEINTE", rang_tache, t)
                break
        if pause is not None and t["famille"] in ("funding_history", "candle", "candle_comptant"):
            pause()                                 # débit partagé : les collecteurs en direct passent d'abord
        tache_execution = dict(t)
        if statut_precedent in ("PARTIEL_ARCHIVE", "PARTIEL_OI"):
            tache_execution["_source_signatures_precedentes"] = precedente.get("source_signatures", {})
        statut, n = fonctions[t["famille"]](tache_execution, root, now_ms=int(maintenant() * 1000))
        resultat = {"statut": statut, "lignes": n, "ms": int(maintenant() * 1000)}
        diagnostic = tache_execution.get("_diagnostic_rattrapage")
        if statut == "ECHEC" and not diagnostic:
            diagnostic = "SOURCE_EN_ECHEC_SANS_DETAIL"
        if diagnostic:
            resultat["diagnostic"] = str(diagnostic)[:240]
        if statut in ("ECHEC", "PARTIEL_SOURCE", "PARTIEL_ARCHIVE", "PARTIEL_OI", "HORS_PORTEE_PARTIELLE"):
            journal(f"  [trous] {statut} {t['cle']} : {resultat.get('diagnostic', 'détail indisponible')}")
        signatures = tache_execution.get("_source_signatures")
        if isinstance(signatures, dict):
            resultat["source_signatures"] = signatures
        if statut in statuts_rejouables:
            # Capturée avant la lecture : l'arrivée d'une archive pendant la tâche invalidera le cache
            # au passage suivant au lieu de solder silencieusement une fenêtre encore incomplète.
            if identite is None and types:
                identite = _empreinte_source_externe(root, t)
                if identite is not None and cle_identite is not None:
                    identites_sources[cle_identite] = identite
            if identite is not None:
                resultat["empreinte_source_externe"] = identite[0]
        faites[t["cle"]] = resultat
        b = bilan.setdefault(t["famille"], {})
        b[statut] = b.get(statut, 0) + 1
        b["lignes"] = b.get("lignes", 0) + n
        # 6/12/2026 : une ligne au journal tout de suite ; l'état complet au plus une fois par minute (et à la fin)
        noter_resultat(root, t["cle"], resultat)
        if _PAQUETS.a_vider():
            _vider_paquets(root)                    # lignes d'abord, journal ensuite
        if time.monotonic() - derniere_sauvegarde >= INTERVALLE_SAUVEGARDE_S:
            _vider_paquets(root)                    # jamais un état en avance sur les lignes
            sauver_etat(root, etat)
            derniere_sauvegarde = time.monotonic()
        publier_progression("TACHE_TERMINEE", rang_tache, t, statut=statut, lignes=n)
    _vider_paquets(root)
    sauver_etat(root, etat)                         # la fin : tout l'état, le journal repart de zéro
    return bilan


def inventaire(carte: dict[str, Any], *, taches: list[dict[str, Any]], heures_carnets: int = 0,
               vaults_a_verifier: int = 0) -> dict[str, Any]:
    """Famille par famille : ce qu'on a (lignes, période, couverture), ce qui manque (trous), qui peut le rendre
    (registre), et ce qu'il faudra télécharger (tâches). Pur : rien n'est demandé au réseau ici."""
    par_famille_taches: dict[str, int] = {}
    for t in taches:
        par_famille_taches[t["famille"]] = par_famille_taches.get(t["famille"], 0) + 1
    familles = {}
    incompletes = set(carte.get("familles_incompletes") or ())
    for nom, f in sorted(carte.get("familles", {}).items()):
        r = REGISTRE.get(nom, {"etat": "A_ETUDIER", "source": "à établir", "exactitude": "—"})
        premiere, derniere = f.get("premiere_s"), f.get("derniere_s")
        etendue = (derniere - premiere + 1) if premiere is not None and derniere is not None else 0
        a_telecharger = par_famille_taches.get(nom, 0)
        if nom in ("bbo", "book_l2", "micro_bbo", "micro_l2"):
            a_telecharger = heures_carnets               # carnets externes : heures-coins, toutes familles de carnets
        familles[nom] = {
            "nature": f.get("nature"), "lignes": f.get("lignes"), "premiere_s": premiere, "derniere_s": derniere,
            "couverture_pct": round(100.0 * f.get("secondes_couvertes", 0) / etendue, 3) if etendue else None,
            "trous": len(f.get("trous_s", [])), "heures_sans_donnee": round(f.get("secondes_en_trou", 0) / 3600, 2),
            "series_ou_coins_troues": len(f.get("trous_coins_min", {})), "pas_manquants": f.get("pas_manquants", 0),
            "incomplete": nom in incompletes, "etat_source": r["etat"], "source": r["source"],
            "exactitude": r["exactitude"], "a_telecharger": a_telecharger,
        }
    if "fills_forward" in familles:
        familles["fills_forward"]["a_telecharger"] = vaults_a_verifier
    return {"schema": "hypersmart.rattrapage_inventaire.v1", "genere_ms": int(time.time() * 1000),
            "familles": familles}


def afficher_inventaire(inv: dict[str, Any], journal: Callable[[str], Any] = print) -> None:
    journal("  INVENTAIRE DU COFFRE — ce qu'on a, ce qui manque, qui peut le rendre, ce qu'on va télécharger")
    for nom, f in inv["familles"].items():
        couv = f"{f['couverture_pct']:.2f} %" if f["couverture_pct"] is not None else "—"
        manque = (f"{f['pas_manquants']:,} pas manquants" if f["nature"] == "PAS_FIXE"
                  else f"{f['trous']} trou(s), {f['heures_sans_donnee']:.1f} h" if f["nature"] == "CONTINUE"
                  else "vérifiée contre sa source")
        journal(f"   {nom:<18} {f['lignes'] or 0:>14,} lignes | couverture {couv:>9} | {manque:<28} | "
                f"{f['etat_source']:<22} | à télécharger : {f['a_telecharger']:,}".replace(",", " ")
                + ("  (carte INCOMPLÈTE)" if f["incomplete"] else ""))


def ecrire_inventaire(root: Path, inv: dict[str, Any]) -> Path:
    from hl_observer.ops import remplacement_patient

    cible = root / INVENTAIRE
    cible.parent.mkdir(parents=True, exist_ok=True)
    provisoire = cible.with_name(cible.name + f".{os.getpid()}.tmp")
    provisoire.write_text(json.dumps(inv, ensure_ascii=False, indent=1), encoding="utf-8")
    remplacement_patient.remplacer(provisoire, cible)
    return cible


def afficher_registre(carte: dict[str, Any], journal: Callable[[str], Any] = print) -> None:
    journal("  CE QUE CHAQUE FAMILLE PEUT RETROUVER")
    for famille in sorted(set(REGISTRE) | set(carte.get("familles", {}))):
        r = REGISTRE.get(famille, {"etat": "A_ETUDIER", "source": "à établir", "exactitude": "—"})
        journal(f"   {famille:<18} {r['etat']:<22} {r['source']} — {r['exactitude']}")


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--carte", default="", help="carte des trous (défaut : runtime/data/rattrapage_carte_des_trous.json)")
    p.add_argument("--budget-s", type=float, default=1800.0)
    p.add_argument("--plan", action="store_true", help="afficher le plan et s'arrêter (aucune requête)")
    a = p.parse_args(argv)
    root = Path(a.root)
    import carte_des_trous as C

    carte = json.loads(Path(a.carte or (root / C.SORTIE)).read_text(encoding="utf-8"))
    afficher_registre(carte)
    taches = plan(carte)
    par_famille: dict[str, int] = {}
    for t in taches:
        par_famille[t["famille"]] = par_famille.get(t["famille"], 0) + 1
    print(f"  [trous] {len(taches):,} trou(s) à reboucher : {par_famille}".replace(",", " "))
    if a.plan:
        return 0
    from hl_observer.collection import collecte_fiable as CF

    limiteur = CF.Limiteur(1.0)

    def pause() -> None:
        CF.ceder_au_direct()
        CF.prendre_la_pause(limiteur)

    bilan = executer(root, taches, budget_s=a.budget_s, pause=pause)
    for famille, b in bilan.items():
        print(f"  [trous] {famille} : {b}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
