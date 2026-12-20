"""Compare l'accord L1/L2 au signal sur des tranches Copy-Vault figées.

Étude exploratoire locale. Le classement ne lit aucun carnet futur. Le replay
commun conserve les refus et ne certifie pas les portefeuilles censurés.
"""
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

from codex_hypothese_l2 import decision, sans_reglement_possible  # noqa: E402
from codex_portefeuille_delai import _sources, portefeuille  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.normalization.l2_book import normalize_l2_levels  # noqa: E402


def accord_l1(ordre: dict, livres: list[dict]) -> str:
    """Classe la pression au meilleur prix parmi les signaux L2 admissibles."""
    verdict = decision(ordre, livres)
    if verdict != "RETENU":
        return verdict
    index = replay.index_des_carnets(livres)
    ref, _ = replay._last_at_or_before(livres, ordre["signal_ts_ms"], 30_000, index)
    if ref is None:
        return "L1_INCONNU"
    bids = normalize_l2_levels(ref.get("bids5"), side="bid")
    asks = normalize_l2_levels(ref.get("asks5"), side="ask")
    if bids is None or asks is None or bids[0][0] >= asks[0][0]:
        return "L1_INCONNU"
    bid, ask = bids[0][0] * bids[0][1], asks[0][0] * asks[0][1]
    if not all(math.isfinite(x) and x > 0 for x in (bid, ask)):
        return "L1_INCONNU"
    if bid == ask:
        return "L1_NEUTRE"
    return "ACCORD_L1_L2" if (bid > ask) == (ordre["direction"] == 1) else "DESACCORD_L1_L2"


def etudier(dossier: Path, config: dict) -> dict:
    manifeste = verifier_tranche_preparee(dossier)
    with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
    livres = {}
    with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(row.get("coin") != coin for row in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = bloc["carnets"]
    comptes = Counter()
    temoin, accord = [], []
    for ordre in ordres:
        groupe = accord_l1(ordre, livres.get(ordre.get("coin"), []))
        if groupe in {"ACCORD_L1_L2", "DESACCORD_L1_L2", "L1_NEUTRE", "L1_INCONNU"}:
            if not sans_reglement_possible(ordre.get("signal_ts_ms"), config["horizon_ms"]):
                groupe = "FENETRE_REGLEMENT_EXCLUE"
            else:
                temoin.append(ordre)
                if groupe == "ACCORD_L1_L2":
                    accord.append(ordre)
        comptes[groupe] += 1
    try:
        resultats = {nom: portefeuille(selection, livres, delai=config["delai_ms"], horizon=config["horizon_ms"])
                     for nom, selection in (("temoin_l2", temoin), ("accord_l1_l2", accord))}
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(dossier) != manifeste:
        raise ValueError("manifeste modifié pendant l'étude")
    return {"tranche": dossier.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "comptes": dict(comptes), "replays": resultats}


def empreintes() -> dict:
    fichiers = ("tools/codex_divergence_l2.py", "tools/codex_hypothese_l2.py", "tools/codex_portefeuille_delai.py",
                "src/hl_observer/normalization/l2_book.py")
    return {**_sources(), **{p: hashlib.sha256((RACINE / p).read_bytes()).hexdigest() for p in fichiers}}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    reference, pre, sources = a.reference.read_bytes(), a.predeclaration.read_bytes(), empreintes()
    config = json.loads(pre)
    if (config["reference_sha256"] != hashlib.sha256(reference).hexdigest()
            or config.get("sources_sha256") != sources
            or config["delai_ms"] != 60_000 or config["horizon_ms"] != 900_000):
        raise ValueError("prédéclaration incompatible")
    resultats, vus = [], set()
    for tranche in json.loads(reference)["tranches"]:
        nom = tranche["tranche"]
        if not isinstance(nom, str) or Path(nom).name != nom or not nom.startswith("t") or nom in vus:
            raise ValueError("tranche invalide ou dupliquée")
        vus.add(nom)
        resultat = etudier(a.dossier / nom, config)
        if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
        resultats.append(resultat)
        print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if not resultats or sources != empreintes() or reference != a.reference.read_bytes() or pre != a.predeclaration.read_bytes():
        raise ValueError("sources ou entrées modifiées")
    rapport = {"statut": "EXPLORATOIRE_LOCAL", "preuve_economique": False, "sources_sha256": sources,
               "reference_sha256": hashlib.sha256(reference).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(), "resultats": resultats,
               "limites": ["Historique déjà exploré, sélection après observation.",
                           "Capital réinitialisé par tranche et groupe. Couverture incomplète possible."]}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
