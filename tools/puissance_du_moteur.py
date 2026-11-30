r"""Puissance a cote de chaque rapport du moteur de decouverte (« Labo » 30, 30/11/2026). Lecture seule.

Le moteur (zone partagee avec Codex) n'est PAS modifie : cet outil lit son dernier ``resultat.json`` et ecrit a cote,
pour chaque cellule a moyenne positive, la puissance du suivi de 30 jours que le moteur exige avant de juger, et le
nombre de jours qu'il faudrait pour 80 % de puissance (t >= 3, approximation normale, bruit journalier mesure).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import puissance_des_tests as P  # noqa: E402

DOSSIER = Path("runtime") / "reports" / "copy_vault_quant_lab" / "decouverte"


def puissance_des_cellules(resultats: list[dict], jours_requis: int = 30) -> list[dict]:
    from statistics import NormalDist

    sortie = []
    for r in resultats:
        s = r.get("selection") or {}
        m, e = s.get("moyenne_bps"), s.get("ecart_bps")
        if not isinstance(m, (int, float)) or not isinstance(e, (int, float)) or m <= 0 or e <= 0:
            continue
        z = m / e * jours_requis ** 0.5 - 3.0                                   # t attendu au bout de 30 jours, moins le seuil
        sortie.append({"id": r.get("id"), "direction": r.get("direction"), "horizon_h": r.get("horizon_h"),
                       "predicats": r.get("predicats"), "moyenne_bps_par_jour": round(m, 2), "bruit_bps_par_jour": round(e, 2),
                       f"puissance_en_{jours_requis}_jours": round(NormalDist().cdf(z), 3),
                       "jours_pour_80_pct": P.jours_necessaires(m, e)})
    return sorted(sortie, key=lambda x: (x["jours_pour_80_pct"] is None, x["jours_pour_80_pct"] or 0))


def mesurer(root: Path, *, ecrire: bool) -> dict:
    runs = sorted(p for p in (root / DOSSIER).glob("*-decouverte") if (p / "resultat.json").is_file())
    if not runs:
        raise SystemExit("aucun rapport du moteur de decouverte")
    d = json.loads((runs[-1] / "resultat.json").read_text(encoding="utf-8"))
    cellules = puissance_des_cellules((d.get("rapport") or {}).get("resultats") or [])
    sortie = {"rapport_lu": runs[-1].name, "cellules_a_moyenne_positive": len(cellules),
              "prouvables_en_30_jours_a_80_pct": sum(1 for c in cellules if (c["jours_pour_80_pct"] or 10 ** 9) <= 30),
              "meilleures": cellules[:10], "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    if ecrire:
        (root / DOSSIER / "PUISSANCE_DU_DERNIER_RAPPORT.json").write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k != "meilleures"}, ensure_ascii=False))
    for c in s["meilleures"]:
        print(f"  {c['direction']:>7} {c['horizon_h']:>2} h {str(c['predicats'])[:60]:<60} {c['moyenne_bps_par_jour']:>7} bps/j, bruit {c['bruit_bps_par_jour']:>7} : "
              f"puissance 30 j {c['puissance_en_30_jours']}, jours pour 80 % {c['jours_pour_80_pct']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
