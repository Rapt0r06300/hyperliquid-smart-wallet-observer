"""Bounded local liveness probe, not certification or a trading launcher."""
import argparse
import datetime as dt
import json
from pathlib import Path
import shutil
import stat
import time

LANES = {
    "books": ("copy_vault_l2_lane.jsonl", "book"),
    "checkpoints": ("copy_vault_l2_tape.jsonl", "book"),
    "wallet_fills": ("vault_fills_live.jsonl", "fills"),
    "mark_oracle_indicative_funding": ("asset_ctx_tape.jsonl", "context"),
}

def eligible(row, kind, now_ms):
    rx = row.get("received_at_ms")
    ex = row.get("exchange_ts_ms" if kind=="book" else "ts_ms")
    if type(rx) is not int or type(ex) is not int or not 0 < ex <= rx <= now_ms or not row.get("coin"):
        return False
    if kind=="book":
        return (row.get("data_origin")=="REAL_OBSERVED" and row.get("causal_observation") is True
                and row.get("paper_read_only") is True and row.get("real_execution") is False
                and bool(row.get("connection_id")) and type(row.get("l2_gap_epoch")) is int
                and row["l2_gap_epoch"]>=0)
    if kind=="fills":
        return (row.get("post_ack") is True and row.get("is_snapshot") is False
                and bool(row.get("stable_event_id")) and bool(row.get("connection_id")))
    return (kind=="context" and row.get("read_only") is True and row.get("real_execution") is False
            and all(row.get(k) is not None for k in ("mark","oracle","funding")))

def pulse(path, kind, now_ms, *, tail_bytes=1<<20, max_age_ms=120000):
    out=dict(status="MISSING",daily_coverage_proven=False,eligible_tail=0,complete_rows=0,
             latest_receive_ms=None, bytes=None, modified_ns=None)
    try:
        if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
            out["status"]="REFUSED_PATH"
            return out
        with path.open("rb") as f:
            s=path.stat()
            out.update(bytes=s.st_size,modified_ns=s.st_mtime_ns)
            offset=max(0,s.st_size-tail_bytes)
            f.seek(offset)
            data=f.read(s.st_size-offset)
    except FileNotFoundError:
        return out
    except OSError:
        out["status"]="UNREADABLE"
        return out
    lines=data.split(b"\n")
    for line in lines[bool(offset):-1]:
        out["complete_rows"]+=1
        try:
            row=json.loads(line)
            if not isinstance(row,dict) or not eligible(row,kind,now_ms):
                continue
        except ValueError:
            continue
        out["eligible_tail"]+=1
        out["latest_receive_ms"]=max(out["latest_receive_ms"] or 0,row["received_at_ms"])
    rx=out["latest_receive_ms"]
    out["status"]="NO_ELIGIBLE_RECENT_TAIL" if rx is None else "FRESH" if now_ms-rx<=max_age_ms else "STALE"
    return out

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path)
    a=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    now=int(time.time()*1000)
    result=dict(checked_at_utc=dt.datetime.fromtimestamp(now/1000,dt.timezone.utc).isoformat(),
                free_bytes=shutil.disk_usage(root).free, daily_coverage_proven=False, funding_settlement_proven=False,
                lanes={key:pulse(root/"runtime/data"/file,kind,now) for key,(file,kind) in LANES.items()})
    payload=json.dumps(result,indent=2,sort_keys=True)+"\n"
    if a.out:
        with a.out.open("x", encoding="utf-8") as f:f.write(payload)
    print(payload,end="")

if __name__=="__main__":
    main()
