"""Localise les refus du replay avant admission, sans modifier la collecte."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_portefeuille_delai import _sources  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting import copy_vault_executable_execution as execution  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.collection.forward_poll_fills import is_local_forward_source  # noqa: E402


def decomposer_rupture(ordre: dict, livres: list[dict], *, delai: int, horizon: int, raison: str) -> str:
    """Localise une frontière sur les trois carnets choisis par le moteur, sans les substituer."""
    points, refus = execution._exact_checkpoint_triplet(
        ordre, livres, horizon_ms=horizon, copy_delay_ms=delai,
        max_reference_lag_ms=replay.MAX_REFERENCE_LAG_MS, max_target_lag_ms=replay.MAX_TARGET_LAG_MS,
    )
    if refus not in (None, "REFERENCE_NOT_AVAILABLE_AT_SIGNAL"):
        raise ValueError(f"points de contrôle incompatibles : {refus}")
    if points is None:
        continus, refus = replay.index_des_carnets(livres).continus()
        if refus:
            raise ValueError(f"carnets continus indisponibles : {refus}")
        index = replay.index_des_carnets(continus)
        signal = ordre["signal_ts_ms"]
        reference, _ = replay._last_at_or_before(continus, signal, replay.MAX_REFERENCE_LAG_MS, index)
        entree, _ = replay._first_at_or_after(continus, signal + delai, replay.MAX_TARGET_LAG_MS, index)
        if entree is None:
            raise ValueError("entrée absente après refus de continuité")
        sortie, _ = replay._first_at_or_after(
            continus, entree["ts_ms"] + horizon, replay.MAX_TARGET_LAG_MS, index,
        )
    else:
        reference, entree, sortie = points[:3]
    if reference is None or sortie is None:
        raise ValueError("triplet absent après refus de continuité")
    trio = (reference, entree, sortie)
    if execution._observed_book_epoch_rejection(trio, require_proven_identity=True) != raison:
        raise ValueError("refus de continuité non reproduit sur le triplet")
    champ = "connection_id" if raison == "L2_CONNECTION_GAP_CROSSED" else "l2_gap_epoch"
    a, b, c = (row[champ] for row in trio)
    if a != b and b != c:
        return "DEUX_TRANSITIONS"
    return "REFERENCE_VERS_ENTREE" if a != b else "ENTREE_VERS_SORTIE"


def diagnostiquer(ordres: list[dict], livres: dict, *, delai: int, horizon: int,
                  executer: Any = replay.execute_metaorder, analyser_ruptures: bool = False) -> dict:
    """Compte chaque signal avant admission au portefeuille, sans estimer de PnL."""
    total: Counter[str] = Counter()
    par_marche: dict[str, Counter[str]] = defaultdict(Counter)
    par_heure: dict[str, Counter[str]] = defaultdict(Counter)
    transitions: dict[str, Counter[str]] = defaultdict(Counter)
    for ordre in ordres:
        ts = ordre.get("signal_ts_ms")
        coin = ordre.get("coin")
        if type(ts) is not int or ts <= 0 or not isinstance(coin, str) or not coin:
            total["SIGNAL_IDENTITE_OU_HEURE_INVALIDE"] += 1
            continue
        heure = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:00Z")
        if not is_local_forward_source(ordre.get("signal_source")) or ordre.get("signal_time_basis") != "LOCAL_RECEIPT":
            raison = "NON_LOCAL_FORWARD_SOURCE"
        elif ordre.get("causal_forward_eligible") is not True:
            raison = "NON_CAUSAL_FORWARD_SIGNAL"
        else:
            trade, refus = executer(ordre, replay.liste_des_carnets(livres.get(coin, [])), horizon_ms=horizon,
                                    copy_delay_ms=delai, require_causal_books=True)
            raison = "EXECUTION_CANDIDATE" if trade is not None else str(refus or "REFUS_NON_IDENTIFIE")
            if analyser_ruptures and raison in {"L2_CONNECTION_GAP_CROSSED", "L2_GAP_EPOCH_CROSSED"}:
                livres_coin = replay.liste_des_carnets(livres.get(coin, []))
                transition = decomposer_rupture(ordre, livres_coin, delai=delai, horizon=horizon, raison=raison)
                transitions[raison][transition] += 1
        total[raison] += 1
        par_marche[coin][raison] += 1
        par_heure[heure][raison] += 1
    return {"total": dict(sorted(total.items())),
            "transitions_de_continuite": {k: dict(sorted(v.items())) for k, v in sorted(transitions.items())},
            "par_marche": {k: dict(sorted(v.items())) for k, v in sorted(par_marche.items())},
            "par_heure_utc": {k: dict(sorted(v.items())) for k, v in sorted(par_heure.items())}}


def lire_tranche(dossier: Path, *, attendu: dict, delai: int, horizon: int) -> dict:
    manifeste = verifier_tranche_preparee(dossier)
    for cle in ("sha256_metaordres", "sha256_carnets"):
        if manifeste.get(cle) != attendu.get(cle) or not manifeste.get(cle):
            raise ValueError(f"{dossier.name} : identité {cle} différente du rapport")
    with (dossier / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
    livres = {}
    with (dossier / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(r.get("coin") != coin for r in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = bloc["carnets"]
    resultat = diagnostiquer(ordres, livres, delai=delai, horizon=horizon, analyser_ruptures=True)
    if verifier_tranche_preparee(dossier) != manifeste:
        raise ValueError("tranche modifiée pendant le diagnostic")
    return {"tranche": dossier.name, **{k: manifeste[k] for k in ("sha256_metaordres", "sha256_carnets")},
            **resultat}


def verifier_decompte(diagnostic: dict, reference: dict) -> None:
    """Les refus avant admission doivent retrouver exactement ceux du replay de référence."""
    total = diagnostic["total"]
    if sum(total.values()) != reference.get("metaorders_considered"):
        raise ValueError("nombre de signaux différent du replay de référence")
    for raison, nombre in total.items():
        if raison != "EXECUTION_CANDIDATE" and reference.get(raison, 0) != nombre:
            raise ValueError(f"refus {raison} différent du replay de référence")
    admissions = sum(reference.get(k, 0) for k in (
        "completed_positions", "portfolio_capacity_rejected", "capital_margin_rejected",
        "capital_cost_reserve_rejected", "capital_accounting_unmeasurable", "capital_finalization_rejected",
        "DUPLICATE_TRADE_ID_REJECTED",
    ))
    if total.get("EXECUTION_CANDIDATE", 0) != admissions:
        raise ValueError("candidats avant admission différents du replay de référence")


def priorites_observees(tranches: list[dict]) -> list[dict]:
    """Classe les obstacles historiques par nombre de signaux, sans modifier la collecte."""
    actions = {
        "L2_CONNECTION_GAP_CROSSED": "Vérifier la continuité des connexions entre référence, entrée et sortie",
        "L2_GAP_EPOCH_CROSSED": "Vérifier les ruptures et la reprise de l’époque L2",
        "NO_OBSERVED_BOOK_FOR_COIN": "Vérifier la présence de carnets observés pour ce marché",
        "STALE_OR_MISSING_REFERENCE_BOOK": "Vérifier la fraîcheur des carnets de référence",
        "STALE_OR_MISSING_ENTRY_BOOK": "Vérifier la fraîcheur des carnets d’entrée",
        "STALE_OR_MISSING_EXIT_BOOK": "Vérifier la fraîcheur des carnets de sortie",
        "FUNDING_RATES_UNAVAILABLE": "Vérifier la couverture des règlements et des oracles de funding",
        "NON_LOCAL_FORWARD_SOURCE": "Vérifier la provenance locale des signaux forward",
        "NON_CAUSAL_FORWARD_SIGNAL": "Vérifier les horodatages de réception des signaux forward",
    }
    compte: Counter[tuple[str, str]] = Counter()
    for tranche in tranches:
        for coin, raisons in tranche["par_marche"].items():
            for raison, nombre in raisons.items():
                if raison in actions:
                    compte[coin, raison] += nombre
    return [{"marche": coin, "motif": raison, "signaux": nombre, "action": actions[raison]}
            for (coin, raison), nombre in sorted(compte.items(), key=lambda item: (-item[1], item[0]))]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dossier", type=Path)
    parser.add_argument("--rapport", type=Path, required=True)
    parser.add_argument("--predeclaration", type=Path, required=True)
    parser.add_argument("--delai-ms", type=int, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    brut, pre = args.rapport.read_bytes(), args.predeclaration.read_bytes()
    rapport, config = json.loads(brut), json.loads(pre)
    sources = _sources()
    if (rapport.get("sources_sha256") != sources
            or rapport.get("predeclaration_sha256") != hashlib.sha256(pre).hexdigest()
            or rapport.get("outil_sha256") != hashlib.sha256((RACINE / "tools/codex_portefeuille_delai.py").read_bytes()).hexdigest()
            or args.delai_ms not in config["delays_ms"]):
        raise ValueError("rapport, prédéclaration ou sources incompatibles")
    horizon = config["holding_ms_after_entry"]
    if type(horizon) is not int or horizon <= 0:
        raise ValueError("horizon invalide")
    resultats = []
    for tranche in rapport["resultats"]:
        nom = tranche["tranche"]
        if not isinstance(nom, str) or Path(nom).name != nom or not nom.startswith("t"):
            raise ValueError("nom de tranche invalide")
        reference = [r for r in tranche["resultats"] if r["delai_ms"] == args.delai_ms]
        if len(reference) != 1:
            raise ValueError(f"{nom} : délai de référence absent ou dupliqué")
        resultat = lire_tranche(args.dossier / nom, attendu=tranche, delai=args.delai_ms, horizon=horizon)
        verifier_decompte(resultat, reference[0]["comptage"])
        resultats.append(resultat)
    if sources != _sources() or brut != args.rapport.read_bytes() or pre != args.predeclaration.read_bytes():
        raise ValueError("sources ou paramètres modifiés pendant le diagnostic")
    sortie = {"portee": "PRE_ADMISSION_EXPLORATOIRE", "delai_ms": args.delai_ms, "horizon_ms": horizon,
              "rapport_sha256": hashlib.sha256(brut).hexdigest(), "predeclaration_sha256": hashlib.sha256(pre).hexdigest(),
              "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "sources_sha256": sources,
              "tranches": resultats, "priorites_historiques": priorites_observees(resultats),
              "preuve_economique": False}
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(sortie, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Diagnostic écrit : {args.sortie}", flush=True)


if __name__ == "__main__":
    main()
