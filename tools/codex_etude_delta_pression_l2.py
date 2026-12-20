"""Étudie la variation du déséquilibre de profondeur avant les signaux Copy-Vault."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_etude_reconstitution_l2 import _profondeur, _reference, indexer  # noqa: E402
from codex_portefeuille_delai import _sources, portefeuille  # noqa: E402

from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe  # noqa: E402

RECUL_MS = 10_000
RETARD_MAX_MS = 5_000
SEUIL = 0.20
DELAI_MS = 250
HORIZON_MS = 120_000


def sources() -> dict:
    chemins = ("tools/codex_etude_delta_pression_l2.py", "tools/codex_etude_reconstitution_l2.py",
               "tools/codex_portefeuille_delai.py", "src/hl_observer/research/semantic_availability.py")
    return {"replay": _sources(), "outils": {p: hashlib.sha256((RACINE / p).read_bytes()).hexdigest()
                                           for p in chemins}}


def classer(ordre: dict, index: tuple[list[int], list[dict]], *, recul: int = RECUL_MS,
            retard: int = RETARD_MAX_MS, seuil: float = SEUIL) -> str:
    """Compare deux profondeurs visibles sur une même connexion, avant décision."""
    if (type(recul) is not int or recul <= 0 or type(retard) is not int or retard < 0
            or isinstance(seuil, bool) or not math.isfinite(seuil) or not 0 < seuil <= 2):
        raise ValueError("paramètres de pression invalides")
    if ordre.get("action") != "ADD":
        return "HORS_PERIMETRE"
    if not _fill_observe(ordre):
        return "SIGNAL_INCONNU"
    signal, sens, coin = ordre.get("signal_ts_ms"), ordre.get("direction"), ordre.get("coin")
    if type(signal) is not int or signal <= recul or type(sens) is not int or sens not in (-1, 1):
        return "SIGNAL_INCONNU"
    if not isinstance(coin, str) or not coin:
        return "SIGNAL_INCONNU"
    avant, actuel = _reference(index, signal - recul, retard), _reference(index, signal, retard)
    if avant is None or actuel is None:
        return "HISTORIQUE_INSUFFISANT"
    profondeurs = [(_profondeur(r, coin, 1), _profondeur(r, coin, -1)) for r in (avant, actuel)]
    if any(a is None or b is None for a, b in profondeurs):
        return "CARNET_INVALIDE"
    if (avant["connection_id"], avant["l2_gap_epoch"]) != (actuel["connection_id"], actuel["l2_gap_epoch"]):
        return "RUPTURE_L2"
    # _profondeur renvoie d'abord les asks pour sens=1 et les bids pour sens=-1.
    desequilibres = [(bid - ask) / (bid + ask) for ask, bid in profondeurs]
    variation = sens * (desequilibres[1] - desequilibres[0])
    if variation >= seuil:
        return "RENFORCEMENT_ALIGNE"
    if variation <= -seuil:
        return "RENFORCEMENT_OPPOSE"
    return "VARIATION_FAIBLE"


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
    livres, indexes = {}, {}
    with (tranche / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(r.get("coin") != coin for r in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = bloc["carnets"]
            indexes[coin] = indexer(bloc["carnets"])
    comptes: Counter[str] = Counter()
    retenus = []
    for ordre in ordres:
        groupe = classer(ordre, indexes.get(ordre.get("coin"), ([], [])))
        comptes[groupe] += 1
        if groupe == "RENFORCEMENT_ALIGNE" or groupe == "HORS_PERIMETRE":
            retenus.append(ordre)
    try:
        temoin = portefeuille(ordres, livres, delai=DELAI_MS, horizon=HORIZON_MS)
        filtre = portefeuille(retenus, livres, delai=DELAI_MS, horizon=HORIZON_MS)
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"tranche": tranche.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "groupes": dict(comptes),
            "temoin": temoin, "filtre": filtre}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("racine", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    pre, code = a.predeclaration.read_bytes(), sources()
    config = json.loads(pre)
    if (config["sources"] != code or config["parametres"] != [RECUL_MS, RETARD_MAX_MS, SEUIL, DELAI_MS, HORIZON_MS]):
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
    rapport = {"statut": "PAPER_EXPLORATOIRE", "preuve_economique": False, "sources": code,
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(), "resultats": resultats,
               "limite": "Profondeurs affichées, pas flux d'ordres natifs. Capital réinitialisé par tranche."}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
