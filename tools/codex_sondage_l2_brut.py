"""Compare les références L2 préparées au coffre local, sans accès réseau."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_diagnostic_reconstitution_l2 import diagnostic  # noqa: E402
from codex_etude_reconstitution_l2 import classer, indexer  # noqa: E402

from hl_observer.backtesting.coffre_tranches import selectionner  # noqa: E402
from hl_observer.backtesting.copy_vault_coffre_vers_labo import _heure_rejeu  # noqa: E402
from hl_observer.backtesting.copy_vault_executable import MAX_TARGET_LAG_MS  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.datasets.flux_compresse import ouvrir_lecture  # noqa: E402

RECUL = 10_000
RETARD = 5_000


def empreinte(chemin: Path) -> str:
    with chemin.open("rb") as flux:
        return hashlib.file_digest(flux, "sha256").hexdigest()


def utile(instant: int, cibles: list[int]) -> bool:
    """Une cible doit être dans [instant, instant + RETARD]."""
    i = bisect_left(cibles, instant)
    return i < len(cibles) and cibles[i] <= instant + RETARD


def ajouter(lignes: dict[str, dict], row: dict, ts: int, provenance: str) -> bool:
    """Conserve une copie par objet brut exact. Les versions distinctes restent présentes."""
    identite = hashlib.sha256(json.dumps(row, sort_keys=True, separators=(",", ":"),
                                        allow_nan=False).encode("utf-8")).hexdigest()
    if identite in lignes:
        return False
    copie = {**row, "ts_ms": ts, "received_at_ms": ts, "source_line": provenance}
    if "checkpoint_id" in copie:
        copie["checkpoint_id_coffre"] = copie.pop("checkpoint_id")
    lignes[identite] = copie
    return True


def sonder(racine: Path, tranche: Path, *, budget_octets: int) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    index_path = racine / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index_sha = empreinte(index_path)
    with index_path.open(encoding="utf-8") as flux:
        index = json.load(flux)
    if index.get("tier") != "LOCAL" or not isinstance(index.get("shards"), list):
        raise ValueError("index local invalide")
    with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
        ordres = [json.loads(ligne) for ligne in flux if ligne.strip()]
    cibles: dict[str, set[int]] = defaultdict(set)
    for ordre in ordres:
        ts, coin = ordre.get("signal_ts_ms"), ordre.get("coin")
        if type(ts) is not int or ts <= RECUL + RETARD or not isinstance(coin, str) or not coin:
            raise ValueError("signal sans identité temporelle")
        cibles[coin].update((ts - RECUL, ts))
    if not cibles:
        raise ValueError("tranche vide")
    dates = {coin: sorted(valeurs) for coin, valeurs in cibles.items()}
    tous = [t for valeurs in dates.values() for t in valeurs]
    choix = selectionner(index["shards"], famille="book_l2", coins=sorted(dates),
                        debut_ms=min(tous) - RETARD - MAX_TARGET_LAG_MS, fin_ms=max(tous))
    if choix["sans_bornes"]:
        raise ValueError("shards sans bornes temporelles")
    shards = choix["retenus"]
    if not shards or sum(int(s["octets"]) for s in shards) > budget_octets:
        raise ValueError("aucun shard ou budget de lecture dépassé")
    bruts: dict[str, dict[str, dict]] = defaultdict(dict)
    comptes = Counter()
    preuves = []
    for shard in shards:
        chemin = (racine / shard["shard"]).resolve()
        if not chemin.is_relative_to(racine.resolve()) or not chemin.is_file():
            raise ValueError("shard absent ou hors dépôt")
        stat = chemin.stat()
        if not isinstance(shard.get("sha256"), str) or empreinte(chemin) != shard["sha256"]:
            raise ValueError("empreinte de shard invalide")
        if stat.st_size != shard["octets"]:
            raise ValueError("taille de shard divergente")
        with ouvrir_lecture(chemin, "rt", encoding="utf-8") as flux:
            for numero, ligne in enumerate(flux, 1):
                if not ligne.strip():
                    continue
                row = json.loads(ligne)
                if not isinstance(row, dict):
                    raise ValueError("ligne de shard invalide")
                coin, exchange = row.get("coin"), row.get("exchange_ts_ms")
                if coin not in dates:
                    continue
                if type(exchange) is not int or exchange <= 0:
                    comptes["horloge_marche_invalide"] += 1
                    continue
                heure = _heure_rejeu(row, exchange, MAX_TARGET_LAG_MS)
                if heure is None or heure[1] is None:
                    comptes["reception_inconnue_ou_invalide"] += 1
                    continue
                ts = heure[0]
                if utile(ts, dates[coin]):
                    comptes["lignes_utiles"] += 1
                    if comptes["lignes_utiles"] > 500_000:
                        raise ValueError("budget mémoire dépassé")
                    if not ajouter(bruts[coin], row, ts, f"{shard['shard']}:{numero}"):
                        comptes["copies_exactes"] += 1
        apres = chemin.stat()
        if (stat.st_size, stat.st_mtime_ns) != (apres.st_size, apres.st_mtime_ns):
            raise ValueError("shard modifié pendant la lecture")
        preuves.append({"shard": shard["shard"], "sha256": shard["sha256"], "octets": stat.st_size})
    indexes_bruts = {coin: indexer(list(rows.values())) for coin, rows in bruts.items()}
    indexes_prepares = {}
    with (tranche / "carnets.jsonl").open(encoding="utf-8") as flux:
        for ligne in flux:
            bloc = json.loads(ligne)
            if bloc["coin"] in indexes_prepares or any(r.get("coin") != bloc["coin"] for r in bloc["carnets"]):
                raise ValueError("identité de carnet incohérente")
            indexes_prepares[bloc["coin"]] = indexer(bloc["carnets"])
    transitions = Counter()
    classifications = Counter()
    for ordre in ordres:
        coin = ordre["coin"]
        avant = diagnostic(ordre["signal_ts_ms"], indexes_prepares.get(coin, ([], [])), RECUL, RETARD)
        apres = diagnostic(ordre["signal_ts_ms"], indexes_bruts.get(coin, ([], [])), RECUL, RETARD)
        transitions[(avant, apres)] += 1
        classes = tuple(classer(ordre, index.get(coin, ([], [])), recul_ms=RECUL,
                                 retard_max_ms=RETARD, ratio_min=1.1)
                        for index in (indexes_prepares, indexes_bruts))
        classifications[classes] += 1
    if verifier_tranche_preparee(tranche) != manifeste or empreinte(index_path) != index_sha:
        raise ValueError("entrées modifiées pendant le sondage")
    return {"statut": "SONDAGE_LOCAL_EXPLORATOIRE", "preuve_economique": False,
            "tranche": tranche.name, "manifestes": manifeste, "index_sha256": index_sha,
            "outil_sha256": empreinte(Path(__file__)),
            "classificateur_sha256": empreinte(RACINE / "tools/codex_etude_reconstitution_l2.py"),
            "shards": preuves, "signaux": len(ordres), "comptes": dict(comptes),
            "transitions": [{"prepare": a, "brut": b, "n": n} for (a, b), n in sorted(transitions.items())],
            "classifications": [{"prepare": a, "brut": b, "n": n}
                                for (a, b), n in sorted(classifications.items())],
            "limite": "Présence temporelle dans les shards sélectionnés, sans preuve de causalité ni de rentabilité."}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tranche", type=Path)
    parser.add_argument("--racine", type=Path, default=RACINE)
    parser.add_argument("--budget-mio", type=int, default=256)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    resultat = sonder(args.racine, args.tranche, budget_octets=args.budget_mio * 1024**2)
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(resultat, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")


if __name__ == "__main__":
    main()
