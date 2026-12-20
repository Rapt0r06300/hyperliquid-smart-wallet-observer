"""Compare des tailles PAPER sur l'hypothèse horaire, hors ligne et sans promotion."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

import codex_hypothese_l2 as etude  # noqa: E402
from codex_identite_etude import identite_etude  # noqa: E402
from codex_portefeuille_delai import portefeuille  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402

TAILLES = (24.0, 40.0, 50.0, 75.0)
OUTILS = ("tools/codex_etude_tailles_horaire.py", "tools/codex_hypothese_l2.py",
          "tools/derive_apres_signal.py", "tools/codex_portefeuille_delai.py")
HYPOTHESE = "docs/quant/RESEARCH_CODEX_HYPOTHESE_HORAIRE_20261215_PREDECLARATION.json"


def portefeuille_taille(ordres: list[dict], livres: dict, *, delai: int, horizon: int) -> dict:
    """Injecte le notionnel au replay canonique dans ce processus d'étude seulement."""
    executer = replay.execute_metaorder
    resultats = {}
    for taille in TAILLES:
        if not math.isfinite(taille) or not 0 < taille <= 100:
            raise ValueError("taille incompatible avec le capital PAPER")

        def executer_taille(*args, _taille=taille, **options):
            if "notional_usd" in options:
                raise ValueError("notionnel déjà fourni au replay")
            return executer(*args, **options, notional_usd=_taille)

        with patch.object(replay, "execute_metaorder", executer_taille):
            resultats[str(taille)] = portefeuille(ordres, livres, delai=delai, horizon=horizon)
    return resultats


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut, pre = a.reference.read_bytes(), a.predeclaration.read_bytes()
    identite = identite_etude(RACINE, OUTILS)
    config = json.loads(pre)
    hypothese = (RACINE / HYPOTHESE).read_bytes()
    if config.get("identite_etude") != identite or config.get("tailles_usd") != list(TAILLES):
        raise ValueError("prédéclaration incompatible")
    if config.get("reference_sha256") != hashlib.sha256(brut).hexdigest():
        raise ValueError("référence différente de la prédéclaration")
    if config.get("hypothese_sha256") != hashlib.sha256(hypothese).hexdigest():
        raise ValueError("hypothèse différente de la prédéclaration")
    resultats, vus = [], set()
    with patch.object(etude, "portefeuille", portefeuille_taille):
        for tranche in json.loads(brut)["tranches"]:
            nom = tranche["tranche"]
            if not isinstance(nom, str) or Path(nom).name != nom or not nom.startswith("t") or nom in vus:
                raise ValueError("tranche invalide ou dupliquée")
            vus.add(nom)
            resultat = etude.etudier(a.dossier / nom, horizon=900_000, eviter_reglement=True)
            if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
                raise ValueError("tranche différente du témoin")
            resultats.append(resultat)
    if (not resultats or identite_etude(RACINE, OUTILS) != identite or brut != a.reference.read_bytes()
            or pre != a.predeclaration.read_bytes() or hypothese != (RACINE / HYPOTHESE).read_bytes()):
        raise ValueError("sources ou entrées modifiées")
    rapport = {"portee": "TAILLES_EXPLORATOIRES", "preuve_economique": False, "tailles_usd": TAILLES,
               "identite_etude": identite, "reference_sha256": hashlib.sha256(brut).hexdigest(),
               "hypothese_sha256": hashlib.sha256(hypothese).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(), "tranches": resultats,
               "limites": ["Capital réinitialisé par tranche et taille.",
                           "Les résultats censurés ne permettent pas de classer les tailles par PnL.",
                           "Comparaison exploratoire après sélection de l'hypothèse sur cet historique."]}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Étude des tailles écrite : {a.sortie}", flush=True)

if __name__ == "__main__":
    main()
