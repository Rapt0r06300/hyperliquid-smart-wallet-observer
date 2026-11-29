r"""Pistes sur les vaults comme placements (29/11/2026). PAPER, lecture seule ; famille CopyVault (depot dans un vault).

Courbes valeur / gain du coffre (``vault_portfolio``, vaults fermes compris), mois de 30 jours, marche avant : chaque
classement ne lit que les mois ecoules. Rendement de Dietz (un depot n'est pas un gain), part du leader de 10 % retiree.
Pistes declarees au registre avant mesure :
  12 afflux de depots : les vaults qui viennent de recevoir beaucoup d'argent font-ils moins bien ensuite ?
  45 arret de perte : un vault a plus de 10 % sous son plus haut continue-t-il de perdre ?
  48 gain concentre : eviter les vaults dont le gain d'un an vient surtout d'un seul mois
  49 tendance a 3 mois, retour a la moyenne a 1 mois
  13 HLP selon l'evolution de sa taille ; 52 HLP apres un mois de perte ou de gros gain ; 14 HLP selon la tension du marche
Unite statistique = le mois ; tout est EXPLORATOIRE (ces courbes ont deja servi a la regle de selection).
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import etude_copiabilite as E  # noqa: E402
import facteurs_marche as T  # noqa: E402
import regle_selection_vaults as R  # noqa: E402

from hl_observer.backtesting import copy_vault_persistence as P  # noqa: E402
from hl_observer.backtesting import facteurs_marche as F  # noqa: E402

SORTIE = R.SORTIE.with_name("PISTES_VAULTS.json")


def comparer_groupes(suivant: np.ndarray, groupe_a: np.ndarray, groupe_b: np.ndarray, minimum: int = 5) -> dict:
    """Moyenne par mois du rendement suivant dans deux groupes de vaults, et t de leur ecart mensuel.
    ``suivant``, ``groupe_a``, ``groupe_b`` : matrices [vaults x mois] (booleens pour les groupes)."""
    lignes = []
    for k in range(suivant.shape[1]):
        ok = np.isfinite(suivant[:, k])
        a, b = suivant[ok & groupe_a[:, k], k], suivant[ok & groupe_b[:, k], k]
        if a.size >= minimum and b.size >= minimum:
            lignes.append((R.net_de_part(a).mean(), R.net_de_part(b).mean(), a.size, b.size))
    if len(lignes) < 8:
        return {"mois": len(lignes)}
    x = np.array(lignes)
    e = x[:, 0] - x[:, 1]
    t = float(e.mean() / (e.std(ddof=1) / e.size ** 0.5)) if e.std(ddof=1) > 0 else None
    return {"mois": int(x.shape[0]), "a_pct": round(float(x[:, 0].mean() * 100), 2), "b_pct": round(float(x[:, 1].mean() * 100), 2),
            "ecart_pct": round(float(e.mean() * 100), 2), "t_ecart": None if t is None else round(t, 2),
            "vaults_a_par_mois": round(float(x[:, 2].mean()), 1), "vaults_b_par_mois": round(float(x[:, 3].mean()), 1)}


def _correlation(x: np.ndarray, y: np.ndarray) -> dict:
    ok = np.isfinite(x) & np.isfinite(y)
    if ok.sum() < 10:
        return {"points": int(ok.sum())}
    r = float(np.corrcoef(x[ok], y[ok])[0, 1])
    n = int(ok.sum())
    return {"points": n, "correlation": round(r, 2), "t": round(r * ((n - 2) / max(1e-12, 1 - r * r)) ** 0.5, 2)}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    shards, _ = E.select_shards(root, {"vault_portfolio": ""})
    curves = E.fusionner_points(list(E.load_snapshots(shards["vault_portfolio"])))
    config = dataclasses.replace(P.PersistenceConfig(), stale_fraction=0.5)
    par_vault = {v: P.period_returns(c, period_days=30, config=config) for v, c in sorted(curves.items())}
    par_vault = {v: r for v, r in par_vault.items() if r}
    periodes = sorted({k for r in par_vault.values() for k in r})
    col = {k: j for j, k in enumerate(periodes)}
    vaults = list(par_vault)
    ret, flux, valeur = (np.full((len(vaults), len(periodes)), np.nan) for _ in range(3))
    for i, v in enumerate(vaults):
        for k, c in par_vault[v].items():
            ret[i, col[k]], flux[i, col[k]], valeur[i, col[k]] = c["ret"], c["flux_ratio"], c["valeur_debut"]
    n_v, n_p = ret.shape
    dec = lambda m, d: np.concatenate([np.full((n_v, d), np.nan), m[:, :-d]], axis=1)       # noqa: E731  (valeur connue d mois avant)
    passe1, flux1 = dec(ret, 1), dec(flux, 1)
    with np.errstate(invalid="ignore"):
        passe3 = (1 + dec(ret, 1)) * (1 + dec(ret, 2)) * (1 + dec(ret, 3)) - 1
        # chute depuis le plus haut, connue au debut du mois (sur les mois connus jusque-la)
        chute = np.full_like(ret, np.nan)
        conc = np.full_like(ret, np.nan)
        for i in range(n_v):
            for k in range(1, n_p):
                h = ret[i, :k]
                h = h[np.isfinite(h)]
                if h.size >= 3:
                    c = np.cumprod(1 + h)
                    chute[i, k] = 1 - c[-1] / c.max()
                h12 = ret[i, max(0, k - 12):k]
                h12 = h12[np.isfinite(h12)]
                if h12.size >= 6 and h12[h12 > 0].sum() > 0:
                    conc[i, k] = h12.max() / h12[h12 > 0].sum()
        tiers_haut = lambda m: m >= np.nanquantile(m, 2 / 3, axis=0)                           # noqa: E731
        tiers_bas = lambda m: m <= np.nanquantile(m, 1 / 3, axis=0)                            # noqa: E731
        pistes = {
            "12_afflux_de_depots": {"a = afflux >= 20 %, b = autres": comparer_groupes(ret, flux1 >= 0.20, (flux1 < 0.20) & np.isfinite(flux1)),
                                    "a = retraits <= -20 %, b = autres": comparer_groupes(ret, flux1 <= -0.20, (flux1 > -0.20) & np.isfinite(flux1))},
            "45_chute_de_10_pct": {"a = a plus de 10 % sous son plus haut, b = les autres": comparer_groupes(ret, chute >= 0.10, chute < 0.10)},
            "48_gain_concentre": {"a = plus de la moitie du gain vient d'un mois, b = les autres": comparer_groupes(ret, conc >= 0.5, conc < 0.5)},
            "49_tendance_et_retour": {"3 mois : a = meilleur tiers, b = pire tiers": comparer_groupes(ret, tiers_haut(passe3), tiers_bas(passe3)),
                                      "1 mois : a = meilleur tiers, b = pire tiers": comparer_groupes(ret, tiers_haut(passe1), tiers_bas(passe1))}}
    sortie = {"vaults": n_v, "mois": n_p, "pistes": pistes, "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    if R.HLP in vaults:
        i = vaults.index(R.HLP)
        r, fl, va = ret[i], flux[i], valeur[i]
        hlp = {"mois_connus": int(np.isfinite(r).sum()),
               "13_rendement_selon_le_flux_du_mois_precedent": _correlation(np.concatenate([[np.nan], fl[:-1]]), r),
               "13_rendement_selon_la_taille_au_debut_du_mois": _correlation(np.log(np.where(va > 0, va, np.nan)), r),
               "52_rendement_selon_celui_du_mois_precedent": _correlation(np.concatenate([[np.nan], r[:-1]]), r)}
        # 14 : tension du marche du mois precedent (funding moyen des 20 coins les plus traites, volatilite de BTC)
        protocole = F.Protocole()
        gel = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE.json").read_text(encoding="utf-8"))
        panel = T.charger_panel(root, protocole, jusqu_a=gel["coupes"]["fin_valid"])               # LE VERROU
        btc = panel.close[:, panel.coins.index("BTC")]
        rbtc = np.concatenate([[np.nan], np.diff(np.log(btc))])
        vol_mois, fund_mois = np.full(n_p, np.nan), np.full(n_p, np.nan)
        liquide = np.argsort(-np.nan_to_num(np.nanmedian(panel.volume_usd, axis=0)))[:20]
        for j, k in enumerate(periodes):
            m = (panel.jours >= k * 30) & (panel.jours < (k + 1) * 30)
            if m.sum() >= 25:
                vol_mois[j] = float(np.nanstd(rbtc[m]))
                fund_mois[j] = float(np.nanmean(panel.funding[m][:, liquide]))
        hlp["14_rendement_selon_la_volatilite_de_btc_du_meme_mois"] = _correlation(vol_mois, r)
        hlp["14_rendement_selon_la_volatilite_de_btc_du_mois_precedent"] = _correlation(np.concatenate([[np.nan], vol_mois[:-1]]), r)
        hlp["14_rendement_selon_le_funding_moyen_du_mois_precedent"] = _correlation(np.concatenate([[np.nan], fund_mois[:-1]]), r)
        sortie["hlp"] = hlp
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print("vaults :", s["vaults"], "| mois :", s["mois"])
    for nom, bloc in s["pistes"].items():
        for cas, x in bloc.items():
            print(f"  {nom:24s} {cas[:62]:62s} a {x.get('a_pct')} % | b {x.get('b_pct')} % | ecart {x.get('ecart_pct')} (t {x.get('t_ecart')}) | {x.get('mois')} mois")
    for nom, x in (s.get("hlp") or {}).items():
        print("  HLP", nom, ":", x)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
