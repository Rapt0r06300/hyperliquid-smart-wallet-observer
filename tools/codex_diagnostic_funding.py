"""Vérifie les refus de funding avec les taux déjà présents dans le coffre local."""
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

from codex_portefeuille_delai import _sources  # noqa: E402

from hl_observer.backtesting.copy_vault_book_index import figer_carnets, oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_executable import execute_metaorder  # noqa: E402
from hl_observer.backtesting.copy_vault_funding_realise import taux_du_coffre  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe  # noqa: E402


def empreinte(path: Path) -> str:
    with path.open("rb") as flux:
        return hashlib.file_digest(flux, "sha256").hexdigest()


def sources() -> dict:
    chemins = ("tools/codex_diagnostic_funding.py", "tools/codex_portefeuille_delai.py",
               "src/hl_observer/backtesting/copy_vault_funding_realise.py",
               "src/hl_observer/research/semantic_availability.py",
               "src/hl_observer/backtesting/coffre_tranches.py",
               "src/hl_observer/datasets/coffre_certifie.py",
               "src/hl_observer/funding/funding_times.py")
    return {"replay": _sources(), "fichiers": {p: empreinte(RACINE / p) for p in chemins}}


def comparer(ordre: dict, livres: list[dict], taux: dict, couverture: tuple[int, int]) -> tuple[str, str] | None:
    """Seuls les refus de funding sont réexaminés avec les taux historiques."""
    options = {"horizon_ms": 120_000, "copy_delay_ms": 250, "require_causal_books": True}
    _, raison = execute_metaorder(ordre, livres, **options)
    if raison != "FUNDING_RATES_UNAVAILABLE":
        return None
    resultat, apres = execute_metaorder(ordre, livres, **options, taux_funding=taux or None,
                                       couverture_funding_ms=couverture if taux else None)
    # Des taux seuls ne prouvent jamais la valorisation au prix oracle du règlement.
    if resultat is not None:
        raise ValueError("un taux seul ne prouve pas le prix oracle au règlement")
    return raison, apres


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [o for ligne in flux if ligne.strip() and _fill_observe(o := json.loads(ligne))
                  and o.get("action") == "ADD"]
    if not ordres:
        raise ValueError("aucun signal causal")
    coins = sorted({o["coin"] for o in ordres if isinstance(o.get("coin"), str) and o["coin"]})
    debut = min(o["signal_ts_ms"] for o in ordres) - 3_600_000
    fin = max(o["signal_ts_ms"] for o in ordres) + 3_600_000
    taux, audit = taux_du_coffre(RACINE, coins=coins, debut_ms=debut, fin_ms=fin)
    livres = {}
    with (tranche / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(row.get("coin") != coin for row in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = figer_carnets(bloc["carnets"])
    comptes = Counter()
    try:
        for ordre in ordres:
            resultat = comparer(ordre, livres.get(ordre.get("coin"), []), taux, (debut, fin))
            if resultat is not None:
                comptes[resultat[1]] += 1
    finally:
        oublier_les_index()
    if manifeste != verifier_tranche_preparee(tranche):
        raise ValueError("tranche modifiée")
    return {"tranche": tranche.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "fenetre_ms": [debut, fin],
            "audit_funding": audit, "refus_apres_lecture": dict(comptes)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("racine_tranches", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    ref, pre, code = a.reference.read_bytes(), a.predeclaration.read_bytes(), sources()
    c = json.loads(pre)
    index = RACINE / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index_sha = empreinte(index)
    if (c["sources"] != code or c["reference_sha256"] != hashlib.sha256(ref).hexdigest()
            or c["index_sha256"] != index_sha):
        raise ValueError("prédéclaration incompatible")
    tranche = next((t for t in json.loads(ref)["tranches"] if t["tranche"] == c["tranche"]), None)
    nom = c["tranche"]
    dossier = (a.racine_tranches / nom).resolve()
    if not isinstance(nom, str) or not nom.startswith("t") or dossier.parent != a.racine_tranches.resolve() or tranche is None:
        raise ValueError("tranche invalide")
    resultat = etudier(dossier)
    if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
        raise ValueError("tranche différente du témoin")
    if code != sources() or index_sha != empreinte(index) or ref != a.reference.read_bytes() or pre != a.predeclaration.read_bytes():
        raise ValueError("entrées modifiées")
    rapport = {"statut": "DIAGNOSTIC_EXPLORATOIRE", "preuve_economique": False, "resultat": resultat,
               "sources": code, "index_sha256": index_sha, "reference_sha256": hashlib.sha256(ref).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
               "limite": "Les taux historiques ne prouvent pas le prix oracle au règlement."}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
