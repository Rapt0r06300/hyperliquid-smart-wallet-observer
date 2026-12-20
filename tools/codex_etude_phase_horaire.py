"""Étudie l'heure du signal Copy-Vault autour du règlement, en PAPER exploratoire."""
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
from hl_observer.research.semantic_availability import _fill_observe  # noqa: E402

CONFIG = {"periode_ms": 3_600_000, "fenetre_ms": 300_000, "delay_ms": 250,
          "holding_ms": 30_000, "notional_usd": 50}
OUTILS = (*audit.OUTILS, "tools/codex_etude_phase_horaire.py")


def identite() -> str:
    return identite_etude(RACINE, OUTILS)["sha256"]


def classer(instant_ms: int) -> str:
    if type(instant_ms) is not int or instant_ms <= 0:
        return "INCONNU"
    phase = instant_ms % CONFIG["periode_ms"]
    if phase == 0:
        return "FRONTIERE"
    if phase <= CONFIG["fenetre_ms"]:
        return "APRES"
    if phase >= CONFIG["periode_ms"] - CONFIG["fenetre_ms"]:
        return "AVANT"
    return "HORS_FENETRE"


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if manifeste.get("source_du_corpus") != "TELECHARGEMENTS":
        raise ValueError("corpus non externe")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        cibles = audit.echantillon(flux, manifeste["tranche_debut_ms"], manifeste["tranche_fin_ms"], audit.PARAMETRES)
    groupes: dict[str, list[dict]] = {k: [] for k in ("TEMOIN", "APRES", "AVANT")}
    classes = Counter()
    for row in cibles:
        classe = classer(row.get("signal_ts_ms")) if _fill_observe(row, externe=True) else "INCONNU"
        classes[classe] += 1
        if classe != "INCONNU":
            groupes["TEMOIN"].append(row)
            if classe in ("APRES", "AVANT"):
                groupes[classe].append(row)
    livres = charger_livres(tranche, {r["coin"] for r in groupes["TEMOIN"]})
    replays = {k: (rejouer(v, livres, taille=CONFIG["notional_usd"], delai=CONFIG["delay_ms"],
                           horizon=CONFIG["holding_ms"]) if v else None) for k, v in groupes.items()}
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée pendant l’étude")
    return {"classes": dict(classes), "signaux_groupes": {k: len(v) for k, v in groupes.items()},
            "replays": replays, "preuve_economique": False,
            "limites": ["Les groupes ont des signaux différents et ne constituent pas une comparaison appariée.",
                        "Échantillon déjà exploré, sans OOS ni forward. Aucun choix de seuil après résultat.",
                        "Le calendrier ne prouve ni le prix ni le taux réglés. Les refus restent des refus."]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tranche", type=Path)
    parser.add_argument("--predeclaration", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    pre, ref, code = args.predeclaration.read_bytes(), args.reference.read_bytes(), identite()
    config = json.loads(pre)
    manifeste = verifier_tranche_preparee(args.tranche)
    matches = [r for r in json.loads(ref)["tranches"] if r.get("tranche") == args.tranche.name]
    cles = ("sha256_metaordres", "sha256_carnets")
    if (config.get("sources") != code or config.get("parametres") != CONFIG
            or config.get("echantillon") != audit.PARAMETRES or config.get("tranche") != args.tranche.name
            or config.get("reference_sha256") != hashlib.sha256(ref).hexdigest() or len(matches) != 1
            or any(config.get(k) != manifeste.get(k) or matches[0].get(k) != manifeste.get(k) for k in cles)):
        raise ValueError("préengagement ou référence incompatible")
    resultat = etudier(args.tranche)
    if code != identite() or pre != args.predeclaration.read_bytes() or ref != args.reference.read_bytes():
        raise ValueError("sources modifiées pendant l’étude")
    resultat.update({"sources": code, "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
                     "reference_sha256": hashlib.sha256(ref).hexdigest(), "tranche": args.tranche.name})
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"classes": resultat["classes"], "groupes": resultat["signaux_groupes"]}))


if __name__ == "__main__":
    main()
