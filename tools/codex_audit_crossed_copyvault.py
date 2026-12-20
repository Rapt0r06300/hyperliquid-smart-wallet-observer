"""Vérifie si l'agresseur du premier fill est observable avant une étude de volatilité."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE, RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_audit_couverture_mouvement import PARAMETRES, echantillon  # noqa: E402
from codex_identite_etude import identite_etude  # noqa: E402

from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe  # noqa: E402


def aggressivite(row: dict) -> str:
    if not _fill_observe(row, externe=True):
        return "SIGNAL_INCONNU"
    premiers = [m for m in row.get("member_events", [])
                if isinstance(m, dict) and m.get("event_id") == row.get("first_event_id")]
    if len(premiers) != 1 or type(premiers[0].get("crossed")) is not bool:
        return "CROSSED_INCONNU"
    return "TAKER" if premiers[0]["crossed"] else "MAKER"


def sources() -> str:
    outils = ("tools/codex_audit_crossed_copyvault.py", "tools/codex_audit_couverture_mouvement.py",
              "tools/codex_etude_mouvement_precedent.py", "tools/codex_etude_reconstitution_l2.py",
              "tools/codex_etude_rejeu_telechargements.py", "tools/codex_etude_taille_portefeuille.py",
              "tools/codex_diagnostic_tfi_copyvault.py", "tools/codex_portefeuille_delai.py")
    return identite_etude(RACINE, outils)["sha256"]


def mesurer(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        rows = echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"], PARAMETRES)
    comptes = Counter(aggressivite(row) for row in rows)
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"signaux": len(rows), "couverture": dict(comptes), "preuve_economique": False,
            "sha256_metaordres": manifeste["sha256_metaordres"], "sha256_carnets": manifeste["sha256_carnets"]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    pre, ref, code = a.predeclaration.read_bytes(), a.reference.read_bytes(), sources()
    c = json.loads(pre)
    matches = [r for r in json.loads(ref)["tranches"] if r.get("tranche") == a.tranche.name]
    if (c.get("sources") != code or c.get("echantillon") != PARAMETRES
            or c.get("tranche") != a.tranche.name or len(matches) != 1
            or c.get("reference_sha256") != hashlib.sha256(ref).hexdigest()):
        raise ValueError("prédéclaration incompatible")
    resultat = mesurer(a.tranche)
    if (any(resultat[k] != c.get(k) or resultat[k] != matches[0].get(k)
            for k in ("sha256_metaordres", "sha256_carnets"))
            or code != sources() or pre != a.predeclaration.read_bytes() or ref != a.reference.read_bytes()):
        raise ValueError("entrées ou sources modifiées")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
                     "reference_sha256": hashlib.sha256(ref).hexdigest()})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps(resultat["couverture"]))


if __name__ == "__main__":
    main()
