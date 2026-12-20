"""Compare hors ligne le substitut complet et borné sur un même bloc futur."""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE) not in sys.path:
    sys.path.insert(0, str(RACINE))

from hl_observer.backtesting import copy_vault_labo_substitut as substitut  # noqa: E402
from tools import labo_banc_prediction as banc  # noqa: E402
from tools import labo_cerveau as cerveau  # noqa: E402


def mesurer(journal: Path, empreinte_attendue: str) -> dict:
    if journal.stat().st_size > 128 * 1024 * 1024:
        raise ValueError("journal au-delà du budget de lecture")
    brut = journal.read_bytes()
    empreinte = hashlib.sha256(brut).hexdigest()
    if empreinte != empreinte_attendue:
        raise ValueError("empreinte du journal différente")
    lignes = brut.splitlines()
    if len(lignes) < 704:
        raise ValueError("704 lignes requises")
    essais = [cerveau.alleger(json.loads(ligne)) for ligne in lignes[:704]]
    domaines, _ = cerveau.moteur_du_labo()
    strates = cerveau.strates(domaines)
    domaines = cerveau.domaines_utiles(domaines)
    passe, bloc = essais[:512], essais[512:]
    _, cibles = banc._preparer_bloc_causal(passe, bloc, strates)
    valides = [(e, c) for e, c in zip(bloc, cibles, strict=True) if c is not None]
    if len(valides) < banc.MESURES_MIN_PAR_BLOC:
        raise ValueError("bloc de test insuffisant")
    train = substitut.essais_a_mise_egale(passe, strates)
    ancien_max = substitut.NOTES_MAX
    mesures = {}
    try:
        # La comparaison complète est limitée aux 512 lignes du préfixe ci-dessus.
        for nom, borne in (("complet", 512), ("borne", ancien_max)):
            substitut.NOTES_MAX = borne
            temps = []
            for _ in range(3):
                debut = time.perf_counter()
                modele = substitut.Substitut(domaines)
                if not modele.ajuster(train):
                    raise ValueError(f"ajustement refusé : {modele.motif_refus}")
                predictions, _ = modele.prevoir([e["parameters"] for e, _ in valides])
                temps.append(time.perf_counter() - debut)
            vraies = [c for _, c in valides]
            mesures[nom] = {
                "notes_utilisees": modele.support["notes_utilisees"],
                "temps_median_s": round(statistics.median(temps), 4),
                "rang": banc._correlation_de_rang(predictions, vraies),
                "quart": banc._taux_meilleur_quart(predictions, vraies)[0],
            }
    finally:
        substitut.NOTES_MAX = ancien_max
    return {"sha256_journal": empreinte, "lignes_train": 512, "lignes_test": 192,
            "test_mesurable": len(valides), "mesures": mesures,
            "portee": "COMPARAISON_PREDICTIVE_EXPLORATOIRE_UNE_CAMPAGNE"}


def main() -> None:
    parseur = argparse.ArgumentParser(description=__doc__)
    parseur.add_argument("journal", type=Path)
    parseur.add_argument("--sha256", required=True)
    args = parseur.parse_args()
    print(json.dumps(mesurer(args.journal, args.sha256), ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
