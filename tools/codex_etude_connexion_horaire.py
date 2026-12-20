"""Compare deux sélections de carnets sur l'hypothèse horaire, hors ligne."""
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
from codex_identite_etude import identite_etude  # noqa: E402
from codex_portefeuille_delai import portefeuille as standard  # noqa: E402
from codex_portefeuille_reference import portefeuille as reference_connexion  # noqa: E402

OUTILS = ("tools/codex_etude_connexion_horaire.py", "tools/codex_hypothese_l2.py",
          "tools/derive_apres_signal.py", "tools/codex_portefeuille_delai.py",
          "tools/codex_portefeuille_reference.py", "tools/codex_continuite_reference.py")
HYPOTHESE = "docs/quant/RESEARCH_CODEX_HYPOTHESE_HORAIRE_20261215_PREDECLARATION.json"


def comparer(ordres: list[dict], livres: dict, *, delai: int, horizon: int) -> dict:
    """Les deux replays utilisent les mêmes ordres et le même capital initial."""
    return {"standard": standard(ordres, livres, delai=delai, horizon=horizon),
            "connexion_reference": reference_connexion(ordres, livres, delai=delai, horizon=horizon)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut, pre = a.reference.read_bytes(), a.predeclaration.read_bytes()
    hypothese = (RACINE / HYPOTHESE).read_bytes()
    identite = identite_etude(RACINE, OUTILS)
    config = json.loads(pre)
    def sha(contenu: bytes) -> str:
        return hashlib.sha256(contenu).hexdigest()
    if (config.get("identite_etude") != identite or config.get("reference_sha256") != sha(brut)
            or config.get("hypothese_sha256") != sha(hypothese)):
        raise ValueError("prédéclaration incompatible")
    resultats, vus = [], set()
    with patch.object(etude, "portefeuille", comparer):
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
    rapport = {"portee": "CONNEXION_EXPLORATOIRE", "preuve_economique": False,
               "identite_etude": identite, "reference_sha256": sha(brut), "predeclaration_sha256": sha(pre),
               "hypothese_sha256": sha(hypothese), "tranches": resultats,
               "limites": ["Sélection de connexion à la référence, sans utiliser les sorties pour la choisir.",
                           "Les résultats censurés ne permettent pas de classer les politiques par PnL.",
                           "Capital réinitialisé par tranche, historique déjà exploré."]}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Étude de connexion écrite : {a.sortie}", flush=True)

if __name__ == "__main__":
    main()
