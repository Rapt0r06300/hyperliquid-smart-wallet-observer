"""Affiche les szDecimals CERTIFIÉS lus au coffre (lecture seule, aucun réseau).

Le code vit dans ``src/hl_observer/datasets/sz_decimals_certifies.py`` (importé par l'étude de réplication) ;
ce lanceur l'appelle : ``tools/python/python.exe tools/sz_decimals_certifies.py [racine]``."""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.datasets.sz_decimals_certifies import lire  # noqa: E402

if __name__ == "__main__":
    table, rapport = lire(Path(sys.argv[1]) if len(sys.argv) > 1 else RACINE)
    print(json.dumps({"table": table, "rapport": rapport}, ensure_ascii=False, indent=1))
