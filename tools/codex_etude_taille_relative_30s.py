"""Répétition exploratoire à 30 s après le blocage de couverture du test 5 min."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE) not in sys.path:
    sys.path.insert(0, str(RACINE))

from tools import codex_etude_taille_relative as base  # noqa: E402

PARAMETRES = {**base.PARAMETRES_ETUDE, "horizon_ms": 30_000}


def sources() -> str:
    return base.identite_etude(RACINE, (*base.OUTILS, "tools/codex_etude_taille_relative_30s.py"))["sha256"]


def etudier(tranche: Path) -> dict:
    # Ce lanceur d'étude isolé restaure les paramètres de la variante même en cas d'erreur.
    with patch.dict(base.PARAMETRES_ETUDE, {"horizon_ms": PARAMETRES["horizon_ms"]}):
        return base.etudier(tranche)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    pre, ref, code = a.predeclaration.read_bytes(), a.reference.read_bytes(), sources()
    config = json.loads(pre)
    manifeste = base.verifier_tranche_preparee(a.tranche)
    matches = [r for r in json.loads(ref)["tranches"] if r.get("tranche") == a.tranche.name]
    cles = ("sha256_metaordres", "sha256_carnets")
    if (config.get("sources") != code or config.get("parametres") != PARAMETRES
            or config.get("echantillon") != base.PARAMETRES or config.get("tranche") != a.tranche.name
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest() or len(matches) != 1
            or any(config.get(k) != manifeste.get(k) or matches[0].get(k) != manifeste.get(k) for k in cles)):
        raise ValueError("prédéclaration ou référence incompatible")
    resultat = etudier(a.tranche)
    if code != sources() or pre != a.predeclaration.read_bytes() or ref != a.reference.read_bytes():
        raise ValueError("sources ou préengagement modifiés")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
                     "reference_sha256": hashlib.sha256(ref).hexdigest(), "tranche": a.tranche.name})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"classes": resultat["classes"], "groupes": resultat["signaux_groupes"]}))


if __name__ == "__main__":
    main()
