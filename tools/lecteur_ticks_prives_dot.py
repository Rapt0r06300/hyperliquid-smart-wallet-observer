"""Read migrated tick archives from the private vault with the lab's native reader."""
import argparse
import copy
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from hl_observer.datasets import coffre_en_ligne as native
from hl_observer.datasets.porte_ticks import ramener_si_ticks
from migrer_ticks_prive_dot import PRIVATE, TARGET_TAG, private_only
from verifier_store_ticks import OK, verifier_shard

INDEX = Path("runtime/donnees_en_ligne/EN_LIGNE_TICKS_PRIVES.ndjson")


def private_row(row, receipts):
    tag = row["tag"]
    if not tag.startswith("ticks-locaux-") or not native._nom_piece_sur(tag):
        return None
    private_parts = []
    for part in native.morceaux_de(row):
        name = part["nom"]
        receipt = receipts.get((tag, name))
        if receipt is None:
            return None
        new_name = f"{tag}--{name}"
        if (receipt.get("destination"), receipt.get("release"), receipt.get("asset"),
                receipt.get("sha256"), receipt.get("octets"), receipt.get("relu_depuis_prive")) != (
                PRIVATE, TARGET_TAG, new_name, part["sha256"], part["taille"], True):
            raise ValueError(f"Unmatched private receipt: {tag}/{name}")
        if not native._nom_piece_sur(new_name) or not re.fullmatch(r"[a-f0-9]{64}", part["sha256"]):
            raise ValueError("Invalid archive identity")
        private_parts.append({**part, "nom": new_name})
    out = copy.deepcopy(row)
    out.update(tag=TARGET_TAG, piece=f"{tag}--{row['piece']}", morceaux=private_parts)
    return out


def restore(root, paths, *, downloader=native.telecharger_gh_prive):
    def private_only_download(tag, name, path):
        if tag != TARGET_TAG or not name.startswith("ticks-locaux-") or not native._nom_piece_sur(name):
            raise native.PieceRefusee("Archive outside the private migration")
        downloader(tag, name, path)
    return native.ramener(root, paths, telecharger=private_only_download, freres=False, noter=False, index=INDEX)


class PrivateTickIndex:
    """Adapter used by the native lab tick gate, with no public download fallback."""
    INDEX_TICKS = INDEX
    chemins_inscrits_sous = staticmethod(native.chemins_inscrits_sous)

    @staticmethod
    def assurer_presents(root, paths, *, index):
        if Path(index) != INDEX:
            raise ValueError("Unexpected tick catalogue")
        result = restore(root, paths)
        if result["refuses"]:
            raise ValueError(result["refuses"])
        return result["inconnus"]


def build_index(root, receipts_dir, source_index):
    receipts = {}
    for p in receipts_dir.glob("ticks-locaux-*.json"):
        receipt = json.loads(p.read_bytes())
        key = receipt["tag_source"], receipt["asset_source"]
        if key in receipts:
            raise ValueError("Duplicate receipt")
        receipts[key] = receipt
    if not receipts:
        raise ValueError("No private receipts")
    # Match the tag prefix before decoding potentially large file lists.
    tags = {json.dumps(t).encode() for t, _ in receipts}
    rows = {}
    with source_index.open("rb") as source:
        for line in source:
            head = line[:4096]
            if not any(t in head for t in tags):
                continue
            row = json.loads(line)
            if not any((row["tag"], p["nom"]) in receipts for p in native.morceaux_de(row)):
                continue
            mapped = private_row(row, receipts)
            if mapped is None:
                continue
            key = row["tag"], row["piece"]
            previous = rows.get(key)
            if previous is not None and previous != mapped:
                raise ValueError("Conflicting private catalogue rows")
            rows[key] = mapped
    if not rows:
        raise ValueError("No migrated row was found in the native catalogue")
    target = root / INDEX
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, encoding="utf-8", mode="w", delete=False) as f:
        pending = Path(f.name)
        for row in rows.values():
            f.write(json.dumps(row) + "\n")
    os.replace(pending, target)
    return {"archives_cataloguees": len(rows),
            "fichiers_catalogues": sum(len(r["fichiers"]) for r in rows.values()),
            "recus_prives": len(receipts)}


def cold_probe(root, receipts_dir, source_index, selection):
    receipts = {}
    for p in receipts_dir.glob("ticks-locaux-*.json"):
        receipt = json.loads(p.read_bytes())
        key = receipt["tag_source"], receipt["asset_source"]
        if key in receipts:
            raise ValueError("Duplicate receipt")
        receipts[key] = receipt
    tag, name = selection
    token_tag, token_name = (json.dumps(x).encode() for x in selection)
    with source_index.open("rb") as f:
        for line in f:
            if token_name not in line or token_tag not in line:
                continue
            row = json.loads(line)
            if row["tag"] == tag and row["piece"] == name:
                mapped = private_row(row, receipts)
                if mapped is not None:
                    break
        else:
            raise ValueError("No matching indexed private archive")
    if not mapped["fichiers"]:
        raise ValueError("Archive has no indexed members")
    private_only()
    paths = [f["chemin"] for f in mapped["fichiers"]]
    if len(set(paths)) != len(paths):
        raise ValueError("Duplicate member paths")
    if not root.is_dir():
        raise ValueError("Working directory must already exist")
    with tempfile.TemporaryDirectory(prefix="cold_ticks_", dir=root) as temp:
        cache = Path(temp)
        index = cache / INDEX
        index.parent.mkdir(parents=True)
        index.write_text(json.dumps(mapped) + "\n", encoding="utf-8")
        ramener_si_ticks(cache, paths, module=PrivateTickIndex(), strict_unlisted=True)
        for member in mapped["fichiers"]:
            path = native._chemin_fragment(cache, member["chemin"])
            if path.stat().st_size != member["octets"] or native.sha256_fichier(path) != member["sha256"]:
                raise ValueError("A restored member failed cold verification")
        shards = []
        for rel in paths:
            if not rel.endswith(".jsonl.gz"):
                continue
            if f"{rel}.manifest.json" not in paths:
                raise ValueError("Tick shard without its indexed manifest")
            status, details = verifier_shard(native._chemin_fragment(cache, rel))
            if status != OK:
                raise ValueError(f"Native tick validation rejected the shard: {status}")
            shards.append(details["evenements_lus"])
        return {"source_tag": tag, "source_asset": name, "private_tag": TARGET_TAG,
                "native_lab_reader": True, "cold_cache": True, "members_verified": len(paths),
                "tick_shards_verified": len(shards), "tick_events_read": sum(shards),
                "bytes_verified": sum(f["octets"] for f in mapped["fichiers"]),
                "archive_sha256": mapped["sha256_piece"], "public_deleted": False}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source-tag")
    p.add_argument("--asset")
    p.add_argument("--construire-index", action="store_true")
    p.add_argument("--chemin", action="append")
    a = p.parse_args()
    diagnostics = ROOT / "runtime/diagnostics"
    if a.construire_index:
        print(json.dumps(build_index(ROOT, diagnostics / "migration-ticks-prive-dot", ROOT / native.INDEX_TICKS)))
        raise SystemExit(0)
    if a.chemin:
        private_only()
        result = restore(ROOT, a.chemin)
        print(json.dumps(result))
        raise SystemExit(bool(result["refuses"] or result["inconnus"]))
    if not a.source_tag or not a.asset:
        p.error("Supply --source-tag and --asset, --construire-index, or --chemin.")
    print(json.dumps(cold_probe(diagnostics, diagnostics / "migration-ticks-prive-dot",
                                ROOT / native.INDEX_TICKS, (a.source_tag, a.asset))))
