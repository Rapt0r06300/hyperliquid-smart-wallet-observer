"""Compare des tailles PAPER fixes avec le replay Copy-Vault canonique."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE, RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_diagnostic_tfi_copyvault import _selectionner  # noqa: E402
from codex_etude_rejeu_telechargements import charger_livres  # noqa: E402
from codex_portefeuille_delai import _sources  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_book_index import oublier_les_index  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.backtesting.copy_vault_protocol import NOTIONAL_USD  # noqa: E402
from hl_observer.backtesting.copy_vault_replay_coverage import couverture_replay  # noqa: E402
from hl_observer.research.semantic_availability import _fill_observe  # noqa: E402


def sources() -> dict:
    noms = ("codex_etude_taille_portefeuille.py", "codex_diagnostic_tfi_copyvault.py",
            "codex_etude_rejeu_telechargements.py", "codex_portefeuille_delai.py")
    return {"replay": _sources(),
            "outils": {nom: hashlib.sha256((RACINE / "tools" / nom).read_bytes()).hexdigest()
                       for nom in noms},
            "admission": hashlib.sha256(
                (RACINE / "src/hl_observer/research/semantic_availability.py").read_bytes()
            ).hexdigest()}


def rejouer(ordres: list[dict], livres: dict[str, list[dict]], *, taille: float,
            delai: int, horizon: int) -> dict:
    """Le moteur existant valorise chaque taille et tient le grand livre partagé."""
    if (type(taille) not in (int, float) or not math.isfinite(taille)
            or not 0 < taille <= NOTIONAL_USD or type(delai) is not int or delai < 0
            or type(horizon) is not int or horizon <= 0):
        raise ValueError("taille, délai ou horizon invalide")
    executer = replay.execute_metaorder

    def execution(*args, **kwargs):
        return executer(*args, **kwargs, notional_usd=taille, copy_delay_ms=delai)

    try:
        # Processus d'étude isolé, sans exécution simultanée dans ce processus.
        with patch.object(replay, "execute_metaorder", execution):
            trades, comptes = replay.replay_metaorders(
                ordres, livres, horizon_ms=horizon, require_causal_observation=True,
                require_local_forward_source=False, economic_mode="EXPLORATORY",
            )
    finally:
        oublier_les_index()
    couverture = couverture_replay(comptes)
    bilan = replay.summarize(trades) if trades else {}
    mesurable = (couverture["status"] == "NO_UNRESOLVED_REJECTION" and bool(trades)
                 and bilan.get("portfolio_financeability_ok") is True
                 and bilan.get("economic_reconciliation_ok") is True
                 and bilan.get("funding_reconciliation_ok") is True)
    return {"taille_usd": taille, "positions": len(trades), "comptes": comptes,
            "couverture": couverture, "pnl_paper_exploratoire_exact_usd":
            bilan.get("net_after_carry_usd_exact_decimal") if mesurable else None,
            "preuve_economique": False}


def etudier(tranche: Path, config: dict) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if (manifeste.get("source_du_corpus") != "TELECHARGEMENTS"
            or any(manifeste.get(k) != config[k] for k in ("sha256_metaordres", "sha256_carnets"))):
        raise ValueError("tranche différente du préengagement externe")
    tailles = config["tailles_usd"]
    if (not isinstance(tailles, list) or not 1 <= len(tailles) <= 4
            or any(type(t) not in (int, float) or not math.isfinite(t)
                   or not 0 < t <= NOTIONAL_USD for t in tailles)
            or len(set(tailles)) != len(tailles)):
        raise ValueError("tailles invalides ou dupliquées")
    ordres = _selectionner(tranche, config["limite"], config["signal_min_ms"])
    if any(not _fill_observe(ordre, externe=True) for ordre in ordres):
        raise ValueError("signal externe non admissible")
    livres = charger_livres(tranche, {ordre["coin"] for ordre in ordres})
    resultats = [rejouer(ordres, livres, taille=t, delai=config["delai_ms"],
                         horizon=config["horizon_ms"]) for t in tailles]
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée pendant l'étude")
    return {"signaux": len(ordres), "resultats": resultats, "preuve_economique": False,
            "limite": "Échantillon externe exploratoire, capital indépendant par taille. "
                      "Aucune preuve SAFE ou forward."}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    brut = a.predeclaration.read_bytes()
    config = json.loads(brut)
    reference = a.reference.read_bytes()
    empreintes = sources()
    if (config.get("sources") != empreintes or config.get("mode") != "EXPLORATORY_EXTERNAL"
            or config.get("tranche") != a.tranche.name
            or config.get("reference_sha256") != hashlib.sha256(reference).hexdigest()):
        raise ValueError("préengagement incompatible")
    lignes = json.loads(reference).get("tranches")
    if not isinstance(lignes, list):
        raise ValueError("référence invalide")
    correspondances = [t for t in lignes if isinstance(t, dict) and t.get("tranche") == a.tranche.name]
    if len(correspondances) != 1 or any(correspondances[0].get(k) != config.get(k)
            for k in ("sha256_metaordres", "sha256_carnets")):
        raise ValueError("tranche non liée à la référence")
    rapport = etudier(a.tranche, config)
    if (sources() != empreintes or a.predeclaration.read_bytes() != brut
            or a.reference.read_bytes() != reference):
        raise ValueError("sources, référence ou préengagement modifiés")
    rapport.update({"sources": empreintes, "predeclaration_sha256": hashlib.sha256(brut).hexdigest(),
                    "mode": "EXPLORATORY_EXTERNAL"})
    with a.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"signaux": rapport["signaux"], "resultats": [
        {"taille_usd": r["taille_usd"], "positions": r["positions"],
         "couverture": r["couverture"]["status"]} for r in rapport["resultats"]
    ]}, ensure_ascii=True))


if __name__ == "__main__":
    main()
