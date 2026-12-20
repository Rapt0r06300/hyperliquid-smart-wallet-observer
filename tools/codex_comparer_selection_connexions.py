"""Compare deux sélections de carnets sur des tranches locales, sans preuve économique."""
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

from codex_diagnostic_connexions_l2 import connexion_au_signal, groupes_par_identite  # noqa: E402
from codex_portefeuille_delai import _sources  # noqa: E402

from hl_observer.backtesting.copy_vault_book_index import figer_carnets, oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_coffre_vers_labo import une_seule_connexion_par_coin  # noqa: E402
from hl_observer.backtesting.copy_vault_executable import execute_metaorder  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe, _profondeur_prouvee  # noqa: E402

DELAI_MS = 250
HORIZON_MS = 120_000


def sources() -> dict:
    chemins = ("tools/codex_comparer_selection_connexions.py", "tools/codex_diagnostic_connexions_l2.py",
               "tools/codex_portefeuille_delai.py", "src/hl_observer/backtesting/copy_vault_coffre_vers_labo.py",
               "src/hl_observer/research/semantic_availability.py")
    return {"replay": _sources(), "outils": {p: hashlib.sha256((RACINE / p).read_bytes()).hexdigest()
                                           for p in chemins}}


def comparer(ordre: dict, complets: list[dict], globales: list[dict], groupes: dict) -> dict[str, str]:
    """Le choix causal est arrêté au signal, avant toute consultation de la sortie."""
    if not _fill_observe(ordre) or ordre.get("action") != "ADD":
        return {"global": "HORS_PERIMETRE", "causal": "HORS_PERIMETRE"}
    cle = connexion_au_signal(complets, ordre["signal_ts_ms"])
    resultats = {}
    for nom, livres in (("global", globales), ("causal", groupes.get(cle, []) if cle else [])):
        resultat, raison = execute_metaorder(ordre, livres, horizon_ms=HORIZON_MS,
                                             copy_delay_ms=DELAI_MS, require_causal_books=True)
        resultats[nom] = ("ADMISSIBLE" if _profondeur_prouvee(resultat) else "PROFONDEUR_NON_PROUVEE"
                          ) if resultat is not None else (raison or "REFUS_INCONNU")
    return resultats


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
    livres = {}
    with (tranche / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(r.get("coin") != coin for r in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = figer_carnets(bloc["carnets"])
    selection, audit = une_seule_connexion_par_coin(livres, copier=False)
    selection = {coin: figer_carnets(rows) for coin, rows in selection.items()}
    groupes = {coin: groupes_par_identite(rows) for coin, rows in livres.items()}
    comptes = {"global": Counter(), "causal": Counter()}
    transitions = Counter()
    try:
        for ordre in ordres:
            coin = ordre.get("coin")
            resultats = comparer(ordre, livres.get(coin, []), selection.get(coin, []), groupes.get(coin, {}))
            for nom, statut in resultats.items():
                comptes[nom][statut] += 1
            transitions[resultats["global"] + " -> " + resultats["causal"]] += 1
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"tranche": tranche.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "audit_global": audit,
            "comptes": comptes, "transitions": transitions}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("racine", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    pre, code = a.predeclaration.read_bytes(), sources()
    config = json.loads(pre)
    if config["sources"] != code or config["parametres"] != [DELAI_MS, HORIZON_MS]:
        raise ValueError("prédéclaration incompatible")
    resultats, vus = [], set()
    for t in config["tranches"]:
        nom = t["tranche"]
        if (not isinstance(nom, str) or not nom.startswith("t") or "/" in nom or "\\" in nom
                or nom in vus or (a.racine / nom).resolve().parent != a.racine.resolve()):
            raise ValueError("tranche invalide")
        vus.add(nom)
        resultat = etudier(a.racine / nom)
        if any(resultat[k] != t[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente de la prédéclaration")
        resultats.append(resultat)
        print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if not resultats or code != sources() or pre != a.predeclaration.read_bytes():
        raise ValueError("entrées modifiées ou vides")
    rapport = {"statut": "DIAGNOSTIC_EXPLORATOIRE", "preuve_economique": False, "sources": code,
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(), "resultats": resultats,
               "limite": "Admission individuelle, aucune preuve de portefeuille. La sélection globale utilise la durée totale observée."}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
