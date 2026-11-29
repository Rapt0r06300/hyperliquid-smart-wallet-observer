r"""Le signal « volatilite / forte hausse » comme FILTRE de la copie (29/11/2026). PAPER, lecture seule ; CopyVault.

Constat de la vague 3 : les coins les plus agites (volatilite 30 j, plus forte hausse 30 j) font MOINS bien ensuite
(t = -8). Hypothese : une decision de leader qui va dans ce sens (acheter un coin calme, vendre un coin agite) se copie
mieux qu'une decision qui va contre (acheter un coin agite, vendre un coin calme).

Lecture seule de la table de decisions deja calculee par le moteur de copie (aucun recalcul, le moteur n'est pas
modifie) ; le rang du coin est celui de la VEILLE de la decision. Unite statistique = le jour.

Exception declaree au registre : les rangs de volatilite sont calcules sur des dates posterieures au verrou des facteurs
(la copie n'a de donnees qu'a ces dates). Aucun rendement de portefeuille de facteurs n'y est calcule.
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

from hl_observer.backtesting import facteurs_marche as F  # noqa: E402

CACHE = Path("runtime") / "research_lab" / "data" / "decouverte_cache"
SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "copiabilite" / "FILTRE_COPIE_VOLATILITE.json"
SIGNAUX = ("vol_30", "max_30")
HORIZONS_H = (4, 12, 24, 48)


def centiles(score: np.ndarray, eligible: np.ndarray) -> np.ndarray:
    """Rang de chaque coin parmi les eligibles du jour, entre 0 (le plus calme) et 1 ; NaN hors univers."""
    sortie = np.full(score.shape, np.nan)
    for d in range(score.shape[0]):
        idx = np.flatnonzero(eligible[d] & np.isfinite(score[d]))
        if idx.size >= 10:
            sortie[d, idx] = np.argsort(np.argsort(score[d, idx], kind="stable"), kind="stable") / (idx.size - 1)
    return sortie


def comparer(net: np.ndarray, aligne: np.ndarray, connu: np.ndarray, jours: np.ndarray) -> dict:
    """Net moyen des decisions alignees et opposees, par jour, et t de leur ECART journalier."""
    ok = connu & np.isfinite(net)
    lignes = []
    for d in np.unique(jours[ok]):
        a, o = net[ok & aligne & (jours == d)], net[ok & ~aligne & (jours == d)]
        if a.size >= 5 and o.size >= 5:
            lignes.append((a.mean(), o.mean()))
    if len(lignes) < 10:
        return {"jours": len(lignes), "decisions": int(ok.sum())}
    x = np.array(lignes)
    ecart = x[:, 0] - x[:, 1]

    def t(v):
        return round(float(v.mean() / (v.std(ddof=1) / v.size ** 0.5)), 2) if v.std(ddof=1) > 0 else None

    return {"jours": int(x.shape[0]), "decisions": int(ok.sum()), "part_alignee": round(float(aligne[ok].mean()), 2),
            "aligne_bps": round(float(x[:, 0].mean()), 1), "t_aligne": t(x[:, 0]),
            "oppose_bps": round(float(x[:, 1].mean()), 1), "ecart_bps": round(float(ecart.mean()), 1), "t_ecart": t(ecart)}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    tables = sorted((root / CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    if not tables:
        raise SystemExit("aucune table de decisions en cache : rien n'est mesure")
    table = pd.read_parquet(tables[-1], columns=["coin", "signe", "action", "jour"] + [f"net_suivre_{h}h" for h in HORIZONS_H])
    protocole = F.Protocole()
    panel = T.charger_panel(root, protocole, jusqu_a=None)       # exception declaree : rangs seulement, aucun rendement de facteur
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    rang_coin = {c: i for i, c in enumerate(panel.coins)}
    j0 = int(panel.jours[0])
    veille = table["jour"].to_numpy(np.int64) - 1 - j0
    col = table["coin"].map(rang_coin).to_numpy(dtype=float)
    dans = np.isfinite(col) & (veille >= 0) & (veille < panel.jours.size)
    jours, signe = table["jour"].to_numpy(np.int64), table["signe"].to_numpy(float)
    entrees = table["action"].isin(["OPEN", "ADD"]).to_numpy()
    sortie = {"table": tables[-1].name, "decisions": int(len(table)), "signaux": {}, "paper_read_only": True,
              "real_execution": False, "calcule_a": time.time(),
              "regle": "aligne = achat d'un coin de la moitie calme OU vente d'un coin de la moitie agitee (rang de la veille)"}
    for s in SIGNAUX:
        pct = centiles(scores[s], eligible)
        rang = np.full(len(table), np.nan)
        rang[dans] = pct[veille[dans], col[dans].astype(np.int64)]
        connu = np.isfinite(rang)
        aligne = ((signe > 0) & (rang < 0.5)) | ((signe < 0) & (rang >= 0.5))
        bloc = {"decisions_dans_l_univers": int(connu.sum()), "toutes": {}, "ouvertures_et_renforts": {}}
        for h in HORIZONS_H:
            net = table[f"net_suivre_{h}h"].to_numpy(float)
            bloc["toutes"][f"{h}h"] = comparer(net, aligne, connu, jours)
            bloc["ouvertures_et_renforts"][f"{h}h"] = comparer(net, aligne, connu & entrees, jours)
        sortie["signaux"][s] = bloc
    if ecrire:
        cible = root / SORTIE
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    for nom, bloc in s["signaux"].items():
        print(nom, "| decisions dans l'univers :", bloc["decisions_dans_l_univers"])
        for groupe in ("toutes", "ouvertures_et_renforts"):
            for h, x in bloc[groupe].items():
                print(f"  {groupe:24s} {h:>3s} : aligne {x.get('aligne_bps')} (t {x.get('t_aligne')}) | oppose {x.get('oppose_bps')} | "
                      f"ecart {x.get('ecart_bps')} (t {x.get('t_ecart')}) | {x.get('jours')} j, {x.get('decisions')} decisions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
