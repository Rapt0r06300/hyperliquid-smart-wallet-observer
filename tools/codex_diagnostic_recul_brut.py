"""Compare les références L2 du coffre local aux références déjà préparées."""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_etude_reconstitution_l2 import indexer  # noqa: E402
from codex_etude_reconstitution_palier import classer, sources  # noqa: E402

from hl_observer.backtesting.copy_vault_executable import MAX_TARGET_LAG_MS  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.datasets.flux_compresse import ouvrir_lecture  # noqa: E402

RECUL = 10_000
AGE = 5_000


def sha_fichier(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for bloc in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloc)
    return h.hexdigest()


def choisir_shards(shards: list[dict], cibles: dict[str, list[int]], *, marge: int) -> list[dict]:
    retenus = []
    for s in shards:
        if s.get("famille") != "book_l2":
            continue
        lo, hi = s.get("ts_min_ms"), s.get("ts_max_ms")
        if type(lo) is not int or type(hi) is not int or lo < 0 or hi < lo:
            raise ValueError("bornes de shard inconnues")
        coins = s.get("coins")
        coins = set(coins) & cibles.keys() if isinstance(coins, list) and coins else cibles.keys()
        for coin in coins:
            dates = cibles[coin]
            i = bisect.bisect_left(dates, lo)
            if i < len(dates) and dates[i] <= hi + marge:
                retenus.append(s)
                break
    return retenus


def lire_shard_local(root: Path, shard: dict):
    rel = shard.get("shard")
    if not isinstance(rel, str) or not rel:
        raise ValueError("chemin de shard absent")
    root = root.resolve(strict=True)
    path = (root / rel).resolve(strict=True)
    path.relative_to(root)
    attendu = shard.get("sha256")
    if not isinstance(attendu, str) or len(attendu) != 64:
        raise ValueError("SHA absent")
    with path.open("rb") as brut:
        avant = os.fstat(brut.fileno())
        h = hashlib.sha256()
        for bloc in iter(lambda: brut.read(1024 * 1024), b""):
            h.update(bloc)
        if h.hexdigest() != attendu or avant.st_size != shard.get("octets"):
            raise ValueError("shard local différent de l'index")
        brut.seek(0)
        with ouvrir_lecture(brut, "rt", encoding="utf-8") as flux:
            for ligne in flux:
                if ligne.strip():
                    row = json.loads(ligne)
                    if not isinstance(row, dict):
                        raise ValueError("ligne non objet")
                    yield row
        apres = path.stat()
        if (avant.st_dev, avant.st_ino, avant.st_size, avant.st_mtime_ns) != (
            apres.st_dev, apres.st_ino, apres.st_size, apres.st_mtime_ns
        ):
            raise ValueError("shard modifié pendant la lecture")


def ajouter_reference(references: dict, coin: str, cible: int, row: dict) -> None:
    ts = row.get("received_at_ms")
    if type(ts) is not int or not 0 <= cible - ts <= AGE:
        return
    cle = (coin, cible)
    precedent = references.get(cle)
    if precedent is None or ts > precedent[0]:
        references[cle] = (ts, row)
    elif ts == precedent[0] and row != precedent[1]:
        references[cle] = (ts, None)


def etat_reference(reference) -> str:
    if reference is None:
        return "ABSENTE"
    return "AMBIGUE" if reference[1] is None else "IDENTIFIEE"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("--sortie", type=Path, required=True)
    p.add_argument("--lire", action="store_true", help="Lire les shards locaux après vérification du budget")
    p.add_argument("--budget-mio", type=int, default=20, help="Budget maximal de lecture locale en Mio (1 à 128)")
    a = p.parse_args()
    if not 1 <= a.budget_mio <= 128:
        raise ValueError("budget hors limites")
    code = sources()
    outil_sha = sha_fichier(Path(__file__))
    manifeste = verifier_tranche_preparee(a.tranche)
    with (a.tranche / "metaordres.jsonl").open(encoding="utf-8") as f:
        ordres = [r for line in f if line.strip() and (r := json.loads(line)).get("action") == "ADD"]
    cibles = defaultdict(set)
    for r in ordres:
        coin, ts = r.get("coin"), r.get("signal_ts_ms")
        if isinstance(coin, str) and type(ts) is int and ts > RECUL:
            cibles[coin].update((ts - RECUL, ts))
    dates = {c: sorted(v) for c, v in cibles.items()}
    index_path = RACINE / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index_sha = sha_fichier(index_path)
    index = json.loads(index_path.read_text(encoding="utf-8"))
    shards = index.get("shards") or index.get("entrees") or []
    shards = list(shards.values()) if isinstance(shards, dict) else shards
    choisis = choisir_shards(shards, dates, marge=AGE + MAX_TARGET_LAG_MS)
    del index, shards
    total = sum(s["octets"] for s in choisis)
    budget = a.budget_mio * 1024 * 1024
    if total > budget:
        raise ValueError(f"budget dépassé {total} > {budget}")
    references, comptes, prepares, transitions = {}, Counter(), Counter(), Counter()
    etats = Counter()
    if a.lire:
        indexes = {}
        with (a.tranche / "carnets.jsonl").open(encoding="utf-8") as f:
            for ligne in f:
                bloc = json.loads(ligne)
                coin, rows = bloc["coin"], bloc["carnets"]
                if coin in indexes or any(r.get("coin") != coin for r in rows):
                    raise ValueError("identité de carnet incohérente")
                indexes[coin] = indexer(rows)
        for shard in choisis:
            for brut in lire_shard_local(RACINE, shard):
                coin, ts = brut.get("coin"), brut.get("received_at_ms")
                if (coin not in dates or type(ts) is not int or brut.get("source") != "HYPERLIQUID_L2_WS"
                        or not brut.get("connection_id") or brut.get("checkpoint_id")):
                    continue
                row = dict(brut, ts_ms=ts)
                cibles_coin = dates[coin]
                for cible in cibles_coin[bisect.bisect_left(cibles_coin, ts):bisect.bisect_right(cibles_coin, ts + AGE)]:
                    ajouter_reference(references, coin, cible, row)
        for ordre in ordres:
            coin, ts = ordre.get("coin"), ordre.get("signal_ts_ms")
            if not isinstance(coin, str) or type(ts) is not int or ts <= RECUL:
                comptes["SIGNAL_INCONNU"] += 1
                continue
            refs = [references.get((coin, t)) for t in (ts - RECUL, ts)]
            etats[f"avant={etat_reference(refs[0])},signal={etat_reference(refs[1])}"] += 1
            rows = [r[1] for r in refs if r is not None and r[1] is not None]
            brut = classer(ordre, indexer(rows))
            prepare = classer(ordre, indexes.get(coin, ([], [])))
            comptes[brut] += 1
            prepares[prepare] += 1
            transitions[f"{prepare} -> {brut}"] += 1
    if (sha_fichier(index_path) != index_sha or verifier_tranche_preparee(a.tranche) != manifeste
            or sources() != code or sha_fichier(Path(__file__)) != outil_sha):
        raise ValueError("entrées modifiées pendant le diagnostic")
    resultat = {"statut": "DIAGNOSTIC_LOCAL_EXPLORATOIRE", "preuve_economique": False,
                "lecture_effectuee": a.lire, "index_sha256": index_sha,
                "outil_sha256": outil_sha, "tranche": a.tranche.name,
                "manifeste": manifeste, "octets_indexes": total, "budget_octets": budget, "shards": [
                    {k: s.get(k) for k in ("shard", "sha256", "octets", "quality_status")} for s in choisis],
                "sources": code, "comptes_bruts": dict(comptes), "comptes_prepares": dict(prepares),
                "transitions": dict(transitions), "etat_ancres_brutes": dict(etats),
                "limite": "Métadonnées et observations locales, sans preuve de PnL."}
    with a.sortie.open("x", encoding="utf-8") as f:
        json.dump(resultat, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")
    print(f"{len(choisis)} shards, {total} octets, {dict(comptes)}", flush=True)


if __name__ == "__main__":
    main()
