r"""Pistes sur l'etat du marche : interet ouvert, prime, prix d'impact (29/11/2026). PAPER, lecture seule.

Famille ``asset_ctx`` du coffre, jamais lue par le labo avant l'audit du 29/11.
  NOS RELEVES (du 07/11 au 29/11/2026, toutes les 5 minutes, 242 coins) -- 22 jours : exploratoire, puissance faible
    57   prime extreme (prix du contrat loin de l'oracle) : le prix revient-il ? Achat au prix d'impact vendeur,
         revente au prix d'impact acheteur (prix REELLEMENT executables), 9 bps de frais, funding compte
    114  cout par coin et par heure : demi-ecart entre les deux prix d'impact
    56   interet ouvert en hausse ou en baisse au moment ou un leader agit
  SOURCE EXTERNE (IRONFLOW, d'avril a octobre 2026, horaire) -- rangee a part, jamais une preuve, jamais presentee
  comme un historique enregistre par Alina :
    95   foule et funding : hausse de l'interet ouvert, seule ou jointe au funding, contre le rendement du lendemain
Declare au registre avant mesure ; unite statistique = le jour.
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
import magasin_barres as M  # noqa: E402
from flux_ordres_facteur import ic_et_ecart  # noqa: E402

SORTIE = T.RAPPORTS / "PISTES_ETAT_MARCHE.json"
SORTIE_COUTS = T.RAPPORTS / "COUTS_IMPACT_PAR_COIN.json"
PAS_MIN = 5
PAR_HEURE, PAR_JOUR = 60 // PAS_MIN, 1440 // PAS_MIN
FRAIS_ALLER_RETOUR_BPS = 9.0


def retours_vers_l_oracle(prime: np.ndarray, bid: np.ndarray, ask: np.ndarray, funding_h: np.ndarray, seuil: float, *,
                          tenue: int, calme: int = PAR_HEURE, decalage: int = 0) -> dict[str, np.ndarray]:
    """``[periode, coin]``. Episode = |prime| >= seuil sans aucun extreme dans les ``calme`` periodes precedentes.
    On traite VERS l'oracle : prime negative -> achat a ``ask``, revente ``tenue`` periodes plus tard a ``bid`` ; prime
    positive -> vente a ``bid``, rachat a ``ask``. Net en bps = prix executables - frais - funding paye (taux horaire
    de l'entree, suppose constant). ``decalage`` deplace l'entree sans changer le sens (placebo)."""
    extreme = np.abs(prime) >= seuil                                        # NaN -> False
    avant = np.zeros_like(extreme)
    for k in range(1, calme + 1):
        avant[k:] |= extreme[:-k]
    lignes = []
    n = prime.shape[0]
    for p, c in np.argwhere(extreme & ~avant):
        e, s = p + decalage, p + decalage + tenue
        if e < 0 or s >= n:
            continue
        sens = -1.0 if prime[p, c] > 0 else 1.0
        entree, sortie = (ask[e, c], bid[s, c]) if sens > 0 else (bid[e, c], ask[s, c])
        if not (np.isfinite(entree) and np.isfinite(sortie) and entree > 0 and sortie > 0):
            continue
        brut = sens * (sortie / entree - 1.0) * 1e4
        f = funding_h[e, c]
        paye = sens * (f if np.isfinite(f) else 0.0) * (tenue / PAR_HEURE) * 1e4          # l'acheteur paie un funding positif
        lignes.append((c, e, sens, prime[p, c], brut, brut - FRAIS_ALLER_RETOUR_BPS - paye))
    a = np.array(lignes, dtype=float).reshape(-1, 6)
    return {"coin": a[:, 0].astype(int), "periode": a[:, 1].astype(int), "sens": a[:, 2], "prime": a[:, 3], "brut": a[:, 4], "net": a[:, 5]}


def variation_passee(serie: np.ndarray, indice: np.ndarray, colonne: np.ndarray, recul: int) -> np.ndarray:
    """``serie[indice, colonne] / serie[indice - recul, colonne] - 1`` ; NaN hors bornes ou valeur manquante."""
    ok = (indice - recul >= 0) & (indice < serie.shape[0]) & (colonne >= 0)
    i, c = np.where(ok, indice, 0), np.where(ok, colonne, 0)
    with np.errstate(invalid="ignore", divide="ignore"):
        v = serie[i, c] / serie[np.maximum(i - recul, 0), c] - 1.0
    return np.where(ok, v, np.nan)


def _pivots(d, champs):
    import pandas as pd

    p0, p1 = int(d["periode"].min()), int(d["periode"].max())
    index = pd.RangeIndex(p0, p1 + 1)
    tables = {c: d.pivot(index="periode", columns="coin", values=c).reindex(index) for c in champs}
    coins = list(tables[champs[0]].columns)
    return p0, coins, {c: tables[c].reindex(columns=coins).to_numpy(float) for c in champs}


def _resume(valeurs: np.ndarray, jours: np.ndarray) -> dict:
    return D.par_jour(valeurs, jours)


def nos_releves(root: Path) -> dict:
    import pandas as pd

    d = M.charger_etats(root, "asset_ctx", PAS_MIN)
    d = d[~d["coin"].str.contains(":")]
    p0, coins, m = _pivots(d, ("premium_bps", "impact_bid", "impact_ask", "oi", "funding"))
    prime, bid, ask, oi, fund = m["premium_bps"], m["impact_bid"], m["impact_ask"], m["oi"], m["funding"]
    n = prime.shape[0]
    jour = (np.arange(n) + p0) // PAR_JOUR
    bloc: dict = {"coins": len(coins), "du": T._jour(int(jour[0])), "au": T._jour(int(jour[-1])), "jours": int(np.unique(jour).size)}
    # --- 57 : prime extreme
    p57 = {"part_des_releves_au_dela_de_20_bps": round(float(np.nanmean(np.abs(prime) >= 20)), 4)}
    for seuil in (20.0, 50.0):
        for nom, tenue in (("1 h", PAR_HEURE), ("4 h", 4 * PAR_HEURE)):
            ev = retours_vers_l_oracle(prime, bid, ask, fund, seuil, tenue=tenue)
            pl = retours_vers_l_oracle(prime, bid, ask, fund, seuil, tenue=tenue, decalage=-PAR_JOUR)
            p57[f"|prime| >= {seuil:g} bps, tenue {nom}"] = {
                "coins_distincts": int(np.unique(ev["coin"]).size), "net": _resume(ev["net"], jour[ev["periode"]]),
                "brut executable (avant frais)": _resume(ev["brut"], jour[ev["periode"]]),
                "prime negative (achat)": _resume(np.where(ev["sens"] > 0, ev["net"], np.nan), jour[ev["periode"]]),
                "prime positive (vente)": _resume(np.where(ev["sens"] < 0, ev["net"], np.nan), jour[ev["periode"]]),
                "PLACEBO meme sens la veille": _resume(pl["net"], jour[pl["periode"]])}
    bloc["57_prime_extreme"] = p57
    # --- 114 : cout par coin et par heure (demi-ecart entre prix d'impact)
    with np.errstate(invalid="ignore", divide="ignore"):
        demi = (ask - bid) / (ask + bid) * 1e4
    demi[~(demi >= 0)] = np.nan
    med_coin = np.nanmedian(demi, axis=0)
    heure = ((np.arange(n) + p0) * PAS_MIN // 60) % 24
    par_heure = {int(h): round(float(np.nanmedian(np.nanmedian(demi[heure == h], axis=0))), 2) for h in range(24)}
    gel = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8")).get("demi_ecarts_bps") or {}
    rapport = [med_coin[j] / gel[c] for j, c in enumerate(coins) if c in gel and gel[c] > 0 and np.isfinite(med_coin[j])]
    bloc["114_cout_par_coin_et_par_heure"] = {
        "demi_ecart_d_impact_median_bps": round(float(np.nanmedian(med_coin)), 2),
        "dixieme_le_moins_cher_bps": round(float(np.nanpercentile(med_coin, 10)), 2),
        "dixieme_le_plus_cher_bps": round(float(np.nanpercentile(med_coin, 90)), 2),
        "par_heure_utc_bps": par_heure, "heure_la_moins_chere_utc": min(par_heure, key=par_heure.get),
        "heure_la_plus_chere_utc": max(par_heure, key=par_heure.get),
        "rapport_median_au_demi_ecart_du_meilleur_prix": round(float(np.median(rapport)), 2) if rapport else None,
        "note": "prix d'impact = prix moyen pour une taille de reference d'Hyperliquid, bien plus grande que 20 USDC : borne HAUTE de notre cout"}
    couts = {c: {"demi_ecart_d_impact_median_bps": round(float(med_coin[j]), 2),
                 "par_heure_utc_bps": {int(h): round(float(np.nanmedian(demi[heure == h, j])), 2) for h in range(24) if np.isfinite(demi[heure == h, j]).any()}}
             for j, c in enumerate(coins) if np.isfinite(med_coin[j])}
    # --- 56 : interet ouvert au moment ou un leader agit
    tables = sorted((root / D.CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    t = pd.read_parquet(tables[-1], columns=["coin", "signe", "action", "t_available", "jour", "net_suivre_4h", "net_suivre_24h",
                                             "net_contrer_4h", "net_contrer_24h"])
    rang = {c: j for j, c in enumerate(coins)}
    col = np.array([rang.get(c, -1) for c in t["coin"].to_numpy(str)])
    q = t["t_available"].to_numpy(np.int64) // (PAS_MIN * 60_000) - 1 - p0          # dernier releve COMPLET avant la decision
    d24 = variation_passee(oi, q, col, PAR_JOUR)
    signe, jt = t["signe"].to_numpy(float), t["jour"].to_numpy(np.int64)
    entree = t["action"].isin(["OPEN", "ADD"]).to_numpy()
    S = lambda v, mk: D.par_jour(np.where(mk, t[v].to_numpy(float), np.nan), jt)                               # noqa: E731
    cas = {"interet ouvert en hausse (>= +3 % en 24 h), leader achete": entree & (d24 >= 0.03) & (signe > 0),
           "interet ouvert en hausse, leader vend": entree & (d24 >= 0.03) & (signe < 0),
           "interet ouvert en baisse (<= -3 %), leader achete": entree & (d24 <= -0.03) & (signe > 0),
           "interet ouvert en baisse, leader vend": entree & (d24 <= -0.03) & (signe < 0)}
    bloc["56_interet_ouvert_et_leaders"] = {"decisions_avec_interet_ouvert_connu": int((entree & np.isfinite(d24)).sum()),
                                            **{k: {"suivre 4h": S("net_suivre_4h", mk), "suivre 24h": S("net_suivre_24h", mk),
                                                   "contrer 4h": S("net_contrer_4h", mk)} for k, mk in cas.items()}}
    return {"bloc": bloc, "couts": couts}


def source_externe(root: Path) -> dict:
    x = M.charger_etats(root, "asset_ctx", 60, externes=True)
    x = x[~x["coin"].str.contains(":") & (x["periode"] % 24 == 0)]                  # un releve par jour, a 00 h UTC
    x = x.assign(periode=x["periode"] // 24)
    j0, coins, m = _pivots(x, ("open_interest", "open_interest_usd", "mark"))
    oi, usd, mark = m["open_interest"], m["open_interest_usd"], m["mark"]
    n = oi.shape[0]
    with np.errstate(invalid="ignore", divide="ignore"):
        doi, passe, futur = np.full_like(oi, np.nan), np.full_like(oi, np.nan), np.full_like(oi, np.nan)
        doi[1:], passe[1:] = oi[1:] / oi[:-1] - 1.0, mark[1:] / mark[:-1] - 1.0
        futur[:-1] = mark[1:] / mark[:-1] - 1.0
    fj = T.funding(root)                                                            # funding officiel releve par Alina
    somme, f0 = np.asarray(fj["somme"]), int(fj["jour0"])
    rang_f = {c: i for i, c in enumerate(fj["coins"])}
    f24 = np.full_like(oi, np.nan)
    for j, c in enumerate(coins):
        if c in rang_f:
            jours = np.arange(n) + j0 - 1 - f0                                      # le jour qui se TERMINE a ce releve
            ok = (jours >= 0) & (jours < somme.shape[1])
            f24[ok, j] = somme[rang_f[c], jours[ok]]
    liquide = usd >= 1e6

    def rangs(v):
        out = np.full_like(v, np.nan)
        for i in range(n):
            ok = np.isfinite(v[i])
            if ok.sum() >= 20:
                out[i, ok] = np.argsort(np.argsort(v[i, ok])) / (ok.sum() - 1.0)
        return out

    signaux = {"hausse de l'interet ouvert sur 24 h": np.where(liquide, doi, np.nan),
               "foule : hausse de l'interet ouvert + funding eleve (rangs)": rangs(np.where(liquide, doi, np.nan)) + rangs(np.where(liquide, f24, np.nan)),
               "nouveaux acheteurs : hausse de l'interet ouvert x sens du prix": np.where(liquide, doi * np.sign(passe), np.nan)}
    jours = np.arange(n) + j0
    bloc: dict = {"ORIGINE": "SOURCE EXTERNE IRONFLOW (data_origin EXTERNAL_HISTORICAL) : exploration seulement, jamais une preuve",
                  "coins": len(coins), "du": T._jour(int(jours[0])), "au": T._jour(int(jours[-1])), "jours": int(n),
                  "coins_liquides_mediane": int(np.median(liquide.sum(axis=1)))}
    for nom, s in signaux.items():
        ic, ec = np.full(n, np.nan), np.full(n, np.nan)
        for i in range(n):
            ic[i], ec[i] = ic_et_ecart(s[i], futur[i])
        ok = np.isfinite(ic)
        t_ic = float(ic[ok].mean() / (ic[ok].std(ddof=1) / ok.sum() ** 0.5)) if ok.sum() > 2 else None
        t_ec = float(ec[ok].mean() / (ec[ok].std(ddof=1) / ok.sum() ** 0.5)) if ok.sum() > 2 else None
        bloc[nom] = {"jours": int(ok.sum()), "ic_moyen_avec_le_rendement_du_lendemain": round(float(ic[ok].mean()), 4) if ok.any() else None,
                     "t_ic": None if t_ic is None else round(t_ic, 2),
                     "cinquieme_haut_moins_bas_bps_par_jour": round(float(ec[ok].mean() * 1e4), 1) if ok.any() else None,
                     "t_ecart": None if t_ec is None else round(t_ec, 2)}
    return bloc


def mesurer(root: Path, *, ecrire: bool) -> dict:
    nos = nos_releves(root)
    sortie = {"NOS_RELEVES": nos["bloc"], "95_SOURCE_EXTERNE_foule_et_funding": source_externe(root),
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    if ecrire:
        T._ecrire(root / SORTIE, sortie)
        T._ecrire(root / SORTIE_COUTS, {"source": "asset_ctx, prix d'impact, nos releves", "du": nos["bloc"]["du"], "au": nos["bloc"]["au"],
                                        "coins": nos["couts"], "calcule_a": time.time()})
    return sortie


def _aplatir(prefixe: str, noeud, lignes: list) -> None:
    if isinstance(noeud, dict) and any(isinstance(v, dict) for v in noeud.values()) and "par_heure_utc_bps" not in noeud:
        for k, v in noeud.items():
            _aplatir(f"{prefixe} | {k}", v, lignes)
    else:
        lignes.append(f"  {prefixe} : {noeud}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    lignes: list = []
    _aplatir("", {k: v for k, v in s.items() if isinstance(v, dict)}, lignes)
    print("\n".join(lignes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
