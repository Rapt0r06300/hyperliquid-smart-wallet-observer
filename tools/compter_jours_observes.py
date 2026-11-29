r"""Compte LEGER des journees observees en direct (29/11/2026). PAPER, lecture seule du coffre certifie.

POURQUOI. L'ecran de suivi affiche « 19/30 jours » : c'est la photo du dernier calcul de l'etude « ouvertures », qui
charge 44,6 millions de fills d'un coup (pres de 9 Go) et ne peut plus tourner a cote des collecteurs. Ce compte lit
les memes fills UN FICHIER A LA FOIS (un seul en memoire) et ne retient que les jours : il dit ou en est la collecte,
il ne remplace PAS le verdict statistique de l'etude.

Definition (celle de l'etude) : ouverture AGRESSIVE (``dir`` commencant par « Open », ordre preneur) dont le fill a
ete observe au plus 5 minutes apres son execution. Un jour compte des qu'il en contient une.
"""
from __future__ import annotations

import argparse
import gc
import json
import sys
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "copiabilite" / "JOURS_OBSERVES_EN_DIRECT.json"
DELAI_DIRECT_MS = 5 * 60_000
JOUR_MS = 86_400_000


def compter(cadres: Iterable[pd.DataFrame]) -> dict[str, dict[int, int]]:
    """Par jour UTC : nombre de fills observes en direct, et d'ouvertures agressives observees en direct."""
    fills: dict[int, int] = {}
    ouvertures: dict[int, int] = {}
    for f in cadres:
        if not len(f):
            continue
        t, obs = f["time"].to_numpy(dtype=np.int64), f["obs"].to_numpy(dtype=np.int64)
        direct = (obs > 0) & (obs >= t) & (obs - t <= DELAI_DIRECT_MS)
        sens = f["dir"].astype(str).str.startswith("Open").to_numpy(dtype=bool)
        preneur = pd.to_numeric(f["crossed"], errors="coerce").fillna(0.0).to_numpy(dtype=float) > 0.5
        for masque, cible in ((direct, fills), (direct & sens & preneur, ouvertures)):
            if masque.any():
                jours, nombres = np.unique(t[masque] // JOUR_MS, return_counts=True)
                for jour, nombre in zip(jours.tolist(), nombres.tolist()):
                    cible[jour] = cible.get(jour, 0) + nombre
    return {"fills": fills, "ouvertures": ouvertures}


def _cadres_du_coffre(root: Path, memoire_min_go: float, etat: dict[str, Any]):
    import psutil

    import etude_copiabilite as E

    shards, _ = E.select_shards(root, {"fills_forward": "vault_fills"})
    etat["fichiers"] = len(shards["fills_forward"])
    for s in shards["fills_forward"]:
        if psutil.virtual_memory().available < memoire_min_go * 1e9:
            etat["interrompu"] = "memoire libre insuffisante : les collecteurs passent avant"
            return
        chemin, _lignes, _rejets = E._parse_fills_shard((s["path"], s["sha256"], str(root / E.CACHE_DIR), None))
        cadre = pd.read_pickle(chemin)
        etat["lus"] = etat.get("lus", 0) + 1
        yield cadre
        del cadre
        gc.collect()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--memoire-min-go", type=float, default=2.0)
    ap.add_argument("--sans-ecriture", action="store_true")
    args = ap.parse_args(argv)
    root, debut, etat = Path(args.root), time.time(), {}
    comptes = compter(_cadres_du_coffre(root, args.memoire_min_go, etat))
    jours = sorted(comptes["ouvertures"])
    resultat = {
        "schema": "hypersmart.jours_observes_en_direct.v1", "calcule_a_utc": datetime.now(UTC).isoformat(),
        "complet": "interrompu" not in etat, **etat, "secondes": round(time.time() - debut),
        "jours_ouvertures_agressives": len(jours), "jours_fills": len(comptes["fills"]),
        "premier_jour": jours[0] if jours else None, "dernier_jour": jours[-1] if jours else None,
        "ouvertures_par_jour": {str(j): comptes["ouvertures"][j] for j in jours},
        "definition": "ouverture agressive observee au plus 5 minutes apres son execution ; un jour compte des qu'il "
                      "en contient une ; le jour en cours est partiel",
        "portee": "etat de la collecte seulement ; ne remplace pas le verdict de l'etude « ouvertures »",
        "paper_read_only": True, "real_execution": False}
    print(json.dumps({k: v for k, v in resultat.items() if k != "ouvertures_par_jour"}, ensure_ascii=False))
    if not args.sans_ecriture and resultat["complet"]:
        cible = root / SORTIE
        cible.parent.mkdir(parents=True, exist_ok=True)
        tmp = cible.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(resultat, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(cible)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
