r"""Les pires journees CONNUES de chaque piste du compte PAPER, avant son gel (« Survie » 16, 30/11/2026). Lecture seule.

Mesure de risque, jamais de selection : rien n'est choisi ni regle ici. Sortie : ``PIRES_JOURNEES_DES_PISTES.json``,
relue chaque jour par le compte PAPER unique qui rejoue ces journees sur la repartition d'aujourd'hui.

  hlp                    -- courbe publiee du vault HLP (nos releves) : rendement de Dietz entre deux points distants
                            de 0,5 a 1,5 jour (un depot n'est pas un gain) ;
  portage_couvert        -- FUNDING SEUL des coins geles (jambe courte payee ou payante), capital = deux fois le
                            notionnel ; l'ecart de prix entre comptant et contrat n'est PAS mesure ici (dit tel quel) ;
  surprise_de_volume_4h  -- simulation de la cellule gelee sur la seule periode de SELECTION (avant le verrou du
                            25/02/2026) : la fenetre deja regardee une fois n'est pas relue.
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

import compte_paper_unique as CU  # noqa: E402
import facteurs_marche as T  # noqa: E402
import portage_couvert_suivi as PC  # noqa: E402
import regle_selection_vaults as V  # noqa: E402

N = 2
JOUR_MS = 86_400_000


def pires(valeurs: list[float], n: int = N) -> list[float]:
    return [round(float(x), 4) for x in sorted(v for v in valeurs if np.isfinite(v))[:n]]


def ecart_type(valeurs: list[float]) -> float | None:
    v = np.array([x for x in valeurs if np.isfinite(x)])
    return round(float(v.std(ddof=1)), 4) if v.size >= 5 else None


def journees_de_dietz(courbe, avant_ms: int) -> list[float]:
    """Rendements (%) entre points consecutifs distants de 0,5 a 1,5 jour, tous anterieurs a ``avant_ms``."""
    pts = [(int(t), v, g) for t, v, g in courbe if v is not None and g is not None and int(t) <= avant_ms]
    sortie = []
    for (t0, v0, g0), (t1, v1, g1) in zip(pts, pts[1:]):
        if not 0.5 * JOUR_MS <= t1 - t0 <= 1.5 * JOUR_MS:
            continue
        gain = g1 - g0
        capital = v0 + 0.5 * (v1 - v0 - gain)
        if v0 > 0 and capital > 0:
            sortie.append(gain / capital * 100)
    return sortie


def hlp(root: Path, avant_ms: int) -> dict:
    import etude_copiabilite as E

    from hl_observer.collection.vault_portfolio_history import fusionner_points

    shards, _ = E.select_shards(root, {"vault_portfolio": ""})
    lignes = [r for r in E.load_snapshots(shards["vault_portfolio"]) if str(r.get("vault") or "").strip().lower() == V.HLP]
    j = journees_de_dietz(fusionner_points(lignes).get(V.HLP, ()), avant_ms)
    return {"journees": len(j), "pires_pct": pires(j), "ecart_type_pct": ecart_type(j)}


def portage(root: Path, coins: list[str], avant_jour: int) -> dict:
    f = T.funding(root)
    idx = [f["coins"].index(c) for c in coins if c in f["coins"]]
    if not idx:
        return {"journees": 0, "pires_pct": []}
    somme, heures = f["somme"][:, idx], f["heures"][:, idx]
    jours = np.arange(somme.shape[0]) + int(f["jour0"])
    complet = (heures >= 24).all(axis=1) & (jours < avant_jour)
    jour_pct = somme[complet].mean(axis=1) * 100 / 2                    # capital immobilise = deux fois le notionnel
    return {"journees": int(jour_pct.size), "pires_pct": pires(jour_pct.tolist()), "ecart_type_pct": ecart_type(jour_pct.tolist()),
            "limite": "funding seul : l'ecart de prix entre comptant et contrat n'est pas mesure"}


def volume_4h(root: Path) -> dict:
    import facteurs_marche_4h as Q

    from hl_observer.backtesting import facteurs_marche as F

    gel = json.loads((root / T.RAPPORTS / "ECHELLE_4H_GEL.json").read_text(encoding="utf-8"))
    c = gel["cellule"]
    gel_v8 = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8"))
    verrou = (int(gel_v8["coupes"]["fin_valid"]) + 1) * Q.PAR_JOUR - 1
    panel = F.construire_panel(Q.bougies_4h(root), T.funding(root), protocole=Q.PROTOCOLE, pas_ms=Q.PAS_MS)
    net = F.simuler(panel, F.rendements(panel), F.univers(panel, Q.PROTOCOLE), Q.signaux_4h(panel)[c["signal"]], sens=c["sens"],
                    rebalancement=c["rebalancement"], protocole=Q.PROTOCOLE,
                    cout_par_coin=T.cout_par_coin(gel_v8, panel.coins, Q.PROTOCOLE), large=True)["net"]
    m = (panel.jours <= verrou) & np.isfinite(net)
    jour = panel.jours[m] // Q.PAR_JOUR
    par_jour = np.bincount(jour - jour.min(), weights=net[m]) if jour.size else np.array([])
    vus = np.bincount(jour - jour.min()) if jour.size else np.array([])
    j = (par_jour[vus == Q.PAR_JOUR] * 100).tolist()
    return {"journees": len(j), "pires_pct": pires(j), "ecart_type_pct": ecart_type(j),
            "periode": "selection seulement (avant le verrou du 25/02/2026)"}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import psutil

    if psutil.virtual_memory().available / 1e9 < 3.0:
        raise SystemExit("moins de 3 Go libres : reporte (les collecteurs passent avant)")
    gel = json.loads((root / CU.GEL).read_text(encoding="utf-8"))
    avant_ms = int(float(gel["gele_a"]) * 1000)
    pc_gel = json.loads((root / PC.GEL).read_text(encoding="utf-8"))
    coins = list((json.loads((root / PC.SUIVI).read_text(encoding="utf-8")).get("positions") or {}).keys()) or list(pc_gel["candidats"])[:3]
    detail = {"hlp": hlp(root, avant_ms), "portage_couvert": portage(root, coins, avant_ms // JOUR_MS)}
    try:
        detail["surprise_de_volume_4h"] = volume_4h(root)
    except (OSError, KeyError, ValueError) as exc:
        detail["surprise_de_volume_4h"] = {"journees": 0, "pires_pct": [], "erreur": f"{type(exc).__name__}: {exc}"[:200]}
    sortie = {"pires_journees_pct": {k: v["pires_pct"] for k, v in detail.items()},
              "ecarts_types_quotidiens_pct": {k: v.get("ecart_type_pct") for k, v in detail.items()}, "detail": detail, "coins_du_portage": coins,
              "avant_le_gel_du": T._jour(avant_ms // JOUR_MS), "usage": "mesure de risque rejouee par le compte PAPER ; aucune selection",
              "calcule_a": time.time(), "paper_read_only": True, "real_execution": False}
    if ecrire:
        (root / CU.PIRES_JOURNEES).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    print(json.dumps(mesurer(Path(a.root), ecrire=not a.sans_ecriture), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
