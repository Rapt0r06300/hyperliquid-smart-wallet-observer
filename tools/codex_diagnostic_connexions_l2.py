"""Diagnostique les refus L2 avec une connexion choisie à l'instant du signal."""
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

from hl_observer.backtesting.copy_vault_book_index import (  # noqa: E402
    _last_at_or_before,
    figer_carnets,
    index_des_carnets,
    oublier_les_index,
)
from hl_observer.backtesting.copy_vault_executable import (  # noqa: E402
    MAX_REFERENCE_LAG_MS,
    execute_metaorder,
)
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.collection.forward_poll_fills import is_local_forward_source  # noqa: E402

REFUS = {"L2_CONNECTION_GAP_CROSSED", "L2_GAP_EPOCH_CROSSED"}


def identite(row: dict) -> tuple[str, int] | None:
    connexion, epoch = row.get("connection_id"), row.get("l2_gap_epoch")
    if (row.get("causal_observation") is not True or row.get("data_origin") != "REAL_OBSERVED"
            or "connection_id_observee" in row or not isinstance(connexion, str)
            or not connexion or connexion.startswith("chaine:") or type(epoch) is not int or epoch < 0):
        return None
    return connexion, epoch


def groupes_par_identite(livres: list[dict]) -> dict[tuple[str, int], list[dict]]:
    groupes = defaultdict(list)
    for row in livres:
        if (cle := identite(row)) is not None:
            groupes[cle].append(row)
    return {cle: figer_carnets(rows) for cle, rows in groupes.items()}


def connexion_au_signal(livres: list[dict], signal_ms: int) -> tuple[str, int] | None:
    continus, refus = index_des_carnets(livres).continus()
    if refus:
        return None
    reference, _ = _last_at_or_before(continus, signal_ms, MAX_REFERENCE_LAG_MS)
    return identite(reference) if reference is not None else None


def empreintes() -> dict:
    return {"replay": _sources(), "outil": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def etudier(tranche: Path) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    livres = {}
    with (tranche / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            coin = bloc["coin"]
            if coin in livres or any(r.get("coin") != coin for r in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            livres[coin] = figer_carnets(bloc["carnets"])
    groupes = {coin: groupes_par_identite(rows) for coin, rows in livres.items()}
    comptes = Counter()
    try:
        with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
            for ligne in flux:
                ordre = json.loads(ligne)
                if (ordre.get("causal_forward_eligible") is not True
                        or ordre.get("signal_time_basis") != "LOCAL_RECEIPT"
                        or not is_local_forward_source(ordre.get("signal_source"))):
                    comptes["SIGNAL_NON_CAUSAL"] += 1
                    continue
                coin, ts = ordre.get("coin"), ordre.get("signal_ts_ms")
                if not isinstance(coin, str) or type(ts) is not int or ts <= 0:
                    comptes["SIGNAL_INVALIDE"] += 1
                    continue
                rows = livres.get(coin, [])
                resultat, raison = execute_metaorder(ordre, rows, horizon_ms=120_000,
                    copy_delay_ms=60_000, require_causal_books=True)
                if raison not in REFUS:
                    comptes["AUTRE_" + ("ACCEPTE" if resultat is not None else raison)] += 1
                    continue
                comptes[raison] += 1
                cle = connexion_au_signal(rows, ts)
                if cle is None:
                    comptes["REFERENCE_SANS_IDENTITE"] += 1
                    continue
                candidats = groupes.get(coin, {}).get(cle, [])
                alternatif, motif = execute_metaorder(ordre, candidats, horizon_ms=120_000,
                    copy_delay_ms=60_000, require_causal_books=True)
                comptes["CONNEXION_FIXEE_" + ("ACCEPTE" if alternatif is not None else motif)] += 1
    finally:
        oublier_les_index()
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée")
    return {"tranche": tranche.name, "sha256_metaordres": manifeste["sha256_metaordres"],
            "sha256_carnets": manifeste["sha256_carnets"], "comptes": dict(comptes)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dossier", type=Path)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--predeclaration", type=Path, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    reference, pre, sources = args.reference.read_bytes(), args.predeclaration.read_bytes(), empreintes()
    config = json.loads(pre)
    if (config["sources"] != sources or config["reference_sha256"] != hashlib.sha256(reference).hexdigest()
            or (config["delai_ms"], config["horizon_ms"]) != (60_000, 120_000)):
        raise ValueError("prédéclaration incompatible")
    resultats, vus = [], set()
    for tranche in json.loads(reference)["tranches"]:
        nom = tranche["tranche"]
        if (not isinstance(nom, str) or Path(nom).name != nom or "/" in nom or "\\" in nom
                or not nom.startswith("t") or nom in vus
                or (args.dossier / nom).resolve().parent != args.dossier.resolve()):
            raise ValueError("tranche invalide")
        vus.add(nom)
        resultat = etudier(args.dossier / nom)
        if any(resultat[k] != tranche[k] for k in ("sha256_metaordres", "sha256_carnets")):
            raise ValueError("tranche différente du témoin")
        resultats.append(resultat)
        print(f"Tranche {len(resultats)} vérifiée", flush=True)
    if not resultats or sources != empreintes() or reference != args.reference.read_bytes() or pre != args.predeclaration.read_bytes():
        raise ValueError("entrées modifiées ou vides")
    rapport = {"statut": "DIAGNOSTIC_EXPLORATOIRE", "preuve_economique": False, "sources": sources,
               "reference_sha256": hashlib.sha256(reference).hexdigest(),
               "predeclaration_sha256": hashlib.sha256(pre).hexdigest(), "tranches": resultats,
               "limite": "Diagnostic par signal, aucune promotion. Connexion choisie au signal, sans choix sur la sortie."}
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
