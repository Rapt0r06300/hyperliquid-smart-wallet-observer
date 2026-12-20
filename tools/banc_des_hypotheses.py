"""BANC DES HYPOTHÈSES — l'outil (4/12/2026). PAPER, lecture seule : aucun ordre, aucune clé, rien d'activé.

DEMANDE DE FLORENT, le 4/12/2026 : « quand je lance le labo il ne doit jamais s'arrêter, toujours s'auto améliorer avec
l'aide de l'IA de re tester des stratégies, apprendre, comprendre (...) Et tout doit être noté ». Le pilote du labo lance
un PASSAGE du banc quand le moteur Copy-Vault n'a plus rien à chercher (au lieu d'« attendre des jours neufs »).

COUPÉ le 6/12/2026 (règle « Copy-Vault seul », DISABLED_BY_SCOPE), RALLUMÉ le 9/12/2026 par Florent : « Pour le banc
des hypothèses oui si ça peut nous permettre d'avoir potentiellement un pnl positif ! ». Seul le banc revient : les
juges HLP et portage restent coupés. Les gardes sont inchangées (choix écrit avant la mesure, jamais deux mesures,
correction pour le nombre d'hypothèses, gel puis jugement EN AVANT sur les jours d'après).

UN PASSAGE :
  1. met à jour le magasin de barres depuis le coffre (borné ; sauté pendant que le Certificateur travaille) et le cache
     compact du banc (cotations Hyperliquid + flux d'ordres, à la minute) ;
  2. rejuge EN AVANT chaque hypothèse gelée (les jours d'après son gel : la seule preuve) ;
  3. choisit les suivantes : propositions de l'IA locale (qwen3:8b, qui ne voit que les résultats de DÉCOUVERTE),
     voisines des meilleures, puis la suite systématique fixée d'avance — chaque choix est ÉCRIT AVANT d'être mesuré ;
  4. mesure chacune UNE fois (cœur pur ``hl_observer.research.banc_hypotheses``), gèle celles qui passent découverte
     corrigée ET confirmation ;
  5. réécrit le registre lisible de TOUTES les stratégies (``docs/labo/REGISTRE_DES_STRATEGIES.md`` et ``.csv``).
Tout est ajouté à ``runtime/research_lab/banc_hypotheses/REGISTRE.jsonl`` (rien n'est jamais réécrit ni effacé).

    python tools/banc_des_hypotheses.py --passage [--combien 12] [--budget-s 900] [--sans-ia]
    python tools/banc_des_hypotheses.py --etat
Codes : 0 fait ; 2 un autre passage tourne ; 4 plus rien à mesurer ni à rejuger aujourd'hui ; 5 les barres ne sont
pas encore dans le coffre (le Certificateur les y dépose, étape 3ter).
"""
from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import random
import statistics
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

from hl_observer.research import banc_hypotheses as B  # noqa: E402

DOSSIER = Path("runtime") / "research_lab" / "banc_hypotheses"
REGISTRE, CACHE, MANIFESTE, VERROU = "REGISTRE.jsonl", "CACHE_MINUTES.npz", "CACHE_MANIFESTE.json", "VERROU.json"
MAGASIN = Path("runtime") / "coffre_certifie" / "derives" / "magasin_barres"
#: 4/12/2026 : le cache compact du banc est une DONNÉE dérivée : le Certificateur le dépose dans le coffre (étape 3ter) ;
#: le banc ne fait que le lire. Le registre des mesures (un résultat) reste dans DOSSIER.
DOSSIER_DU_CACHE = Path("runtime") / "coffre_certifie" / "derives" / "banc_hypotheses"
VERROU_DU_COFFRE = Path("runtime") / "data" / "coffre_certificateur.lock"
TABLE_DES_FRAIS = Path("runtime") / "reports" / "copy_vault_quant_lab" / "marches_frais_reduits" / "TABLE_DES_FRAIS.json"
PLACE = "HL"
FRAIS_PRENEUR_PB = 4.5            # un marché à frais réduits INCONNU de la table paie le tarif plein (prudence)
PART_DECOUVERTE = 0.6
COMBIEN, BUDGET_S, MAJ_MAX_SHARDS = 12, 900.0, 40
#: Code de sortie : les barres du labo ne sont pas encore dans le coffre (le Certificateur les y déposera, étape 3ter).
ATTENTE_DU_CERTIFICATEUR = 5
SOURCES_EN_CLAIR = {"ia": "choisie par l'IA", "voisin": "voisine d'une meilleure", "suite": "suite systématique",
                    "imposee": "demandée à la main"}
VERDICTS_EN_CLAIR = {"RIEN": "rien", "TROP_PEU": "trop peu de trades", "TROP_PEU_EN_CONFIRMATION": "trop peu en confirmation",
                     "ECHOUE_EN_CONFIRMATION": "échoue en confirmation",
                     "RETENUE_POUR_L_AVANT": "GELÉE : jugée seule sur les jours suivants (pas encore une preuve)"}


#: 4/12/2026 — PARTS MÉRITÉES. Mesure du jour (marchés à frais réduits) : en confirmation, l'IA −5,9 pb par trade, la
#: suite systématique −5,2, les voisines −8,8. Chaque méthode ne voit que la découverte : on la juge sur la confirmation de
#: ce qu'elle a choisi, comparée à la suite du même univers ; sa part du lot suit (plancher : elle peut se rattraper).
PARTS_PAR_DEFAUT = {"ia": 0.5, "voisin": 0.25}
PLANCHER_DES_PARTS, PLAFOND_DES_PARTS, PENTE_DES_PARTS = 0.15, 0.6, 0.1
MESURES_POUR_JUGER, DERNIERES_MESURES = 20, 60


def parts_meritees(mesures: Sequence[Mapping[str, Any]]) -> tuple[dict[str, float], str]:
    def conf(m: Mapping[str, Any]) -> float | None:
        v = ((m.get("bilan") or {}).get("confirmation") or {}).get("net_moyen_pb")
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        try:
            valeur = float(v)
        except OverflowError:
            return None
        return valeur if math.isfinite(valeur) else None

    par_univers: dict[str, list[float]] = {}
    for m in mesures:
        if m.get("source") == "suite" and conf(m) is not None:
            par_univers.setdefault(str((m.get("hypothese") or {}).get("univers")), []).append(conf(m) or 0.0)
    reference = {u: statistics.median(v) for u, v in par_univers.items() if len(v) >= 10}
    if sum(len(par_univers.get(u, [])) for u in reference) < MESURES_POUR_JUGER:
        return dict(PARTS_PAR_DEFAUT), "parts par défaut (pas encore assez de mesures du hasard pour comparer)"
    parts, details = {}, []
    for source, defaut in PARTS_PAR_DEFAUT.items():
        ecarts = [(conf(m) or 0.0) - reference[u] for m in mesures
                  if m.get("source") == source and conf(m) is not None
                  and (u := str((m.get("hypothese") or {}).get("univers"))) in reference][-DERNIERES_MESURES:]
        if len(ecarts) < MESURES_POUR_JUGER:
            parts[source] = defaut
            details.append(f"{source} : trop tôt pour juger")
            continue
        avantage = statistics.median(ecarts)
        parts[source] = round(min(PLAFOND_DES_PARTS, max(PLANCHER_DES_PARTS, defaut + PENTE_DES_PARTS * avantage)), 3)
        details.append(f"{source} : {_fr(avantage)} pb par trade face au hasard")
    total = parts["ia"] + parts["voisin"]
    if total > 0.85:
        parts = {s: round(v * 0.85 / total, 3) for s, v in parts.items()}
    texte = (f"Parts du lot, méritées sur les jours que chaque méthode n'a jamais vus : IA {parts['ia']:.0%}, voisines "
             f"{parts['voisin']:.0%}, hasard fixé d'avance {1 - parts['ia'] - parts['voisin']:.0%} ({' ; '.join(details)})")
    return parts, texte


def _fr(x: Any) -> str:
    return "—" if not isinstance(x, (int, float)) else f"{float(x):+.1f}".replace(".", ",").replace("-", "−")


def _maintenant() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _ecrire_atomique(chemin: Path, texte: str) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_name(chemin.name + ".tmp")
    tmp.write_text(texte, encoding="utf-8")
    tmp.replace(chemin)


def ajouter(racine: Path, ligne: Mapping[str, Any]) -> None:
    chemin = racine / DOSSIER / REGISTRE
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with open(chemin, "a", encoding="utf-8") as h:
        h.write(json.dumps({"a": _maintenant(), **ligne}, ensure_ascii=False) + "\n")


def lire_le_registre(racine: Path) -> list[dict[str, Any]]:
    chemin = racine / DOSSIER / REGISTRE
    if not chemin.is_file():
        return []
    lignes = []
    for brut in chemin.read_text(encoding="utf-8").splitlines():
        with contextlib.suppress(ValueError):
            lignes.append(json.loads(brut))
    return lignes


def essais_distincts(mesures: Iterable[Mapping[str, Any]]) -> int:
    """10/12/2026 : le nombre d'ESSAIS RÉELS mesurés (deux jumelles « prime / funding » ne comptent qu'une fois)."""
    return len({B.cle_effective(str(m["ident"])) + ("@externe" if m.get("donnees") == "externe" else "") for m in mesures})


def donnees_auto(externe_pret: bool, mesures: Iterable[Mapping[str, Any]],
                 zone: Callable[[B.Hypothese], bool] | None = None) -> str:
    """« auto » : l'historique externe tant qu'il est prêt et qu'il lui reste des hypothèses, sinon nos collectes.
    11/12/2026 : pour un passage limité à une zone, « il reste » se lit DANS la zone (sinon l'externe, à qui il reste des
    hypothèses réfutées hors zone, serait choisi pour toujours et nos nouveaux jours ne seraient jamais lus)."""
    externes = [m for m in mesures if m.get("donnees") == "externe"]
    if zone is None:
        return "externe" if externe_pret and essais_distincts(externes) < len(B.toutes_les_hypotheses()) else "alina"
    faites = {B.cle_effective(str(m["ident"])) for m in externes}
    reste = any(B.cle_effective(h.ident) not in faites for h in B.toutes_les_hypotheses() if zone(h))
    return "externe" if externe_pret and reste else "alina"


def cle_de_mesure(x: Mapping[str, Any]) -> str:
    """4/12/2026 : une même hypothèse peut être mesurée une fois sur NOS collectes et une fois sur l'historique EXTERNE."""
    return str(x["ident"]) + ("@externe" if x.get("donnees") == "externe" else "")


def mesures_du_registre(lignes: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    return {cle_de_mesure(x): dict(x) for x in lignes if x.get("type") == "MESURE"}


def mesures_pour_la_correction(mesures: Sequence[Mapping[str, Any]], lignes: Iterable[Mapping[str, Any]]) -> int:
    """10/12/2026 : la correction de la découverte compte AUSSI les pistes libres mesurées (``tools/piste_libre.py``)."""
    return len(mesures) + sum(1 for x in lignes if x.get("type") == "LIBRE_MESURE")


# ====================================================================================== les données
def _fichiers_du_magasin(racine: Path) -> list[Path]:
    return [f for d in ("carnet_bbo", "flux", "etat_asset_ctx") for f in sorted((racine / MAGASIN / d).glob("*.npz"))
            if not f.name.endswith(".tmp.npz")]


def construire_le_cache(racine: Path, dire: Callable[[str], None] = print) -> Path:
    """Cache compact du banc, refait seulement si les fichiers du magasin ont changé : cotations de fin de minute de la
    place Hyperliquid (la plus récente par minute) et flux des agresseurs (sommé par minute, plus grosse transaction)."""
    cible, manifeste = racine / DOSSIER_DU_CACHE / CACHE, racine / DOSSIER_DU_CACHE / MANIFESTE
    fichiers = _fichiers_du_magasin(racine)
    vu = {f"{f.parent.name}/{f.name}": f.stat().st_size for f in fichiers}
    with contextlib.suppress(OSError, ValueError):
        if cible.is_file() and json.loads(manifeste.read_text(encoding="utf-8")) == vu:
            return cible
    q_nom, q_min, q_bid, q_ask, q_ts, f_nom, f_min, f_a, f_v, f_g = ([] for _ in range(10))
    a_nom, a_min, a_ts, a_fund, a_prime = ([] for _ in range(5))
    for f in fichiers:
        z = np.load(f, allow_pickle=False)
        if f.parent.name == "carnet_bbo":
            if "q_minute" not in z.files or not z["q_minute"].size or PLACE not in z["q_places"].tolist():
                continue
            garde = z["q_place"] == z["q_places"].tolist().index(PLACE)
            q_nom.append(z["q_coins"][z["q_coin"][garde]])
            q_min.append(z["q_minute"][garde]); q_bid.append(z["q_bid_fin"][garde])  # noqa: E702
            q_ask.append(z["q_ask_fin"][garde]); q_ts.append(z["q_ts_fin"][garde])  # noqa: E702
        elif f.parent.name == "etat_asset_ctx":         # 4/12/2026 : funding prévu et prime, minute par minute
            if "funding" in z.files and z["minute"].size:
                a_nom.append(z["coins"][z["coin"]]); a_min.append(z["minute"]); a_ts.append(z["ts"])  # noqa: E702
                a_fund.append(z["funding"]); a_prime.append(z["premium_bps"])  # noqa: E702
        elif z["minute"].size:
            f_nom.append(z["coins"][z["coin"]]); f_min.append(z["minute"])  # noqa: E702
            f_a.append(z["achat_usd"]); f_v.append(z["vente_usd"]); f_g.append(z["plus_gros_usd"])  # noqa: E702
    noms = np.unique(np.concatenate([*q_nom, *f_nom, *a_nom])) if (q_nom or f_nom or a_nom) else np.array([], dtype=str)
    sortie: dict[str, np.ndarray] = {"coins": noms}
    if q_nom:
        code, minute = np.searchsorted(noms, np.concatenate(q_nom)), np.concatenate(q_min).astype(np.int64)
        ts = np.nan_to_num(np.concatenate(q_ts).astype(float), nan=-1.0)
        ordre = np.lexsort((ts, minute, code))
        code, minute = code[ordre], minute[ordre]
        dernier = np.r_[(code[1:] != code[:-1]) | (minute[1:] != minute[:-1]), True]
        sortie.update(q_code=code[dernier].astype(np.int32), q_minute=minute[dernier],
                      q_bid=np.concatenate(q_bid)[ordre][dernier], q_ask=np.concatenate(q_ask)[ordre][dernier])
    if f_nom:
        code, minute = np.searchsorted(noms, np.concatenate(f_nom)).astype(np.int64), np.concatenate(f_min).astype(np.int64)
        cles, inverse = np.unique((code << 32) | minute, return_inverse=True)
        gros = np.zeros(cles.size)
        np.maximum.at(gros, inverse, np.nan_to_num(np.concatenate(f_g)))
        sortie.update(f_code=(cles >> 32).astype(np.int32), f_minute=(cles & 0xFFFFFFFF).astype(np.int64),
                      f_achat=np.bincount(inverse, weights=np.nan_to_num(np.concatenate(f_a)), minlength=cles.size),
                      f_vente=np.bincount(inverse, weights=np.nan_to_num(np.concatenate(f_v)), minlength=cles.size), f_gros=gros)
    if a_nom:
        code, minute = np.searchsorted(noms, np.concatenate(a_nom)), np.concatenate(a_min).astype(np.int64)
        ordre = np.lexsort((np.concatenate(a_ts).astype(np.int64), minute, code))
        code, minute = code[ordre], minute[ordre]
        dernier = np.r_[(code[1:] != code[:-1]) | (minute[1:] != minute[:-1]), True]
        sortie.update(a_code=code[dernier].astype(np.int32), a_minute=minute[dernier],
                      a_funding=np.concatenate(a_fund).astype(float)[ordre][dernier],
                      a_prime=np.concatenate(a_prime).astype(float)[ordre][dernier])
    cible.parent.mkdir(parents=True, exist_ok=True)
    tmp = cible.with_name("CACHE_MINUTES.tmp.npz")
    np.savez(tmp, **sortie)
    tmp.replace(cible)
    _ecrire_atomique(manifeste, json.dumps(vu))
    dire(f"Cache du banc refait : {len(noms)} marchés, {int(sortie.get('q_minute', np.array([])).size):,} minutes cotées."
         .replace(",", " "))
    return cible


def charger_le_cache(racine: Path) -> dict[str, np.ndarray]:
    with np.load(racine / DOSSIER_DU_CACHE / CACHE, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


def funding_du_coffre(racine: Path) -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """9/12/2026 : le funding RÉEL de chaque heure (et la prime), tel que le Certificateur l'a déposé
    (``magasin_externe.FUNDING``). LECTURE SEULE : avant, le banc appelait ``magasin_externe.funding_horaire``, qui
    réécrit le fichier dérivé quand il est périmé (le labo fabriquait une donnée sans le Certificateur). Absent : rien
    n'est fabriqué, une tenue longue sans funding connu n'est simplement pas comptée."""
    import magasin_externe

    try:
        with np.load(racine / magasin_externe.FUNDING, allow_pickle=False) as z:
            return {str(c): (z[f"h_{i}"], z[f"t_{i}"], z[f"p_{i}"]) for i, c in enumerate(z["coins"].tolist())}
    except (OSError, KeyError, ValueError):
        return {}


def series(cache: Mapping[str, np.ndarray], *, coins: Iterable[str] | None = None,
           funding: Mapping[str, tuple[np.ndarray, np.ndarray, np.ndarray]] | None = None) -> Iterable[B.Serie]:
    """9/12/2026 : un marché sans état minute par minute (les contrats xyz: dans nos collectes) prend le funding RÉEL de
    chaque heure (``funding``) ; l'état mesuré, quand il existe, n'est jamais remplacé."""
    noms = cache["coins"].tolist()
    if "q_code" not in cache:
        return
    vide_i, vide_f = np.array([], dtype=np.int64), np.array([], dtype=float)
    f_code = cache.get("f_code", np.array([], dtype=np.int32))
    a_code = cache.get("a_code", np.array([], dtype=np.int32))
    voulus = set(noms if coins is None else coins)
    for code, coin in enumerate(noms):
        if coin not in voulus:
            continue
        qa, qb = np.searchsorted(cache["q_code"], code), np.searchsorted(cache["q_code"], code, side="right")
        fa, fb = np.searchsorted(f_code, code), np.searchsorted(f_code, code, side="right")
        if qb - qa < B.JOUR_MIN:
            continue
        flux = ((cache["f_minute"][fa:fb], cache["f_achat"][fa:fb], cache["f_vente"][fa:fb], cache["f_gros"][fa:fb])
                if fb > fa else (vide_i, vide_f, vide_f, vide_f))
        aa, ab = np.searchsorted(a_code, code), np.searchsorted(a_code, code, side="right")
        etat = ({"a_minutes": cache["a_minute"][aa:ab], "funding": cache["a_funding"][aa:ab], "prime": cache["a_prime"][aa:ab]}
                if ab > aa else {})
        if not etat and funding is not None and coin in funding:
            heures, taux, prime = funding[coin]
            etat = {"a_minutes": heures, "funding": taux, "prime": prime}
        yield B.Serie.depuis(coin, cache["q_minute"][qa:qb], cache["q_bid"][qa:qb], cache["q_ask"][qa:qb], *flux, **etat)


def frais_des_marches(racine: Path) -> Callable[[str], float]:
    table: dict[str, Any] = {}
    with contextlib.suppress(OSError, ValueError, KeyError):
        table = json.loads((racine / TABLE_DES_FRAIS).read_text(encoding="utf-8"))["table"]

    def frais(coin: str) -> float:
        ligne = table.get(coin)
        if ":" in coin and isinstance(ligne, Mapping) and isinstance(ligne.get("multiplicateur"), (int, float)):
            return FRAIS_PRENEUR_PB * float(ligne["multiplicateur"])
        return FRAIS_PRENEUR_PB

    return frais


def jours_du_cache(cache: Mapping[str, np.ndarray], univers: str) -> tuple[list[str], list[str]]:
    """Les jours où l'UNIVERS a des cotations ET du flux d'ordres : découverte = les 60 % premiers, confirmation = le
    reste ; le dernier jour (incomplet) est écarté. 4/12/2026 : un découpage commun à tous les marchés mettait presque
    toutes les données des marchés à frais réduits (collectés depuis mi-novembre) en confirmation (mesures n° 1 à 4)."""
    if "q_minute" not in cache or not cache["q_minute"].size or "f_minute" not in cache:
        return [], []
    noms = cache["coins"]
    garde = np.array([(":" in str(c)) == (univers == "frais_reduits") for c in noms], dtype=bool)

    def jours(code: np.ndarray, minute: np.ndarray) -> set[int]:
        return set(np.unique(minute[garde[code]] // B.JOUR_MIN).tolist()) if code.size else set()

    communs = sorted(jours(cache["q_code"], cache["q_minute"]) & jours(cache["f_code"], cache["f_minute"]))[:-1]
    liste = [B.jour_de(j * B.JOUR_MIN) for j in communs]
    coupe = int(round(len(liste) * PART_DECOUVERTE))
    return liste[:coupe], liste[coupe:]


def trades_par_hypothese(hypotheses: Sequence[B.Hypothese], cache: Mapping[str, np.ndarray],
                         frais: Callable[[str], float], *,
                         fournir: Callable[[], Iterable[B.Serie]] | None = None,
                         funding: Mapping[str, tuple[np.ndarray, np.ndarray, np.ndarray]] | None = None,
                         ) -> dict[str, list[B.Trade]]:
    """Marché par marché (une seule série en mémoire à la fois), toutes les hypothèses du lot. ``fournir`` : une autre
    source de séries (l'historique externe) que le cache de nos collectes.

    9/12/2026 : dans le même passage, l'index de marché de chaque univers (``B.IndexDeMarche``) ; chaque trade reçoit
    ensuite la part du marché pendant sa tenue (pour apprendre ; le verdict reste au net brut).

    11/12/2026 : « mouvement propre » lit l'index COMPLET de l'univers au moment de la décision ; s'il est au lot, un
    premier passage bâtit l'index, un second mesure (deux lectures, une série en mémoire à la fois ; sinon une seule)."""
    def lire() -> Iterable[B.Serie]:
        return fournir() if fournir is not None else series(cache, funding=funding)

    def univers_de(coin: str) -> str:
        return "frais_reduits" if ":" in coin else "crypto"

    sortie: dict[str, list[B.Trade]] = {h.ident: [] for h in hypotheses}
    index = {u: B.IndexDeMarche() for u in B.UNIVERS}
    deux_passages = any(h.declencheur == "relatif" for h in hypotheses)
    if deux_passages:
        for serie in lire():
            index[univers_de(serie.coin)].ajouter(serie)
    for serie in lire():
        if not deux_passages:
            index[univers_de(serie.coin)].ajouter(serie)
        for h in hypotheses:
            if B.concerne(h, serie.coin):
                sortie[h.ident].extend(B.trades_de(h, serie, frais_pb=frais(serie.coin),
                                                   index=index[univers_de(serie.coin)] if deux_passages else None))
    univers = {h.ident: h.univers for h in hypotheses}
    return {ident: B.avec_le_marche(trades, index[univers[ident]]) for ident, trades in sortie.items()}


# ====================================================================================== l'IA
#: 4/12/2026 — Florent : « C'est là justement où tu vois que l'IA n'est pas top tu dois mieux la configurer », puis
#: « L'IA doit être ultra intelligente » (et son choix : qwen3:14b local, qwen3:8b en secours). MESURÉ avant (99
#: passages, 1 174 mesures) : on lui demandait d'INVENTER des hypothèses à l'aveugle (« 1 174 déjà mesurées sur 2 520 »,
#: sans dire lesquelles) ; sur ses 12 propositions, souvent 1 à 4 seulement étaient neuves et valides, parfois aucune.
#: Désormais : elle CHOISIT dans une liste de candidates valides et jamais mesurées, chacune avec une prévision chiffrée
#: (découverte seulement) ; trois avis indépendants, un vote, puis une relecture critique face aux lois et à son bilan.
#: Elle reçoit les mesures par BORNE BASSE, les lois déjà mesurées, son bilan, et peut noter des idées hors grammaire
#: pour Florent (jamais testées automatiquement). Chaque choix porte ``VERSION_IA`` : on juge chaque version contre le
#: hasard (parts méritées, sur la confirmation).
VERSION_IA = "v3-candidates-prevision-3avis-vote-relecture"
CANDIDATS, AVIS, CONTEXTE_IA = 40, 3, 12288
IDEES = Path("docs") / "labo" / "IDEES_DE_L_IA.md"
REGLAGES = ("univers", "declencheur", "seuil", "fenetre_min", "sens", "duree_min", "filtre")
VERDICTS_EN_AVANT_ETABLIS = {"PROMETTEUSE_EN_AVANT": "prometteuse en avant", "REFUTEE_EN_AVANT": "réfutée en avant",
                             "NON_PROUVEE_EN_AVANT": "non prouvée en avant"}


def schema_ia(n: int) -> dict[str, Any]:
    """Le format imposé à l'IA : des NUMÉROS de candidates (rien d'autre n'est possible) et, à part, des idées."""
    return {"type": "object", "required": ["choix"], "properties": {
        "choix": {"type": "array", "items": {"type": "object", "required": ["candidat", "pourquoi"], "properties": {
            "candidat": {"type": "integer", "minimum": 1, "maximum": max(1, int(n))}, "pourquoi": {"type": "string"}}}},
        "idees_hors_grammaire": {"type": "array", "maxItems": 3, "items": {
            "type": "object", "required": ["idee", "donnees", "pourquoi"], "properties": {
                "idee": {"type": "string"}, "donnees": {"type": "string"}, "pourquoi": {"type": "string"}}}}}}


SCHEMA_IA = schema_ia(CANDIDATS)


def _g(x: Any) -> str:
    return "?" if x is None else f"{round(float(x), 2):g}"


def _decouverte(m: Mapping[str, Any]) -> Mapping[str, Any]:
    return (m.get("bilan") or {}).get("decouverte") or {}


def candidats_pour_l_ia(mesures: Sequence[Mapping[str, Any]], *, deja: Iterable[str], univers_permis: Iterable[str],
                        n: int = CANDIDATS, graine: int = 0) -> list[dict[str, Any]]:
    """Une liste courte de candidates VALIDES (dans la grammaire), JAMAIS mesurées, dans un univers qui a assez de
    jours : d'abord les voisines des plus solides (borne basse de découverte), puis quelques-unes au hasard (explorer)."""
    grammaire = {h.ident: h for h in B.toutes_les_hypotheses()}
    # 10/12/2026 : comparé sur l'ESSAI RÉEL : la jumelle « prime / funding » d'un essai fait n'est jamais proposée.
    permis, vues, sortie = set(univers_permis), {B.cle_effective(x) for x in deja}, []

    def prendre(h: B.Hypothese, origine: str) -> None:
        if h.ident in grammaire and h.ident not in vues and h.univers in permis and len(sortie) < n:
            vues.add(h.ident)
            sortie.append({"hypothese": grammaire[h.ident], "origine": origine})

    solides = sorted((m for m in mesures if _decouverte(m).get("borne_basse_pb") is not None),
                     key=lambda m: -float(_decouverte(m)["borne_basse_pb"]))[:12]
    for m in solides:
        h = B.Hypothese.depuis(m.get("hypothese") or {})
        if h is None:
            continue
        d = _decouverte(m)
        for v in B.voisins(h):
            if len(sortie) >= (2 * n) // 3:
                break
            prendre(v, f"voisine de {h.ident} (borne basse {_g(d.get('borne_basse_pb'))} pb, {d.get('trades')} trades)")
    reste = [h for i, h in grammaire.items() if i not in vues and h.univers in permis]
    random.Random(graine).shuffle(reste)
    for h in reste:
        prendre(h, "au hasard (exploration)")
    return sortie


def prevoir(mesures: Sequence[Mapping[str, Any]], hypotheses: Sequence[B.Hypothese]) -> dict[str, dict[str, Any]]:
    """Prévision GROSSIÈRE et honnête du net par trade en DÉCOUVERTE : la moyenne de toutes les mesures plus l'effet,
    amorti, de chaque réglage (un réglage peu vu pèse peu). ``appui`` = le nombre de mesures du réglage le moins vu.
    Sans mesures, aucune prévision n'est inventée."""
    nets = [(m.get("hypothese") or {}, float(_decouverte(m)["net_moyen_pb"])) for m in mesures
            if _decouverte(m).get("net_moyen_pb") is not None]
    if not nets:
        return {h.ident: {"net_pb": None, "appui": 0} for h in hypotheses}
    moyenne = statistics.fmean(n for _, n in nets)
    ecarts: dict[tuple[str, str], list[float]] = {}
    for h, n in nets:
        for cle in REGLAGES:
            ecarts.setdefault((cle, str(h.get(cle))), []).append(n - moyenne)
    sortie = {}
    for h in hypotheses:
        d, total, appuis = h.en_dict(), moyenne, []
        for cle in REGLAGES:
            vus = ecarts.get((cle, str(d.get(cle))), [])
            appuis.append(len(vus))
            if vus:
                total += sum(vus) / (len(vus) + 10.0)          # amorti : 10 mesures « neutres » ajoutées
        sortie[h.ident] = {"net_pb": round(total, 2), "appui": min(appuis)}
    return sortie


def verdicts_en_avant_etablis(lignes: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Le DERNIER jugement en avant de chaque hypothèse gelée, s'il est établi (jamais « trop tôt » ni « en cours »).
    11/12/2026 : aussi ceux des gels À L'ESSAI (``a_l_essai``) ; jamais le gel lui-même, défini par la confirmation."""
    sources = {}
    for x in lignes:
        if x.get("type") == "MESURE":
            sources.setdefault(str(x.get("ident")), x.get("source"))
    derniers: dict[tuple[str, bool], Mapping[str, Any]] = {}
    for x in lignes:
        if x.get("type") in ("EN_AVANT", EN_AVANT_A_L_ESSAI):
            derniers[(str(x.get("ident")), x.get("type") == EN_AVANT_A_L_ESSAI)] = x.get("jugement") or {}
    return [{"ident": i, "source": sources.get(i), "verdict": j.get("verdict"), "net_moyen_pb": j.get("net_moyen_pb"),
             "trades": j.get("trades"), "a_l_essai": essai}
            for (i, essai), j in derniers.items() if j.get("verdict") in VERDICTS_EN_AVANT_ETABLIS]


def _sections_communes(mesures: Sequence[Mapping[str, Any]], en_avant: Sequence[Mapping[str, Any]]) -> list[str]:
    from hl_observer.research import lois_mesurees as L

    par_source: dict[str, list[float]] = {}
    for m in mesures:
        if _decouverte(m).get("net_moyen_pb") is not None:
            par_source.setdefault(str(m.get("source")), []).append(float(_decouverte(m)["net_moyen_pb"]))
    bilan = [f"- {SOURCES_EN_CLAIR.get(s, s)} : {len(v)} mesurées, net médian en découverte {_g(statistics.median(v))} pb"
             for s, v in sorted(par_source.items())]
    avant = [f"- {x['ident']} ({SOURCES_EN_CLAIR.get(str(x.get('source')), x.get('source'))}"
             f"{', gelée ' + _A_L_ESSAI_EN_CLAIR if x.get('a_l_essai') else ''}) : "
             f"{VERDICTS_EN_AVANT_ETABLIS[x['verdict']]}, net {_g(x.get('net_moyen_pb'))} pb sur {x.get('trades')} trades"
             for x in list(en_avant)[-10:] if x.get("verdict") in VERDICTS_EN_AVANT_ETABLIS]
    lois = [f"- [{loi.verdict}] {loi.titre[:100]}" for loi in L.LOIS]
    return ["TON BILAN (découverte seulement : la confirmation ne t'est jamais montrée, elle sert à te juger) :",
            *(bilan or ["(pas encore de mesures)"]),
            "Jugées EN AVANT (les jours après leur gel, la seule preuve), à ce jour :", *(avant or ["(aucune encore)"]),
            "", "LOIS DÉJÀ MESURÉES par le labo (ne choisis rien qu'elles réfutent déjà) :", *lois]


def consigne_pour_l_ia(mesures: Sequence[Mapping[str, Any]], combien: int, *, en_avant: Sequence[Mapping[str, Any]] = (),
                       candidats: Sequence[Mapping[str, Any]] = (),
                       prevision: Mapping[str, Mapping[str, Any]] | None = None) -> list[dict[str, str]]:
    def ligne(m: Mapping[str, Any]) -> str:
        d = _decouverte(m)
        marche = (f", dont marché {_g(d['marche_moyen_pb'])} pb, hors marché {_g(d.get('hors_marche_moyen_pb'))} pb"
                  if d.get("marche_moyen_pb") is not None else "")
        return (f"- {m['ident']} : borne basse {_g(d.get('borne_basse_pb'))} pb, moyenne {_g(d.get('net_moyen_pb'))} pb"
                f"{marche}, {d.get('trades')} trades")

    classees = sorted((m for m in mesures if _decouverte(m).get("borne_basse_pb") is not None),
                      key=lambda m: -float(_decouverte(m)["borne_basse_pb"]))
    appris = B.ce_que_le_banc_a_appris(mesures)
    grammaire = "\n".join([f"- univers : {', '.join(B.UNIVERS)}",
                           *[f"- declencheur {d} : seuils {', '.join(f'{s:g}' for s in v)}" for d, v in B.DECLENCHEURS.items()],
                           f"- fenetre_min : {B.FENETRES}", f"- sens : {B.SENS}", f"- duree_min : {B.DUREES}",
                           f"- filtre : {', '.join(B.FILTRES)}"])
    hyps = [c["hypothese"] for c in candidats]
    prevision = prevoir(mesures, hyps) if prevision is None else prevision
    lignes_candidats = [f"{k}. {c['hypothese'].ident} — {c['origine']} — prévision {_g(prevision.get(c['hypothese'].ident, {}).get('net_pb'))} pb "
                        f"(appui {prevision.get(c['hypothese'].ident, {}).get('appui', 0)} mesures)"
                        for k, c in enumerate(candidats, 1)]
    texte = "\n".join([
        "GRAMMAIRE (une hypothèse = une valeur de chaque ligne ; notation : univers|declencheur|seuil|fenetre_min|sens|"
        "duree_min|filtre ; les tenues de 1440 et 4320 min comptent le funding réel heure par heure, sur les cryptos comme "
        "sur les contrats à frais réduits depuis le 9/12/2026) :", grammaire,
        "« relatif » (neuf, 11/12/2026) = mouvement du marché MOINS celui de son univers sur la fenêtre.", "",
        f"DÉJÀ MESURÉES : {essais_distincts(mesures)} sur {len(B.toutes_les_hypotheses())}. Les frais et l'écart acheteur-vendeur sont "
        "payés à l'entrée et à la sortie : il faut battre environ 10 pb sur les cryptos.",
        "Lis la BORNE BASSE (le pire plausible), pas la moyenne : une belle moyenne sur peu de trades est le plus souvent "
        "de la chance, et la chance ne se reproduit pas.",
        "« dont marché » = ce que le marché entier de l'univers a fait pendant les tenues, dans le sens des trades. Un net "
        "qui vient surtout du marché est un pari sur la tendance : mesuré le 9/12/2026, ces paris s'inversent d'une "
        "période à l'autre. Préfère ce qui gagne HORS marché.",
        "LES PLUS SOLIDES EN DÉCOUVERTE (par borne basse) :", *([ligne(m) for m in classees[:12]] or ["(aucune)"]),
        "LES PIRES :", *([ligne(m) for m in classees[-5:]] or ["(aucune)"]),
        "CE QUI PERD LE MOINS, réglage par réglage (net médian en découverte) :",
        *([f"- {a['reglage']} = {a['valeur']} : {a['net_median_pb']} pb ({a['hypotheses']} hypothèses"
            + (f" ; hors marché médian {_g(a['hors_marche_median_pb'])} pb" if "hors_marche_median_pb" in a else "") + ")"
            for a in appris]
          or ["(pas encore assez de mesures)"]), "",
        *_sections_communes(mesures, en_avant), "",
        "CANDIDATES (toutes valides et jamais mesurées ; la prévision est grossière, tirée de la découverte ; « appui » = "
        "mesures du réglage le moins vu) :",
        *(lignes_candidats or ["(aucune)"]), "",
        f"Choisis les {combien} candidates les plus prometteuses par leur NUMÉRO, de la meilleure à la moins bonne. Pour "
        "chacune, un « pourquoi » d'une phrase qui cite le chiffre qui le justifie (borne basse, trades, prévision, loi). "
        "Raisonne comme un chercheur prudent : ce qui a passé sur beaucoup de trades vaut plus que ce qui a brillé une "
        "fois. Si tu vois une piste HORS de cette grammaire (autres données, autres marchés), écris-la dans "
        "idees_hors_grammaire (3 au plus) : Florent la lira, elle n'est jamais testée automatiquement. Ne promets aucun gain."])
    import manuel_ia

    return [{"role": "system", "content": manuel_ia.avec_manuel(
        "Tu es le chercheur du labo (PAPER, aucun ordre réel). Tu choisis quelles hypothèses mesurer ensuite parmi des "
        "candidates, en appliquant ce manuel. Tu ne vois que la DÉCOUVERTE ; la preuve viendra des jours suivants. "
        "Réponds uniquement en JSON.")}, {"role": "user", "content": texte}]


def consigne_de_relecture(mesures: Sequence[Mapping[str, Any]], retenues: Sequence[tuple[int, Mapping[str, Any]]], *,
                          en_avant: Sequence[Mapping[str, Any]] = ()) -> list[dict[str, str]]:
    texte = "\n".join([
        "RELECTURE CRITIQUE. Voici la liste votée par trois avis indépendants (numéro, hypothèse, raison) :",
        *[f"{k}. {c['hypothese'].ident} — {c['origine']}" for k, c in retenues], "",
        *_sections_communes(mesures, en_avant), "",
        "Relis chaque hypothèse en sceptique : une loi la réfute-t-elle déjà ? Ton bilan la contredit-il ? Rends dans "
        "« choix » SEULEMENT celles que tu gardes (leur numéro), dans l'ordre, chacune avec un « pourquoi » d'une phrase. "
        "Retirer est permis, ajouter ne l'est pas. Ne promets aucun gain."])
    import manuel_ia

    return [{"role": "system", "content": manuel_ia.avec_manuel(
        "Tu es le relecteur sceptique du labo (PAPER) : applique la section « Relecture » du manuel. Réponds "
        "uniquement en JSON.")}, {"role": "user", "content": texte}]


def voter(avis: Sequence[Sequence[int]], *, combien: int, prevision: Mapping[int, float | None] | None = None) -> list[int]:
    """Chaque avis classe des numéros ; un rang vaut (longueur maximale − rang) points. Égalité : la meilleure
    prévision, puis le plus petit numéro."""
    longueur = max((len(a) for a in avis), default=0)
    points: dict[int, float] = {}
    for a in avis:
        for rang, k in enumerate(a):
            points[k] = points.get(k, 0.0) + (longueur - rang)
    prevision = prevision or {}

    def cle(k: int) -> tuple[float, float, int]:
        p = prevision.get(k)
        return (-points[k], -(p if p is not None else float("-inf")), k)

    return sorted(points, key=cle)[:combien]


def _numeros(reponse: Mapping[str, Any] | None, n: int) -> tuple[list[int], dict[int, str]]:
    """Les numéros valides d'une réponse, sans doublon, dans l'ordre, avec leur « pourquoi »."""
    vus, raisons = [], {}
    for item in (reponse or {}).get("choix") or []:
        if not isinstance(item, dict):
            continue
        try:
            k = int(item.get("candidat"))
        except (TypeError, ValueError):
            continue
        if 1 <= k <= n and k not in raisons:
            vus.append(k)
            raisons[k] = str(item.get("pourquoi") or "")[:300]
    return vus, raisons


def noter_les_idees(racine: Path, idees: Any) -> int:
    """Les idées HORS grammaire, écrites pour Florent dans ``docs/labo/IDEES_DE_L_IA.md`` (sans doublon). Jamais une
    idée ne devient une mesure toute seule."""
    if not isinstance(idees, list):
        return 0
    fichier = racine / IDEES
    texte = fichier.read_text(encoding="utf-8") if fichier.is_file() else (
        "# Idées de l'IA hors grammaire\n\nÉcrites par l'IA du banc des hypothèses pour Florent. Elles ne sont jamais "
        "testées automatiquement : une idée ne devient une mesure que si Florent le décide.\n\n")
    connues = texte.lower()
    ajoutees = 0
    for x in idees[:3]:
        if not isinstance(x, dict) or not str(x.get("idee") or "").strip():
            continue
        idee, donnees, pourquoi = (" ".join(str(x.get(c) or "").split())[:300] for c in ("idee", "donnees", "pourquoi"))
        if idee.lower() in connues:
            continue
        texte += f"- **{time.strftime('%d/%m/%Y %H:%M')}** — {idee} — données nécessaires : {donnees} — pourquoi : {pourquoi}\n"
        connues += idee.lower()
        ajoutees += 1
    if ajoutees:
        fichier.parent.mkdir(parents=True, exist_ok=True)
        _ecrire_atomique(fichier, texte)
    return ajoutees


def propositions_de_l_ia(mesures: Sequence[Mapping[str, Any]], combien: int,
                         demander: Callable[..., dict[str, Any] | None] | None = None, *, racine: Path | None = None,
                         en_avant: Sequence[Mapping[str, Any]] = (),
                         candidats: Sequence[Mapping[str, Any]] = ()) -> tuple[list[dict[str, Any]], str]:
    """Le choix de l'IA : trois avis indépendants sur les candidates, un vote, une relecture critique. Allumée le temps
    des questions si la place le permet ; jamais bloquant. ``demander(messages, schema)`` remplace l'IA (essais)."""
    if not candidats:
        return [], "IA non consultée : aucune candidate neuve"
    n = len(candidats)
    schema = schema_ia(n)
    prevision = prevoir(mesures, [c["hypothese"] for c in candidats])
    consigne = consigne_pour_l_ia(mesures, combien, en_avant=en_avant, candidats=candidats, prevision=prevision)
    jetons: list[int] = []
    appels: list[dict[str, Any]] = []      # 9/12/2026 : durée, fin et panne de chaque appel (la note du passage les garde)
    modele = "essai"
    processeur = False                     # 12/12/2026 : carte graphique pleine -> l'IA sur le processeur

    def poser(messages: list[dict[str, str]], *, graine: int, temperature: float) -> dict[str, Any] | None:
        if demander is not None:
            return demander(messages, schema)
        import labo_ia_locale as ia

        rapport: dict[str, Any] = {}
        r = ia.demander(messages, schema, modele=modele, temperature=temperature, reflexion=True,
                        contexte=ia.contexte_pour(modele), graine=graine, rapport=rapport, delai_s=900.0,
                        **({"sur_processeur": True} if processeur else {}))
        if isinstance(rapport.get("jetons_consigne"), int):
            jetons.append(rapport["jetons_consigne"])
        appels.append({**rapport, "rendu": r is not None})
        return r

    def resume_des_appels() -> str:
        if not appels:
            return ""
        durees = [float(a.get("duree_s") or 0.0) for a in appels]
        coupees = sum(1 for a in appels if a.get("reponse_coupee"))
        sans = [a for a in appels if not a["rendu"]]
        pannes = sorted({str(a.get("panne") or a.get("fin") or "contrat") for a in sans})
        return (f" ; {len(appels)} appels en {sum(durees):.0f} s (le plus long {max(durees):.0f} s"
                + (f", {coupees} coupé(s)" if coupees else "")
                + (f", {len(sans)} sans réponse ({', '.join(pannes)})" if sans else "") + ")")

    def executer() -> tuple[list[dict[str, Any]], str]:
        reponses = [poser(consigne, graine=1000 * len(mesures) + k, temperature=0.6) for k in range(AVIS)]
        for r in reponses:
            if racine is not None and isinstance(r, dict):
                noter_les_idees(racine, r.get("idees_hors_grammaire"))
        anciennes = next((r.get("propositions") for r in reponses if isinstance(r, dict) and r.get("propositions")), None)
        if isinstance(anciennes, list):              # ancien format (propositions libres) : vérifiées ensuite par choisir
            return [p for p in anciennes if isinstance(p, dict)], f"IA consultée : {len(anciennes)} propositions"
        avis = [_numeros(r, n) for r in reponses]
        valides = [a for a, _ in avis if a]
        if not valides:
            return [], f"IA consultée ({modele}{' sur le processeur' if processeur else ''}) : réponses inutilisables{resume_des_appels()}"
        raisons: dict[int, str] = {}
        for _a, rs in avis:
            for k, txt in rs.items():
                raisons.setdefault(k, txt)
        votees = voter(valides, combien=combien,
                       prevision={k: prevision.get(candidats[k - 1]["hypothese"].ident, {}).get("net_pb") for k in range(1, n + 1)})
        relue = poser(consigne_de_relecture(mesures, [(k, candidats[k - 1]) for k in votees], en_avant=en_avant),
                      graine=1000 * len(mesures) + 99, temperature=0.2)
        gardees, raisons_relues = _numeros(relue, n)
        if relue is None or not isinstance(relue, dict):
            finales, relecture = votees, "relecture impossible, vote gardé"
        else:
            finales = [k for k in votees if k in set(gardees)]
            hors = [k for k in gardees if k not in set(votees)]     # 11/12/2026 : rien gardé ≠ réponse hors de la liste
            relecture = (f"relecture : {len(votees) - len(finales)} retirée(s)"
                         + (f", {len(hors)} numéro(s) hors de la liste votée" if hors else ""))
        propositions = [{**candidats[k - 1]["hypothese"].en_dict(), "pourquoi": raisons_relues.get(k) or raisons.get(k, "")}
                        for k in finales]
        taille = f", consigne {max(jetons)} jetons" if jetons else ""
        return propositions, (f"IA consultée ({modele}{' sur le processeur' if processeur else ''}, {VERSION_IA}) : "
                              f"{len(finales)} choix sur {n} candidates — "
                              f"{AVIS} avis, vote, {relecture}{taille}{resume_des_appels()}")

    if demander is not None:
        return executer()
    import labo_ia_locale as ia

    lieu, raison = ia.ou_tourner()
    if lieu is None:
        return [], f"IA non consultée : {raison}"
    processeur = lieu == "processeur"
    with ia.serveur_a_la_demande(**({"sur_processeur": True} if processeur else {})) as pret:
        if not pret:
            return [], "IA non consultée : serveur local injoignable"
        modele = ia.modele_pour(lieu)
        return executer()


# ====================================================================================== un passage
def _vivant(pid: Any) -> bool:
    import psutil

    try:
        return isinstance(pid, int) and psutil.pid_exists(pid) and pid != os.getpid()
    except Exception:  # noqa: BLE001
        return False


# 4/12/2026 : la mise à jour du magasin de barres a quitté le banc : elle est faite par le Certificateur (étape 3ter,
# ``tools/coffre_derives.py``) — « Toutes les données du dépôt doivent passer par le certificateur » (Florent).


#: 11/12/2026 : un gel À L'ESSAI (``B.retenue_exploratoire``) a ses propres lignes, jamais confondues avec un gel strict
#: (``GEL`` / ``EN_AVANT`` sont lus ailleurs comme des gels prouvables : registre des stratégies, bilan du labo).
GEL_A_L_ESSAI, EN_AVANT_A_L_ESSAI = "GEL_EXPLORATOIRE", "EN_AVANT_EXPLORATOIRE"
_A_L_ESSAI_EN_CLAIR = "à l'essai, non prouvée"
REGLE_DU_GEL_A_L_ESSAI = ("net moyen > 0 en découverte ET en confirmation (assez de trades et de jours), méthodes actuelles ; "
                          "écrite le 11/12/2026 avant tout regard sur les jours d'après le gel")


def gel_a_l_essai(ident: str, hypothese: Mapping[str, Any] | None, gel_jour: str, bilan: Mapping[str, Any],
                  donnees: Any) -> dict[str, Any]:
    return {"type": GEL_A_L_ESSAI, "ident": ident, "hypothese": dict(hypothese or {}), "gel_jour": gel_jour,
            "bilan": dict(bilan), "donnees": donnees, "statut": "NON_PROUVE",
            "porte_par_le_marche": B.porte_par_le_marche(bilan), "regle": REGLE_DU_GEL_A_L_ESSAI}


def gels_exploratoires_manquants(lignes: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Les mesures déjà faites qui passent la règle du gel à l'essai et ne sont pas encore gelées. Le jour du gel est la
    fin de la confirmation du passage qui les a MESURÉES (le dernier choix écrit avant la mesure). Rien n'est mesuré."""
    passages = {x.get("n"): x for x in lignes if x.get("type") == "PASSAGE"}
    deja = {str(x.get("ident")) for x in lignes if x.get("type") in ("GEL", GEL_A_L_ESSAI)}
    passage_du_choix: dict[str, Any] = {}
    sortie: list[dict[str, Any]] = []
    for x in lignes:
        if x.get("type") == "CHOIX":
            passage_du_choix[str(x.get("ident"))] = x.get("passage")
        elif x.get("type") == "MESURE":
            ident, bilan = str(x.get("ident")), x.get("bilan") or {}
            if ident in deja or not B.retenue_exploratoire(bilan):
                continue
            univers = (x.get("hypothese") or {}).get("univers")
            jours = ((passages.get(passage_du_choix.get(ident)) or {}).get("jours") or {}).get(univers) or {}
            if not jours.get("confirmation"):
                continue
            sortie.append(gel_a_l_essai(ident, x.get("hypothese"), str(jours["confirmation"][-1]), bilan, x.get("donnees")))
            deja.add(ident)
    return sortie


#: 11/12/2026 — TRI DES K MEILLEURES (``B.tri_des_k_meilleures``). Une campagne est déclarée au registre AVANT ses
#: mesures : ce sont les ``taille`` premières lignes MESURE écrites après sa ligne PROTOCOLE_TRI_K. Close une seule fois,
#: avec la règle écrite dans sa ligne (jamais celle du jour) ; ses retenues sont GELÉES et jugées seules en avant.
TRI_K_TAILLE, TRI_K_K = 100, 5
REGLE_DU_TRI_K = ("les mesures de la campagne sont classées par leur seule découverte (t des jours, Newey-West) ; les K "
                  "premières passent en confirmation sur d'autres jours au niveau 1 - risque/K ; écrite avant ses mesures")


def tri_k_a_faire(lignes: Sequence[Mapping[str, Any]], *, taille: int = TRI_K_TAILLE, k: int = TRI_K_K) -> list[dict[str, Any]]:
    """Les lignes à ajouter, dans l'ordre : la clôture de chaque campagne complète (TRI_K, puis un GEL par retenue),
    puis la déclaration d'une nouvelle campagne s'il n'en reste aucune ouverte."""
    sortie: list[dict[str, Any]] = []
    closes = {x.get("campagne") for x in lignes if x.get("type") == "TRI_K"}
    gelees = {str(x.get("ident")) for x in lignes if x.get("type") == "GEL"}
    numeros = [0]
    ouverte = False
    for i, p in enumerate(lignes):
        if p.get("type") != "PROTOCOLE_TRI_K":
            continue
        numeros.append(int(p.get("campagne") or 0))
        if p.get("campagne") in closes:
            continue
        mesures = [x for x in lignes[i + 1:] if x.get("type") == "MESURE"][: int(p["taille"])]
        if len(mesures) < int(p["taille"]):
            ouverte = True
            continue
        r = B.tri_des_k_meilleures(mesures, k=int(p["k"]), risque=float(p.get("risque", B.RISQUE_FAMILLE)))
        sortie.append({"type": "TRI_K", "campagne": p["campagne"], **r})
        for choisie in r["choisies"]:
            m = next(x for x in mesures if str(x.get("ident")) == choisie["ident"])
            if choisie["verdict"] != "RETENUE_TRI_K" or choisie["ident"] in gelees or not m.get("fin_confirmation"):
                continue
            sortie.append({"type": "GEL", "ident": choisie["ident"], "hypothese": m.get("hypothese"),
                           "gel_jour": str(m["fin_confirmation"]), "bilan": m.get("bilan"), "donnees": m.get("donnees"),
                           "origine": "tri_k", "campagne": p["campagne"]})
            gelees.add(choisie["ident"])
    if not ouverte:
        sortie.append({"type": "PROTOCOLE_TRI_K", "campagne": max(numeros) + 1, "taille": int(taille), "k": int(k),
                       "risque": B.RISQUE_FAMILLE, "regle": REGLE_DU_TRI_K})
    return sortie


def juger_les_gelees(racine: Path, lignes: Sequence[Mapping[str, Any]], cache: Mapping[str, np.ndarray],
                     frais: Callable[[str], float], dire: Callable[[str], None]) -> int:
    aujourd_hui = time.strftime("%Y-%m-%d")
    a_juger: list[tuple[B.Hypothese, str, str, int]] = []
    for type_gel, type_avant in (("GEL", "EN_AVANT"), (GEL_A_L_ESSAI, EN_AVANT_A_L_ESSAI)):
        gelees = {str(x["ident"]): x for x in lignes if x.get("type") == type_gel and x.get("hypothese")}
        deja = {str(x["ident"]) for x in lignes if x.get("type") == type_avant and str(x.get("a", ""))[:10] == aujourd_hui}
        en_competition = 1 if type_gel == "GEL" else len(gelees)
        for i, g in gelees.items():
            h = B.Hypothese.depuis(g["hypothese"])
            if i not in deja and h is not None:
                a_juger.append((h, str(g["gel_jour"]), type_avant, en_competition))
    if not a_juger:
        return 0
    trades = trades_par_hypothese([x[0] for x in a_juger], cache, frais, funding=funding_du_coffre(racine))
    for h, gel_jour, type_avant, en_competition in a_juger:
        j = B.juger_en_avant(trades[h.ident], gel_jour=gel_jour, duree_min=h.duree_min, en_competition=en_competition)
        ajouter(racine, {"type": type_avant, "ident": h.ident, "jugement": j})
        essai = f" ({_A_L_ESSAI_EN_CLAIR})" if type_avant == EN_AVANT_A_L_ESSAI else ""
        dire(f"En avant{essai} — {h.en_clair()} → "
             f"{j['verdict']} ({j['trades']} trades après le gel, net {_fr(j['net_moyen_pb'])} pb).")
    return len(a_juger)


def passage(racine: Path, *, combien: int = COMBIEN, budget_s: float = BUDGET_S, ia: bool = True,
            imposees: Sequence[B.Hypothese] = (), dire: Callable[[str], None] = print,
            demander: Callable[..., dict[str, Any] | None] | None = None, maj_magasin: bool = True,
            donnees: str = "auto", zone: Callable[[B.Hypothese], bool] | None = None, nom_de_zone: str = "",
            zone_d_abord: bool = False) -> int:
    """``donnees`` (4/12/2026) : « externe » = chercher sur l'historique Hyperliquid externe (dix mois), « alina » = sur
    nos collectes, « auto » = l'externe tant qu'il est prêt et qu'il lui reste des hypothèses, sinon nos collectes. Le
    jugement EN AVANT se fait toujours sur nos collectes. ``zone`` (11/12/2026) : ne choisir que les hypothèses qu'elle
    accepte (``--zone-ouverte`` : celles que les lois laissent ouvertes) ; les autres sont écartées comme déjà prises."""
    debut = time.monotonic()
    verrou = racine / DOSSIER / VERROU
    with contextlib.suppress(OSError, ValueError):
        if _vivant(json.loads(verrou.read_text(encoding="utf-8")).get("pid")):
            dire("Un autre passage du banc tourne déjà : je ne le double pas.")
            return 2
    _ecrire_atomique(verrou, json.dumps({"pid": os.getpid(), "depuis": _maintenant()}))
    try:
        # Le banc LIT le coffre : les barres et son cache y sont déposés par le Certificateur (étape 3ter).
        if not (racine / DOSSIER_DU_CACHE / CACHE).is_file():
            dire("Les barres du labo ne sont pas encore dans le coffre : le Certificateur les y déposera (étape 3ter). "
                 "Rien à mesurer pour l'instant.")
            return ATTENTE_DU_CERTIFICATEUR
        cache, frais = charger_le_cache(racine), frais_des_marches(racine)
        lignes = lire_le_registre(racine)
        rattrapes = gels_exploratoires_manquants(lignes)
        for g in rattrapes:
            ajouter(racine, g)
        if rattrapes:
            dire(f"{len(rattrapes)} mesure(s) déjà faite(s) positive(s) en découverte ET en confirmation : gelée(s) À L'ESSAI "
                 f"(dont {sum(1 for g in rattrapes if g['porte_par_le_marche'])} portée(s) par le marché). Ce n'est pas "
                 "une preuve : seul le jugement en avant compte.")
            lignes = lire_le_registre(racine)
        tri = tri_k_a_faire(lignes)          # écrit AVANT les mesures de ce passage : elles comptent dans la campagne
        for x in tri:
            ajouter(racine, x)
            if x["type"] == "TRI_K":
                retenues = [c for c in x["choisies"] if c["verdict"] == "RETENUE_TRI_K"]
                dire(f"Tri des {x['k']} meilleures, campagne n° {x['campagne']} ({x['mesures']} mesures, {x['eligibles']} "
                     f"classables) : {len(retenues)} retenue(s) en confirmation"
                     + (" — GELÉE(S), à juger seules en avant (pas encore une preuve)." if retenues else "."))
        if tri:
            lignes = lire_le_registre(racine)
        rejugees = juger_les_gelees(racine, lignes, cache, frais, dire)
        toutes_les_mesures = list(mesures_du_registre(lignes).values())
        if donnees == "auto":
            import banc_externe

            donnees = donnees_auto(banc_externe.externe_pret(racine), toutes_les_mesures,
                                   zone=None if zone_d_abord else zone)
        fournir = None
        funding_de_nos_collectes = funding_du_coffre(racine) if donnees != "externe" else None
        if donnees == "externe":
            import banc_externe

            demi = banc_externe.demi_ecarts(cache)
            funding = funding_du_coffre(racine)
            jours = {u: banc_externe.jours_externes(racine, u, PART_DECOUVERTE) for u in B.UNIVERS}
            dire(f"Données : historique externe Hyperliquid ({banc_externe.resume_des_demi_ecarts(demi)}, funding horaire réel "
                 f"de {len(funding)} marchés) ; la preuve viendra de nos jours d'après le gel.")

            def fournir() -> Iterable[B.Serie]:
                return banc_externe.series_externes(racine, demi, funding)
        else:
            jours = {u: jours_du_cache(cache, u) for u in B.UNIVERS}
        assez = {u for u, (dec, conf) in jours.items() if len(dec) >= 5 and len(conf) >= 3}
        mesures = [m for m in toutes_les_mesures if (m.get("donnees") or "alina") == donnees]
        # 11/12/2026 : hors de la zone, une hypothèse compte comme déjà prise (même voie qu'un univers sans assez de jours).
        hors_zone = set() if zone is None else {h.ident for h in B.toutes_les_hypotheses() if not zone(h)}
        if zone is not None and zone_d_abord:      # « d'abord » : la zone tant qu'il y reste de quoi mesurer
            faits = {B.cle_effective(m["ident"]) for m in mesures}
            if not any(zone(h) and h.univers in assez and B.cle_effective(h.ident) == h.ident and h.ident not in faits
                       for h in B.toutes_les_hypotheses()):
                dire(f"Zone : {nom_de_zone or 'restreinte'} sans hypothèse mesurable restante : toute la grammaire.")
                zone, hors_zone = None, set()
        if zone is not None:
            dire(f"Zone : {nom_de_zone or 'restreinte'} ; le reste de la grammaire n'est pas choisi dans ce passage.")
        if not assez:
            dire("Trop peu de jours dans le magasin (" + ", ".join(f"{u} : {len(d)} + {len(c)}" for u, (d, c) in jours.items())
                 + ") : rien à mesurer.")
            return 0 if rejugees else 4
        propositions, note = ([], "IA non consultée (désactivée)")
        if ia and not imposees:
            # 4/12/2026 : l'IA CHOISIT parmi des candidates valides et jamais mesurées (voir la section « l'IA »).
            candidats = candidats_pour_l_ia(mesures, deja={m["ident"] for m in mesures} | hors_zone, univers_permis=assez,
                                            graine=len(mesures))
            propositions, note = propositions_de_l_ia(mesures, combien, demander=demander, racine=racine,
                                                      en_avant=verdicts_en_avant_etablis(lignes), candidats=candidats)
        dire(note + ".")
        if imposees:
            choix = [{"hypothese": h, "source": "imposee", "pourquoi": "demandée à la main"} for h in imposees
                     if B.cle_effective(h.ident) not in {B.cle_effective(m["ident"]) for m in mesures}]
        else:
            meilleures = [B.Hypothese.depuis(m["hypothese"]) for m in sorted(
                (m for m in mesures if m["bilan"]["decouverte"].get("borne_basse_pb") is not None),
                key=lambda m: -float(m["bilan"]["decouverte"]["borne_basse_pb"]))[:3]]
            parts, note_parts = parts_meritees(mesures)
            dire(note_parts + ".")
            choix = B.choisir(combien=combien, deja={m["ident"] for m in mesures} | hors_zone, propositions_ia=propositions,
                              meilleures=[h for h in meilleures if h is not None], graine=len(mesures), univers_permis=assez,
                              parts=parts)
        if not choix:
            dire("Ces hypothèses sont déjà mesurées (une seule mesure par hypothèse)." if imposees else
                 f"Toute la zone « {nom_de_zone or 'restreinte'} » est mesurée." if zone is not None else
                 "Toute la grammaire est mesurée : le banc ne fait plus que rejuger en avant les hypothèses gelées.")
            return 0 if rejugees else 4
        passage_n = 1 + sum(1 for x in lignes if x.get("type") == "PASSAGE")
        ajouter(racine, {"type": "PASSAGE", "n": passage_n, "note_ia": note, "donnees": donnees, "jours": {
            u: {"decouverte": [d[0], d[-1]], "confirmation": [c[0], c[-1]]} for u, (d, c) in jours.items() if u in assez},
            **({"zone": nom_de_zone or "restreinte"} if zone is not None else {})})
        for c in choix:                    # écrits AVANT toute mesure : on sait d'où vient chaque essai
            ajouter(racine, {"type": "CHOIX", "passage": passage_n, "ident": c["hypothese"].ident,
                             "hypothese": c["hypothese"].en_dict(), "source": c["source"], "pourquoi": c["pourquoi"],
                             **({"ia_version": VERSION_IA} if c["source"] == "ia" else {})})
        n_avant = mesures_pour_la_correction(toutes_les_mesures, lignes)   # TOUTES les mesures, pistes libres comprises
        for k in range(0, len(choix), 4):
            # 9/12/2026 (passage n° 101 : 12 choix écrits, AUCUN mesuré) : le premier lot est toujours mesuré.
            if k and time.monotonic() - debut > budget_s:
                dire("Budget de temps du passage atteint : la suite au prochain passage.")
                break
            lot = choix[k:k + 4]
            trades = trades_par_hypothese([c["hypothese"] for c in lot], cache, frais, fournir=fournir,
                                          funding=funding_de_nos_collectes)
            for c in lot:
                h = c["hypothese"]
                decouverte, confirmation = jours[h.univers]
                n_avant += 1
                b = B.bilan(trades[h.ident], jours_decouverte=decouverte, jours_confirmation=confirmation,
                            hypotheses_mesurees=n_avant, duree_min=h.duree_min)
                dollars = {p: B.dollars_par_jour(b[p]["net_moyen_pb"], trades_par_jour=b[p]["trades_par_jour"], duree_min=h.duree_min)
                           for p in ("decouverte", "confirmation")}
                ajouter(racine, {"type": "MESURE", "n": n_avant, "ident": h.ident, "hypothese": h.en_dict(), "en_clair": h.en_clair(),
                                 "source": c["source"], "pourquoi": c["pourquoi"], "bilan": b, "dollars_par_jour_100": dollars,
                                 "donnees": donnees, "fin_confirmation": confirmation[-1]})
                if b["verdict"] == "RETENUE_POUR_L_AVANT":
                    ajouter(racine, {"type": "GEL", "ident": h.ident, "hypothese": h.en_dict(), "gel_jour": confirmation[-1],
                                     "bilan": b, "donnees": donnees})
                    dire(f">>> GELÉE : « {h.en_clair()} » sera jugée seule sur les jours après le {confirmation[-1]}. "
                         "Ce n'est pas encore une preuve.")
                elif B.retenue_exploratoire(b):
                    essai = gel_a_l_essai(h.ident, h.en_dict(), confirmation[-1], b, donnees)
                    ajouter(racine, essai)
                    dire(f">>> GEL À L'ESSAI : « {h.en_clair()} » est positive en découverte et en confirmation"
                         + (" (portée par le marché)" if essai["porte_par_le_marche"] else "")
                         + f" ; jugée sur les jours après le {confirmation[-1]}. Ce n'est pas une preuve.")
                d, cf = b["decouverte"], b["confirmation"]
                dire(f"Hypothèse n° {n_avant} ({SOURCES_EN_CLAIR.get(c['source'], c['source'])}"
                     f"{', historique externe' if donnees == 'externe' else ''}) : {h.en_clair()}\n"
                     f"    découverte {_fr(d['net_moyen_pb'])} pb par trade"
                     + (f" (dont marché {_fr(d['marche_moyen_pb'])} pb)" if d.get("marche_moyen_pb") is not None else "")
                     + f" ({d['trades']} trades, du {decouverte[0]} au "
                     f"{decouverte[-1]}), confirmation {_fr(cf['net_moyen_pb'])} pb par trade ({cf['trades']} trades) "
                     f"→ {VERDICTS_EN_CLAIR.get(b['verdict'], b['verdict'])}")
        return 0
    finally:
        with contextlib.suppress(OSError):
            verrou.unlink()
        with contextlib.suppress(Exception):
            import registre_des_strategies

            registre_des_strategies.ecrire(racine)


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="Banc des hypothèses du labo (PAPER, recherche seulement).")
    groupe = p.add_mutually_exclusive_group(required=True)
    groupe.add_argument("--passage", action="store_true")
    groupe.add_argument("--etat", action="store_true")
    p.add_argument("--combien", type=int, default=COMBIEN)
    p.add_argument("--budget-s", type=float, default=BUDGET_S)
    p.add_argument("--sans-ia", action="store_true")
    p.add_argument("--sans-mise-a-jour", action="store_true", help="ne pas lire le coffre (le cache du magasin suffit)")
    p.add_argument("--zone-ouverte", action="store_true", help="ne choisir que ce que les lois laissent ouvert (11/12/2026)")
    p.add_argument("--zone-ouverte-d-abord", action="store_true",
                   help="la zone ouverte tant qu'il y reste de quoi mesurer, puis toute la grammaire (le pilote)")
    args = p.parse_args(argv)
    if args.etat:
        lignes = lire_le_registre(RACINE)
        mesures = mesures_du_registre(lignes)
        print(f"{essais_distincts(mesures.values())} hypothèses mesurées sur {len(B.toutes_les_hypotheses())} ; "
              f"{sum(1 for x in lignes if x.get('type') == 'GEL')} gelée(s), "
              f"{sum(1 for x in lignes if x.get('type') == GEL_A_L_ESSAI)} à l'essai (non prouvées) ; registre : {DOSSIER / REGISTRE}")
        return 0
    return passage(RACINE, combien=args.combien, budget_s=args.budget_s, ia=not args.sans_ia,
                   dire=lambda t: print(t, flush=True), maj_magasin=not args.sans_mise_a_jour,
                   zone=B.dans_la_zone_ouverte if args.zone_ouverte or args.zone_ouverte_d_abord else None,
                   nom_de_zone=B.NOM_DE_LA_ZONE_OUVERTE if args.zone_ouverte or args.zone_ouverte_d_abord else "",
                   zone_d_abord=args.zone_ouverte_d_abord and not args.zone_ouverte)


if __name__ == "__main__":
    sys.exit(main())
