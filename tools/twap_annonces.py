r"""TWAP annonces sur Hyperliquid : les suivre, ou leur faire face ? (29/11/2026). PAPER, lecture seule.

Un TWAP publie des son depart le coin, le sens, la taille totale et la duree. Barone et Lillo (2026, 465 000 TWAP) :
ils laissent peu d'impact permanent et attirent la liquidite. Deux questions, mesurees sur l'historique collecte par
``tools/collecter_twap.py`` et les bougies de 5 minutes du coffre :
  SUIVRE     : entrer dans le sens du TWAP a son depart et sortir a sa fin -- le prix derive-t-il dans son sens ?
  FAIRE FACE : vendre a un TWAP acheteur pendant qu'il s'execute (prix moyen de la periode) et racheter une heure
               apres sa fin -- le prix revient-il ?
Mouvements BRUTS, en points de base. Unite statistique = le jour (moyenne par adresse et par jour d'abord, pour qu'une
adresse tres active ne pese pas plus qu'une autre). Regles declarees au registre avant mesure.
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

import collecter_twap as C  # noqa: E402
import decroissance_avantage_leader as D  # noqa: E402

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "copiabilite" / "TWAP_ANNONCES.json"
MINUTES_MIN, NOTIONNEL_MIN_USD = 15, 5_000.0


def prix_a(clotures: np.ndarray, prix: np.ndarray, t_ms: np.ndarray) -> np.ndarray:
    """Prix de la premiere bougie de 5 min qui se termine a ``t_ms`` ou apres ; NaN si elle manque (trou)."""
    i = np.searchsorted(clotures, t_ms, "left")
    ok = i < clotures.size
    i = np.minimum(i, clotures.size - 1)
    ok &= clotures[i] - t_ms <= D.PAS_MS
    return np.where(ok, prix[i], np.nan)


def mesurer_twap(clotures: np.ndarray, prix: np.ndarray, debut_ms: np.ndarray, fin_ms: np.ndarray, sens: np.ndarray) -> dict[str, np.ndarray]:
    p_avant, p0, p1 = prix_a(clotures, prix, debut_ms - 15 * 60_000), prix_a(clotures, prix, debut_ms), prix_a(clotures, prix, fin_ms)
    sortie = {"avant_15": sens * (p0 / p_avant - 1.0) * 1e4, "pendant": sens * (p1 / p0 - 1.0) * 1e4}
    for h in (30, 60, 240):
        sortie[f"apres_{h}"] = sens * (prix_a(clotures, prix, fin_ms + h * 60_000) / p1 - 1.0) * 1e4
    moyen = np.full(debut_ms.size, np.nan)
    for k in range(debut_ms.size):
        a, b = np.searchsorted(clotures, debut_ms[k], "left"), np.searchsorted(clotures, fin_ms[k], "right")
        if b - a >= 3:
            moyen[k] = prix[a:b].mean()
    sortie["faire_face_60"] = -sens * (prix_a(clotures, prix, fin_ms + 60 * 60_000) / moyen - 1.0) * 1e4
    return sortie


def par_adresse_et_jour(valeurs: np.ndarray, adresses: np.ndarray, jours: np.ndarray) -> dict:
    """Moyenne par (adresse, jour), puis par jour, puis t sur les jours."""
    import pandas as pd

    ok = np.isfinite(valeurs)
    if ok.sum() < 30:
        return {"twap": int(ok.sum())}
    d = pd.DataFrame({"v": valeurs[ok], "a": adresses[ok], "j": jours[ok]})
    m = d.groupby(["j", "a"])["v"].mean().groupby("j").mean().to_numpy()
    t = float(m.mean() / (m.std(ddof=1) / m.size ** 0.5)) if m.size > 2 and m.std(ddof=1) > 0 else None
    return {"twap": int(ok.sum()), "adresses": int(d["a"].nunique()), "jours": int(m.size), "moyenne_bps": round(float(m.mean()), 2),
            "mediane_bps": round(float(np.median(valeurs[ok])), 2), "t_par_jour": None if t is None else round(t, 2)}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    lignes = [json.loads(x) for x in (root / C.ARCHIVE).read_text(encoding="utf-8").splitlines() if x.strip()]
    t = pd.DataFrame(lignes)
    total = len(t)
    t = t[(t["statut"] == "finished") & ~t["coin"].str.contains(":") & (t["minutes"] >= MINUTES_MIN)
          & (t["notionnel_execute"] >= NOTIONNEL_MIN_USD)].reset_index(drop=True)
    bougies = D.bougies_5m(root)
    cols = ("avant_15", "pendant", "apres_30", "apres_60", "apres_240", "faire_face_60")
    m = {k: np.full(len(t), np.nan) for k in cols}
    for coin, idx in t.groupby("coin").indices.items():
        if coin not in bougies:
            continue
        g = t.iloc[idx]
        debut = g["debut_ms"].to_numpy(np.int64)
        r = mesurer_twap(*bougies[coin], debut, debut + g["minutes"].to_numpy(np.int64) * 60_000, g["sens"].to_numpy(float))
        for k in cols:
            m[k][idx] = r[k]
    adresses, jours = t["user"].to_numpy(str), (t["debut_ms"].to_numpy(np.int64) // 86_400_000)
    couvert = np.isfinite(m["pendant"])
    gros = (t["notionnel_execute"] >= 50_000).to_numpy()
    long_ = (t["minutes"] >= 60).to_numpy()
    sortie = {"twap_collectes": int(total), "twap_retenus": int(len(t)), "twap_couverts_par_les_bougies": int(couvert.sum()),
              "adresses": int(pd.Series(adresses[couvert]).nunique()),
              "regle": f"termines, coins sans espace de noms, >= {MINUTES_MIN} min, >= {NOTIONNEL_MIN_USD:.0f} USD executes",
              "groupes": {nom: {k: par_adresse_et_jour(np.where(masque, m[k], np.nan), adresses, jours) for k in cols}
                          for nom, masque in (("tous", np.ones(len(t), dtype=bool)), ("au moins 50 000 USD", gros), ("au moins 60 minutes", long_))},
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k != "groupes"}, ensure_ascii=False))
    for nom, g in s["groupes"].items():
        for k, x in g.items():
            print(f"  {nom:22s} {k:14s} {x.get('moyenne_bps')} bps (t {x.get('t_par_jour')}) | mediane {x.get('mediane_bps')} | {x.get('twap')} TWAP, {x.get('adresses')} adresses, {x.get('jours')} j")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
