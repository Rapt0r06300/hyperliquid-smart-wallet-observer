"""Read-only reconciliation of cold migration receipts and private release metadata."""
import argparse
from collections import Counter
import json
from pathlib import Path
import tempfile
from migrer_ticks_prive_dot import PRIVATE, TARGET_TAG, ROOT, api, gh, private_only

def reconcile(plan, receipts, assets):
    wanted = [(r["tag"], r["nom"]) for r in plan]
    if len(set(wanted)) != len(wanted):
        raise ValueError("Duplicate plan entries")
    names = {f"{tag}--{name}": (tag, name) for tag, name in wanted}
    if len(names) != len(wanted):
        raise ValueError("Ambiguous plan names")
    if len({a["name"] for a in assets}) != len(assets):
        raise ValueError("Duplicate release assets")
    remote = {a["name"]: a for a in assets}
    good, conflicts, ignored = {}, [], []
    counters = {}
    for (tag, name) in wanted:
        counters.setdefault(tag, Counter())["expected"] += 1
    for name, r in receipts.items():
        if name not in names:
            ignored.append(name)
            continue
        tag, source = names[name]
        a = remote.get(name, {})
        if (r.get("tag_source"), r.get("asset_source"), r.get("asset"),
                r.get("destination"), r.get("release")) != (tag, source, name, PRIVATE, TARGET_TAG):
            conflicts.append(name)
        elif (r.get("relu_depuis_prive") is not True or a.get("state") != "uploaded"
                or type(r.get("octets")) is not int or r["octets"] <= 0
                or a.get("size") != r["octets"] or a.get("id") != r.get("id_prive")
                or a.get("digest") != "sha256:" + str(r.get("sha256") or "")):
            conflicts.append(name)
        else:
            good[name] = r["octets"]
            counters[tag]["cold_verified"] += 1
            counters[tag]["verified_bytes"] += r["octets"]
    return dict(expected=len(names), cold_verified=len(good), verified_bytes=sum(good.values()),
                remaining=len(names)-len(good), conflicts=sorted(conflicts), outside_plan_receipts=sorted(ignored),
                awaiting_receipt=sorted((remote.keys() & names.keys()) - receipts.keys()),
                by_source={tag: dict(stats) for tag, stats in sorted(counters.items())},
                lab_readiness_proven=False, deletion_authorized=False)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    d = ROOT / "runtime" / "diagnostics"
    plan = json.loads((d / "migration-ticks-prive-dot-plan.json").read_bytes())["cibles"]
    receipts = {p.stem: json.loads(p.read_bytes()) for p in (d / "migration-ticks-prive-dot").glob("ticks-locaux-*.json")}
    private_only()
    release = api(f"repos/{PRIVATE}/releases/tags/{TARGET_TAG}")
    pages = json.loads(gh("api", "--paginate", "--slurp",
                          f"repos/{PRIVATE}/releases/{release['id']}/assets?per_page=100"))
    result = reconcile(plan, receipts, [a for page in pages for a in page])
    payload = json.dumps(result, indent=2, sort_keys=True)
    if args.out:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False, dir=args.out.parent) as tmp:
            tmp.write(payload + "\n")
        Path(tmp.name).replace(args.out)
    print(payload)
    return 2 if result["conflicts"] else 0

if __name__ == "__main__":
    raise SystemExit(main())
