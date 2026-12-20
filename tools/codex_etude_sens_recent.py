"""Rejeu exploratoire des directions antérieures du même vault et actif."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

import codex_audit_sens_recent as audit  # noqa: E402
from codex_etude_rejeu_telechargements import charger_livres  # noqa: E402
from codex_etude_taille_portefeuille import rejouer  # noqa: E402
from codex_identite_etude import identite_etude  # noqa: E402

from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402

CONFIG = {"delay_ms": 250, "holding_ms": 30_000, "notional_usd": 50}
OUTILS = (*audit.OUTILS, "tools/codex_etude_sens_recent.py", "tools/codex_etude_taille_portefeuille.py")
GROUPES = ("MEME_SENS_OBSERVE", "SENS_OPPOSE_OBSERVE", "MIXTE_OBSERVE", "AUCUN_SENS_OBSERVE")


def identite() -> str:
    return identite_etude(RACINE, OUTILS)["sha256"]


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        cibles = audit.echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"], audit.PARAMETRES)
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        passes = audit.historiques(flux, cibles)
    groupes = {k: [] for k in ("TEMOIN", *GROUPES)}
    comptes = Counter()
    for row in cibles:
        vault, coin = row.get("vault"), row.get("coin")
        historique = passes.get((vault.lower(), coin), []) if isinstance(vault, str) and isinstance(coin, str) else []
        classe = audit.classer(row, historique, manifeste["tranche_debut_ms"])
        comptes[classe] += 1
        if classe in GROUPES:
            groupes[classe].append(row)
            groupes["TEMOIN"].append(row)
    livres = charger_livres(tranche, {r["coin"] for r in groupes["TEMOIN"]})
    replays = {k: (rejouer(v, livres, taille=CONFIG["notional_usd"], delai=CONFIG["delay_ms"],
                           horizon=CONFIG["holding_ms"]) if v else None) for k, v in groupes.items()}
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée pendant l'étude")
    return {"classes": dict(comptes), "signaux_groupes": {k: len(v) for k, v in groupes.items()},
            "replays": replays, "preuve_economique": False,
            "limites": ["Absence de direction observée sans garantie de couverture historique.",
                        "Groupes non appariés par vault et heure, capital séparé.",
                        "Échantillon exploratoire, aucun OOS ni forward."]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    pre, ref, code = a.predeclaration.read_bytes(), a.reference.read_bytes(), identite()
    config = json.loads(pre)
    manifeste = verifier_tranche_preparee(a.tranche)
    matches = [r for r in json.loads(ref)["tranches"] if r.get("tranche") == a.tranche.name]
    cles = ("sha256_metaordres", "sha256_carnets")
    if (config.get("sources") != code or config.get("parametres") != CONFIG
            or config.get("echantillon") != audit.PARAMETRES or config.get("tranche") != a.tranche.name
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest() or len(matches) != 1
            or any(config.get(k) != manifeste.get(k) or matches[0].get(k) != manifeste.get(k) for k in cles)):
        raise ValueError("préengagement ou référence incompatible")
    resultat = etudier(a.tranche)
    if code != identite() or pre != a.predeclaration.read_bytes() or ref != a.reference.read_bytes():
        raise ValueError("sources modifiées pendant l'étude")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
                     "reference_sha256": hashlib.sha256(ref).hexdigest(), "tranche": a.tranche.name})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"classes": resultat["classes"], "groupes": resultat["signaux_groupes"]}))


if __name__ == "__main__":
    main()
