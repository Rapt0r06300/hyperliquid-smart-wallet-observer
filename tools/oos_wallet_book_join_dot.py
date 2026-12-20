"""Read-only pre-signal L2 readiness on a bounded live tail; never scores trades."""
import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import math
import time
from oos_capture_health_dot import eligible

def coverage(fills,books,now,*,max_age=30000):
    index=defaultdict(list)
    for b in books:
        if not eligible(b,"book",now):
            continue
        try:
            bid,ask=float(b["bid"]),float(b["ask"])
        except (ValueError,TypeError,KeyError):
            continue
        if not (math.isfinite(bid) and math.isfinite(ask) and 0<bid<=ask):
            continue
        index[b["coin"]].append(b["received_at_ms"])
    for values in index.values():
        values.sort()
    candidates=defaultdict(set)
    totals=Counter(fills=0,matched=0,missing_before=0,stale_before=0,exact_duplicates=0,conflicts=0)
    for f in fills:
        if eligible(f,"fills",now):
            identity=f["stable_event_id"]
            if not isinstance(identity,str):
                continue
            key=(f["coin"],f["ts_ms"],f["received_at_ms"],f["connection_id"])
            if key in candidates[identity]:
                totals["exact_duplicates"]+=1
            candidates[identity].add(key)
    ages=[]
    by_coin=Counter()
    for vals in candidates.values():
        if len(vals)!=1:
            totals["conflicts"]+=1
            continue
        coin,_,t,_=next(iter(vals))
        totals["fills"]+=1
        values=index.get(coin,[])
        ix=bisect_left(values,t)
        if ix==0:
            totals["missing_before"]+=1
            by_coin[coin]+=1
        elif t-values[ix-1]>max_age:
            totals["stale_before"]+=1
            by_coin[coin]+=1
        else:
            totals["matched"]+=1
            ages.append(t-values[ix-1])
    ages.sort()
    return dict(totals, p50_matched_age_ms=ages[len(ages)//2] if ages else None,
                p95_matched_age_ms=ages[min(len(ages)-1,math.ceil(.95*len(ages))-1)] if ages else None,
                max_age_ms=max_age,top_missing_markets=dict(by_coin.most_common(10)),
                pnl_proven=False, execution_proven=False)

def tail(p,use_bytes):
    with p.open("rb") as f:
        n=p.stat().st_size;o=max(n-use_bytes,0);f.seek(o)
        lines=f.read(n-o).split(b"\n")
    for line in lines[bool(o):-1]:
        try:
            r=json.loads(line)
            if isinstance(r,dict):
                yield r
        except ValueError:
            continue

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    arg=parser.parse_args()
    root=Path(__file__).resolve().parents[1]/"runtime/data"
    now=int(time.time()*1000)
    b=[r for r in tail(root/"copy_vault_l2_lane.jsonl",12<<20) if eligible(r,"book",now)]
    t=[r for r in tail(root/"vault_fills_live.jsonl",6<<20) if eligible(r,"fills",now)]
    if not b or not t: raise ValueError("no valid tails")
    lo=max(min(r["received_at_ms"] for r in b)+30000,min(r["received_at_ms"] for r in t))
    hi=min(max(r["received_at_ms"] for r in b),max(r["received_at_ms"] for r in t))
    if lo>=hi: raise ValueError("no matching observation window")
    report=coverage((r for r in t if lo<=r["received_at_ms"]<hi),b,now)
    iso=lambda ms:datetime.fromtimestamp(ms/1000,timezone.utc).isoformat()
    report.update(start_utc=iso(lo),end_exclusive_utc=iso(hi),evaluated_at_utc=iso(now),bounded_tail=True,
                  daily_coverage_proven=False)
    payload=json.dumps(report,indent=2,sort_keys=True)+"\n"
    with arg.out.open("x",encoding="utf-8") as f:f.write(payload)
    print(payload,end="")

if __name__=="__main__":
    main()
