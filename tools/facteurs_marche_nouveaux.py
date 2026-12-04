r"""Facteurs de marche -- signaux des donnees NOUVELLES (29/11/2026). PAPER, lecture seule, hors famille CopyVault.

Liquidations et contexte des perps (interet ouvert, prime) : ces familles ne commencent qu'en 2026. Elles sont
explorees sur la fenetre ouverte par l'amendement du verrou (jusqu'au 27/08/2026) ; les trois derniers mois restent
fermes. Source historique EXTERNE (IronFlow) : exploration seulement, jamais une preuve. La question posee est celle
de la vague 3 : le signal PREDIT-il le rendement qui suit (IC de rang, placebo du maximum) ?
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from hl_observer.datasets.flux_compresse import ouvrir_lecture

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import facteurs_marche as T  # noqa: E402

from hl_observer.backtesting import facteurs_marche as F  # noqa: E402
from hl_observer.backtesting import facteurs_marche_flux as X  # noqa: E402

FIN_EXPLORATION = int(datetime(2026, 8, 27, tzinfo=UTC).timestamp() // 86_400)      # dernier jour lisible
DEBUT_DONNEES = int(datetime(2026, 4, 1, tzinfo=UTC).timestamp() // 86_400)
HORIZONS = (1, 7)


def _lignes(root: Path, famille: str, motif: str):
    index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    fin_ms = (FIN_EXPLORATION + 1) * F.JOUR_MS
    for s in sorted((x for x in index.get("shards", []) if x.get("famille") == famille and motif in x["shard"]),
                    key=lambda x: x["shard"]):
        if int(s.get("ts_min_ms") or 0) >= fin_ms:               # fichier entierement apres le verrou : jamais ouvert
            continue
        with ouvrir_lecture(root / s["shard"], "rt", encoding="utf-8") as h:
            for ligne in h:
                if ligne.strip():
                    yield json.loads(ligne)


def mesurer(root: Path, *, tirages: int, ecrire: bool) -> dict:
    protocole = F.Protocole()
    panel = T.charger_panel(root, protocole, jusqu_a=FIN_EXPLORATION)          # LE VERROU : rien apres le 27/08/2026
    assert int(panel.jours.max()) <= FIN_EXPLORATION
    eligible = F.univers(panel, protocole)
    longs, courts = X.liquidations_par_jour(_lignes(root, "liquidation", "externe"), panel.jours, panel.coins,
                                            FIN_EXPLORATION)
    oi, prime = X.contexte_par_jour(_lignes(root, "asset_ctx", "externe"), panel.jours, panel.coins, FIN_EXPLORATION)
    scores = X.signaux_nouveaux(panel, longs, courts, oi, prime)
    avant = panel.jours < DEBUT_DONNEES + 8                       # pas de donnees avant avril 2026 (+ 8 jours d'amorce)
    for nom in scores:
        scores[nom] = np.where(avant[:, None], np.nan, scores[nom])
    debut = DEBUT_DONNEES + 8
    coupes = {"debut": debut, "fin_train": (debut + FIN_EXPLORATION) // 2, "fin_valid": FIN_EXPLORATION}
    cellules = []
    for nom in X.SIGNAUX_NOUVEAUX:
        for h in HORIZONS:
            brut = json.dumps({"nouveau": nom, "h": h, "fin": FIN_EXPLORATION, "p": protocole.empreinte()}, sort_keys=True)
            cellules.append({"id": hashlib.sha256(brut.encode()).hexdigest()[:16], "signal": nom, "horizon": h})
    registre = root / T.RAPPORTS / "REGISTRE.ndjson"
    if ecrire:
        with registre.open("a", encoding="utf-8") as fichier:
            fichier.write(json.dumps({
                "evenement": "PRE_ENREGISTREMENT_DONNEES_NOUVELLES", "ts": time.time(),
                "regle": "IC de rang a 1 j et 7 j de 7 signaux (liquidations nettes 1 j et 3 j, liquidations totales, "
                         "variation d'interet ouvert 1 j et 7 j, prime moyenne, variation d'OI x signe du rendement) ; "
                         "fenetre 09/04/2026 -> 27/08/2026 ; PREDICTIF si placebo du maximum <= 0,05, BH, et meme signe "
                         "sur les deux moities ; source externe IronFlow = exploration seulement",
                "cellules": [c["id"] for c in cellules]}, ensure_ascii=False) + chr(10))
    ics = {c["id"]: F.ic_journalier(panel, eligible, scores[c["signal"]], horizon=c["horizon"],
                                    decalage=protocole.decalage_execution_jours) for c in cellules}
    t0 = time.time()
    nul = F.placebo_ic_max(panel, eligible, scores, cellules, coupes, protocole, tirages=tirages)
    verdict = F.juger_ic(ics, cellules, panel.jours, coupes, protocole, placebo=nul)
    couverture = {nom: int(np.isfinite(scores[nom][panel.jours >= debut]).any(axis=1).sum()) for nom in scores}
    verdict.update({"fenetre": [T._jour(debut), T._jour(FIN_EXPLORATION)], "dernier_jour_lu": T._jour(int(panel.jours.max())),
                    "jours_avec_signal": couverture, "source": "EXTERNE IronFlow (exploration seulement)",
                    "placebo": {"tirages": int(nul.size), "t_max_median": float(np.median(nul)),
                                "t_max_q95": float(np.quantile(nul, 0.95)), "secondes": round(time.time() - t0)},
                    "paper_read_only": True, "real_execution": False})
    if ecrire:
        T._ecrire(root / T.RAPPORTS / "NOUVELLES_DONNEES.json", verdict)
        with registre.open("a", encoding="utf-8") as fichier:
            fichier.write(json.dumps({"evenement": "DONNEES_NOUVELLES", "ts": time.time(),
                                      "predictifs": verdict["predictifs"]}) + chr(10))
    return verdict


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--tirages", type=int, default=200)
    ap.add_argument("--sans-ecriture", action="store_true")
    args = ap.parse_args(argv)
    v = mesurer(Path(args.root), tirages=args.tirages, ecrire=not args.sans_ecriture)
    print(json.dumps({"fenetre": v["fenetre"], "jours_avec_signal": v["jours_avec_signal"], "placebo": v["placebo"],
                      "predictifs": v["predictifs"]}, ensure_ascii=False))
    for r in sorted(v["resultats"], key=lambda r: -abs(r["t"]) if r["t"] == r["t"] else 0.0):
        print(f"  {r['signal']:10s} h={r['horizon']} j={r['n_jours']:4d} IC={r['ic_moyen']:+.4f} t={r['t']:+.2f} "
              f"moities {r['ic_train']:+.4f} / {r['ic_valid']:+.4f} p_placebo={r['p_max_placebo']} "
              f"{'PREDICTIF' if r['predictif'] else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
