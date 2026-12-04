"""BANC DES HYPOTHÈSES — l'outil (4/12/2026). PAPER, lecture seule : aucun ordre, aucune clé, rien d'activé.

DEMANDE DE FLORENT, le 4/12/2026 : « quand je lance le labo il ne doit jamais s'arrêter, toujours s'auto améliorer avec
l'aide de l'IA de re tester des stratégies, apprendre, comprendre (...) Et tout doit être noté ». Le pilote du labo lance
un PASSAGE du banc quand le moteur Copy-Vault n'a plus rien à chercher (au lieu d'« attendre des jours neufs »).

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
        return float(v) if isinstance(v, (int, float)) else None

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


def cle_de_mesure(x: Mapping[str, Any]) -> str:
    """4/12/2026 : une même hypothèse peut être mesurée une fois sur NOS collectes et une fois sur l'historique EXTERNE."""
    return str(x["ident"]) + ("@externe" if x.get("donnees") == "externe" else "")


def mesures_du_registre(lignes: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    return {cle_de_mesure(x): dict(x) for x in lignes if x.get("type") == "MESURE"}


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


def series(cache: Mapping[str, np.ndarray], *, coins: Iterable[str] | None = None) -> Iterable[B.Serie]:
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
                         fournir: Callable[[], Iterable[B.Serie]] | None = None) -> dict[str, list[B.Trade]]:
    """Marché par marché (une seule série en mémoire à la fois), toutes les hypothèses du lot. ``fournir`` : une autre
    source de séries (l'historique externe) que le cache de nos collectes."""
    sortie: dict[str, list[B.Trade]] = {h.ident: [] for h in hypotheses}
    for serie in (fournir() if fournir is not None else series(cache)):
        for h in hypotheses:
            if B.concerne(h, serie.coin):
                sortie[h.ident].extend(B.trades_de(h, serie, frais_pb=frais(serie.coin)))
    return sortie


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
    permis, vues, sortie = set(univers_permis), set(deja), []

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
    """Le DERNIER jugement en avant de chaque hypothèse gelée, s'il est établi (jamais « trop tôt » ni « en cours »)."""
    sources = {}
    for x in lignes:
        if x.get("type") == "MESURE":
            sources.setdefault(str(x.get("ident")), x.get("source"))
    derniers: dict[str, Mapping[str, Any]] = {}
    for x in lignes:
        if x.get("type") == "EN_AVANT":
            derniers[str(x.get("ident"))] = x.get("jugement") or {}
    return [{"ident": i, "source": sources.get(i), "verdict": j.get("verdict"), "net_moyen_pb": j.get("net_moyen_pb"),
             "trades": j.get("trades")} for i, j in derniers.items() if j.get("verdict") in VERDICTS_EN_AVANT_ETABLIS]


def _sections_communes(mesures: Sequence[Mapping[str, Any]], en_avant: Sequence[Mapping[str, Any]]) -> list[str]:
    from hl_observer.research import lois_mesurees as L

    par_source: dict[str, list[float]] = {}
    for m in mesures:
        if _decouverte(m).get("net_moyen_pb") is not None:
            par_source.setdefault(str(m.get("source")), []).append(float(_decouverte(m)["net_moyen_pb"]))
    bilan = [f"- {SOURCES_EN_CLAIR.get(s, s)} : {len(v)} mesurées, net médian en découverte {_g(statistics.median(v))} pb"
             for s, v in sorted(par_source.items())]
    avant = [f"- {x['ident']} ({SOURCES_EN_CLAIR.get(str(x.get('source')), x.get('source'))}) : "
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
        return (f"- {m['ident']} : borne basse {_g(d.get('borne_basse_pb'))} pb, moyenne {_g(d.get('net_moyen_pb'))} pb, "
                f"{d.get('trades')} trades")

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
                        f"(réglage le moins vu : {prevision.get(c['hypothese'].ident, {}).get('appui', 0)} mesures)"
                        for k, c in enumerate(candidats, 1)]
    texte = "\n".join([
        "GRAMMAIRE (une hypothèse = une valeur de chaque ligne ; notation : univers|declencheur|seuil|fenetre_min|sens|"
        "duree_min|filtre ; funding, prime et les tenues de 1440 et 4320 min sont réservés aux cryptos, le funding y est "
        "compté heure par heure) :", grammaire, "",
        f"DÉJÀ MESURÉES : {len(mesures)} sur {len(B.toutes_les_hypotheses())}. Les frais et l'écart acheteur-vendeur sont "
        "payés à l'entrée et à la sortie : il faut battre environ 10 pb sur les cryptos.",
        "Lis la BORNE BASSE (le pire plausible), pas la moyenne : une belle moyenne sur peu de trades est le plus souvent "
        "de la chance, et la chance ne se reproduit pas.",
        "LES PLUS SOLIDES EN DÉCOUVERTE (par borne basse) :", *([ligne(m) for m in classees[:12]] or ["(aucune)"]),
        "LES PIRES :", *([ligne(m) for m in classees[-5:]] or ["(aucune)"]),
        "CE QUI PERD LE MOINS, réglage par réglage (net médian en découverte) :",
        *([f"- {a['reglage']} = {a['valeur']} : {a['net_median_pb']} pb ({a['hypotheses']} hypothèses)" for a in appris]
          or ["(pas encore assez de mesures)"]), "",
        *_sections_communes(mesures, en_avant), "",
        "CANDIDATES (toutes valides et jamais mesurées ; la prévision est grossière, tirée de la découverte) :",
        *(lignes_candidats or ["(aucune)"]), "",
        f"Choisis les {combien} candidates les plus prometteuses par leur NUMÉRO, de la meilleure à la moins bonne. Pour "
        "chacune, un « pourquoi » d'une phrase qui cite le chiffre qui le justifie (borne basse, trades, prévision, loi). "
        "Raisonne comme un chercheur prudent : ce qui a passé sur beaucoup de trades vaut plus que ce qui a brillé une "
        "fois. Si tu vois une piste HORS de cette grammaire (autres données, autres marchés), écris-la dans "
        "idees_hors_grammaire (3 au plus) : Florent la lira, elle n'est jamais testée automatiquement. Ne promets aucun gain."])
    return [{"role": "system", "content": "Tu es le chercheur du labo (PAPER, aucun ordre réel). Tu choisis quelles "
             "hypothèses mesurer ensuite parmi des candidates. Tu ne vois que la DÉCOUVERTE ; la preuve viendra des jours "
             "suivants. Réponds uniquement en JSON."}, {"role": "user", "content": texte}]


def consigne_de_relecture(mesures: Sequence[Mapping[str, Any]], retenues: Sequence[tuple[int, Mapping[str, Any]]], *,
                          en_avant: Sequence[Mapping[str, Any]] = ()) -> list[dict[str, str]]:
    texte = "\n".join([
        "RELECTURE CRITIQUE. Voici la liste votée par trois avis indépendants (numéro, hypothèse, raison) :",
        *[f"{k}. {c['hypothese'].ident} — {c['origine']}" for k, c in retenues], "",
        *_sections_communes(mesures, en_avant), "",
        "Relis chaque hypothèse en sceptique : une loi la réfute-t-elle déjà ? Ton bilan la contredit-il ? Rends dans "
        "« choix » SEULEMENT celles que tu gardes (leur numéro), dans l'ordre, chacune avec un « pourquoi » d'une phrase. "
        "Retirer est permis, ajouter ne l'est pas. Ne promets aucun gain."])
    return [{"role": "system", "content": "Tu es le relecteur sceptique du labo (PAPER). Réponds uniquement en JSON."},
            {"role": "user", "content": texte}]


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


def propositions_de_l_ia(mesures: Sequence[Mapping[str, Any]], combien: 