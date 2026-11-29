r"""Que gagne ou perd un ordre PASSIF servi ? (29/11/2026). PAPER, lecture seule, hors famille CopyVault -- a valider.

Idees 78 (toxicite du flux par coin), 111, 112 et « Survie » 11 (fournir de la liquidite au lieu de la prendre).
Donnees : nos transactions de marche (magasin, par coin et par minute, prix moyen paye par les acheteurs agressifs et
recu par les vendeurs agressifs) et bougies 5 min pour le prix d'apres.

L'ordre passif d'en face :
  vend au prix moyen paye par les acheteurs agressifs -> il gagne si le prix est plus BAS ensuite ;
  achete au prix moyen recu par les vendeurs agressifs -> il gagne si le prix est plus HAUT ensuite.
« Marquage » = ce gain en bps, pondere par les dollars traites, au premier prix de cloture 5 min situe au moins 5, 30
et 60 minutes apres la minute. On en retire les 1,5 bps de frais d'un ordre passif.

LIMITE ecrite avant la mesure : c'est le gain du dollar passif MOYEN. Un petit ordre arrive en fin de file est servi
plus souvent quand le prix part contre lui : le chiffre est une borne HAUTE de ce qu'on obtiendrait. S'il est negatif,
l'idee est morte ; s'il est positif, il reste a simuler la file d'attente avant d'y croire.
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
from twap_annonces import prix_a  # noqa: E402

SORTIE = T.RAPPORTS / "MARQUAGE_PASSIF.json"
FRAIS_PASSIF_BPS = 1.5
HORIZONS_MIN = (5, 30, 60)
GROUPES = (("ecart serre (<= 2 bps)", 0.0, 2.0), ("ecart moyen (2 a 10 bps)", 2.0, 10.0), ("ecart large (> 10 bps)", 10.0, 1e9))


def marquage_minute(achat_usd: np.ndarray, achat_qte: np.ndarray, vente_usd: np.ndarray, vente_qte: np.ndarray,
                    prix_apres: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Par minute : (gain en bps du dollar passif moyen, dollars passifs servis). Le vendeur passif a vendu au prix
    moyen des achats agressifs, l'acheteur passif a achete au prix moyen des ventes agressives."""
    with np.errstate(invalid="ignore", divide="ignore"):
        vendeur = (achat_usd / achat_qte / prix_apres - 1.0) * 1e4          # vendu cher, prix plus bas ensuite = gain
        acheteur = (prix_apres / (vente_usd / vente_qte) - 1.0) * 1e4
    pv = np.where(np.isfinite(vendeur), achat_usd, 0.0)
    pa = np.where(np.isfinite(acheteur), vente_usd, 0.0)
    poids = pv + pa
    with np.errstate(invalid="ignore", divide="ignore"):
        m = (np.nan_to_num(vendeur) * pv + np.nan_to_num(acheteur) * pa) / poids
    return np.where(poids > 0, m, np.nan), poids


def moyenne_ponderee_par_jour(valeurs: np.ndarray, poids: np.ndarray, jours: np.ndarray) -> dict:
    """Moyenne ponderee de chaque jour, puis moyenne et t sur les jours."""
    ok = np.isfinite(valeurs) & (poids > 0)
    if ok.sum() < 100:
        return {"minutes": int(ok.sum())}
    u = np.unique(jours[ok])
    m = np.array([np.average(valeurs[ok & (jours == j)], weights=poids[ok & (jours == j)]) for j in u])
    t = float(m.mean() / (m.std(ddof=1) / m.size ** 0.5)) if m.size > 2 and m.std(ddof=1) > 0 else None
    return {"minutes": int(ok.sum()), "jours": int(u.size), "dollars_passifs_millions": round(float(poids[ok].sum() / 1e6), 1),
            "marquage_bps": round(float(m.mean()), 2), "net_du_frais_passif_bps": round(float(m.mean() - FRAIS_PASSIF_BPS), 2),
            "t_du_net": None if t is None else round(float((m.mean() - FRAIS_PASSIF_BPS) / (m.std(ddof=1) / m.size ** 0.5)), 2)}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    d = M.charger_flux(root, pas_minutes=1)
    d = d[np.isfinite(d["achat_qte"]) & np.isfinite(d["vente_qte"])]
    if d.empty:
        raise SystemExit("le magasin de flux n'a pas encore les quantites : lancer tools/magasin_barres.py")
    b5 = D.bougies_5m(root)
    couts_f = root / T.RAPPORTS / "COUTS_IMPACT_PAR_COIN.json"
    couts = {c: v["demi_ecart_d_impact_median_bps"] for c, v in json.loads(couts_f.read_text(encoding="utf-8"))["coins"].items()} if couts_f.is_file() else {}
    coin = d["coin"].to_numpy(str)
    minute = d["pas"].to_numpy(np.int64)
    au, aq, vu, vq = (d[k].to_numpy(float) for k in ("achat_usd", "achat_qte", "vente_usd", "vente_qte"))
    jours = minute // 1440
    marques = {h: np.full(len(d), np.nan) for h in HORIZONS_MIN}
    poids = np.zeros(len(d))
    ecart = np.array([couts.get(c, np.nan) for c in coin])
    for c in np.unique(coin):
        if c not in b5:
            continue
        m = coin == c
        clot, px = b5[c]
        for h in HORIZONS_MIN:
            apres = prix_a(clot, px, (minute[m] + 1 + h) * 60_000)
            marques[h][m], w = marquage_minute(au[m], aq[m], vu[m], vq[m], apres)
            if h == HORIZONS_MIN[0]:
                poids[m] = w
    sortie: dict = {"coins": int(np.unique(coin).size), "du": T._jour(int(jours.min())), "au": T._jour(int(jours.max())),
                    "frais_passif_bps": FRAIS_PASSIF_BPS, "groupes": {}, "par_coin": {},
                    "limite": "gain du dollar passif MOYEN : borne haute pour un petit ordre en fin de file",
                    "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    for nom, bas, haut in GROUPES:
        g = (ecart > bas) & (ecart <= haut) if bas > 0 else (ecart <= haut)
        sortie["groupes"][nom] = {"coins": int(np.unique(coin[g]).size),
                                  **{f"{h} min": moyenne_ponderee_par_jour(marques[h][g], poids[g], jours[g]) for h in HORIZONS_MIN}}
    sortie["groupes"]["tous les coins"] = {f"{h} min": moyenne_ponderee_par_jour(marques[h], poids, jours) for h in HORIZONS_MIN}
    for c in np.unique(coin):
        m = coin == c
        r = moyenne_ponderee_par_jour(marques[30][m], poids[m], jours[m])
        if r.get("jours", 0) >= 10:
            sortie["par_coin"][c] = {"demi_ecart_d_impact_bps": None if not np.isfinite(ecart[m][0]) else float(ecart[m][0]), **r}
    if ecrire:
        T._ecrire(root / SORTIE, sortie)
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k not in ("groupes", "par_coin")}, ensure_ascii=False))
    for nom, g in s["groupes"].items():
        for h in HORIZONS_MIN:
            print(f"  {nom} ({g.get('coins', '')} coins) | {h} min : {g[f'{h} min']}")
    tri = sorted(s["par_coin"].items(), key=lambda kv: -(kv[1].get("net_du_frais_passif_bps") or -1e9))
    print("  10 meilleurs coins a 30 min :", [(c, v["net_du_frais_passif_bps"], v["t_du_net"]) for c, v in tri[:10]])
    print("  10 pires :", [(c, v["net_du_frais_passif_bps"], v["t_du_net"]) for c, v in tri[-10:]])
    print("  coins au net positif avec t >= 3 :", sum(1 for _, v in tri if (v.get("t_du_net") or 0) >= 3), "sur", len(tri))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
