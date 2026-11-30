r"""Regles de survie du compte PAPER unique (30/11/2026). PAPER, lecture seule : chaque regle produit un CONSTAT, jamais
une action automatique, et ne modifie aucune piste gelee.

Ecrites le 30/11, AVANT tout resultat mesurable (le compte a un jour), dans ``COMPTE_PAPER_UNIQUE_REGLES_30_11.json``
(ecrit une seule fois ; les regles du 29/11 restent en vigueur a cote). Une regle changee = un nouveau fichier date.

  Survie 2, 4, 14, 15, 16, 17, 18, 20, 34 ; idees 116 et 117 ; Labo 38 ; methode : Survie 35, 36, 39, 40, 50.
"""
from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path

import numpy as np

JOUR_S = 86_400

#: Annonces americaines a fort mouvement (heure UTC), lues sur les calendriers officiels le 30/11/2026 :
#: bls.gov/schedule/news_release/cpi.htm (inflation, 08:30 ET) ; FOMC 8-9/12/2026 et 26-27/01/2027, decision 14:00 ET
#: (calendrier de la Fed repris par plusieurs sources ; date tenue pour provisoire jusqu'a la reunion precedente).
CALENDRIER_A_RISQUE = (
    ("2026-12-09T19:00", "decision de la Fed (FOMC)"),
    ("2026-12-10T13:30", "inflation americaine (CPI de novembre)"),
    ("2027-01-13T13:30", "inflation americaine (CPI de decembre)"),
    ("2027-01-27T19:00", "decision de la Fed (FOMC)"),
    ("2027-02-11T13:30", "inflation americaine (CPI de janvier)"),
)

GROUPES_DE_COINS_LIES = {
    "majeurs": ("BTC", "ETH", "SOL"),
    "ecosysteme_hyperliquid": ("HYPE", "PURR", "HFUN"),
    "vie_privee": ("ZEC", "XMR"),
    "memes": ("DOGE", "kPEPE", "kSHIB", "kBONK", "WIF", "FARTCOIN", "POPCAT", "MOODENG", "PUMP"),
}

REGLES_SURVIE = {
    "ordres": "passifs par defaut ; un ordre agressif n'est simule que pour une piste mesuree avec les frais preneur (Survie 2)",
    "frais_max_part_du_gain_brut": 0.5,                                # Survie 4 : au-dela, la piste travaille pour la place
    "perte_max_par_position_pct_du_capital": 0.5,                      # Survie 14 : 0,50 USDC sur 100
    "plafond_par_coin_pct_du_capital": 30.0,                           # Survie 15
    "plafond_par_groupe_pct_du_capital": 50.0,
    "groupes_de_coins_lies": {k: list(v) for k, v in GROUPES_DE_COINS_LIES.items()},
    "pires_journees_a_rejouer": 2,                                     # Survie 16 : les deux pires journees connues de chaque piste
    "source_en_retard_heures": 30.0,                                   # Survie 17 : au-dela, aucune nouvelle position sur la piste
    "moments_a_risque": "aucune nouvelle position dans les 4 h qui precedent une annonce du calendrier (Survie 18)",
    "fenetre_avant_annonce_heures": 4.0,
    "pire_jour_max_en_jours_de_gain_moyen": 3.0,                       # Survie 20
    "cout_du_capital_pct_par_an": 4.0,                                 # Survie 34 : HYPOTHESE, rendement d'un depot USDC sans risque de marche
    "test_sequentiel": "sequence de confiance a 95 % sur le gain journalier (melange normal de Robbins) : on peut la regarder "
                       "chaque jour sans fausser le risque d'erreur (idee 116, Labo 38)",
    "niveau_sequentiel": 0.05, "jours_de_reglage": 30, "jours_minimum": 5,
    "mise": "proportionnelle a la borne basse de la sequence de confiance ; zero tant qu'elle est <= 0 (idee 117) ; "
            "constat seulement : la repartition gelee ne change que sur decision de l'utilisateur",
    "methode": {
        "une_question_par_semaine": "une seule question de recherche par semaine, mesuree a fond, declaree avant (Survie 35)",
        "trois_meilleures_pistes": "le temps de calcul va d'abord aux 3 pistes les mieux classees du tableau (Survie 36)",
        "qui_perd_en_face": "aucune piste nouvelle sans une phrase qui dit qui paie le gain et pourquoi il continuera (Survie 39)",
        "vitesse": "preferer les avantages qui survivent a 6 minutes de retard ; nous ne sommes pas rapides (Survie 40)",
        "second_regard": "aucune promotion sans une relecture contradictoire ecrite qui cherche a tuer la piste (Survie 50)",
    },
}


def sequence_de_confiance(x, alpha: float = 0.05, jours_de_reglage: int = 30, minimum: int = 5) -> dict:
    """Intervalle valable a TOUT instant pour la moyenne de ``x`` (borne du melange normal de Robbins, variance estimee :
    approximation honnete tant que les jours ne sont pas trop lourds en queue). Verdict : PROUVE_POSITIF (borne basse
    > 0), PROUVE_NEGATIF (borne haute < 0), EN_COURS, ou TROP_COURT sous ``minimum`` jours."""
    v = np.asarray([a for a in x if a is not None and math.isfinite(a)], dtype=float)
    n = int(v.size)
    if n < minimum:
        return {"jours": n, "moyenne": float(v.mean()) if n else None, "borne_basse": None, "borne_haute": None, "verdict": "TROP_COURT"}
    s2 = max(float(v.var(ddof=1)), 1e-12)
    rho = s2 * jours_de_reglage
    V = n * s2
    demi = math.sqrt((V + rho) * math.log((V + rho) / (rho * alpha ** 2))) / n
    m = float(v.mean())
    bas, haut = m - demi, m + demi
    verdict = "PROUVE_POSITIF" if bas > 0 else "PROUVE_NEGATIF" if haut < 0 else "EN_COURS"
    return {"jours": n, "moyenne": round(m, 6), "borne_basse": round(bas, 6), "borne_haute": round(haut, 6), "verdict": verdict}


def series_journalieres(historique: list[dict]) -> dict[str, list[float]]:
    """Gain de chaque jour UTC (total et par piste) : derniere ligne du journal de chaque jour, moins celle du jour
    precedent present. Un jour sans ligne n'invente rien : l'ecart couvre alors plusieurs jours et est ecarte."""
    par_jour: dict[int, dict] = {}
    for h in historique:
        if h.get("ts") is not None:
            par_jour[int(h["ts"] // JOUR_S)] = h                            # la derniere du jour gagne (journal chronologique)
    jours = sorted(par_jour)
    sortie: dict[str, list[float]] = {"total": []}
    for a, b in zip(jours, jours[1:]):
        if b - a != 1:
            continue
        ha, hb = par_jour[a], par_jour[b]
        sortie["total"].append(float(hb["pnl_usdc"]) - float(ha["pnl_usdc"]))
        for nom, g in (hb.get("gains") or {}).items():
            if nom in (ha.get("gains") or {}):
                sortie.setdefault(nom, []).append(float(g) - float(ha["gains"][nom]))
    return sortie


def mises_selon_borne_basse(sequences: dict[str, dict]) -> dict[str, float]:
    """Part de capital que meriterait chaque piste : proportionnelle a sa borne basse positive ; tout a zero sinon."""
    poids = {k: max(0.0, s["borne_basse"]) if s.get("borne_basse") is not None else 0.0 for k, s in sequences.items()}
    total = sum(poids.values())
    return {k: (round(p / total, 4) if total > 0 else 0.0) for k, p in poids.items()}


def pire_jour(serie: list[float], maximum_en_jours: float) -> dict:
    """Pire journee du compte rapportee au gain moyen ; ``alerte`` si elle efface plus de ``maximum_en_jours`` jours."""
    if len(serie) < 5:
        return {"jours": len(serie), "etat": "TROP_COURT"}
    v = np.asarray(serie, dtype=float)
    pire, moyen = float(v.min()), float(v.mean())
    if moyen <= 0:
        return {"jours": int(v.size), "pire_usdc": round(pire, 4), "gain_moyen_usdc": round(moyen, 4), "etat": "GAIN_MOYEN_NUL_OU_NEGATIF"}
    efface = -pire / moyen if pire < 0 else 0.0
    return {"jours": int(v.size), "pire_usdc": round(pire, 4), "gain_moyen_usdc": round(moyen, 4), "jours_effaces": round(efface, 2),
            "etat": "ALERTE" if efface > maximum_en_jours else "OK"}


def notionnel_max(capital: float, distance_stop_pct: float, perte_max_pct: float) -> float:
    """Taille maximale d'une position dont l'arret a ``distance_stop_pct`` ne perd pas plus de ``perte_max_pct`` du capital."""
    if distance_stop_pct <= 0:
        raise ValueError("une position sans arret n'a pas de taille maximale : interdite")
    return capital * perte_max_pct / distance_stop_pct


def depassements_de_plafond(expositions: dict[str, float], capital: float, par_coin_pct: float, par_groupe_pct: float,
                            groupes: dict[str, tuple | list] = GROUPES_DE_COINS_LIES) -> list[str]:
    """Expositions en USDC (valeur absolue du notionnel) -> constats de depassement par coin et par groupe de coins lies."""
    sortie = [f"{c} : {abs(e) / capital * 100:.1f} % du capital > {par_coin_pct:.0f} %"
              for c, e in sorted(expositions.items()) if abs(e) / capital * 100 > par_coin_pct]
    for nom, membres in groupes.items():
        e = sum(abs(expositions.get(c, 0.0)) for c in membres)
        if e / capital * 100 > par_groupe_pct:
            sortie.append(f"groupe {nom} : {e / capital * 100:.1f} % du capital > {par_groupe_pct:.0f} %")
    return sortie


def annonces_proches(t: float, fenetre_h: float, calendrier=CALENDRIER_A_RISQUE) -> list[str]:
    """Annonces du calendrier dans les ``fenetre_h`` prochaines heures (ou en cours depuis moins d'une heure)."""
    sortie = []
    for quand, quoi in calendrier:
        ts = dt.datetime.fromisoformat(quand).replace(tzinfo=dt.timezone.utc).timestamp()
        if -3600 <= ts - t <= fenetre_h * 3600:
            sortie.append(f"{quoi} le {quand.replace('T', ' a ')} UTC")
    return sortie


def sources_en_retard(ages_h: dict[str, float | None], maximum_h: float) -> list[str]:
    """Pistes dont la source n'a pas ete recalculee depuis ``maximum_h`` heures (ou jamais)."""
    return [f"{nom} : {'jamais calculee' if a is None else f'derniere mesure il y a {a:.0f} h'}"
            for nom, a in sorted(ages_h.items()) if a is None or a > maximum_h]


def stress_des_pires_journees(pires: dict[str, list[float]], parts_usdc: dict[str, float]) -> dict:
    """Rejoue sur le compte d'aujourd'hui les pires journees connues de chaque piste (rendements en %, tires de leur
    historique avant gel) : perte en USDC si elles revenaient toutes le meme jour."""
    par_piste = {nom: round(parts_usdc.get(nom, 0.0) * min(v) / 100.0, 4) for nom, v in pires.items() if v}
    return {"par_piste_usdc": par_piste, "toutes_le_meme_jour_usdc": round(sum(par_piste.values()), 4)}


def parite_de_risque(ecarts_types: dict[str, float | None]) -> dict[str, float] | None:
    """Idee 64 : parts qui donneraient a chaque piste le MEME risque quotidien (inverse de son ecart type). Constat :
    la repartition gelee ne change pas. None si une piste n'a pas d'ecart type mesure."""
    if not ecarts_types or any(v is None or v <= 0 for v in ecarts_types.values()):
        return None
    inv = {k: 1.0 / float(v) for k, v in ecarts_types.items()}
    s = sum(inv.values())
    return {k: round(x / s, 3) for k, x in inv.items()}


def reglage_selon_le_bruit(recent: list[float], reference_pct: float | None, minimum: int = 10, plafond: float = 1.0) -> dict:
    """Idee 65 : si le bruit des derniers jours depasse le bruit de reference, l'exposition conseillee baisse d'autant
    (jamais au-dessus de ``plafond``). Constat seulement."""
    v = np.array([x for x in recent if x is not None and math.isfinite(x)])
    if v.size < minimum or not reference_pct:
        return {"jours": int(v.size), "etat": "TROP_COURT"}
    bruit = float(v.std(ddof=1))
    return {"jours": int(v.size), "bruit_recent": round(bruit, 4), "bruit_de_reference": reference_pct,
            "exposition_conseillee": round(min(plafond, reference_pct / bruit) if bruit > 0 else plafond, 2), "etat": "MESURE"}


def ecrire_une_fois(chemin: Path, t: float) -> dict:
    """Ecrit les regles a la premiere execution seulement ; ensuite, relit toujours le fichier (jamais le code)."""
    if not chemin.is_file():
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(json.dumps({"ecrites_a": t, **REGLES_SURVIE, "calendrier_a_risque": [list(c) for c in CALENDRIER_A_RISQUE],
                                      "note": "ecrites une seule fois, avant le resultat ; constats seulement, aucune action automatique"},
                                     ensure_ascii=False, indent=1), encoding="utf-8")
    return json.loads(chemin.read_text(encoding="utf-8"))
