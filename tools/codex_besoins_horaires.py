"""Localise les données manquantes du replay horaire sans modifier la collecte."""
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

import codex_hypothese_l2 as etude  # noqa: E402
from codex_continuite_reference import indexer_identites, livres_de_reference  # noqa: E402
from codex_diagnostic_couverture import diagnostiquer, priorites_observees, verifier_decompte  # noqa: E402
from codex_identite_etude import identite_etude  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402

OUTILS = ("tools/codex_besoins_horaires.py", "tools/codex_hypothese_l2.py", "tools/derive_apres_signal.py",
          "tools/codex_diagnostic_couverture.py", "tools/codex_continuite_reference.py")


def diagnostiquer_modes(ordres: list[dict], livres: dict, *, delai: int, horizon: int) -> dict:
    groupes = {coin: indexer_identites(replay.liste_des_carnets(rows)) for coin, rows in livres.items()}
    executer = replay.execute_metaorder

    def sur_reference(ordre, rows, **options):
        if replay.index_des_carnets(rows).points_de_controle(str(ordre.get("metaorder_id") or "")):
            selection = rows
        else:
            selection = livres_de_reference(ordre, rows, groupes.get(ordre.get("coin"), {})) or []
        return executer(ordre, selection, **options)

    return {"standard": diagnostiquer(ordres, livres, delai=delai, horizon=horizon, executer=executer),
            "connexion_reference": diagnostiquer(ordres, livres, delai=delai, horizon=horizon,
                                                  executer=sur_reference)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut = a.reference.read_bytes()
    reference = json.loads(brut)
    identite = identite_etude(RACINE, OUTILS)
    resultats, vus = [], set()
    with patch.object(etude, "portefeuille", diagnostiquer_modes):
        for tranche in reference["tranches"]:
            nom = tranche["tranche"]
            if not isinstance(nom, str) or Path(nom).name != nom or not nom.startswith("t") or nom in vus:
                raise ValueError("tranche invalide ou dupliquée")
            vus.add(nom)
            resultat = etude.etudier(a.dossier / nom, horizon=900_000, eviter_reglement=True)
            if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
                raise ValueError("tranche différente du témoin")
            for groupe in ("candidat", "temoin"):
                for mode in ("standard", "connexion_reference"):
                    verifier_decompte(resultat[groupe][mode], tranche[groupe][mode]["comptage"])
            resultats.append(resultat)
    if not resultats or identite_etude(RACINE, OUTILS) != identite or brut != a.reference.read_bytes():
        raise ValueError("sources ou référence modifiées")
    priorites = {g: {m: priorites_observees([t[g][m] for t in resultats])
                      for m in ("standard", "connexion_reference")} for g in ("candidat", "temoin")}
    rapport = {"portee": "BESOINS_DONNEES_EXPLORATOIRES", "preuve_economique": False,
               "reference_sha256": hashlib.sha256(brut).hexdigest(), "identite_etude": identite,
               "priorites": priorites, "tranches": resultats,
               "limites": ["Les refus indiquent des besoins d'investigation historiques.",
                           "Aucune modification de collecteur ni estimation de gain économique."]}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Diagnostic écrit : {a.sortie}", flush=True)

if __name__ == "__main__":
    main()
