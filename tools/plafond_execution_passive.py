r"""Plafond de l'execution PASSIVE pour la copie (Labo 25, 30/11/2026). PAPER, lecture seule.

QUESTION. Le moteur ne connait qu'un ordre agressif (cout aller-retour = 2 x (4,5 bps + demi-ecart + 1 bps de
glissement)). Faut-il lui ajouter un modele d'execution passive ? Avant de construire ce modele (file d'attente,
selection adverse), on mesure son PLAFOND : on retire TOUT le cout agressif et on ne paie que les frais d'un ordre
passif (1,5 bps par cote), comme si chaque ordre passif etait servi au prix d'entree, sans selection adverse ni
ordre manque. Le funding porte reste compte.

REGLE DECLAREE AVANT LA MESURE. Unite = le jour (moyenne des decisions du jour), t sur les jours. Si le plafond est
<= 0 ou t < 3 a TOUS les horizons, aucune execution passive ne rend la copie rentable : le modele passif n'est pas
construit dans le moteur (piste close). Sinon, il faut simuler la file d'attente avant d'y croire.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import index_tables_moteur as I  # noqa: E402

RAPPORTS = Path("runtime/reports/copy_vault_quant_lab/facteurs_marche")
SORTIE = RAPPORTS / "PLAFOND_EXECUTION_PASSIVE.json"
FRAIS_PASSIF_BPS = 1.5
HORIZONS_H = (4, 12, 24, 48)


def plafond(net: np.ndarray, cout: np.ndarray) -> np.ndarray:
    """Net d'une copie si l'entree et la sortie etaient passives et toujours servies : on rend le cout agressif."""
    return net + cout - 2.0 * FRAIS_PASSIF_BPS


def par_jour(valeurs: np.ndarray, jours: np.ndarray) -> dict:
    ok = np.isfinite(valeurs)
    if ok.sum() < 30:
        return {"decisions": int(ok.sum())}
    s = pd.Series(valeurs[ok]).groupby(jours[ok]).mean()
    m = s.to_numpy()
    t = float(m.mean() / (m.std(ddof=1) / np.sqrt(m.size))) if m.size > 2 and m.std(ddof=1) > 0 else None
    return {"decisions": int(ok.sum()), "jours": int(m.size), "moyenne_bps": round(float(m.mean()), 2),
            "t": round(t, 2) if t is not None else None}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    table_chemin = I.table_courante(root)
    if table_chemin is None:
        raise SystemExit("aucune table du moteur : rien n'est mesure")
    colonnes = ["jour", "cout_bps", "observe_en_direct"] + [f"net_suivre_{h}h" for h in HORIZONS_H]
    if ecrire:
        with (root / RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h:
            h.write(json.dumps({"evenement": "PRE_ENREGISTREMENT", "ts": time.time(), "etude": "plafond_execution_passive",
                                "table": table_chemin.name, "regle": "plafond <= 0 ou t < 3 a tous les horizons -> "
                                "pas de modele passif dans le moteur", "unite": "jour"}, ensure_ascii=False) + "\n")
    t = pd.read_parquet(table_chemin, columns=colonnes)
    jours = t["jour"].to_numpy(dtype=np.int64)
    cout = t["cout_bps"].to_numpy(dtype=float)
    direct = t["observe_en_direct"].to_numpy(dtype=bool)
    resultat: dict = {"table": table_chemin.name, "decisions": len(t), "cout_agressif_median_bps": round(float(np.median(cout)), 2),
                      "frais_passif_par_cote_bps": FRAIS_PASSIF_BPS, "horizons": {}}
    for h in HORIZONS_H:
        net = t[f"net_suivre_{h}h"].to_numpy(dtype=float)
        p = plafond(net, cout)
        resultat["horizons"][f"{h}h"] = {"agressif_actuel": par_jour(net, jours), "plafond_passif": par_jour(p, jours),
                                         "plafond_passif_directes": par_jour(np.where(direct, p, np.nan), jours)}
    lignes = [v["plafond_passif"] for v in resultat["horizons"].values()]
    passe = any((x.get("moyenne_bps") or 0) > 0 and (x.get("t") or 0) >= 3 for x in lignes)
    resultat["verdict"] = ("PLAFOND_POSITIF_A_SIMULER" if passe else
                           "CLOS : meme servie sans selection adverse, l'execution passive ne rend pas la copie rentable")
    if ecrire:
        (root / SORTIE).write_text(json.dumps(resultat, ensure_ascii=False, indent=1), encoding="utf-8")
    return resultat


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Plafond de l'execution passive pour la copie (lecture seule).")
    p.add_argument("--root", default=str(ROOT))
    p.add_argument("--sans-ecrire", action="store_true")
    a = p.parse_args(argv)
    r = mesurer(Path(a.root), ecrire=not a.sans_ecrire)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
