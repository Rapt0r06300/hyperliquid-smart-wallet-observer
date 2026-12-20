"""Archive new, sealed market tick shards to the verified private GitHub vault."""
import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import shutil
import stat
import tempfile
import time

from lecteur_ticks_prives_dot import native, verifier_shard, OK
from migrer_ticks_prive_dot import ROOT, PRIVATE, TARGET_TAG, private_only, gh, asset, checked_download

STORE = pathlib.Path("runtime/data/market_ticks")
STATE = ROOT / "runtime/diagnostics/collecte-privee-dot"
MIGRATION = ROOT / "runtime/diagnostics/migration-ticks-prive-dot"
TAG = "collecte-ticks-scelles-2026-12"
CUTOFF_MS = int(dt.datetime(2026, 12, 18, 12, 38, tzinfo=dt.timezone.utc).timestamp() * 1000)
ALLOWED = frozenset({"binance_derived_capacity", "binance_usdm_public", "binance_usdm_public_readonly",
    "binance_usdm_public_rest", "bitget_public_readonly", "bitget_public_rest", "bitget_public_ws",
    "bybit_public_readonly", "bybit_public_rest", "bybit_public_ws", "gate_public_readonly", "gate_public_rest",
    "gate_public_ws", "hyperliquid_mainnet_readonly", "hyperliquid_public_rest", "okx_public_readonly",
    "okx_public_rest", "okx_public_ws"})
CHANNELS = frozenset({"trades", "bbo", "l2Book", "l2Book_partial_snapshot", "orderbook", "ticker",
    "tickers", "allMids", "publicTrade", "bookTicker", "depth", "liquidations", "instrument_metadata"})
SHARD = re.compile(r"ticks\.(\d{13})-(\d{13})\.\d+\.jsonl\.gz")


def seal(root, path, *, now=None):
    """Refuse temporary files, symlinks, untargeted feeds, and invalid or changing shards."""
    root = root.resolve()
    rel = path.relative_to(root).as_posix()
    bits = rel.split("/")
    if len(bits) != 8 or bits[:3] != list(STORE.parts) or bits[3] not in ALLOWED or bits[4] not in CHANNELS:
        return None
    if bits[6] != "shards" or not SHARD.fullmatch(bits[-1]):
        return None
    paths = [native._chemin_fragment(root, rel), native._chemin_fragment(root, rel + ".manifest.json")]
    signatures = []
    for p in paths:
        try:
            s = p.stat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(s.st_mode) or (time.time() if now is None else now) - s.st_mtime < 120:
            return None
        signatures.append((s.st_size, s.st_mtime_ns))
    code, info = verifier_shard(paths[0])
    if code != OK or info.get("metadata_issues") or not info.get("evenements_lus"):
        return None
    if [(p.stat().st_size, p.stat().st_mtime_ns) for p in paths] != signatures:
        return None
    members = [{"chemin": p.relative_to(root).as_posix(), "octets": p.stat().st_size,
                "sha256": native.sha256_fichier(p)} for p in paths]
    if [(p.stat().st_size, p.stat().st_mtime_ns) for p in paths] != signatures:
        return None
    if members[0]["sha256"] != info.get("sha256_actuel") or members[1]["sha256"] != info.get("sha256_manifeste"):
        return None
    ident = hashlib.sha256(json.dumps(members, sort_keys=True).encode()).hexdigest()
    return {"id": ident, "members": members, "events": info["evenements_lus"]}


def iter_candidates(root, earliest, max_dirs, *, new_only=False):
    directories = 0
    for folder, dirs, names in os.walk(root / STORE, followlinks=False):
        directories += 1
        if directories > max_dirs:
            break
        dirs.sort()
        for name in sorted(names, reverse=True):
            m = SHARD.fullmatch(name)
            if m and int(m[1 if new_only else 2]) >= earliest:
                yield pathlib.Path(folder) / name


def archive(root, record, *, upload=False):
    """Only original paths from the verified seal. All writes stay in temporary space or the private vault."""
    import tarfile
    ident = record["id"]
    name = f"ticks-scelles-{ident}.tar"
    receipt = STATE / f"{ident}.json"
    if receipt.exists():
        return None
    if not upload:
        return {"pilot": True, **record}
    private_only()
    STATE.mkdir(parents=True, exist_ok=True)
    total = sum(member["octets"] for member in record["members"])
    if shutil.disk_usage(pathlib.Path.home()).free < 5_000_000_000 + total * 3:
        raise ValueError("Insufficient free disk space")
    with tempfile.TemporaryDirectory(prefix="adt-", dir=pathlib.Path.home()) as tmp:
        tmp = pathlib.Path(tmp)
        local = tmp / name
        with tarfile.open(local, "w", format=tarfile.PAX_FORMAT) as pack:
            for m in record["members"]:
                p = native._chemin_fragment(root, m["chemin"])
                tar = tarfile.TarInfo(m["chemin"])
                tar.size = m["octets"]
                with p.open("rb") as stream:
                    pack.addfile(tar, stream)
                if native.sha256_fichier(p) != m["sha256"]:
                    raise ValueError("Original changed during archive preparation")
        sha, size = native.sha256_fichier(local), local.stat().st_size
        probe = gh("release", "list", "-R", PRIVATE, "--limit", "100", "--json", "tagName")
        if TAG not in {row["tagName"] for row in json.loads(probe)}:
            gh("release", "create", TAG, "-R", PRIVATE, "--title", "Collecte scellee, coffre prive",
               "--notes", "Donnees de marche scellees. Aucune suppression des originaux.")
        remote = asset(PRIVATE, TAG, name)
        if remote is None:
            gh("release", "upload", TAG, "-R", PRIVATE, str(local))
            remote = asset(PRIVATE, TAG, name)
        if not remote or remote.get("digest") != "sha256:" + sha or remote.get("size") != size:
            raise ValueError("Private archive has a different identity")
        cold_tar = tmp / "cold.tar"
        checked_download(PRIVATE, TAG, name, cold_tar, sha, size)
        cold_root = tmp / "restored"
        cold_root.mkdir()
        paths = {m["chemin"]: m["sha256"] for m in record["members"]}
        if set(native.extraire(cold_root, cold_tar, paths, tag=TAG, piece=name)) != set(paths):
            raise ValueError("Cold restore did not recover every member")
        code, meta = verifier_shard(cold_root / record["members"][0]["chemin"])
        if code != OK or meta.get("metadata_issues") or meta.get("evenements_lus") != record["events"]:
            raise ValueError("Cold tick verification failed")
        result = {**record, "depot": PRIVATE, "tag": TAG, "piece": name, "asset_id": remote["id"],
                  "sha256_piece": sha, "taille_piece": size, "fichiers": record["members"],
                  "cold_read": True, "original_deleted": False}
        with receipt.open("x", encoding="utf-8") as f:
            json.dump(result, f)
        return result


@contextlib.contextmanager
def shared_lock():
    import msvcrt
    with (MIGRATION / "migration.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        yield


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--depuis-ms", type=int, required=True)
    parser.add_argument("--lot", type=int, default=3, choices=range(1, 13))
    parser.add_argument("--publier", action="store_true")
    parser.add_argument("--shard")
    args = parser.parse_args()
    state = contextlib.nullcontext() if not args.publier else shared_lock()
    with state:
        done = 0
        earliest = max(CUTOFF_MS, args.depuis_ms) if args.publier else args.depuis_ms
        if args.shard:
            chosen = native._chemin_fragment(ROOT, args.shard)
            match = SHARD.fullmatch(chosen.name)
            if not match or int(match[1 if args.publier else 2]) < earliest:
                raise ValueError("Selected shard is outside the permitted window")
            candidates = [chosen]
        else:
            candidates = iter_candidates(ROOT, earliest, 80000, new_only=args.publier)
        for path in candidates:
            record = seal(ROOT, path)
            if record and (result := archive(ROOT, record, upload=args.publier)):
                print(json.dumps(result), flush=True)
                done += 1
                if done == args.lot:
                    break
        print(json.dumps({"archived_or_previewed": done, "published": args.publier}), flush=True)


if __name__ == "__main__":
    main()
