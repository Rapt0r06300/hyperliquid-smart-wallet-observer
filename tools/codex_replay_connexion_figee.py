"""Compare en PAPER une connexion L2 fixée au signal au replay existant."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_diagnostic_connexions_l2 import connexion_au_signal, groupes_par_identite  # noqa: E402
from codex_portefeuille_delai import _sources, portefeuille  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402


def selecteur(executer):
    """La connexion est choisie au signal pour chaque ordre, sans examiner son résultat."""
    cache = {}

    def selectionner(ordre, livres, **options):
        cle = connexion_au_signal(livres, ordre["signal_ts_ms"])
        if cle is None:
            return None, "REFERENCE_CONNECTION_UNPROVEN"
        identifiant = id(livres)
        if identifiant not in cache:
            cache[identifiant] = (livres, groupes_par_identite(livres))
        candidats = cache[identifiant][1].get(cle)
        if not candidats:
            return None, "REFERENCE_CONNECTION_UNPROVEN"
        return executer(ordre, candidats, **options)

    return selectionner


def empreintes() -> dict:
    chemins = ("tools/codex_replay_connexion_figee.py", "tools/codex_diagnostic_connexions_l2.py",
               "tools/codex_portefeuille_delai.py")
    return {"replay": _sources(), "outils": {p: hashlib.sha256((RACINE / p).read_bytes()).hexdigest()
                                            for p in chemins}}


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
            livres[coin] = bloc["carnets"]
    executer = replay.execute_metaorder
    try:
        temoin = portefeuille(ordres, livres, delai=60_000, horizon=120_000)
        # Le remplacement est limité au processus de recherche mono-thread.
        with patch.object(replay, "execute_metaorder", selecteur(executer)):
            variante = portefeuille(ordres, livres, delai=60_000, horizon=120_000)
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"tranche": tranche.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "temoin": temoin, "variante": variante}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dossier", type=Path)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--predeclaration", type=Path, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    ref, pre, sources = args.reference.read_bytes(), args.predeclaration.read_bytes(), empreintes()
    config = json.loads(pre)
    if (config["sources"] != sources or config["reference_sha256"] != hashlib.sha256(ref).hexdigest()
            or (config["delai_ms"], config["horizon_ms"]) != (60_000, 120_000)):
        raise ValueError("prédéclaration incompatible")
    resultats, vus = [], set()
    for tranche in json.loads(ref)["tranches"]:
        nom = tranche["tranche"]
        if (not isinstance(nom, str) or Path(nom).name != nom or "/" in nom or "\\" in nom
                or not nom.startswith("t") or nom in vus
                or (args.dossier / nom).resolve().parent != args.dossier.resolve()):
            raise ValueError("tranche invalide")
        vus.add(nom)
        resultat = etudier(args.dossier / nom)
        if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
        resultats.append(resultat)
        print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if not resultats or sources != empreintes() or ref != args.reference.read_bytes() or pre != args.predeclaration.read_bytes():
        raise ValueError("entrées modifiées ou vides")
    rapport = {"statut": "EXPLORATOIRE_LOCAL", "preuve_economique": False, "sources": sources,
               "reference_sha256": hashlib.sha256(ref).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(), "tranches": resultats,
               "limite": "Capital réinitialisé par tranche. Les refus non résolus censurent le PnL."}
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
