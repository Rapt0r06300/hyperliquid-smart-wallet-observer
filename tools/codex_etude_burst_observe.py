"""Compare des groupes de fills connus au signal avec le replay PAPER existant."""
from __future__ import annotations

import argparse
import hashlib
import inspect
import json
from pathlib import Path
from typing import Any

from codex_portefeuille_delai import _sources, portefeuille

from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee
from hl_observer.backtesting.copy_vault_replay_coverage import couverture_replay
from hl_observer.collection.forward_poll_fills import is_local_forward_source


def _dependances_etude() -> dict[str, str]:
    """Lie aussi les règles de classement et de couverture au reçu de l'étude."""
    fonctions = {"couverture_replay": couverture_replay, "source_locale": is_local_forward_source,
                 "verification_tranche": verifier_tranche_preparee, "portefeuille": portefeuille}
    empreintes = {}
    for nom, fonction in fonctions.items():
        fichier = inspect.getsourcefile(fonction)
        if fichier is None:
            raise ValueError(f"source introuvable : {nom}")
        empreintes[nom] = hashlib.sha256(Path(fichier).read_bytes()).hexdigest()
    return empreintes


def nombre_fills_observes(signal: dict[str, Any], fenetre_ms: int) -> int | None:
    """Compte les identités natives reçues dans la fenêtre avant la décision."""
    ts = signal.get("signal_ts_ms")
    membres = signal.get("member_events")
    if (type(ts) is not int or ts <= 0 or type(fenetre_ms) is not int or fenetre_ms <= 0
            or signal.get("causal_forward_eligible") is not True
            or signal.get("signal_time_basis") != "LOCAL_RECEIPT"
            or not is_local_forward_source(signal.get("signal_source"))
            or not isinstance(membres, list) or not membres):
        return None
    vus: dict[str, tuple[int, int]] = {}
    for membre in membres:
        if not isinstance(membre, dict):
            return None
        recu = membre.get("local_receipt_at_ms")
        if type(recu) is not int or recu <= 0:
            return None
        if recu > ts:
            continue
        event_id, exchange = membre.get("event_id"), membre.get("ts_ms")
        if (not isinstance(event_id, str) or not event_id
                or type(exchange) is not int or not 0 < exchange <= recu
                or membre.get("causal_forward_eligible") is not True
                or not is_local_forward_source(membre.get("source"))):
            return None
        if recu < ts - fenetre_ms:
            continue
        if event_id in vus and vus[event_id] != (exchange, recu):
            return None
        vus[event_id] = (exchange, recu)
    premier = signal.get("first_event_id")
    if not vus or not isinstance(premier, str) or premier not in vus:
        return None
    return len(vus)


def etudier(dossier: Path, config: dict[str, Any]) -> dict[str, Any]:
    manifeste = verifier_tranche_preparee(dossier)
    with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
    livres = {}
    with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            if bloc["coin"] in livres or any(r.get("coin") != bloc["coin"] for r in bloc["carnets"]):
                raise ValueError("identité de marché incohérente")
            livres[bloc["coin"]] = bloc["carnets"]
    comptes = [nombre_fills_observes(o, config["lookback_ms"]) for o in ordres]
    groupes = {
        "temoin": [o for o, n in zip(ordres, comptes, strict=True) if n is not None],
        "unique": [o for o, n in zip(ordres, comptes, strict=True) if n == 1],
        "multiple": [o for o, n in zip(ordres, comptes, strict=True)
                     if n is not None and n >= config["minimum_distinct_fills"]],
    }
    resultats = {}
    for nom, selection in groupes.items():
        replay = portefeuille(selection, livres, delai=config["delay_ms"],
                               horizon=config["holding_ms_after_entry"])
        resultats[nom] = {"signaux": len(selection), "replay": replay,
                          "couverture": couverture_replay(replay["comptage"])}
    if verifier_tranche_preparee(dossier) != manifeste:
        raise ValueError("manifeste modifié pendant l'étude")
    return {"tranche": dossier.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "non_classables": comptes.count(None),
            "groupes": resultats}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dossier", type=Path)
    parser.add_argument("--predeclaration", type=Path, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    brut = args.predeclaration.read_bytes()
    config = json.loads(brut)
    if config["minimum_distinct_fills"] != 2 or config["lookback_ms"] <= 0:
        raise ValueError("configuration de groupes invalide")
    sources = _sources()
    dependances = _dependances_etude()
    script_sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    replay_sha = hashlib.sha256(Path(__file__).with_name("codex_portefeuille_delai.py").read_bytes()).hexdigest()
    dossiers = sorted(d for d in args.dossier.glob("t*") if d.is_dir())
    indices = config["tranche_indices_zero_based"]
    if not indices or len(set(indices)) != len(indices) or any(type(i) is not int or not 0 <= i < len(dossiers) for i in indices):
        raise ValueError("indices de tranches invalides")
    resultats = []
    for i in indices:
        resultats.append(etudier(dossiers[i], config))
        print(f"Tranche {len(resultats)}/{len(indices)} terminée", flush=True)
    if (sources != _sources() or dependances != _dependances_etude() or brut != args.predeclaration.read_bytes()
            or script_sha != hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
            or replay_sha != hashlib.sha256(Path(__file__).with_name("codex_portefeuille_delai.py").read_bytes()).hexdigest()):
        raise ValueError("sources modifiées pendant l'étude")
    rapport = {"statut": "EXPLORATOIRE_LOCAL", "economiquement_prouve": False,
               "predeclaration_sha256": hashlib.sha256(brut).hexdigest(), "outil_sha256": script_sha,
               "outil_replay_sha256": replay_sha, "sources_sha256": sources, "resultats": resultats,
               "dependances_sha256": dependances,
               "limites": ["Les groupes sont sélectionnés rétrospectivement dans des métaordres préparés.",
                           "Les résultats partiels peuvent être censurés. Aucun résultat ne vaut preuve SAFE ou forward.",
                           "Capital réinitialisé par tranche et groupe, délai simulé."]}
    with args.sortie.open("x", encoding="utf-8") as sortie:
        json.dump(rapport, sortie, ensure_ascii=False, indent=2, allow_nan=False)
        sortie.write("\n")


if __name__ == "__main__":
    main()
