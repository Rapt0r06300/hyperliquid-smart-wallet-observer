r"""Deux pistes de portage hors copie de vaults (29/11/2026). PAPER, lecture seule. Autorisees par Florent le 29/11.

A. FUNDING ENTRE DEUX PLACES. Quand le funding d'un contrat est plus haut sur Hyperliquid que sur Binance, on vend le
   contrat sur Hyperliquid et on l'achete sur Binance : le prix ne compte plus, on encaisse la difference de funding
   (et l'inverse quand il est plus bas). Donnee : magasin ``etat_venue_dispersion`` (funding des deux places par coin,
   nos releves, ~26 jours). MARCHE AVANT : chaque semaine, on prend les coins dont l'ecart moyen de la semaine PASSEE
   depasse 10 % par an, les 5 plus forts, a parts egales, tenus la semaine suivante ; chaque entree ou sortie coute
   11 bps de la position (deux ordres agressifs et l'ecart du carnet, sur deux places).
B. LEVIER SUR LA JAMBE VENDEUSE DU PORTAGE. Le portage couvert immobilise deux fois le notionnel. En mettant moins
   de marge sur le contrat vendu, on immobilise moins -- au prix d'un risque de liquidation si le prix bondit. On lit
   le pire bond en un jour de chaque coin et on en deduit un levier qui garde une marge de securite.
Declare au registre avant mesure. 26 jours seulement pour A : indication, jamais une preuve.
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

import facteurs_marche as T  # noqa: E402
import magasin_barres as M  # noqa: E402

SORTIE = T.RAPPORTS / "PORTAGE_ENTRE_PLACES.json"
HEURES_PAR_AN = 8760.0
SEUIL_BPS_H = 10.0 * 100.0 / HEURES_PAR_AN            # 10 % par an, en bps par heure
COUT_ENTREE_OU_SORTIE_BPS = 11.0
BLOC_H, K = 168, 5
MARGE_DE_MAINTIEN, SECURITE = 0.05, 1.5              # hypothese prudente ; facteur sur le pire bond connu


def par_an(bps_par_heure: float) -> float:
    return bps_par_heure * HEURES_PAR_AN / 100.0


def marche_avant(diff: np.ndarray, *, bloc: int = BLOC_H, k: int = K, seuil: float = SEUIL_BPS_H,
                 cout: float = COUT_ENTREE_OU_SORTIE_BPS, connu_min: float = 0.8) -> list[dict]:
    """``diff[heure, coin]`` = funding Hyperliquid - funding Binance, en bps par heure. A chaque debut de bloc : note =
    ecart moyen du bloc PRECEDENT (au moins ``connu_min`` des heures connues) ; on garde les ``k`` coins de plus forte
    note absolue au-dela de ``seuil``, sens = signe de la note ; gain du bloc suivant = somme de sens x ecart (heure
    inconnue = 0), parts de 1/k ; chaque coin qui entre ou sort coute ``cout`` x 1/k. Resultats en bps du notionnel."""
    n_h = diff.shape[0]
    tenus: dict[int, float] = {}
    sortie = []
    for b in range(bloc, n_h - bloc + 1, bloc):
        passe = diff[b - bloc:b]
        assez = np.isfinite(passe).mean(axis=0) >= connu_min
        with np.errstate(invalid="ignore"):
            note = np.where(assez, np.nanmean(passe, axis=0), np.nan)
        candidats = [c for c in np.argsort(-np.abs(np.nan_to_num(note))) if np.isfinite(note[c]) and abs(note[c]) >= seuil][:k]
        cible = {int(c): float(np.sign(note[c])) for c in candidats}
        changes = sum(1 for c in set(cible) ^ set(tenus)) + 2 * sum(1 for c in set(cible) & set(tenus) if cible[c] != tenus[c])
        futur = np.nan_to_num(diff[b:b + bloc])
        brut = sum(s * futur[:, c].sum() for c, s in cible.items()) / k
        frais = changes * cout / k
        sortie.append({"heure": int(b), "positions": len(cible), "brut_bps": float(brut), "frais_bps": float(frais), "net_bps": float(brut - frais)})
        tenus = cible
    return sortie


def levier_sur(pire_bond: float, *, marge_de_maintien: float = MARGE_DE_MAINTIEN, securite: float = SECURITE, plafond: float = 5.0) -> float:
    """Plus grand levier sur la jambe vendeuse tel que la liquidation reste a plus de ``securite`` fois le pire bond
    connu en un jour : il faut 1 / levier - marge_de_maintien >= securite x pire_bond. Jamais sous 1."""
    besoin = securite * pire_bond + marge_de_maintien
    return float(min(plafond, max(1.0, 1.0 / besoin))) if besoin > 0 else plafond


def entre_places(root: Path) -> dict:
    d = M.charger_etats(root, "venue_dispersion", 60)
    d = d[~d["coin"].str.contains(":")]
    h0, h1 = int(d["periode"].min()), int(d["periode"].max())
    import pandas as pd

    index = pd.RangeIndex(h0, h1 + 1)
    hl = d.pivot(index="periode", columns="coin", values="hl_bps_h").reindex(index)
    bi = d.pivot(index="periode", columns="coin", values="bin_bps_h").reindex(index, columns=hl.columns)
    coins = list(hl.columns)
    diff = hl.to_numpy(float) - bi.to_numpy(float)
    connu = np.isfinite(diff).mean(axis=0)
    bons = connu >= 0.8
    with np.errstate(invalid="ignore"):
        moyenne = np.nanmean(diff, axis=0)
        moitie = diff.shape[0] // 2
        m1, m2 = np.nanmean(diff[:moitie], axis=0), np.nanmean(diff[moitie:], axis=0)
    blocs = marche_avant(diff)
    net = np.array([b["net_bps"] for b in blocs])
    brut = np.array([b["brut_bps"] for b in blocs])
    ok = bons & np.isfinite(m1) & np.isfinite(m2)
    sortie = {"du": T._jour(h0 // 24), "au": T._jour(h1 // 24), "heures": int(diff.shape[0]), "coins_suivis": int(bons.sum()),
              "ecart_absolu_median_pct_par_an": round(float(np.nanmedian(np.abs(par_an(moyenne[bons])))), 1),
              "coins_dont_l_ecart_moyen_depasse_10_pct_par_an": int((np.abs(moyenne[bons]) >= SEUIL_BPS_H).sum()),
              "meme_signe_dans_les_deux_moities": round(float((np.sign(m1[ok]) == np.sign(m2[ok])).mean()), 2) if ok.any() else None,
              "correlation_des_deux_moities": round(float(np.corrcoef(m1[ok], m2[ok])[0, 1]), 2) if ok.sum() > 3 else None,
              "grands_coins_pct_par_an (Hyperliquid moins Binance)": {c: round(par_an(float(moyenne[coins.index(c)])), 1)
                                                                      for c in ("BTC", "ETH", "SOL", "HYPE", "XRP", "DOGE") if c in coins and np.isfinite(moyenne[coins.index(c)])},
              "marche_avant": {"regle": f"note sur {BLOC_H} h passees, {K} coins au-dela de 10 % par an, tenus {BLOC_H} h, {COUT_ENTREE_OU_SORTIE_BPS:g} bps par entree ou sortie",
                               "semaines_mesurees": len(blocs), "detail": blocs,
                               "brut_pct_par_an_sur_le_notionnel": round(float(brut.mean() * HEURES_PAR_AN / BLOC_H / 100), 1) if blocs else None,
                               "net_pct_par_an_sur_le_notionnel": round(float(net.mean() * HEURES_PAR_AN / BLOC_H / 100), 1) if blocs else None,
                               "capital": "avec un levier de 2 sur chaque jambe, le capital immobilise egale le notionnel"},
              "risques": "deux comptes (Hyperliquid et Binance), marge a rapatrier d'une place a l'autre si le prix bouge fort, "
                         "ecart de prix entre places a l'entree et a la sortie ; 26 jours de donnees seulement"}
    return sortie


def levier_du_portage(root: Path) -> dict:
    gel = json.loads((root / T.RAPPORTS / "PORTAGE_COUVERT_GEL.json").read_text(encoding="utf-8"))
    coins = set(gel["candidats"])
    haut, clot = {c: {} for c in coins}, {c: {} for c in coins}
    for r in T.bougies_1j(root):
        c, t = r.get("coin"), r.get("t_ms")
        if c in coins and isinstance(t, int):
            try:
                haut[c][t // 86_400_000], clot[c][t // 86_400_000] = float(r["h"]), float(r["c"])
            except (KeyError, TypeError, ValueError):
                continue
    rot = json.loads((root / T.RAPPORTS / "PORTAGE_ROTATION.json").read_text(encoding="utf-8"))["regles"]["REGLE GELEE : 3 meilleurs sur 30 jours"]
    recent, long = rot["52 dernieres semaines | passif"]["net_pct_an_sur_le_notionnel"], rot["tout | passif"]["net_pct_an_sur_le_notionnel"]
    sortie: dict = {"hypotheses": f"marge de maintien {MARGE_DE_MAINTIEN:.0%} (prudente), securite x{SECURITE:g} sur le pire bond en un jour, marge reajustee chaque jour",
                    "par_coin": {}}
    leviers = []
    for c in sorted(coins):
        jours = sorted(set(haut[c]) & set(clot[c]))
        bonds = [haut[c][j] / clot[c][j - 1] - 1.0 for j in jours if j - 1 in clot[c] and clot[c][j - 1] > 0]
        if len(bonds) < 100:
            continue
        pire = float(max(bonds))
        lev = levier_sur(pire)
        leviers.append(lev)
        sortie["par_coin"][c] = {"jours": len(bonds), "pire_bond_en_un_jour_pct": round(pire * 100, 1), "levier_sur": round(lev, 2),
                                 "capital_pour_1_de_notionnel": round(1.0 + 1.0 / lev, 2)}
    if leviers:
        lev = min(leviers)
        capital = 1.0 + 1.0 / lev
        sortie["ensemble"] = {"levier_retenu (le plus prudent des coins)": round(lev, 2), "capital_pour_1_de_notionnel": round(capital, 2),
                              "portage_par_an_sur_le_capital_pct": {"sans levier (capital = 2)": {"52 semaines": round(recent / 2, 1), "historique": round(long / 2, 1)},
                                                                    "avec ce levier": {"52 semaines": round(recent / capital, 1), "historique": round(long / capital, 1)}}}
    return sortie


def mesurer(root: Path, *, ecrire: bool) -> dict:
    sortie = {"A_funding_entre_deux_places": entre_places(root), "B_levier_sur_le_portage": levier_du_portage(root),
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
    for nom in ("A_funding_entre_deux_places", "B_levier_sur_le_portage"):
        for k, v in s[nom].items():
            if isinstance(v, dict) and "detail" in v:
                v = {x: y for x, y in v.items() if x != "detail"} | {"net_par_semaine_bps": [round(b["net_bps"], 1) for b in v["detail"]]}
            print(f"  {nom} | {k} : {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
