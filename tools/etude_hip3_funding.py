r"""ETUDE : ecart de funding entre bourses HIP-3 sur la MEME action (1/12/2026). PAPER, lecture seule.

Piste NEUVE (absente du tableau des pistes du 29/11) : une meme action (AAPL, NVDA, META...) est cotee sur plusieurs
bourses HIP-3 d'Hyperliquid (``xyz:``, ``io:``, ``para:``...), chacune avec son funding. Vendre la jambe au funding haut
et acheter celle au funding bas annule le risque de prix (meme sous-jacent) et encaisse l'ecart de funding.

Donnees : CryptoHFTData (SOURCE EXTERNE, jamais SAFE), prix de marque + funding toutes les ~30 s, lus par le lecteur du
coffre (``cryptohftdata_compacteur.charger``) et reduits a UNE ligne par (contrat, heure) : dernier funding, dernier
prix de marque et d'oracle de l'heure. Cache par jour (reprise), priorite basse, garde memoire.

Regles (fixees AVANT de regarder le test) :
  * decision une fois par jour a 00 h UTC, sur l'ecart moyen de funding des ``L`` derniers jours ; position si l'ecart
    depasse ``seuil`` (sinon rien) ; tenue jusqu'a la decision suivante ;
  * PnL par jambe de notionnel 1 : funding (horaire, somme sur la journee) + effet prix (les deux jambes) - couts ;
  * couts a chaque changement de position : ``cout`` par jambe et par passage (frais + ecart), deux jambes ;
  * decoupage CHRONOLOGIQUE : 50 % apprentissage (choix de L et du seuil), 25 % validation, 25 % TEST touche une fois ;
  * significativite : t de la moyenne journaliere (ecart-type de Newey-West, 5 jours) et nombre de reglages essayes ;
  * capital 100 $ : ordres de 10 $ minimum ; on rapporte le rendement par $ de capital engage (2 jambes = 2 $).
Aucun ordre, aucune cle : les resultats sont des mesures, jamais une promesse.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import cryptohftdata_compacteur as M  # noqa: E402

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "hip3_funding"
MARCHE, TYPE = "hyperliquid_futures", "mark_price"
LONGUEURS = (3, 7, 14)                       # jours d'historique pour la decision
SEUILS_BPS_JOUR = (0.0, 2.0, 5.0, 10.0)      # ecart de funding minimal (points de base par jour)
COUTS = (0.0005, 0.0010, 0.0020)             # par jambe et par passage ; 0,10 % = hypothese centrale prudente


def _memoire_ok(minimum_go: float = 4.0) -> None:
    try:
        import psutil
        while psutil.virtual_memory().available / 1e9 < minimum_go:
            time.sleep(15)
    except ImportError:
        pass


def symboles_hip3(root: Path) -> list[str]:
    cat = json.loads((root / M.BRUT / "CATALOGUE_SYMBOLES.json").read_text(encoding="utf-8"))["marches"]
    return sorted(s for s in cat[MARCHE][TYPE] if ":" in s)


def extraire_jour(root: Path, jour: str, symboles: list[str]) -> pd.DataFrame:
    t = M.charger(root, MARCHE, TYPE, debut=jour, fin=jour, symboles=symboles,
                  colonnes=["symbol", "event_time", "mark_price", "index_price", "funding_rate"])
    if t is None or t.num_rows == 0:
        return pd.DataFrame(columns=["symbol", "heure", "funding", "mark", "index", "n"])
    d = t.to_pandas()
    d["ts"] = M.en_millisecondes(d["event_time"].to_numpy())
    for c, n in (("mark_price", "mark"), ("index_price", "index"), ("funding_rate", "funding")):
        d[n] = pd.to_numeric(d[c], errors="coerce")
    d["heure"] = d["ts"] // 3_600_000
    d = d.sort_values(["symbol", "ts"])
    g = d.groupby(["symbol", "heure"], sort=True)
    return pd.DataFrame({"funding": g["funding"].last(), "mark": g["mark"].last(), "index": g["index"].last(),
                         "n": g.size()}).reset_index()


def extraire(root: Path) -> pd.DataFrame:
    """Une ligne par (contrat HIP-3, heure), tous les jours disponibles ; cache par jour (reprise)."""
    cache = root / SORTIE / "horaire"
    cache.mkdir(parents=True, exist_ok=True)
    symboles = symboles_hip3(root)
    jours = M.jours_disponibles(root, MARCHE, TYPE)
    blocs = []
    for i, jour in enumerate(jours, start=1):
        f = cache / f"{jour}.parquet"
        if not f.is_file():
            _memoire_ok()
            d = extraire_jour(root, jour, symboles)
            d.to_parquet(f, index=False)
            print(f"   extraction {i}/{len(jours)} {jour} : {len(d)} lignes", flush=True)
        blocs.append(pd.read_parquet(f))
    return pd.concat(blocs, ignore_index=True) if blocs else pd.DataFrame()


def paires(h: pd.DataFrame) -> list[tuple[str, str, str]]:
    """(action, contrat A, contrat B) pour chaque action cotee sur au moins deux bourses."""
    par: dict[str, list[str]] = {}
    for s in sorted(h["symbol"].unique()):
        par.setdefault(s.split(":", 1)[1].upper(), []).append(s)
    out = []
    for act, contrats in par.items():
        for i in range(len(contrats)):
            for j in range(i + 1, len(contrats)):
                out.append((act, contrats[i], contrats[j]))
    return out


def journal_paire(h: pd.DataFrame, a: str, b: str) -> pd.DataFrame:
    """Par jour UTC : ecart de funding (somme horaire f_A - f_B) et rendements des deux jambes (heures communes)."""
    pa = h[h["symbol"] == a].set_index("heure")
    pb = h[h["symbol"] == b].set_index("heure")
    commun = pa.join(pb, lsuffix="_a", rsuffix="_b", how="inner").sort_index()
    commun = commun.dropna(subset=["funding_a", "funding_b", "mark_a", "mark_b"])
    if commun.empty:
        return pd.DataFrame()
    commun["jour"] = commun.index // 24
    j = commun.groupby("jour").agg(ecart=("funding_a", "sum"), fb=("funding_b", "sum"), mark_a=("mark_a", "last"),
                                    mark_b=("mark_b", "last"), heures=("funding_a", "size"))
    j["ecart"] = j["ecart"] - j["fb"]
    j = j[j["heures"] >= 20]                                     # jours presque complets seulement
    j["r_a"] = j["mark_a"].pct_change()
    j["r_b"] = j["mark_b"].pct_change()
    return j.drop(columns=["fb"]).dropna()


def simuler(j: pd.DataFrame, longueur: int, seuil_bps: float, cout: float) -> pd.Series:
    """PnL journalier par $ de capital engage (2 jambes de 0,5 $) ; decision sur le passe uniquement."""
    signal = j["ecart"].rolling(longueur, min_periods=longueur).mean().shift(1)     # connu a 00 h du jour
    pos = np.where(signal > seuil_bps / 1e4, 1.0, np.where(signal < -seuil_bps / 1e4, -1.0, 0.0))
    pos = pd.Series(pos, index=j.index)
    # pos = +1 : vendre A, acheter B -> recoit funding_A, paie funding_B, gagne -r_A + r_B
    brut = pos * (j["ecart"] - j["r_a"] + j["r_b"])
    passages = pos.diff().abs().fillna(pos.abs())
    return 0.5 * (brut - passages * 2 * cout)                    # 2 jambes de 0,5 $ par $ de capital


def t_newey_west(x: pd.Series, lags: int = 5) -> float:
    x = x.dropna().to_numpy()
    n = len(x)
    if n < 10:
        return float("nan")
    e = x - x.mean()
    var = (e @ e) / n
    for k in range(1, min(lags, n - 1) + 1):
        var += 2 * (1 - k / (lags + 1)) * (e[k:] @ e[:-k]) / n
    return float(x.mean() / math.sqrt(var / n)) if var > 0 else float("nan")


def etudier(h: pd.DataFrame) -> dict:
    journaux = {f"{a}|{b}": journal_paire(h, a, b) for _act, a, b in paires(h)}
    journaux = {k: v for k, v in journaux.items() if len(v) >= 60}
    jours = sorted(set().union(*[set(v.index) for v in journaux.values()])) if journaux else []
    if not jours:
        return {"verdict": "PAS_DE_DONNEES"}
    c1, c2 = jours[len(jours) // 2], jours[3 * len(jours) // 4]
    resultat = {"paires": len(journaux), "jours": len(jours), "coupures_jour_utc": [int(c1), int(c2)], "reglages": []}
    meilleur = None
    for longueur in LONGUEURS:
        for seuil in SEUILS_BPS_JOUR:
            pnl = pd.concat([simuler(v, longueur, seuil, COUTS[1]) for v in journaux.values()], axis=1).mean(axis=1)
            app = pnl[pnl.index < c1]
            ligne = {"L": longueur, "seuil_bps_jour": seuil, "app_moyenne_bps": round(1e4 * app.mean(), 3),
                     "app_t": round(t_newey_west(app), 2)}
            resultat["reglages"].append(ligne)
            if meilleur is None or ligne["app_t"] > meilleur[0]:
                meilleur = (ligne["app_t"], longueur, seuil)
    _t, longueur, seuil = meilleur
    resultat["choisi_sur_apprentissage"] = {"L": longueur, "seuil_bps_jour": seuil, "reglages_essayes": len(resultat["reglages"])}
    for cout in COUTS:
        pnl = pd.concat([simuler(v, longueur, seuil, cout) for v in journaux.values()], axis=1).mean(axis=1)
        for nom, morceau in (("apprentissage", pnl[pnl.index < c1]), ("validation", pnl[(pnl.index >= c1) & (pnl.index < c2)]),
                             ("TEST", pnl[pnl.index >= c2])):
            resultat.setdefault(f"cout_{cout * 1e4:.0f}bps", {})[nom] = {
                "jours": int(morceau.notna().sum()), "moyenne_bps_jour": round(1e4 * morceau.mean(), 3),
                "annualise_pct": round(100 * 365 * morceau.mean(), 2), "t_newey_west": round(t_newey_west(morceau), 2),
                "jours_gagnants_pct": round(100 * float((morceau > 0).mean()), 1)}
    test = resultat["cout_10bps"]["TEST"]
    resultat["verdict"] = ("PROMETTEUR_A_CONFIRMER" if test["t_newey_west"] >= 3 and test["moyenne_bps_jour"] > 0
                           and resultat["cout_10bps"]["validation"]["moyenne_bps_jour"] > 0 else "PAS_D_AVANTAGE_PROUVE")
    return resultat


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    a = ap.parse_args(argv)
    root = Path(a.root)
    try:
        import psutil
        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:  # noqa: BLE001
        pass
    print("Etude HIP-3 : ecart de funding entre bourses sur la meme action (SOURCE EXTERNE, PAPER).", flush=True)
    h = extraire(root)
    print(f"   {len(h):,} lignes horaires, {h['symbol'].nunique() if len(h) else 0} contrats".replace(",", " "), flush=True)
    r = etudier(h) if len(h) else {"verdict": "PAS_DE_DONNEES"}
    r.update(source="CryptoHFTData (EXTERNE)", genere_ms=int(time.time() * 1000))
    (root / SORTIE).mkdir(parents=True, exist_ok=True)
    (root / SORTIE / "RESULTAT.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(r, ensure_ascii=False, indent=1)[:4000], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
