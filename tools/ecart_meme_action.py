"""MESURE : l'écart de prix d'une MÊME action entre deux bourses HIP-3 d'Hyperliquid (10/12/2026). PAPER, lecture
seule, recherche isolée ; rien n'est jamais exécuté.

HYPOTHÈSE, ÉCRITE AVANT TOUT RENDEMENT (``PROTOCOLE``, figé par ``--pre-enregistrer`` avant ``--mesurer``). Une même
action (ou un même ETF) est cotée sur plusieurs bourses HIP-3 (xyz, io, para…). Les deux contrats renvoient au MÊME cours
de l'action : quand leur écart de prix s'éloigne de son niveau habituel de plus de S pb, vendre le plus cher et acheter
le moins cher, à montants égaux, devrait rapporter plus que les frais quand l'écart se referme.

POURQUOI UNE ESPÉRANCE POSITIVE (et pas seulement une médiane) : le gain attendu vient d'un ancrage commun (même action,
oracles sur le même cours, funding qui ramène chaque contrat vers son oracle), pas d'un effet de forme de la trajectoire.
Le 10/12/2026, une autre idée (l'érosion des ETF à levier) a été ÉCARTÉE par le calcul avant toute mesure : une
couverture fixe gagne (L²−L)/2 × (Σr² − (Σr)²), d'espérance nulle quand les rendements sont indépendants.

DÉJÀ TRANCHÉ ET NON REFAIT : l'écart de FUNDING entre deux bourses sur la même action (clos le 1/12/2026) ; la loi
``arb_ecart_fige`` (un gros écart immobile est un prix périmé) : ici une minute ne compte que si les DEUX contrats y ont
réellement échangé, et l'entrée se fait à la minute SUIVANTE, où les deux doivent encore échanger.

    python tools/ecart_meme_action.py --pre-enregistrer
    python tools/ecart_meme_action.py --mesurer
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import statistics
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
DOSSIER = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "ecart_meme_action"
PRE, RESULTAT, LIGNES = ("ECART_MEME_ACTION_PREENREGISTREMENT.json", "ECART_MEME_ACTION_RESULTAT.json",
                         "ECART_MEME_ACTION_TRADES.jsonl")
SCHEMA = "hypersmart.ecart_meme_action.v1"

PROTOCOLE: dict[str, Any] = {
    "nom": "ECART_MEME_ACTION_DEUX_BOURSES_HIP3",
    "version": 1,
    "hypothese": "quand le prix d'une même action (ou d'un même ETF) s'écarte entre deux bourses HIP-3 de plus de S pb "
                 "par rapport à son écart habituel, vendre le contrat cher et acheter le bon marché, à montants égaux, "
                 "rapporte plus que les frais et le funding",
    "tickers": ["AAOI", "AAPL", "AMZN", "AVGO", "BABA", "BMNR", "COIN", "CRCL", "CRWD", "DRAM", "EWY", "GLW", "GOOGL",
                "HOOD", "INTC", "IREN", "LRCX", "META", "MSFT", "MU", "NBIS", "NET", "NVDA", "PLTR", "RDDT", "SKHX",
                "SMH", "SNDK", "TSLA", "TTWO", "XIAOMI"],
    "exclus_d_avance": {
        "matieres_premieres": "GOLD SILVER COPPER PALLADIUM PLATINUM (spécifications de contrat possiblement différentes)",
        "indices_et_devises": "US500 USA500 SMALL2000 USBOND USTECH EUR (méthodes de calcul différentes)",
        "non_cotees": "ANTH UNITREE (prix synthétiques, pas une action cotée commune)",
        "crypto": "XMR (hors du sujet)",
    },
    "bourses": ["io", "para", "xyz"],
    "bourses_sans_funding_au_coffre": "cash, flx, km : leurs paires ne sont pas mesurables (exclues d'avance, jamais "
                                      "selon le résultat)",
    "donnees": "historique externe à la minute du coffre (DERIVES/externe_cryptohftdata/barres_par_marche : dernier "
               "prix de la minute, volumes acheteur et vendeur) ; funding réellement payé à chaque heure "
               "(DERIVES/funding/funding_horaire.npz, famille funding_history) ; demi-écarts mesurés sur nos "
               "cotations ; frais : table du banc des hypothèses",
    "vivant": "une minute compte pour un contrat si des transactions y ont eu lieu (achat_usd + vente_usd > 0)",
    "grille": "les minutes où les DEUX contrats ont échangé",
    "ecart": "ln(prix A / prix B) × 10 000 ; A = le contrat dont le nom vient en premier par ordre alphabétique",
    "reference": "médiane des 120 écarts de la grille STRICTEMENT avant la minute de décision, s'ils tiennent en 3 "
                 "jours ou moins (sinon pas de décision) ; figée au signal pendant toute la tenue",
    "decision": "|écart − référence| ≥ S ; au-delà de 2 000 pb, prix aberrant : écarté et compté",
    "entree": "minute suivante (t+1), seulement si les deux contrats y échangent ; dernier prix de la minute ∓ "
              "demi-écart (achat au-dessus, vente au-dessous)",
    "sortie": "décidée sur une minute de la grille où |écart − référence| ≤ S/4, exécutée à la minute suivante de la "
              "grille ; sinon à la première minute de la grille ≥ entrée + H ; non soldé en 7 jours : exclu et compté",
    "une_position_a_la_fois_par_paire": True,
    "couts": "frais preneur de chaque contrat (table du banc ; contrat absent de la table = 4,5 pb) à chacune des "
             "quatre exécutions + demi-écart mesuré (contrat jamais coté par nous = 90e centile des demi-écarts "
             "mesurés des contrats à préfixe)",
    "funding": "payé à chaque heure pleine franchie pendant la tenue (l'acheteur paie le taux réel de l'heure, le "
               "vendeur le reçoit) ; un trade n'est mesurable que si les deux contrats ont un taux dans les 2 heures "
               "avant la décision ; une heure manquante pendant la tenue : exclu et compté",
    "fractionnements": "un saut > 40 % d'un prix au suivant sur un contrat, dans le jour avant la décision ou pendant "
                       "la tenue : trade exclu et compté",
    "cases": [{"nom": "S50_H360", "seuil_pb": 50.0, "tenue_min": 360},
              {"nom": "S25_H360", "seuil_pb": 25.0, "tenue_min": 360},
              {"nom": "S100_H360", "seuil_pb": 100.0, "tenue_min": 360},
              {"nom": "S50_H60", "seuil_pb": 50.0, "tenue_min": 60},
              {"nom": "S50_H1440", "seuil_pb": 50.0, "tenue_min": 1440}],
    "case_principale": "S50_H360",
    "unite": "pb du montant d'UNE jambe, par trade (le capital engagé vaut deux jambes)",
    "decoupage": "jours où au moins une paire a 60 minutes de grille ou plus (disponibilité, pas résultat) : 60 % "
                 "premiers = découverte, reste = confirmation",
    "statistique": "grappe = un jour de décision (tous les trades du jour, toutes paires) ; moyenne des jours ; borne "
                   "basse = moyenne − z × √(variance de long terme Newey-West, retard 1, jamais sous la variance "
                   "simple / n jours)",
    "verdict": "RETENUE_POUR_L_AVANT seulement si, sur la case principale : découverte ≥ 30 trades et 10 jours, net > 0 "
               "et borne basse à 99 % > 0 ; puis confirmation ≥ 20 trades et 5 jours, net > 0 et borne basse à 95 % > 0. "
               "Les autres cases sont descriptives et ne retiennent rien. Une case retenue n'est pas une preuve : "
               "seulement le droit d'ouvrir un suivi en avant sur papier.",
    "un_seul_regard": True,
    "limites": ["le dernier prix d'une minute n'est pas une cotation : l'entrée et la sortie au dernier prix ∓ "
                "demi-écart supposent qu'on aurait pu traiter à ce prix-là",
                "les demi-écarts des contrats io et para ne sont pas mesurés par nous : on prend le 90e centile des "
                "contrats mesurés (prudent, pas exact)",
                "aucune file d'attente, aucun impact : montants supposés petits",
                "les heures de fermeture de la bourse américaine sont incluses (les oracles peuvent y différer)"],
}

SAUT = 0.40
ABERRANT_PB = 2000.0
FENETRE_REF = 120
PORTEE_REF_MIN = 3 * 1440
SOLDE_MAX_MIN = 7 * 1440
FENETRE_SAUT_MIN = 1440
FRAICHEUR_FUNDING_MIN = 120
Z_DECOUVERTE, Z_CONFIRMATION = 2.326347874, 1.644853627


class ProtocoleNonEnregistre(RuntimeError):
    """La mesure n'a pas de pré-enregistrement valide : elle ne tourne pas."""


# ====================================================================================== pré-enregistrement
def empreinte(protocole: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(protocole, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def pre_enregistrer(dossier: Path, *, maintenant: str) -> Path:
    """Écrit le protocole et son empreinte UNE fois, avant toute mesure (refuse s'il existe déjà)."""
    chemin = Path(dossier) / PRE
    if chemin.exists():
        raise FileExistsError(f"déjà pré-enregistré : {chemin}")
    chemin.parent.mkdir(parents=True, exist_ok=True)
    texte = json.dumps({"schema": SCHEMA, "ecrit_le": maintenant, "empreinte": empreinte(PROTOCOLE),
                        "protocole": PROTOCOLE}, ensure_ascii=False, indent=1)
    with open(chemin, "x", encoding="utf-8", newline="\n") as flux:
        flux.write(texte + "\n")
    return chemin


def verifier_pre_enregistrement(dossier: Path) -> dict[str, Any]:
    chemin = Path(dossier) / PRE
    try:
        pre = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError) as erreur:
        raise ProtocoleNonEnregistre(f"aucun pré-enregistrement lisible ({chemin}) : {erreur}") from erreur
    if pre.get("empreinte") != empreinte(PROTOCOLE) or empreinte(pre.get("protocole") or {}) != empreinte(PROTOCOLE):
        raise ProtocoleNonEnregistre("le protocole a changé depuis son pré-enregistrement : la mesure refuse de tourner")
    return pre


# ====================================================================================== le calcul (pur)
def funding_paye_long(heures: np.ndarray, taux: np.ndarray, debut_min: int, fin_min: int) -> float | None:
    """Funding (pb) payé par un ACHETEUR entre la fin de la minute ``debut_min`` et celle de ``fin_min`` : le taux
    réellement payé à chaque heure pleine franchie (rangé à la minute de l'heure pile). ``None`` si une heure manque."""
    premiere = (int(debut_min) // 60 + 1) * 60
    voulues = np.arange(premiere, int(fin_min) + 1, 60, dtype=np.int64)
    if not voulues.size:
        return 0.0
    if heures.size == 0:
        return None
    k = np.searchsorted(heures, voulues)
    ok = (k < heures.size) & (heures[np.minimum(k, heures.size - 1)] == voulues)
    if not bool(ok.all()):
        return None
    return float(np.sum(taux[k]) * 1e4)


def funding_connu_a(heures: np.ndarray, minute: int) -> bool:
    """Le contrat a-t-il un taux relevé dans les ``FRAICHEUR_FUNDING_MIN`` minutes avant ``minute`` (disponibilité) ?"""
    if heures.size == 0:
        return False
    k = int(np.searchsorted(heures, int(minute), side="right")) - 1
    return k >= 0 and int(minute) - int(heures[k]) <= FRAICHEUR_FUNDING_MIN


def reference_glissante(m: np.ndarray, ecart: np.ndarray, fenetre: int, portee_min: int = PORTEE_REF_MIN) -> np.ndarray:
    """Médiane des ``fenetre`` écarts STRICTEMENT avant chaque point, s'ils tiennent dans ``portee_min`` (sinon NaN)."""
    n = ecart.size
    ref = np.full(n, np.nan)
    if n <= fenetre:
        return ref
    from numpy.lib.stride_tricks import sliding_window_view

    med = np.median(sliding_window_view(ecart, fenetre), axis=1)    # med[j] = médiane de ecart[j : j+fenetre]
    i = np.arange(fenetre, n)
    portee = m[i - 1] - m[i - fenetre]
    ref[i] = np.where(portee <= portee_min, med[i - fenetre], np.nan)
    return ref


def _dans(sauts: np.ndarray, debut: int, fin: int) -> bool:
    if sauts is None or len(sauts) == 0:
        return False
    k = int(np.searchsorted(sauts, debut))
    return k < len(sauts) and int(sauts[k]) <= fin


def trades_d_une_paire(m: np.ndarray, pa: np.ndarray, pb: np.ndarray, *, seuil_pb: float, sortie_pb: float,
                       tenue_min: int, fenetre_ref: int, frais_a: float, frais_b: float, demi_a: float, demi_b: float,
                       funding_a: Callable[[int, int], float | None], funding_b: Callable[[int, int], float | None],
                       sauts_a: Sequence[int] | np.ndarray = (), sauts_b: Sequence[int] | np.ndarray = (),
                       aberrant_pb: float = ABERRANT_PB, fenetre_saut_min: int = FENETRE_SAUT_MIN,
                       solde_max_min: int = SOLDE_MAX_MIN,
                       disponible: Callable[[int], bool] | None = None) -> tuple[list[dict[str, Any]], Counter]:
    """Trades d'une paire sur sa grille (minutes où les DEUX contrats ont échangé). Décision sur la minute i, entrée à
    la minute i+1 si elle suit immédiatement, sortie décidée sur une minute de la grille et exécutée à la suivante (ou à
    la durée limite). Une position à la fois. Un trade exclu (fractionnement, funding inconnu, non soldé) occupe quand
    même sa durée : on n'aurait pas pu en ouvrir un autre."""
    m = np.asarray(m, dtype=np.int64)
    pa, pb = np.asarray(pa, dtype=float), np.asarray(pb, dtype=float)
    sauts_a, sauts_b = np.asarray(sauts_a, dtype=np.int64), np.asarray(sauts_b, dtype=np.int64)
    n = m.size
    compte: Counter = Counter()
    trades: list[dict[str, Any]] = []
    if n < fenetre_ref + 3:
        return trades, compte
    ecart = (np.log(pa) - np.log(pb)) * 1e4
    ref = reference_glissante(m, ecart, fenetre_ref)
    dev = ecart - ref
    da, db = demi_a / 1e4, demi_b / 1e4
    i = fenetre_ref
    while i < n - 1:
        d = dev[i]
        if not math.isfinite(d) or abs(d) < seuil_pb:
            i += 1
            continue
        if abs(d) > aberrant_pb:
            compte["aberrant"] += 1
            i += 1
            continue
        if m[i + 1] != m[i] + 1:
            compte["entree_impossible"] += 1
            i += 1
            continue
        if disponible is not None and not disponible(int(m[i])):
            compte["funding_indisponible"] += 1
            i += 1
            continue
        e, r0 = i + 1, ref[i]
        sens_a = -1 if d > 0 else 1          # A cher : on vend A, on achète B
        x, motif, k = None, None, e
        limite = m[e] + tenue_min
        while k < n - 1:
            k += 1
            if m[k] >= limite:
                x, motif = k, "duree"
                break
            if abs(ecart[k] - r0) <= sortie_pb:
                x, motif = k + 1, "retour"
                break
        if x is None:                       # la grille s'arrête avant toute sortie : plus rien à mesurer sur la paire
            compte["non_solde"] += 1
            break
        if m[x] - m[e] > solde_max_min:
            compte["non_solde"] += 1
            i = x + 1
            continue
        if _dans(sauts_a, int(m[i]) - fenetre_saut_min, int(m[x])) or _dans(sauts_b, int(m[i]) - fenetre_saut_min, int(m[x])):
            compte["fractionnement"] += 1
            i = x + 1
            continue
        fa, fb = funding_a(int(m[e]), int(m[x])), funding_b(int(m[e]), int(m[x]))
        if fa is None or fb is None:
            compte["funding_inconnu"] += 1
            i = x + 1
            continue
        # exécutions : achat au-dessus du dernier prix, vente au-dessous
        if sens_a > 0:
            entree_a, sortie_a = pa[e] * (1 + da), pa[x] * (1 - da)
            entree_b, sortie_b = pb[e] * (1 - db), pb[x] * (1 + db)
        else:
            entree_a, sortie_a = pa[e] * (1 - da), pa[x] * (1 + da)
            entree_b, sortie_b = pb[e] * (1 + db), pb[x] * (1 - db)
        pnl_a = sens_a * (sortie_a - entree_a) / entree_a
        pnl_b = -sens_a * (sortie_b - entree_b) / entree_b
        net = 1e4 * (pnl_a + pnl_b) - 2.0 * (frais_a + frais_b) - sens_a * fa + sens_a * fb
        trades.append({"decision_min": int(m[i]), "entree_min": int(m[e]), "sortie_min": int(m[x]), "motif": motif,
                       "sens_a": sens_a, "ecart_pb": round(float(d), 3), "net_pb": float(net),
                       "funding_pb": float(-sens_a * fa + sens_a * fb)})
        i = x + 1
    return trades, compte


# ====================================================================================== la statistique
def _variance_longue(x: Sequence[float], retard: int) -> float:
    m = statistics.fmean(x)
    d = [v - m for v in x]
    s = sum(v * v for v in d)
    for lag in range(1, retard + 1):
        s += 2.0 * (1.0 - lag / (retard + 1)) * sum(d[t] * d[t - lag] for t in range(lag, len(d)))
    return max(s / (len(x) - 1), statistics.variance(x))


def resume(trades: Sequence[Mapping[str, Any]], z: float) -> dict[str, Any]:
    jours: dict[int, list[float]] = {}
    for t in trades:
        jours.setdefault(int(t["decision_min"]) // 1440, []).append(float(t["net_pb"]))
    moyennes = [statistics.fmean(jours[j]) for j in sorted(jours)]
    sortie: dict[str, Any] = {"trades": len(trades), "jours": len(moyennes),
                              "net_moyen_pb": round(statistics.fmean(t["net_pb"] for t in trades), 3) if trades else None,
                              "moyenne_des_jours_pb": round(statistics.fmean(moyennes), 3) if moyennes else None,
                              "borne_basse_pb": None}
    if len(moyennes) >= 3:
        sortie["borne_basse_pb"] = round(statistics.fmean(moyennes) - z * math.sqrt(_variance_longue(moyennes, 1) / len(moyennes)), 3)
    return sortie


def verdict(dec: Mapping[str, Any], conf: Mapping[str, Any]) -> str:
    if dec["trades"] < 30 or dec["jours"] < 10:
        return "TROP_PEU"
    if (dec["borne_basse_pb"] or -1.0) <= 0 or (dec["moyenne_des_jours_pb"] or -1.0) <= 0:
        return "RIEN"
    if conf["trades"] < 20 or conf["jours"] < 5:
        return "TROP_PEU_EN_CONFIRMATION"
    if (conf["borne_basse_pb"] or -1.0) <= 0 or (conf["moyenne_des_jours_pb"] or -1.0) <= 0:
        return "ECHOUE_EN_CONFIRMATION"
    return "RETENUE_POUR_L_AVANT"


# ====================================================================================== les données (lecture seule)
def _marches(racine: Path) -> dict[str, Path]:
    sys.path.insert(0, str(racine / "tools"))
    import magasin_externe as X

    sortie = {}
    for f in sorted((racine / X.PAR_MARCHE).glob("*.npz")):
        if f.name.endswith(".tmp.npz"):
            continue
        with np.load(f, allow_pickle=False) as z:
            sortie[str(z["coin"][0])] = f
    return sortie


def _charger(fichier: Path) -> dict[str, np.ndarray]:
    with np.load(fichier, allow_pickle=False) as z:
        minute = z["minute"].astype(np.int64)
        prix = z["cloture"].astype(float)
        volume = np.nan_to_num(z["achat_usd"].astype(float)) + np.nan_to_num(z["vente_usd"].astype(float))
    ok = np.isfinite(prix) & (prix > 0)
    minute, prix, volume = minute[ok], prix[ok], volume[ok]
    r = prix[1:] / prix[:-1]
    sauts = minute[1:][(r > 1.0 + SAUT) | (r < 1.0 / (1.0 + SAUT))]
    vivant = volume > 0
    return {"minute": minute[vivant], "prix": prix[vivant], "sauts": sauts}


def paires(marches: Mapping[str, Path]) -> list[tuple[str, str, str]]:
    sortie = []
    for t in PROTOCOLE["tickers"]:
        coins = sorted(f"{b}:{t}" for b in PROTOCOLE["bourses"] if f"{b}:{t}" in marches)
        sortie.extend((t, a, b) for a, b in itertools.combinations(coins, 2))
    return sortie


def mesurer(racine: Path, dossier: Path, *, dire: Callable[[str], None] = print) -> dict[str, Any]:
    pre = verifier_pre_enregistrement(dossier)
    if (dossier / RESULTAT).exists():
        raise FileExistsError(f"un seul regard : le résultat existe déjà ({dossier / RESULTAT})")
    sys.path.insert(0, str(racine / "tools"))
    sys.path.insert(0, str(racine / "src"))
    import banc_des_hypotheses as T
    import banc_externe

    debut = time.monotonic()
    marches = _marches(racine)
    liste = paires(marches)
    funding = T.funding_du_coffre(racine)
    frais = T.frais_des_marches(racine)
    demi = banc_externe.demi_ecarts(T.charger_le_cache(racine))
    mesures_pref = [v for c, v in demi.items() if ":" in c]
    repli = float(np.percentile(mesures_pref, 90)) if mesures_pref else 10.0
    dire(f"{len(liste)} paires (bourses {', '.join(PROTOCOLE['bourses'])}) ; funding au coffre pour {len(funding)} "
         f"marchés ; demi-écart de repli (90e centile mesuré) {repli:.2f} pb")
    vide = (np.array([], dtype=np.int64), np.array([], dtype=float))
    grilles: dict[tuple[str, str], tuple[np.ndarray, np.ndarray, np.ndarray, dict, dict]] = {}
    par_jour: Counter = Counter()
    for _ticker, a, b in liste:
        A, B_ = _charger(marches[a]), _charger(marches[b])
        m, ia, ib = np.intersect1d(A["minute"], B_["minute"], assume_unique=True, return_indices=True)
        grilles[(a, b)] = (m, A["prix"][ia], B_["prix"][ib], A, B_)
        jours, nb = np.unique(m // 1440, return_counts=True)
        for j in jours[nb >= 60].tolist():
            par_jour[j] += 1
    jours = sorted(par_jour)
    coupe = int(round(len(jours) * 0.6))
    j_dec, j_conf = set(jours[:coupe]), set(jours[coupe:])
    dire(f"jours mesurables : {len(jours)} (découverte {len(j_dec)}, confirmation {len(j_conf)})")
    resultats: dict[str, Any] = {}
    lignes: list[dict[str, Any]] = []
    for case in PROTOCOLE["cases"]:
        tous: list[dict[str, Any]] = []
        exclus: Counter = Counter()
        par_paire: dict[str, dict[str, Any]] = {}
        for (a, b), (m, pa, pb, A, B_) in grilles.items():
            ha, ta = funding.get(a, vide)[:2]
            hb, tb = funding.get(b, vide)[:2]
            tr, cpt = trades_d_une_paire(
                m, pa, pb, seuil_pb=case["seuil_pb"], sortie_pb=case["seuil_pb"] / 4.0, tenue_min=case["tenue_min"],
                fenetre_ref=FENETRE_REF, frais_a=frais(a), frais_b=frais(b), demi_a=demi.get(a, repli),
                demi_b=demi.get(b, repli), sauts_a=A["sauts"], sauts_b=B_["sauts"],
                funding_a=lambda e, x, h=ha, r=ta: funding_paye_long(h, r, e, x),
                funding_b=lambda e, x, h=hb, r=tb: funding_paye_long(h, r, e, x),
                disponible=lambda mn, h1=ha, h2=hb: funding_connu_a(h1, mn) and funding_connu_a(h2, mn))
            for x in tr:
                x.update(paire=f"{a}/{b}", case=case["nom"])
            tous.extend(tr)
            exclus.update(cpt)
            par_paire[f"{a}/{b}"] = {"grille_minutes": int(m.size), "trades": len(tr),
                                     "net_moyen_pb": round(statistics.fmean(x["net_pb"] for x in tr), 3) if tr else None,
                                     "demi_ecarts_mesures": [a in demi, b in demi], "frais_pb": [frais(a), frais(b)]}
        dec = [x for x in tous if int(x["decision_min"]) // 1440 in j_dec]
        conf = [x for x in tous if int(x["decision_min"]) // 1440 in j_conf]
        rd, rc = resume(dec, Z_DECOUVERTE), resume(conf, Z_CONFIRMATION)
        resultats[case["nom"]] = {"decouverte": rd, "confirmation": rc, "verdict": verdict(rd, rc),
                                  "principale": case["nom"] == PROTOCOLE["case_principale"],
                                  "exclus": dict(exclus), "par_paire": par_paire,
                                  "part_retour": round(sum(x["motif"] == "retour" for x in tous) / len(tous), 3) if tous else None,
                                  "funding_moyen_pb": round(statistics.fmean(x["funding_pb"] for x in tous), 3) if tous else None}
        lignes.extend(tous)
        dire(f"{case['nom']} : découverte {rd['moyenne_des_jours_pb']} pb/trade ({rd['trades']} trades, {rd['jours']} j, "
             f"borne {rd['borne_basse_pb']}) ; confirmation {rc['moyenne_des_jours_pb']} ({rc['trades']} trades, "
             f"{rc['jours']} j, borne {rc['borne_basse_pb']}) → {resultats[case['nom']]['verdict']}")
    sortie = {"schema": SCHEMA, "empreinte_protocole": pre["empreinte"], "pre_enregistre_le": pre["ecrit_le"],
              "jours": {"decouverte": [min(j_dec, default=None), max(j_dec, default=None)],
                        "confirmation": [min(j_conf, default=None), max(j_conf, default=None)]},
              "demi_ecart_de_repli_pb": round(repli, 3), "cases": resultats,
              "verdict_principal": resultats[PROTOCOLE["case_principale"]]["verdict"],
              "duree_s": round(time.monotonic() - debut, 1)}
    with open(dossier / LIGNES, "x", encoding="utf-8", newline="\n") as flux:
        for x in lignes:
            flux.write(json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n")
    with open(dossier / RESULTAT, "x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(sortie, ensure_ascii=False, indent=1, default=str) + "\n")
    return sortie


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--pre-enregistrer", action="store_true")
    g.add_argument("--mesurer", action="store_true")
    p.add_argument("--racine", type=Path, default=RACINE)
    args = p.parse_args(argv)
    dossier = args.racine / DOSSIER
    if args.pre_enregistrer:
        from datetime import datetime

        chemin = pre_enregistrer(dossier, maintenant=datetime.now().astimezone().isoformat(timespec="seconds"))
        print(f"Protocole pré-enregistré : {chemin} (empreinte {empreinte(PROTOCOLE)[:12]}…)")
        return 0
    sortie = mesurer(args.racine, dossier)
    print(f"Verdict de la case principale ({PROTOCOLE['case_principale']}) : {sortie['verdict_principal']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
