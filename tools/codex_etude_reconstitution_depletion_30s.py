"""Variante exploratoire à 30 s, adaptée à la cadence des carnets observés.

Le lanceur s'exécute seul. Le remplacement des paramètres reste limité à ce
processus d'étude et ne touche aucun moteur actif.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "tools") not in sys.path:
    sys.path.insert(0, str(RACINE / "tools"))

import codex_etude_reconstitution_depletion as etude  # noqa: E402

PARAMETRES = {"avant_ms": 30_000, "creux_ms": 15_000, "retard_max_ms": 7_000,
              "baisse_min": "0.20", "recup_min": "0.50"}


def sources() -> dict:
    return {"etude": etude.sources(), "variante": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def etudier(tranche: Path) -> dict:
    """Exécuter uniquement dans le processus isolé de ce CLI, sans concurrence."""
    with patch.object(etude, "PARAMETRES", PARAMETRES):
        return etude.etudier(tranche)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut, ref = a.predeclaration.read_bytes(), a.reference.read_bytes()
    config, code = json.loads(brut), sources()
    manifeste = etude.verifier_tranche_preparee(a.tranche)
    correspondances = [t for t in json.loads(ref)["tranches"] if t.get("tranche") == a.tranche.name]
    if (config.get("sources") != code or config.get("parametres") != PARAMETRES
            or config.get("execution") != etude.EXECUTION or config.get("echantillon") != etude.ECHANTILLON
            or config.get("tranche") != a.tranche.name or len(correspondances) != 1
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest()
            or any(config.get(k) != manifeste.get(k) or correspondances[0].get(k) != manifeste.get(k)
                   for k in ("sha256_metaordres", "sha256_carnets"))):
        raise ValueError("préengagement ou référence incompatible")
    resultat = etudier(a.tranche)
    if code != sources() or brut != a.predeclaration.read_bytes() or ref != a.reference.read_bytes():
        raise ValueError("sources ou préengagement modifiés")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(brut).hexdigest()})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"groupes": resultat["groupes"], "preuve_economique": False}))


if __name__ == "__main__":
    main()
