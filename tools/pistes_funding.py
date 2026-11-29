r"""Pistes autour du funding et de l'heure (29/11/2026). PAPER, lecture seule, hors famille CopyVault.

Donnees : funding horaire du coffre (2023-2026), bougies 1 h (208 jours) et 5 min (35 jours). Pistes declarees au
registre avant mesure ; unite statistique = le jour ; EXPLORATOIRE ; |t| >= 3 et gain superieur aux frais pour meriter
un suivi.
  84 / 53  funding extreme : prendre le cote qui ENCAISSE (vendre si le funding est tres positif, acheter s'il est
           tres negatif), tenir 24 h ; gain = mouvement du prix + funding encaisse - frais ; compare aux memes coins
           une semaine plus tot (derive de fond)
  80       pression autour du reglement horaire : le prix bouge-t-il contre les payeurs dans les 10 minutes avant
           l'heure, puis revient-il dans les 10 minutes apres ?
  96       heure de la journee : le rendement d'un coin a une heure donnee se repete-t-il d'un jour a l'autre ?
  81       portage conditionnel : ne tenir le portage que si le funding des 7 derniers jours depasse l'interet de base
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import decroissance_avantage_leader as D  # noqa: E402
import facteurs_marche as T  # noqa: E402
from flux_ordres_facteur import ic_et_ecart  # noqa: E402

SORTIE = T.RAPPORTS / "PISTES_FUNDING.json"
HEURE_MS = 3_600_000
FRAIS_ALLER_RETOUR = 19e-4                      # 2 x (4,5 bps de frais + 5 bps de demi-ecart par defaut)
INTERET_DE_BASE_JOUR = 0.0003                   # 0,01 % par 8 h, verse aux vendeurs quand la prime est nulle


def evenements_funding(funding: np.ndarray, close: np.ndarray, seuil: float, *, tenue_h: int = 24, espacement_h: int = 24,
                       decalage_h: int = 0) -> list[dict]:
    """``funding[h, c]`` : taux regle a l'heure h ; ``close[h, c]`` : cloture de la bougie ouverte a l'heure h.
    Evenement = premiere heure ou |funding| >= seuil (aucun autre dans les ``espacement_h`` heures precedentes du coin).
    On prend le cote qui encaisse a la cloture de l'heure h, on sort ``tenue_h`` heures plus tard. ``decalage_h`` deplace
    l'entree (placebo) sans changer le sens ni les heures detectees."""
    sortie = []
    n_h, n_c = funding.shape
    for c in range(n_c):
        f = funding[:, c]
        heures = np.flatnonzero(np.isfinite(f) & (np.abs(f) >= seuil))
        dernier = -10 ** 9
        for h in heures:
            if h - dernier < espacement_h:
                dernier = h
                continue
            dernier = h
            e, s = h + decalage_h, h + decalage_h + tenue_h
            if e < 0 or s >= n_h:
                continue
            p0, p1 = close[e, c], close[s, c]
            fs = funding[e + 2:s + 2, c] if s + 2 <= n_h else funding[e + 2:, c]
            if not (np.isfinite(p0) and np.isfinite(p1)) or fs.size < tenue_h or not np.isfinite(fs).all():
                continue
            sens = -1.0 if f[h] > 0 else 1.0                          # funding positif : on VEND (les vendeurs encaissent)
            prix = sens * (p1 / p0 - 1.0)
            encaisse = float(-sens * fs.sum())                        # vendeur : +funding ; acheteur : -funding
            sortie.append({"coin": c, "heure": int(e), "sens": sens, "prix": float(prix), "funding": encaisse,
                           "net": float(prix + encaisse - FRAIS_ALLER_RETOUR)})
    return sortie


def _resume(ev: list[dict], jour_de: np.ndarray) -> dict:
    if len(ev) < 20:
        return {"evenements": len(ev)}
    net, jours = np.array([e["net"] for e in ev]), np.array([jour_de[e["heure"]] for e in ev])
    u = np.unique(jours)
    m = np.array([net[jours == j].mean() for j in u])
    t = float(m.mean() / (m.std(ddof=1) / m.size ** 0.5)) if m.size > 2 and m.std(ddof=1) > 0 else None
    return {"evenements": len(ev), "jours": int(u.size), "net_moyen_bps": round(float(m.mean() * 1e4), 1),
            "prix_bps": round(float(np.mean([e["prix"] for e in ev]) * 1e4), 1),
            "funding_encaisse_bps": round(float(np.mean([e["funding"] for e in ev]) * 1e4), 1),
            "gagnants": round(float((net > 0).mean()), 2), "pire_bps": round(float(net.min() * 1e4)), "t_par_jour": None if t is None else round(t, 2)}


def charger(root: Path, pas_h: int = 1):
    """Funding horaire et clotures sur une grille HORAIRE commune (heures UTC), coins sans espace de noms.
    ``pas_h`` = 1 : bougies 1 h (226 jours). ``pas_h`` = 4 : bougies 4 h (depuis aout 2024) ; la cloture d'une barre
    est rangee a sa DERNIERE heure, les autres heures restent inconnues (NaN)."""
    pas_ms = pas_h * HEURE_MS
    clot: dict[str, dict[int, float]] = {}
    for r in T._lignes(root, T._shards(root, "candle", f"candles_{pas_h}h")):
        c, t = r.get("coin"), r.get("t_ms")
        if (not isinstance(c, str) or ":" in c or not isinstance(t, int) or t % pas_ms or r.get("interval") not in (None, f"{pas_h}h")
                or "IRONFLOW" in str(r.get("source") or "").upper()):
            continue
        if isinstance(r.get("recv_ms"), (int, float)) and r["recv_ms"] >= t + pas_ms:        # bougie terminee seulement
            try:
                clot.setdefault(c, {})[t // HEURE_MS + pas_h - 1] = float(r["c"])
            except (TypeError, ValueError):
                continue
    candidats = sorted(clot)
    rang = {c: j for j, c in enumerate(candidats)}
    h0, h1 = min(min(v) for v in clot.values()), max(max(v) for v in clot.values())
    funding, close = np.full((h1 - h0 + 1, len(candidats)), np.nan), np.full((h1 - h0 + 1, len(candidats)), np.nan)
    for c, v in clot.items():
        for h, x in v.items():
            close[h - h0, rang[c]] = x
    del clot
    for r in T._lignes(root, T._shards(root, "funding_history", "funding_1h")):
        c, ts = r.get("coin"), r.get("ts_ms")
        if r.get("interval") != "1h" or c not in rang or not isinstance(ts, (int, float)) or not h0 <= int(ts) // HEURE_MS <= h1:
            continue
        try:
            funding[int(ts) // HEURE_MS - h0, rang[c]] = float(r.get("funding"))
        except (TypeError, ValueError):
            continue
    garde = np.isfinite(funding).any(axis=0)
    return [c for c, g in zip(candidats, garde) if g], h0, funding[:, garde], close[:, garde]


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    coins, h0, funding, close = charger(root)
    n_h = funding.shape[0]
    jour_de = (np.arange(n_h) + h0) // 24
    sortie: dict = {"coins": len(coins), "heures": int(n_h), "du": T._jour(h0 // 24), "au": T._jour((h0 + n_h - 1) // 24), "pistes": {},
                    "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    # --- 84 / 53 : funding extreme
    bloc = {}
    for seuil in (0.0002, 0.0005):
        ev = evenements_funding(funding, close, seuil)
        pl = evenements_funding(funding, close, seuil, decalage_h=-168)
        bloc[f">= {seuil * 1e4:g} bps par heure"] = {
            "tous": _resume(ev, jour_de), "funding tres positif (on vend)": _resume([e for e in ev if e["sens"] < 0], jour_de),
            "funding tres negatif (on achete)": _resume([e for e in ev if e["sens"] > 0], jour_de),
            "PLACEBO une semaine plus tot": _resume(pl, jour_de)}
    sortie["pistes"]["84_53_funding_extreme"] = bloc
    # --- 96 : heure de la journee
    r1 = np.full_like(close, np.nan)
    r1[1:] = close[1:] / close[:-1] - 1.0
    liquide = np.isfinite(close).mean(axis=0) >= 0.9
    ics, ecarts = np.full(n_h, np.nan), np.full(n_h, np.nan)
    for h in range(24 * 6, n_h):
        passe = np.nanmean(np.stack([r1[h - 24 * k] for k in range(1, 6)]), axis=0)
        ics[h], ecarts[h] = ic_et_ecart(np.where(liquide, passe, np.nan), r1[h])
    def par_jour(v):
        ok = np.isfinite(v)
        u = np.unique(jour_de[ok])
        m = np.array([v[ok & (jour_de == j)].mean() for j in u])
        return {"heures": int(ok.sum()), "jours": int(u.size), "moyenne": float(m.mean()), "t_par_jour": round(float(m.mean() / (m.std(ddof=1) / m.size ** 0.5)), 2)}
    e = par_jour(ecarts * 1e4)
    sortie["pistes"]["96_heure_de_la_journee"] = {"ic_meme_heure_des_5_jours_precedents": par_jour(ics),
                                                  "ecart_haut_moins_bas_bps_par_heure": {**e, "moyenne": round(e["moyenne"], 2)}}
    # --- 80 : pression autour du reglement horaire (bougies 5 min)
    b5 = D.bougies_5m(root)
    avant, apres, j80 = [], [], []
    for j, c in enumerate(coins):
        if c not in b5:
            continue
        clot5, px5 = b5[c]
        hs = np.flatnonzero(np.isfinite(funding[:, j]) & (np.abs(funding[:, j]) >= 0.0001))
        t_h = (hs + h0) * HEURE_MS                                             # instant du reglement
        def prix(t):
            i = np.searchsorted(clot5, t, "left")
            ok = (i < clot5.size)
            i = np.minimum(i, clot5.size - 1)
            return np.where(ok & (clot5[i] == t), px5[i], np.nan)
        p_m10, p_0, p_p10 = prix(t_h - 600_000), prix(t_h), prix(t_h + 600_000)
        s = np.sign(funding[hs, j])
        avant.append(-s * (p_0 / p_m10 - 1.0) * 1e4); apres.append(s * (p_p10 / p_0 - 1.0) * 1e4); j80.append((hs + h0) // 24)
    if avant:
        a, p, jj = np.concatenate(avant), np.concatenate(apres), np.concatenate(j80)
        sortie["pistes"]["80_reglement_horaire"] = {"seuil": "|funding| >= 1 bps par heure",
                                                    "10 min avant, contre les payeurs": D.par_jour(a, jj),
                                                    "10 min apres, vers les payeurs": D.par_jour(p, jj)}
    # --- 81 : portage conditionnel (funding journalier, 2023-2026)
    fj = T.funding(root)
    somme, heures, f0 = np.asarray(fj["somme"]), np.asarray(fj["heures"]), int(fj["jour0"])
    bloc81 = {}
    for c in ("BTC", "ETH", "SOL", "HYPE"):
        if c not in fj["coins"]:
            continue
        i = fj["coins"].index(c)
        s = pd.Series(np.where(heures[i] >= 20, somme[i], np.nan))
        passe7, suite7 = s.rolling(7, min_periods=6).sum().to_numpy(), s[::-1].rolling(7, min_periods=6).sum()[::-1].shift(-1).to_numpy()
        ok = np.isfinite(passe7) & np.isfinite(suite7)
        idx = np.flatnonzero(ok)[::7]                                         # une decision par semaine
        tenu = passe7[idx] >= 7 * INTERET_DE_BASE_JOUR
        bloc81[c] = {"semaines": int(idx.size), "premier_jour": T._jour(f0 + int(idx[0])) if idx.size else None,
                     "part_des_semaines_tenues": round(float(tenu.mean()), 2) if idx.size else None,
                     "funding_7j_suivants_si_tenu_pct": round(float(suite7[idx][tenu].mean() * 100), 3) if tenu.any() else None,
                     "funding_7j_suivants_sinon_pct": round(float(suite7[idx][~tenu].mean() * 100), 3) if (~tenu).any() else None,
                     "funding_7j_toujours_pct": round(float(suite7[idx].mean() * 100), 3) if idx.size else None}
    sortie["pistes"]["81_portage_conditionnel"] = {"regle": "tenir la semaine si le funding des 7 jours precedents >= 7 x 0,03 %", **bloc81}
    if ecrire:
        T._ecrire(root / SORTIE, sortie)
    return sortie


# --------------------------------------------------------------------------- controle du MIROIR de la piste 53
#
# La mesure du 29/11 : ACHETER un coin au funding tres negatif perd 168 bps en 24 h (t -3,3). Son miroir (le VENDRE)
# gagnerait donc. Avant d'y croire, quatre questions, declarees au registre avant la mesure :
#   1. est-ce seulement « un coin qui chute continue de chuter » ? -> temoins : la meme vente sur des coins au funding
#      NORMAL, compares a chute egale sur les 24 h precedentes ;
#   2. est-ce porte par quelques coins, quelques mois, des coins tout juste cotes ?
#   3. que reste-t-il avec le cout MESURE de chaque coin, et quel est le pire cas (un vendeur peut perdre plus de 100 %) ?
#   4. le retrouve-t-on sur une AUTRE periode (bougies 4 h, avant le 17/04/2026) ?

SORTIE_CONTROLE = T.RAPPORTS / "PISTES_FUNDING_CONTROLE.json"
BORNES_PASSE = (-0.20, -0.10, -0.05, 0.0, 0.05, 0.10)
NOMS_PASSE = ("<= -20 %", "-20 a -10 %", "-10 a -5 %", "-5 a 0 %", "0 a +5 %", "+5 a +10 %", "> +10 %")
FUNDING_NORMAL = 0.00005                       # 0,5 bps par heure
FRAIS_PAR_COTE_BPS, DEMI_ECART_DEFAUT_BPS = 4.5, 5.0


def ventes_funding_negatif(funding: np.ndarray, close: np.ndarray, seuil: float, cout_par_cote: np.ndarray, *, tenue_h: int = 24,
                           espacement_h: int = 24, attente_max_h: int = 0) -> dict[str, np.ndarray]:
    """Premiere heure d'un episode de funding <= -seuil : on VEND a la premiere cloture connue (au plus ``attente_max_h``
    heures plus tard) et on rachete ``tenue_h`` heures apres. Le vendeur PAIE le funding negatif. ``passe`` = mouvement
    du prix sur les 24 h avant l'entree (connu a l'entree)."""
    lignes = []
    n_h, n_c = funding.shape
    for c in range(n_c):
        f = funding[:, c]
        dernier = -10 ** 9
        for h in np.flatnonzero(np.isfinite(f) & (f <= -seuil)):
            nouveau, dernier = h - dernier >= espacement_h, h
            if not nouveau:
                continue
            e = next((x for x in range(h, min(h + attente_max_h, n_h - 1) + 1) if np.isfinite(close[x, c])), None)
            if e is None or e + tenue_h + 2 > n_h:
                continue
            p0, p1, fs = close[e, c], close[e + tenue_h, c], funding[e + 2:e + tenue_h + 2, c]
            if not np.isfinite(p1) or not np.isfinite(fs).all():
                continue
            prix, paye = -(p1 / p0 - 1.0), float(fs.sum())
            passe = p0 / close[e - 24, c] - 1.0 if e >= 24 else np.nan
            lignes.append((c, e, prix, paye, prix + paye - 2.0 * cout_par_cote[c], passe))
    a = np.array(lignes, dtype=float).reshape(-1, 6)
    return {"coin": a[:, 0].astype(int), "heure": a[:, 1].astype(int), "prix": a[:, 2], "funding": a[:, 3], "net": a[:, 4], "passe": a[:, 5]}


def ventes_temoins(funding: np.ndarray, close: np.ndarray, seuil: float, cout_par_cote: np.ndarray, *, heure0: int,
                   tenue_h: int = 24) -> dict[str, np.ndarray]:
    """La MEME vente, une fois par jour et par coin (derniere heure du jour UTC), quand le funding est NORMAL : moins de
    0,5 bps par heure a l'entree et aucune heure extreme (|funding| >= seuil) dans les 24 h precedentes."""
    n_h = funding.shape[0]
    blocs = []
    for e in range(24, n_h - tenue_h - 2):
        if (heure0 + e) % 24 != 23:
            continue
        fs = funding[e + 2:e + tenue_h + 2]
        ok = (np.isfinite(close[e]) & np.isfinite(close[e + tenue_h]) & np.isfinite(close[e - 24]) & (np.abs(funding[e]) < FUNDING_NORMAL)
              & ~(np.abs(funding[e - 23:e + 1]) >= seuil).any(axis=0) & np.isfinite(fs).all(axis=0))
        i = np.flatnonzero(ok)
        if i.size:
            prix = -(close[e + tenue_h, i] / close[e, i] - 1.0)
            blocs.append(np.column_stack([i, np.full(i.size, e), prix + fs[:, i].sum(axis=0) - 2.0 * cout_par_cote[i],
                                          close[e, i] / close[e - 24, i] - 1.0]))
    a = np.concatenate(blocs) if blocs else np.empty((0, 4))
    return {"coin": a[:, 0].astype(int), "heure": a[:, 1].astype(int), "net": a[:, 2], "passe": a[:, 3]}


def exces_a_chute_egale(ev: dict[str, np.ndarray], temoins: dict[str, np.ndarray], minimum: int = 30):
    """Net de chaque evenement moins le net moyen des temoins de la MEME tranche de mouvement passe (NaN si la tranche
    compte moins de ``minimum`` temoins). Renvoie (exces, tableau par tranche)."""
    be, bt = np.digitize(ev["passe"], BORNES_PASSE), np.digitize(temoins["passe"], BORNES_PASSE)
    exces, tableau = np.full(ev["net"].size, np.nan), {}
    for b, nom in enumerate(NOMS_PASSE):
        me, mt = (be == b) & np.isfinite(ev["passe"]), (bt == b) & np.isfinite(temoins["passe"])
        if not me.any():
            continue
        ligne = {"evenements": int(me.sum()), "net_evenements_bps": round(float(ev["net"][me].mean() * 1e4), 1), "temoins": int(mt.sum())}
        if mt.sum() >= minimum:
            moyenne = float(temoins["net"][mt].mean())
            exces[me] = ev["net"][me] - moyenne
            ligne["net_temoins_bps"] = round(moyenne * 1e4, 1)
        tableau[nom] = ligne
    return exces, tableau


def _stat(valeurs: np.ndarray, jours: np.ndarray) -> dict:
    ok = np.isfinite(valeurs)
    if ok.sum() < 20:
        return {"evenements": int(ok.sum())}
    v, j = valeurs[ok], jours[ok]
    u = np.unique(j)
    m = np.array([v[j == x].mean() for x in u])
    t = float(m.mean() / (m.std(ddof=1) / m.size ** 0.5)) if m.size > 2 and m.std(ddof=1) > 0 else None
    return {"evenements": int(v.size), "jours": int(u.size), "moyenne_par_evenement_bps": round(float(v.mean() * 1e4), 1),
            "moyenne_par_jour_bps": round(float(m.mean() * 1e4), 1), "t_par_jour": None if t is None else round(t, 2),
            "mediane_bps": round(float(np.median(v) * 1e4), 1), "gagnants": round(float((v > 0).mean()), 2),
            "pire_bps": round(float(v.min() * 1e4)), "centile_5_bps": round(float(np.percentile(v, 5) * 1e4))}


def controler_un_jeu(coins: list[str], h0: int, funding: np.ndarray, close: np.ndarray, demi_ecarts: dict, *, attente_max_h: int,
                     avant_heure: int | None = None) -> dict:
    cout = np.array([(FRAIS_PAR_COTE_BPS + float(demi_ecarts.get(c, DEMI_ECART_DEFAUT_BPS))) / 1e4 for c in coins])
    premiere = np.array([np.flatnonzero(np.isfinite(close[:, j]))[0] if np.isfinite(close[:, j]).any() else 0 for j in range(len(coins))])
    sortie: dict = {"coins": len(coins), "du": T._jour(h0 // 24), "au": T._jour((h0 + (funding.shape[0] if avant_heure is None else avant_heure - h0) - 1) // 24),
                    "cout_aller_retour_median_bps": round(float(np.median(cout) * 2e4), 1), "seuils": {}}
    for seuil in (0.0002, 0.0005):
        ev = ventes_funding_negatif(funding, close, seuil, cout, attente_max_h=attente_max_h)
        te = ventes_temoins(funding, close, seuil, cout, heure0=h0)
        if avant_heure is not None:
            ev = {k: v[ev["heure"] + h0 < avant_heure] for k, v in ev.items()}
            te = {k: v[te["heure"] + h0 < avant_heure] for k, v in te.items()}
        jours = (ev["heure"] + h0) // 24
        exces, tableau = exces_a_chute_egale(ev, te)
        bloc = {"vente": _stat(ev["net"], jours), "dont_prix_bps": round(float(ev["prix"].mean() * 1e4), 1) if ev["net"].size else None,
                "dont_funding_paye_bps": round(float(ev["funding"].mean() * 1e4), 1) if ev["net"].size else None,
                "temoins_funding_normal": _stat(te["net"], (te["heure"] + h0) // 24),
                "1_exces_a_chute_egale": _stat(exces, jours), "1_par_tranche_de_mouvement_passe": tableau}
        if ev["net"].size >= 20:
            compte = np.bincount(ev["coin"], minlength=len(coins))
            gros = np.argsort(-compte)[:5]
            hors = ~np.isin(ev["coin"], gros)
            mois = np.array([T._jour(j)[:7] for j in jours])
            par_mois = {m: round(float(ev["net"][mois == m].mean() * 1e4), 1) for m in sorted(set(mois))}
            milieu = np.median(ev["heure"])
            vieux = ev["heure"] - premiere[ev["coin"]] >= 14 * 24
            bloc.update({
                "2_coins_distincts": int((compte > 0).sum()),
                "2_cinq_coins_les_plus_frequents": {coins[g]: int(compte[g]) for g in gros},
                "2_sans_ces_cinq_coins": _stat(np.where(hors, ev["net"], np.nan), jours),
                "2_par_mois_bps": par_mois, "2_mois_positifs": f"{sum(v > 0 for v in par_mois.values())} sur {len(par_mois)}",
                "2_premiere_moitie": _stat(np.where(ev["heure"] <= milieu, ev["net"], np.nan), jours),
                "2_seconde_moitie": _stat(np.where(ev["heure"] > milieu, ev["net"], np.nan), jours),
                "2_coins_cotes_depuis_plus_de_14_jours": _stat(np.where(vieux, ev["net"], np.nan), jours)})
        sortie["seuils"][f"funding <= -{seuil * 1e4:g} bps par heure"] = bloc
    return sortie


def controler(root: Path, *, ecrire: bool) -> dict:
    demi = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8")).get("demi_ecarts_bps") or {}
    coins, h0, funding, close = charger(root, 1)
    sortie = {"regle": "vendre a la premiere heure d'un episode de funding tres negatif, racheter 24 h plus tard ; net = prix + funding "
                       "(paye) - 2 x (4,5 bps + demi-ecart mesure du coin)",
              "bougies 1 h": controler_un_jeu(coins, h0, funding, close, demi, attente_max_h=0),
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    debut_1h = h0
    del funding, close
    coins, h0, funding, close = charger(root, 4)
    sortie["4_REPLICATION bougies 4 h, avant la fenetre 1 h"] = controler_un_jeu(coins, h0, funding, close, demi, attente_max_h=3,
                                                                                avant_heure=debut_1h - 26)
    if ecrire:
        T._ecrire(root / SORTIE_CONTROLE, sortie)
    return sortie


# --------------------------------------------------------------------------- 82 : quels coins porter, et quand changer ?
#
# Le portage est le seul poste a esperance positive mesuree. Chiffrage (pas une preuve : le funding passe ne garantit
# rien, et comparer cinq regles sur le meme passe flatte la meilleure). Coins couvrables aujourd'hui sur Hyperliquid
# (paire au comptant liquide) : ceux du gel du 29/11. HYPOTHESE ecrite : ces paires auraient existe sur tout le passe.

SORTIE_ROTATION = T.RAPPORTS / "PORTAGE_ROTATION.json"
COUT_CHANGEMENT = {"agressif": 13.5e-4, "passif": 5.5e-4}       # par jambe ouverte OU fermee, en part du notionnel de la position


def simuler_rotation(funding_7j_suivant: np.ndarray, score: np.ndarray, k: int, *, cout: float, marge: float = 0.0,
                     tous: bool = False) -> dict[str, float]:
    """``[semaine, coin]``. Chaque semaine on tient ``k`` coins a parts egales : ceux au meilleur ``score`` (connu au
    debut de la semaine, NaN = non eligible), seulement si leur score est positif. ``marge`` : un coin tenu n'est
    remplace que si le nouveau le depasse de plus de ``marge``. ``tous`` : tenir tous les coins eligibles, sans tri.
    Renvoie funding brut, cout des changements, net (parts du notionnel total sur toute la periode) et changements."""
    n_s, n_c = score.shape
    tenus: list[int] = []
    brut = couts = 0.0
    changements = 0
    for s in range(n_s):
        eligibles = [c for c in range(n_c) if np.isfinite(score[s, c]) and np.isfinite(funding_7j_suivant[s, c])]
        if tous:
            cible = eligibles
        else:
            classement = sorted((c for c in eligibles if score[s, c] > 0), key=lambda c: -score[s, c])
            cible = [c for c in tenus if c in classement]                                   # on garde d'abord ce qu'on tient
            for c in classement:
                if len(cible) >= k:
                    pire = min(cible, key=lambda x: score[s, x])
                    if c not in cible and score[s, c] > score[s, pire] + marge and classement.index(c) < k:
                        cible[cible.index(pire)] = c
                elif c not in cible:
                    cible.append(c)
            cible = cible[:k]
        taille = max(k, 1) if not tous else max(len(cible), 1)
        bouge = len(set(cible) ^ set(tenus))                                                # jambes ouvertes + fermees
        couts += bouge * cout / taille
        changements += bouge
        brut += sum(funding_7j_suivant[s, c] for c in cible) / taille
        tenus = list(cible)
    return {"brut": brut, "couts": couts, "net": brut - couts, "changements": float(changements)}


def rotation_du_portage(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    gel = json.loads((root / T.RAPPORTS / "PORTAGE_COUVERT_GEL.json").read_text(encoding="utf-8"))
    coins = [c for c in gel["candidats"]]
    fj = T.funding(root)
    somme, heures, f0 = np.asarray(fj["somme"]), np.asarray(fj["heures"]), int(fj["jour0"])
    coins = [c for c in coins if c in fj["coins"]]
    jour = pd.DataFrame({c: np.where(heures[fj["coins"].index(c)] >= 20, somme[fj["coins"].index(c)], np.nan) for c in coins})
    passe7, passe30 = jour.rolling(7, min_periods=6).sum(), jour.rolling(30, min_periods=25).sum()
    suite7 = jour[::-1].rolling(7, min_periods=6).sum()[::-1].shift(-1)
    idx = np.arange(30, len(jour) - 7, 7)
    f_suite, s7, s30 = suite7.to_numpy()[idx], passe7.to_numpy()[idx], passe30.to_numpy()[idx]
    regles = {"tous les coins couvrables, toujours": dict(score=s30, k=len(coins), tous=True),
              "REGLE GELEE : 3 meilleurs sur 30 jours": dict(score=s30, k=3),
              "3 meilleurs sur 30 jours, marge de 0,1 % avant de changer": dict(score=s30, k=3, marge=0.001),
              "3 meilleurs sur 7 jours": dict(score=s7, k=3),
              "le meilleur seul sur 30 jours": dict(score=s30, k=1)}
    sortie: dict = {"coins": coins, "hypothese": "paires au comptant supposees disponibles sur tout le passe",
                    "du": T._jour(f0 + int(idx[0])), "au": T._jour(f0 + int(idx[-1]) + 7), "semaines": int(idx.size), "regles": {},
                    "note": "chiffrage sur le passe, cinq regles comparees : la meilleure est flattee ; rien ne remplace le suivi gele",
                    "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    for nom, r in regles.items():
        bloc = {}
        for periode, sel in (("tout", slice(None)), ("52 dernieres semaines", slice(-52, None)), ("26 dernieres semaines", slice(-26, None))):
            ans = f_suite[sel].shape[0] * 7 / 365.0
            for mode, cout in COUT_CHANGEMENT.items():
                x = simuler_rotation(f_suite[sel], r["score"][sel], r["k"], cout=cout, marge=r.get("marge", 0.0), tous=r.get("tous", False))
                bloc[f"{periode} | {mode}"] = {"net_pct_an_sur_le_notionnel": round(x["net"] / ans * 100, 2), "brut_pct_an": round(x["brut"] / ans * 100, 2),
                                               "changements_par_an": round(x["changements"] / ans, 1)}
        sortie["regles"][nom] = bloc
    if ecrire:
        T._ecrire(root / SORTIE_ROTATION, sortie)
    return sortie


def _afficher(prefixe: str, objet) -> None:
    if isinstance(objet, dict) and objet and any(isinstance(v, dict) for v in objet.values()):
        for k, v in objet.items():
            _afficher(f"{prefixe} | {k}", v)
    else:
        print(f"  {prefixe} : {objet}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    ap.add_argument("--controle", action="store_true", help="controle du miroir de la piste 53 (vendre un funding tres negatif)")
    ap.add_argument("--rotation", action="store_true", help="idee 82 : quels coins porter et quand changer (chiffrage)")
    a = ap.parse_args(argv)
    if a.rotation:
        s = rotation_du_portage(Path(a.root), ecrire=not a.sans_ecriture)
        print(json.dumps({k: v for k, v in s.items() if k != "regles"}, ensure_ascii=False))
        for nom, bloc in s["regles"].items():
            for k, v in bloc.items():
                if "passif" in k:
                    print(f"  {nom} | {k} : {v}")
        return 0
    if a.controle:
        s = controler(Path(a.root), ecrire=not a.sans_ecriture)
        for k, v in s.items():
            _afficher(k, v)
        return 0
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k != "pistes"}, ensure_ascii=False))
    for nom, bloc in s["pistes"].items():
        for k, v in bloc.items():
            if isinstance(v, dict) and v and all(isinstance(x, dict) for x in v.values()):
                for kk, vv in v.items():
                    print(f"  {nom} | {k} | {kk} : {vv}")
            else:
                print(f"  {nom} | {k} : {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
