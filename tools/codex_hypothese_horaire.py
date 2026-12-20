"""Étude historique de l'hypothèse L2 à 15 min hors règlement de funding."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_hypothese_l2 import DELAI_MS, etudier  # noqa: E402
from codex_identite_etude import identite_etude  # noqa: E402

HORIZON = 900_000
OUTILS = ("tools/codex_hypothese_horaire.py", "tools/codex_hypothese_l2.py",
          "tools/derive_apres_signal.py", "tools/codex_portefeuille_delai.py")
PARAMETRES = {"delai_ms": DELAI_MS, "horizon_ms": HORIZON, "seuil_penche": 0.2,
              "seuil_usd": 100, "marches": ["BTC", "ETH", "SOL", "HYPE"],
              "eviter_reglement_possible": True}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier", type=Path)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut, pre = a.reference.read_bytes(), a.predeclaration.read_bytes()
    config = json.loads(pre)
    identite = identite_etude(RACINE, OUTILS)
    if config.get("parametres") != PARAMETRES or config.get("identite_etude") != identite:
        raise ValueError("préférence ou sources différentes de la prédéclaration")
    resultats, vus = [], set()
    for tranche in json.loads(brut)["tranches"]:
        nom = tranche["tranche"]
        if not isinstance(nom, str) or Path(nom).name != nom or not nom.startswith("t") or nom in vus:
            raise ValueError("tranche invalide ou dupliquée")
        vus.add(nom)
        resultat = etudier(a.dossier / nom, horizon=HORIZON, eviter_reglement=True)
        if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
        resultats.append(resultat)
    if (not resultats or identite_etude(RACINE, OUTILS) != identite or brut != a.reference.read_bytes()
            or pre != a.predeclaration.read_bytes()):
        raise ValueError("sources ou entrées modifiées")
    rapport = {"portee": "REPLAY_HISTORIQUE_EXPLORATOIRE", "preuve_economique": False,
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
               "reference_sha256": hashlib.sha256(brut).hexdigest(), "identite_etude": identite,
               "parametres": PARAMETRES, "limites": ["Hypothèse postérieure à l'exploration historique.",
               "Capital réinitialisé par tranche. Les observations absentes restent des refus.",
               "Le témoin applique aussi la fenêtre horaire. Aucun forward ni promotion."],
               "tranches": resultats}
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Étude écrite : {a.sortie}", flush=True)


if __name__ == "__main__":
    main()
