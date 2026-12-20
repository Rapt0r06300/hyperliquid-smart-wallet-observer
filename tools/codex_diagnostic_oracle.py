"""Mesure la proximité des observations oracle locales aux règlements de funding."""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_diagnostic_funding import empreinte  # noqa: E402
from codex_diagnostic_funding import sources as sources_funding  # noqa: E402

from hl_observer.backtesting import coffre_tranches  # noqa: E402
from hl_observer.backtesting.copy_vault_funding_realise import taux_du_coffre  # noqa: E402


def sources() -> dict:
    return {"funding": sources_funding(), "outil": empreinte(Path(__file__))}


def oracle_local_valide(ligne: dict) -> bool:
    prix = ligne.get("oracle")
    return bool(ligne.get("source") == "metaAndAssetCtxs" and ligne.get("read_only") is True
                and ligne.get("real_execution") is False and type(ligne.get("ts_ms")) is int
                and ligne["ts_ms"] > 0 and type(prix) in (float, int) and math.isfinite(prix) and prix > 0)


def classe_proximite(instants: list[int], reglement: int) -> str:
    """Seule une observation antérieure ou égale est retenue pour ce diagnostic."""
    i = bisect.bisect_right(instants, reglement) - 1
    if i < 0:
        return "SANS_OBSERVATION_ANTERIEURE"
    age = reglement - instants[i]
    if age == 0:
        return "HORODATAGE_LOCAL_IDENTIQUE"
    if age <= 1000:
        return "MOINS_OU_EGAL_1S"
    if age <= 5000:
        return "MOINS_OU_EGAL_5S"
    if age <= 60_000:
        return "MOINS_OU_EGAL_60S"
    return "PLUS_DE_60S"


def etudier(index: Path, fenetre: tuple[int, int]) -> dict:
    debut, fin = fenetre
    taux, audit = taux_du_coffre(RACINE, coins=None, debut_ms=debut, fin_ms=fin)
    if audit.get("status") != "LU_DEPUIS_LE_COFFRE" or not taux:
        raise ValueError(f"taux indisponibles : {audit.get('status')}")
    contenu = json.loads(index.read_bytes())
    lignes = contenu.get("shards") or contenu.get("entrees") or []
    if isinstance(lignes, dict):
        lignes = list(lignes.values())
    selection = coffre_tranches.selectionner(lignes, famille="asset_ctx", coins=sorted(taux),
                                             debut_ms=debut, fin_ms=fin)
    shards = selection.get("shards") or selection.get("retenus") or []
    if selection.get("sans_bornes") or not shards or len(shards) > 32:
        raise ValueError("tranches de contexte absentes ou hors budget")
    compteurs = {}
    instants = defaultdict(list)
    nombre = 0
    for ligne in coffre_tranches.flux(RACINE, shards, famille="asset_ctx", coins=sorted(taux),
                                      debut_ms=debut, fin_ms=fin, verifier_sha=True, compteurs=compteurs):
        if oracle_local_valide(ligne):
            instants[ligne["coin"]].append(ligne["ts_ms"])
            nombre += 1
            if nombre > 2_000_000:
                raise ValueError("budget de contexte dépassé")
    if compteurs.get("shards_refuses"):
        raise ValueError("lecture de contexte incomplète")
    for serie in instants.values():
        serie.sort()
    comptes = Counter()
    for coin, serie in taux.items():
        for timestamp, _ in serie:
            comptes[classe_proximite(instants.get(coin, []), timestamp)] += 1
    return {"reglements_observes": sum(comptes.values()), "proximite_locale": dict(comptes),
            "lignes_contexte": sum(map(len, instants.values())), "shards_contexte": len(shards),
            "audit_funding": audit, "economic_proof_allowed": False,
            "raison": "Les snapshots metaAndAssetCtxs ne prouvent pas le prix oracle exact au règlement."}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--diagnostic", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    index = RACINE / "runtime/coffre_certifie/LOCAL_INDEX.json"
    diagnostic, pre = a.diagnostic.read_bytes(), a.predeclaration.read_bytes()
    c, code, index_sha = json.loads(pre), sources(), empreinte(index)
    if (c["sources"] != code or c["index_sha256"] != index_sha
            or c["diagnostic_sha256"] != hashlib.sha256(diagnostic).hexdigest()):
        raise ValueError("prédéclaration incompatible")
    fenetre = tuple(json.loads(diagnostic)["resultat"]["fenetre_ms"])
    resultat = etudier(index, fenetre)
    if code != sources() or index_sha != empreinte(index) or diagnostic != a.diagnostic.read_bytes() or pre != a.predeclaration.read_bytes():
        raise ValueError("entrées modifiées")
    rapport = {"statut": "DIAGNOSTIC_LOCAL", "preuve_economique": False, "resultat": resultat,
               "sources": code, "index_sha256": index_sha,
               "diagnostic_sha256": hashlib.sha256(diagnostic).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest()}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
