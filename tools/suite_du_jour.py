r"""Suite de tests du jour, en arriere-plan (« Labo » 44, 30/11/2026).

La suite complete (~31 min, plusieurs processus) ne peut pas tourner chaque jour a cote des collecteurs. Chaque jour, le
passage quotidien lance ICI, en priorite basse et seulement si au moins ``MEMOIRE_MIN_GO`` sont libres, les tests qui
gardent l'argent fictif et les mesures : outils de recherche du labo, grand livre et risque. Bilan date :
``SUITE_DU_JOUR.json`` (vert, rouges, liste des rouges). La suite complete reste a lancer a la main.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "SUITE_DU_JOUR.json"
MEMOIRE_MIN_GO = 6.0
MOTIFS = ("ledger", "risk", "risque", "contrat_paper", "compte_paper", "compte_rejeu", "verifier_prix_paper", "suite_du_jour", "regles_de_survie", "magasin_barres", "suivi_quotidien",
          "portage", "pires_journees", "puissance", "executabilite", "compteur_erreurs", "battements", "verdicts", "budget_memoire",
          "replication_quotidienne", "habilete", "leaders_variantes", "vaults_variantes", "recherche_automatique", "indicateur_de_stress",
          "pistes_copie_evenements", "collecter_cryptohftdata", "copie_vrais_prix")


def fichiers(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in (root / "tests").glob("test_*.py") if any(m in p.name for m in MOTIFS))


def resume(sortie_pytest: str) -> dict:
    rouges = sorted(set(re.findall(r"^(?:FAILED|ERROR) (\S+)", sortie_pytest, flags=re.M)))
    compte = {k: int(v) for v, k in re.findall(r"(\d+) (passed|failed|error|errors|skipped)", sortie_pytest)}
    return {"verts": compte.get("passed", 0), "rouges": compte.get("failed", 0) + compte.get("error", 0) + compte.get("errors", 0),
            "rouges_liste": rouges}


def lancer(root: Path, *, executer=subprocess.run, libre_go=None) -> dict:
    import psutil

    libre = psutil.virtual_memory().available / 1e9 if libre_go is None else libre_go
    t = time.time()
    if libre < MEMOIRE_MIN_GO:
        bilan = {"ts": t, "etat": f"REPORTE : {libre:.1f} Go libres, il en faut {MEMOIRE_MIN_GO}"}
    else:
        f = fichiers(root)
        r = executer([sys.executable, "-X", "utf8", "-B", "-m", "pytest", *f, "-q", "-p", "no:cacheprovider", "-W", "ignore",
                      "--timeout=180", "-rfE"], cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace")
        bilan = {"ts": t, "etat": "FAIT", "fichiers": len(f), **resume((r.stdout or "") + (r.stderr or "")), "secondes": round(time.time() - t)}
    (root / SORTIE).parent.mkdir(parents=True, exist_ok=True)
    (root / SORTIE).write_text(json.dumps(bilan, ensure_ascii=False, indent=1), encoding="utf-8")
    return bilan


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    a = ap.parse_args(argv)
    b = lancer(Path(a.root))
    print(json.dumps({k: v for k, v in b.items() if k != "rouges_liste"}, ensure_ascii=False))
    for x in b.get("rouges_liste", []):
        print("  ROUGE", x)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
