"""Compare les portefeuilles avec sélection globale ou au signal des connexions L2."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_diagnostic_connexions_l2 import connexion_au_signal  # noqa: E402
from codex_portefeuille_delai import _sources, portefeuille  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_book_index import figer_carnets, oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_coffre_vers_labo import une_seule_connexion_par_coin  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402

DELAI_MS = 250
HORIZON_MS = 120_000


def sources() -> dict:
    chemins = ("tools/codex_portefeuille_connexion_au_signal.py", "tools/codex_diagnostic_connexions_l2.py",
               "tools/codex_portefeuille_delai.py", "src/hl_observer/backtesting/copy_vault_coffre_vers_labo.py")
    return {"replay": _sources(), "outils": {p: hashlib.sha256((RACINE / p).read_bytes()).hexdigest()
                                           for p in chemins}}


def groupes_complets(livres: list[dict]) -> dict:
    """Conserve aussi les lignes invalides attribuables à une identité native."""
    groupes = defaultdict(list)
    for row in livres:
        connexion, epoch = row.get("connection_id"), row.get("l2_gap_epoch")
        if ("connection_id_observee" not in row and isinstance(connexion, str) and connexion
                and not connexion.startswith("chaine:") and type(epoch) is int and epoch >= 0):
            groupes[(connexion, epoch)].append(row)
    return {cle: figer_carnets(rows) for cle, rows in groupes.items()}


def portefeuille_causal(ordres: list[dict], livres: dict[str, list[dict]]) -> dict:
    groupes = {coin: groupes_complets(rows) for coin, rows in livres.items()}
    executer = replay.execute_metaorder

    def router(ordre, carnet, **kwargs):
        cle = connexion_au_signal(carnet, ordre["signal_ts_ms"])
        if cle is None:
            return None, "L2_CONNECTION_IDENTITY_INCOMPLETE"
        return executer(ordre, groupes.get(ordre["coin"], {}).get(cle, []), **kwargs)

    # Le grand livre, les coûts et les contraintes restent ceux du replay existant.
    with patch.object(replay, "execute_metaorder", router):
        return portefeuille(ordres, livres, delai=DELAI_MS, horizon=HORIZON_MS)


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
    try:
        global_ = portefeuille(ordres, selection, delai=DELAI_MS, horizon=HORIZON_MS)
        causal = portefeuille_causal(ordres, livres)
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"tranche": tranche.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "audit_global": audit,
            "global": global_, "causal": causal}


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
    rapport = {"statut": "PAPER_EXPLORATOIRE_ADAPTATIF", "preuve_economique": False, "sources": code,
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(), "resultats": resultats,
               "limite": "Tranches déjà examinées pour l'admission. Capital réinitialisé par tranche. "
                         "Les sorties manquantes et coûts inconnus empêchent une preuve économique."}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
