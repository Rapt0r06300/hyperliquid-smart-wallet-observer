"""Audit timing coverage of OPEN/ADD with sealed archived books; no execution."""
import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

from tools.probe_signal_open_add_dot import _download_provenance_matches
from tools.corpus_open_add_dot import premiere_action


def observed(row):
    t = row.get("received_at_ms")
    return t if type(t) is int and t > 0 and row.get("causal_observation") is True else None


def reference(times, signal, max_age_ms):
    index = bisect_left(times, signal) - 1
    if index < 0 or signal - times[index] > max_age_ms:
        return None
    return times[index]


def audit(tape, receipt, tranche, *, complements=None):
    rec = json.loads(receipt.read_bytes())
    m = json.loads((tranche / "MANIFESTE.json").read_bytes())
    start, end = m["tranche_debut_ms"], m["tranche_fin_ms"]
    if (rec["etat"] != "SIGNAUX_SEULEMENT" or rec["intervalle_ms"] != [start, end]
            or m["source_du_corpus"] != "TELECHARGEMENTS"
            or not _download_provenance_matches(
                tranche / "PROVENANCE_TELECHARGEMENTS.json", m, start, end)):
        raise ValueError("Provenance ou intervalle non conforme.")
    books = tranche / "carnets.jsonl"
    # Check and index the same handle so a replaced file cannot pass the check.
    digest, n, by_coin = hashlib.sha256(), 0, defaultdict(list)
    with books.open("rb") as stream:
        for line in stream:
            n += 1
            digest.update(line)
            group = json.loads(line)
            coin = group["coin"]
            for row in group["carnets"]:
                t = observed(row)
                if t is not None and row.get("coin") == coin:
                    by_coin[coin].append(t)
    if n != m["lignes_carnets"] or digest.hexdigest() != m["sha256_carnets"]:
        raise ValueError("Carnets non conformes.")
    for coin, rows in (complements or {}).items():
        for row in rows:
            t = observed(row)
            if t is not None and row.get("coin") == coin:
                by_coin[coin].append(t)
    by_coin = {coin: sorted(set(times)) for coin, times in by_coin.items()}
    counters = {a: Counter() for a in ("OPEN","ADD")}
    gaps = defaultdict(Counter)
    paired = defaultdict(set)
    seen = Counter()
    digest = hashlib.sha256()
    with tape.open("rb") as stream:
        for line in stream:
            digest.update(line)
            r = json.loads(line)
            a, coin, t = premiere_action(r), r["coin"], r["signal_ts_ms"]
            if a not in counters or type(t) is not int or not start <= t <= end:
                raise ValueError("Signal hors contrat.")
            seen[a] += 1
            if reference(by_coin.get(coin, ()), t, 30_000) is None:
                counters[a]["sans_reference"] += 1
                for hour in range((t - 30_000)//3_600_000, t//3_600_000 + 1):
                    gaps[(coin, hour * 3_600_000)][a] += 1
            else:
                counters[a]["reference_avant_signal"] += 1
                paired[coin].add(a)
    if digest.hexdigest() != rec["sha256"] or any(seen[a] != rec["signaux"][a] for a in counters):
        raise ValueError("Ruban de signaux non conforme.")
    return {"etat":"COUVERTURE_TEMPORELLE_SEULEMENT", "intervalle_ms":[start,end],
            "max_age_ms":30_000, "comptes":counters,
            "marches_communs_avec_reference":sum(v == {"OPEN","ADD"} for v in paired.values()),
            "cibles_a_verifier":[{"coin":c,"heure_ms":h,"signaux":v} for (c,h),v in sorted(gaps.items())],
            "pnl_calcule":False, "couverture_complete_certifiee":False}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("ruban",type=Path)
    p.add_argument("recu",type=Path)
    p.add_argument("tranche",type=Path)
    a = p.parse_args()
    print(json.dumps(audit(a.ruban,a.recu,a.tranche)))
