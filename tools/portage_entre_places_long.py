r"""Funding entre Hyperliquid et Binance, rejoue sur l'historique LONG (29/11/2026). PAPER, lecture seule.

La piste du jour : +198 bps en une semaine sur 5 petits coins, mais UNE seule semaine de nos releves. Ici la meme regle
est rejouee semaine apres semaine sur plus de deux ans :
  * funding d'Hyperliquid : notre historique horaire (releve par Alina) ;
  * funding et prix de Binance : SOURCE EXTERNE publique (``externe_binance/``), rangee a part ;
  * prix d'Hyperliquid : nos bougies de 4 heures.
Tout est ramene a des fenetres de 8 heures (00 h, 08 h, 16 h UTC).

REGLE (identique a la mesure courte, fixee avant de regarder) : chaque semaine (21 fenetres), note = ecart moyen de
funding de la semaine PASSEE (Hyperliquid - Binance, connu 80 % du temps) ; candidats = |note| >= 10 % par an ET ecart
de prix entre places <= 10 % a la decision (au-dela : deux jetons differents sous un meme nom) ; les 5 plus forts, parts
egales ; sens = signe de la note (on vend le contrat la ou le funding est le plus haut, on l'achete en face) ; tenus une
semaine. Gain = funding encaisse + variation de l'ecart de prix entre places - frais (4,5 bps Hyperliquid + 5 bps
Binance + deux demi-ecarts du coin, a chaque entree et a chaque sortie).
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

import collecter_binance_funding as B  # noqa: E402
import facteurs_marche as T  # noqa: E402

SORTIE = T.RAPPORTS / "PORTAGE_ENTRE_PLACES_LONG.json"
HEURE_MS, FENETRE_H = 3_600_000, 8
BLOC, K = 21, 5
SEUIL = 0.10 * FENETRE_H / 8760.0                 # 10 % par an, par fenetre de 8 h
ECART_DE_PRIX_MAX = 0.10
FRAIS_FIXES_BPS, DEMI_ECART_DEFAUT_BPS = 9.5, 5.0


def rejouer(diff: np.ndarray, base: np.ndarray, cout_bps: np.ndarray, *, bloc: int = BLOC, k: int = K, seuil: float = SEUIL,
            base_max: float = ECART_DE_PRIX_MAX, connu_min: float = 0.8, tous: bool = False) -> list[dict]:
    """``diff[fenetre, coin]`` = funding Hyperliquid - funding Binance sur la fenetre (fraction) ; ``base`` = log du prix
    Hyperliquid moins log du prix Binance a la FIN de la fenetre. Renvoie une ligne par semaine tenue, en bps du
    notionnel total : funding, prix, frais, net, pire ecart de prix subi en cours de semaine, et gain par coin."""
    n_w = diff.shape[0]
    tenus: dict[int, float] = {}
    semaines = []
    for b in range(bloc, n_w - bloc + 1, bloc):
        passe = diff[b - bloc:b]
        assez = np.isfinite(passe).mean(axis=0) >= connu_min
        with np.errstate(invalid="ignore"):
            note = np.where(assez, np.nanmean(passe, axis=0), np.nan)
        entree = base[b - 1]
        ok = np.isfinite(note) & (np.abs(np.nan_to_num(note)) >= seuil) & np.isfinite(entree) & (np.abs(np.nan_to_num(entree)) <= base_max)
        ordre = [int(c) for c in np.argsort(-np.abs(np.nan_to_num(note)), kind="stable") if ok[c]]
        choisis = ordre if tous else ordre[:k]
        parts = max(len(choisis), 1) if tous else k
        cible = {c: float(np.sign(note[c])) for c in choisis}
        frais = sum(cout_bps[c] for c in set(cible) ^ set(tenus)) + sum(2.0 * cout_bps[c] for c in set(cible) & set(tenus) if cible[c] != tenus[c])
        funding = prix = pire = 0.0
        par_coin = {}
        for c, s in cible.items():
            f = s * float(np.nansum(diff[b:b + bloc, c])) * 1e4
            xb = base[b:b + bloc, c]
            connus = xb[np.isfinite(xb)]
            sortie = connus[-1] if connus.size else entree[c]
            p = -s * float(sortie - entree[c]) * 1e4
            if connus.size:
                pire = min(pire, float((-s * (connus - entree[c]) * 1e4).min()))
            funding, prix = funding + f, prix + p
            par_coin[c] = f + p
        semaines.append({"fenetre": int(b), "positions": len(cible), "funding_bps": funding / parts, "prix_bps": prix / parts,
                         "frais_bps": float(frais) / parts, "net_bps": (funding + prix - float(frais)) / parts,
                         "pire_ecart_de_prix_bps": pire, "par_coin": par_coin})
        tenus = cible
    return semaines


def resumer(semaines: list[dict], capital: float = 100.0) -> dict:
    x = np.array([s["net_bps"] for s in semaines if s["positions"] > 0])
    if x.size < 8:
        return {"semaines_investies": int(x.size)}
    tout = np.array([s["net_bps"] for s in semaines]) / 1e4
    courbe = np.cumprod(1.0 + tout)
    t = float(tout.mean() / (tout.std(ddof=1) / tout.size ** 0.5)) if tout.std(ddof=1) > 0 else None
    return {"semaines": int(tout.size), "semaines_investies": int(x.size), "net_bps_par_semaine": round(float(tout.mean() * 1e4), 1),
            "t": None if t is None else round(t, 2), "par_an_pct_sur_le_notionnel": round(float(tout.mean() * 52 * 100), 1),
            "dont_funding_bps": round(float(np.mean([s["funding_bps"] for s in semaines])), 1),
            "dont_prix_bps": round(float(np.mean([s["prix_bps"] for s in semaines])), 1),
            "dont_frais_bps": round(float(np.mean([s["frais_bps"] for s in semaines])), 1),
            "semaines_gagnantes": round(float((x > 0).mean()), 2), "pire_semaine_bps": round(float(tout.min() * 1e4)),
            "pire_recul_pct": round(float((1.0 - courbe / np.maximum.accumulate(courbe)).max() * 100), 2),
            "pire_ecart_de_prix_en_cours_de_semaine_bps": round(float(min(s["pire_ecart_de_prix_bps"] for s in semaines))),
            f"sur_{capital:.0f}_usdc_par_mois": round(float(tout.mean() * (30 / 7) * capital), 2)}


def charger(root: Path):
    """Grilles de 8 h : ecart de funding et ecart de prix entre places, pour les coins presents des deux cotes."""
    manifeste = json.loads((root / B.DOSSIER / "MANIFESTE.json").read_text(encoding="utf-8"))
    paires = sorted((v["coin"], s) for s, v in manifeste["contrats"].items() if v.get("reglements"))
    coins = [c for c, _ in paires]
    rang = {c: j for j, c in enumerate(coins)}
    w0 = B.DEBUT_MS // HEURE_MS // FENETRE_H
    n_w = int(time.time() * 1000) // HEURE_MS // FENETRE_H - w0 + 1
    f_hl, f_bi = np.full((n_w, len(coins)), np.nan), np.full((n_w, len(coins)), np.nan)
    p_hl, p_bi = np.full((n_w, len(coins)), np.nan), np.full((n_w, len(coins)), np.nan)

    def ajouter(m, w, j, v):
        if 0 <= w < n_w:
            m[w, j] = v if np.isnan(m[w, j]) else m[w, j] + v

    for r in T._lignes(root, T._shards(root, "funding_history", "funding_1h")):
        c, ts = r.get("coin"), r.get("ts_ms")
        if r.get("interval") != "1h" or c not in rang or not isinstance(ts, (int, float)):
            continue
        try:
            ajouter(f_hl, (round(ts / HEURE_MS) - 1) // FENETRE_H - w0, rang[c], float(r["funding"]))
        except (KeyError, TypeError, ValueError):
            continue
    for r in T._lignes(root, T._shards(root, "candle", "candles_4h")):
        c, t = r.get("coin"), r.get("t_ms")
        if (c not in rang or r.get("interval") != "4h" or not isinstance(t, int) or "IRONFLOW" in str(r.get("source") or "").upper()
                or not isinstance(r.get("recv_ms"), (int, float)) or r["recv_ms"] < t + 4 * HEURE_MS):
            continue
        fin_h = t // HEURE_MS + 4
        if fin_h % FENETRE_H == 0 and 0 <= fin_h // FENETRE_H - 1 - w0 < n_w:
            try:
                p_hl[fin_h // FENETRE_H - 1 - w0, rang[c]] = float(r["c"])
            except (KeyError, TypeError, ValueError):
                continue
    for coin, symbole in paires:
        j = rang[coin]
        with (root / B.DOSSIER / "funding" / f"{symbole}.jsonl").open(encoding="utf-8") as h:
            for ligne in h:
                try:
                    r = json.loads(ligne)
                    hb = round(r["t"] / HEURE_MS)
                    ajouter(f_bi, (hb - 1) // FENETRE_H - w0, j, float(r["taux"]))
                    if hb % FENETRE_H == 0 and r.get("prix") and 0 <= hb // FENETRE_H - 1 - w0 < n_w:
                        p_bi[hb // FENETRE_H - 1 - w0, j] = float(r["prix"])
                except (KeyError, TypeError, ValueError):
                    continue
        prix = root / B.DOSSIER / "prix" / f"{symbole}.jsonl"           # archive officielle : cloture du jour, valable a 00 h UTC
        if prix.is_file():
            with prix.open(encoding="utf-8") as h:
                for ligne in h:
                    try:
                        r = json.loads(ligne)
                        hb = round(r["t"] / HEURE_MS)
                        if hb % FENETRE_H == 0 and 0 <= hb // FENETRE_H - 1 - w0 < n_w:
                            p_bi[hb // FENETRE_H - 1 - w0, j] = float(r["prix"])
                    except (KeyError, TypeError, ValueError):
                        continue
    with np.errstate(invalid="ignore", divide="ignore"):
        base = np.log(p_hl) - np.log(p_bi)
    return coins, w0, f_hl - f_bi, base


def mesurer(root: Path, *, ecrire: bool) -> dict:
    coins, w0, diff, base = charger(root)
    demi = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8")).get("demi_ecarts_bps") or {}
    cout = np.array([FRAIS_FIXES_BPS + 2.0 * float(demi.get(c, DEMI_ECART_DEFAUT_BPS)) for c in coins])
    semaines = rejouer(diff, base, cout)
    jour = lambda w: T._jour((w0 + w + 1) * FENETRE_H // 24)                                         # noqa: E731
    investies = [s for s in semaines if s["positions"] > 0]
    gains: dict[int, float] = {}
    for s in semaines:
        for c, g in s["par_coin"].items():
            gains[c] = gains.get(c, 0.0) + g / K
    total = sum(gains.values())
    gros = sorted(gains.items(), key=lambda kv: -abs(kv[1]))[:5]
    par_an = {}
    for s in semaines:
        par_an.setdefault(jour(s["fenetre"])[:4], []).append(s)
    connus = np.isfinite(diff) & np.isfinite(base)
    sortie = {"coins_des_deux_cotes": len(coins), "du": jour(semaines[0]["fenetre"]) if semaines else None,
              "au": jour(semaines[-1]["fenetre"]) if semaines else None,
              "part_des_fenetres_connues_des_deux_cotes": round(float(connus.mean()), 3),
              "REGLE_5_COINS": resumer(semaines), "par_annee": {a: resumer(l) for a, l in sorted(par_an.items())},
              "coins_distincts_tenus": len(gains),
              "cinq_coins_qui_pesent_le_plus (bps cumules)": {coins[c]: round(g) for c, g in gros},
              "part_du_gain_venant_du_premier_coin": round(float(abs(gros[0][1]) / abs(total)), 2) if gros and total else None,
              "ROBUSTESSE_tous_les_candidats": resumer(rejouer(diff, base, cout, tous=True)),
              "premiere_semaine_investie": jour(investies[0]["fenetre"]) if investies else None,
              "origine": "funding Hyperliquid et prix Hyperliquid : nos releves ; funding et prix Binance : SOURCE EXTERNE publique",
              "prudences": "une place peut plafonner le funding ou fermer d'office une position ; la marge doit suivre le prix sur "
                           "chaque jambe ; petits coins peu liquides ; frais comptes aux tarifs publics, ecart du carnet suppose egal des deux cotes",
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    if ecrire:
        T._ecrire(root / SORTIE, sortie)
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    for k, v in s.items():
        if k == "par_annee":
            for an, x in v.items():
                print(f"  {an} : {x}")
        else:
            print(f"  {k} : {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
