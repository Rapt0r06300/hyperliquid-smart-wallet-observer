"""Expérience exploratoire hors ligne : conserver la connexion vue à la référence.

La connexion est choisie par la dernière observation disponible au signal. Aucun
choix parmi les connexions futures. Le moteur canonique juge ensuite l'entrée et
la sortie sur cette seule identité et époque. Aucun PnL n'est publié.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_portefeuille_delai import _sources  # noqa: E402

from hl_observer.backtesting import copy_vault_executable as replay  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.collection.forward_poll_fills import is_local_forward_source  # noqa: E402


def indexer_identites(livres: list[dict]) -> dict[tuple[str, int], list[dict]]:
    """Prépare les listes sans modifier les observations ni réordonner les lignes."""
    groupes: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for row in livres:
        if row.get("checkpoint_id"):
            continue
        cid, epoch = row.get("connection_id"), row.get("l2_gap_epoch")
        if isinstance(cid, str) and cid and type(epoch) is int and epoch >= 0:
            groupes[cid, epoch].append(row)
    return dict(groupes)


def livres_de_reference(ordre: dict, livres: list[dict], groupes: dict) -> list[dict] | None:
    """Choix effectué à l'instant du signal, sans rechercher une sortie favorable."""
    index_initial = replay.index_des_carnets(livres)
    if index_initial.points_de_controle(str(ordre.get("metaorder_id") or "")):
        return None  # Les points liés au métaordre ne sont jamais remplacés.
    continus, refus = index_initial.continus()
    if refus:
        return None
    index = replay.index_des_carnets(continus)
    reference, _ = replay._last_at_or_before(continus, ordre["signal_ts_ms"], replay.MAX_REFERENCE_LAG_MS, index)
    if reference is None:
        return None
    reception = reference.get("received_at_ms")
    exchange = reference.get("exchange_ts_ms")
    if (reference.get("causal_observation") is not True or reference.get("data_origin") != "REAL_OBSERVED"
            or reference.get("source") not in {"HYPERLIQUID_L2_WS", "HYPERLIQUID_INFO_L2BOOK_CAUSAL_CHECKPOINT"}
            or type(reception) is not int or type(exchange) is not int
            or not 0 < exchange <= reference["ts_ms"] <= reception <= ordre["signal_ts_ms"]):
        return None
    cid, epoch = reference.get("connection_id"), reference.get("l2_gap_epoch")
    if not isinstance(cid, str) or type(epoch) is not int or epoch < 0:
        return None
    return groupes.get((cid, epoch))


def mesurer(ordres: list[dict], livres: dict[str, list[dict]], *, delai: int, horizon: int) -> dict:
    groupes = {coin: indexer_identites(rows) for coin, rows in livres.items()}
    compte: Counter[str] = Counter()
    details: dict[str, Counter[str]] = defaultdict(Counter)
    for ordre in ordres:
        if (not is_local_forward_source(ordre.get("signal_source"))
                or ordre.get("signal_time_basis") != "LOCAL_RECEIPT"
                or ordre.get("causal_forward_eligible") is not True):
            continue
        coin = ordre["coin"]
        rows = livres.get(coin, [])
        _, raison = replay.execute_metaorder(ordre, rows, horizon_ms=horizon, copy_delay_ms=delai,
                                              require_causal_books=True)
        if raison not in {"L2_CONNECTION_GAP_CROSSED", "L2_GAP_EPOCH_CROSSED"}:
            continue
        compte[raison] += 1
        selection = livres_de_reference(ordre, rows, groupes.get(coin, {}))
        if not selection:
            resultat = "REFERENCE_NON_IDENTIFIABLE"
        else:
            trade, refus = replay.execute_metaorder(ordre, selection, horizon_ms=horizon, copy_delay_ms=delai,
                                                     require_causal_books=True)
            resultat = "CANDIDAT_EXECUTION" if trade is not None else str(refus or "REFUS_INCONNU")
        details[raison][resultat] += 1
    return {"refus_initiaux": dict(sorted(compte.items())),
            "resultats_reference_figee": {k: dict(sorted(v.items())) for k, v in sorted(details.items())}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dossier", type=Path)
    parser.add_argument("--diagnostic", type=Path, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    brut = args.diagnostic.read_bytes()
    reference = json.loads(brut)
    sources = _sources()
    if reference["sources_sha256"] != sources:
        raise ValueError("sources du replay modifiées depuis le diagnostic")
    resultats = []
    for tranche in reference["tranches"]:
        nom = tranche["tranche"]
        if not isinstance(nom, str) or Path(nom).name != nom or not nom.startswith("t"):
            raise ValueError("nom de tranche invalide")
        dossier = args.dossier / nom
        manifeste = verifier_tranche_preparee(dossier)
        for cle in ("sha256_metaordres", "sha256_carnets"):
            if not manifeste.get(cle) or manifeste[cle] != tranche.get(cle):
                raise ValueError("identité de tranche différente du diagnostic")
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
        mesure = mesurer(ordres, livres, delai=reference["delai_ms"], horizon=reference["horizon_ms"])
        attendu = {k: tranche["total"].get(k, 0) for k in ("L2_CONNECTION_GAP_CROSSED", "L2_GAP_EPOCH_CROSSED")}
        if any(mesure["refus_initiaux"].get(k, 0) != n for k, n in attendu.items()):
            raise ValueError("refus initiaux différents du diagnostic")
        if verifier_tranche_preparee(dossier) != manifeste:
            raise ValueError("tranche modifiée pendant la mesure")
        resultats.append({"tranche": nom, **mesure})
    if sources != _sources() or brut != args.diagnostic.read_bytes():
        raise ValueError("sources ou diagnostic modifiés pendant la mesure")
    sortie = {"portee": "EXPERIENCE_SELECTION_REFERENCE_SANS_PREUVE_PNL", "tranches": resultats,
              "diagnostic_sha256": hashlib.sha256(brut).hexdigest(), "sources_sha256": sources,
              "outil_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(sortie, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(f"Expérience écrite : {args.sortie}", flush=True)


if __name__ == "__main__":
    main()
