"""Compare les temps d'exécution de deux fills connus au signal, en PAPER local."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import codex_etude_cadence as cadence
from codex_etude_burst_observe import nombre_fills_observes

RACINE = Path(__file__).resolve().parents[1]


def classe_cadence_exchange(signal: dict[str, Any], fenetre_ms: int, seuil_ms: int) -> str:
    """Utilise les temps exchange des seuls événements déjà reçus et validés."""
    if type(seuil_ms) is not int or not 0 < seuil_ms < fenetre_ms:
        raise ValueError("seuil de cadence invalide")
    if nombre_fills_observes(signal, fenetre_ms) != 2:
        return "HORS_GROUPE_OU_INCONNU"
    ts = signal["signal_ts_ms"]
    temps = {m["event_id"]: m["ts_ms"] for m in signal["member_events"]
             if ts - fenetre_ms <= m["local_receipt_at_ms"] <= ts}
    if len(temps) != 2:
        return "HORS_GROUPE_OU_INCONNU"
    duree = max(temps.values()) - min(temps.values())
    return "RAPIDE" if duree <= seuil_ms else "LENTE"


def empreintes() -> dict[str, Any]:
    return {"cadence": cadence.empreintes(),
            "outil": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dossier", type=Path)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--predeclaration", type=Path, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    reference, pre, sources = args.reference.read_bytes(), args.predeclaration.read_bytes(), empreintes()
    config = json.loads(pre)
    if (config["reference_sha256"] != hashlib.sha256(reference).hexdigest()
            or config["sources"] != sources or config["fenetre_ms"] != 60_000
            or config["seuil_ms"] != 10_000 or config["delai_ms"] != 60_000
            or config["horizon_ms"] != 120_000):
        raise ValueError("prédéclaration incompatible")
    resultats, vus = [], set()
    # L'étude est un processus local mono-thread. Le replay reste inchangé.
    with patch.object(cadence, "classe_cadence", classe_cadence_exchange):
        for tranche in json.loads(reference)["tranches"]:
            nom = tranche["tranche"]
            if (not isinstance(nom, str) or Path(nom).name != nom or "/" in nom or "\\" in nom
                    or not nom.startswith("t") or nom in vus
                    or (args.dossier / nom).resolve().parent != args.dossier.resolve()):
                raise ValueError("tranche invalide ou dupliquée")
            vus.add(nom)
            resultat = cadence.etudier(args.dossier / nom, config)
            if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
                raise ValueError("tranche différente de la référence")
            resultats.append(resultat)
            print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if not resultats or sources != empreintes() or reference != args.reference.read_bytes() or pre != args.predeclaration.read_bytes():
        raise ValueError("entrées ou sources modifiées")
    rapport = {"statut": "EXPLORATOIRE_LOCAL", "preuve_economique": False, "sources": sources,
               "reference_sha256": hashlib.sha256(reference).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(), "tranches": resultats,
               "limites": ["Temps exchange connus après réception locale, historique déjà exploré.",
                           "Capital réinitialisé par tranche et groupe. Les rejets non résolus censurent le PnL."]}
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
