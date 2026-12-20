"""Compare les seuils sur montant observé au signal et total d'audit, hors ligne."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.backtesting.copy_vault_coffre_vers_labo import copiable_par_la_politique  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.collection.forward_poll_fills import is_local_forward_source  # noqa: E402

SEUILS = (100, 1_000, 20_000, 100_000)


def montant(valeur: object) -> float | None:
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return None
    return float(valeur) if math.isfinite(valeur) and valeur > 0 else None


def comparer(ordres, seuils=SEUILS) -> dict:
    comptes = {seuil: Counter() for seuil in seuils}
    for ordre in ordres:
        if (not copiable_par_la_politique(ordre) or ordre.get("causal_forward_eligible") is not True
                or not is_local_forward_source(ordre.get("signal_source"))
                or ordre.get("signal_time_basis") != "LOCAL_RECEIPT"):
            continue
        total = montant(ordre.get("leader_notional_usd"))
        signal = montant(ordre.get("leader_notional_usd_at_signal"))
        for seuil, compte in comptes.items():
            compte["ordres"] += 1
            if total is None or signal is None:
                compte["montant_non_prouve"] += 1
            elif total >= seuil and signal >= seuil:
                compte["retenus_deux"] += 1
            elif total >= seuil:
                compte["retenu_par_total_seulement"] += 1
            elif signal >= seuil:
                compte["retenu_par_signal_seulement"] += 1
            else:
                compte["rejetes_deux"] += 1
    return {str(k): dict(sorted(v.items())) for k, v in comptes.items()}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut = a.reference.read_bytes()
    reference = json.loads(brut)
    resultats, vus = [], set()
    for tranche in reference["tranches"]:
        nom = tranche["tranche"]
        if not isinstance(nom, str) or Path(nom).name != nom or not nom.startswith("t") or nom in vus:
            raise ValueError("tranche invalide ou dupliquée")
        vus.add(nom)
        dossier = a.dossier / nom
        manifeste = verifier_tranche_preparee(dossier)
        if any(not manifeste.get(k) or manifeste[k] != tranche.get(k) for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
        with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
            compte = comparer(json.loads(ligne) for ligne in flux if ligne.strip())
        if verifier_tranche_preparee(dossier) != manifeste:
            raise ValueError("tranche modifiée pendant la lecture")
        resultats.append({"tranche": nom, "sha256_metaordres": manifeste["sha256_metaordres"], "comptes": compte})
    if not resultats or brut != a.reference.read_bytes():
        raise ValueError("référence absente ou modifiée")
    rapport = {"portee": "DIAGNOSTIC_SEUIL_NON_ECONOMIQUE", "reference_sha256": hashlib.sha256(brut).hexdigest(),
               "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "tranches": resultats}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Diagnostic écrit : {a.sortie}", flush=True)


if __name__ == "__main__":
    main()
