"""Read-only admission check for an OPEN vs ADD paper experiment; never runs replay."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

DAY = 86_400_000


def _integer(value):
    return type(value) is int and value > 0


def _books_match(path, manifest):
    expected = manifest.get("sha256_carnets")
    if not isinstance(expected, str) or len(expected) != 64:
        return False
    digest = hashlib.sha256()
    lines = 0
    last = b""
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
            lines += chunk.count(b"\n")
            last = chunk[-1:]
    lines += bool(last and last != b"\n")
    return (lines == manifest["lignes_carnets"]
            and digest.hexdigest() == expected)


def _download_provenance_matches(path, manifest, start, end):
    expected = manifest.get("sha256_provenance_telechargements")
    if not isinstance(expected, str) or len(expected) != 64:
        return False
    try:
        # The receipt is metadata, not a tape; bound the read on malformed input.
        with path.open("rb") as stream:
            raw = stream.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != expected:
            return False
        rec = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return False
    return (isinstance(rec, dict)
            and rec.get("schema") == "hypersmart.tranche_telechargee.v2"
            and rec.get("tranche") == [start, end])


def inspect(slices):
    """Check prepared tape integrity, continuous days and same-market cohort overlap."""
    refus = Counter()
    coverage = defaultdict(list)
    counts = defaultdict(Counter)
    scopes = set()
    requested = verified_books = 0
    for path in map(Path, slices):
        requested += 1
        try:
            manifest = json.loads((path / "MANIFESTE.json").read_bytes())
            start, end = manifest["tranche_debut_ms"], manifest["tranche_fin_ms"]
            if not _integer(start) or not _integer(end) or start > end:
                raise ValueError("invalid interval")
            scope = manifest["source_du_corpus"]
            if not isinstance(scope, str) or not scope:
                raise ValueError("unknown source")
            if not _integer(manifest["metaordres"]) or not _integer(manifest["lignes_carnets"]):
                raise ValueError("empty tape")
            if scope == "TELECHARGEMENTS" and not _download_provenance_matches(
                    path / "PROVENANCE_TELECHARGEMENTS.json", manifest, start, end):
                refus["provenance_non_conforme"] += 1
                continue
            if not _books_match(path / "carnets.jsonl", manifest):
                refus["carnets_non_conformes"] += 1
                continue
            verified_books += 1
            scopes.add(scope)
            h = hashlib.sha256()
            n = 0
            slice_counts = defaultdict(Counter)
            with (path / "metaordres.jsonl").open("rb") as stream:
                for line in stream:
                    h.update(line)
                    n += 1
                    try:
                        row = json.loads(line)
                        ts = row["signal_ts_ms"]
                        if not _integer(ts):
                            raise ValueError("bad timestamp")
                        if not start <= ts <= end:
                            refus["hors_tranche"] += 1
                            continue
                        market = row["coin"]
                        if not isinstance(market, str) or not market.strip():
                            raise ValueError("missing market")
                        members = row.get("member_events") or []
                        first = members[0] if members else row
                        action = first["action"]
                        if not isinstance(action, str) or not action.strip():
                            raise ValueError("missing action")
                        action = action.strip().upper()
                        if action not in ("OPEN", "ADD"):
                            refus["autre_geste"] += 1
                            continue
                        slice_counts[(ts // DAY, market.strip().upper())][action] += 1
                    except (ValueError, KeyError, TypeError, IndexError):
                        refus["ligne_invalide"] += 1
            if n != manifest["metaordres"] or h.hexdigest() != manifest["sha256_metaordres"]:
                refus["ruban_non_conforme"] += 1
                continue
            for day in range(start // DAY, end // DAY + 1):
                coverage[day].append((max(start, day * DAY), min(end + 1, (day + 1) * DAY)))
            for key, cohort in slice_counts.items():
                counts[key].update(cohort)
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            refus["tranche_incomplete"] += 1
    if len(scopes) > 1:
        refus["sources_melangees"] += 1
    common = {}
    if not coverage:
        refus["aucune_journee"] += 1
    for day, intervals in sorted(coverage.items()):
        cursor = day * DAY
        for start, end in sorted(intervals):
            if start != cursor:
                refus["couverture_discontinue_ou_chevauchee"] += 1
                break
            cursor = end
        if cursor != (day + 1) * DAY:
            refus["journee_incomplete"] += 1
        markets = {m: dict(c) for (d, m), c in sorted(counts.items())
                   if d == day and c["OPEN"] and c["ADD"]}
        if not markets:
            refus["aucun_marche_commun"] += 1
        common[datetime.fromtimestamp(day * DAY // 1000, tz=timezone.utc).date().isoformat()] = markets
    blocking = set(refus) - {"hors_tranche", "autre_geste"}
    return {"precontrole_ok": not blocking, "marches_communs_par_jour_utc": common,
            "refus": dict(refus), "capital_papier_usd": 100,
            "pnl_calcule": False,
            "carnets_verifies": requested > 0 and verified_books == requested}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tranches", nargs="+", type=Path)
    result = inspect(parser.parse_args().tranches)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["precontrole_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
