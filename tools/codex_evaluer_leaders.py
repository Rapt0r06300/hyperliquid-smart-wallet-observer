"""Évalue le modèle de leaders existant sur les courbes locales, sans ordre ni promotion."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))
if str(RACINE) not in sys.path:
    sys.path.insert(0, str(RACINE))

from hl_observer.backtesting import copy_vault_leader_model as modele  # noqa: E402
from hl_observer.backtesting import copy_vault_persistence as persistance  # noqa: E402
from tools import etude_copiabilite as etude  # noqa: E402


def evaluer(racine: Path) -> dict:
    config = persistance.PersistenceConfig(bootstrap_samples=300, permutation_samples=300)
    shards, exclus = etude.select_shards(racine, {"vault_portfolio": ""})
    if not shards["vault_portfolio"]:
        return {"statut": "UNMEASURABLE", "raison": "Aucun shard de portefeuille vérifié", "exclus": len(exclus)}
    identite = etude.experiment_identity(racine, shards, config, "vault_portfolio")
    sources = (Path(__file__), Path(modele.__file__), Path(persistance.__file__))
    identite["config_sha256"] = hashlib.sha256(json.dumps(
        [config.as_dict(), modele.LeaderModelConfig().as_dict()], sort_keys=True).encode()).hexdigest()
    identite = etude.inclure_sources_dans_identite(identite, {str(p.name): etude._sha256_file(p) for p in sources})
    lignes = list(etude.load_snapshots(shards["vault_portfolio"]))
    courbes = etude.fusionner_points(lignes)
    rotation = persistance.turnover_per_day(lignes, courbes)
    resultat = modele.run_leader_model_study(courbes, turnover_per_day=rotation, persistence=config)
    # Les données lues doivent encore correspondre aux empreintes sélectionnées.
    if any(etude._sha256_file(Path(s["path"])) != s["sha256"] for s in shards["vault_portfolio"]):
        raise ValueError("corpus modifié pendant l'étude")
    return {"statut": "EXPLORATOIRE_LOCAL", "identite": identite, "exclus": len(exclus),
            "resultat": etude._jsonable(resultat), "limites": ["Courbes historiques de vaults, biais de survivance possible.",
            "La réplication et les coûts sont approximatifs. Aucun PnL PAPER démontré.",
            "Bootstrap et permutations limités à 300 répétitions pour cette étude exploratoire."]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=RACINE)
    args = parser.parse_args()
    print(json.dumps(evaluer(args.root), ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
