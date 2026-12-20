from pathlib import Path
from datetime import datetime,UTC
from urllib.request import Request,urlopen
from urllib.parse import urlencode
import sys,json,hashlib,io,os,re,argparse
p=Path(sys.argv[1]);sys.path[:0]=[str(p/"tools"),str(p/"src")]
from tick_native_repair_probe_dot import plan_native_ticks
from rattrapage_trous import _en_ms
import pyarrow.parquet as pq

parser=argparse.ArgumentParser(description="Rattrapage de ticks Hyperliquid par ID natif")
parser.add_argument("--marche",default="BTC")
parser.add_argument("--jour",default="2026-12-12")
parser.add_argument("--heure",default="08")
args=parser.parse_args(sys.argv[2:])
m,day,hh=args.marche,args.jour,args.heure
assert re.fullmatch(r"[A-Z0-9_-]{1,32}",m) and re.fullmatch(r"[01][0-9]|2[0-3]",hh)
assert "2026-10-01"<=day<="2026-12-17"
a=int(datetime.fromisoformat(day+"T"+hh+":00:00+00:00").timestamp()*1000);b=a+3600000
pad=15*60*1000
f=p/"runtime/data/copy_vault_trades_lane.jsonl"
source=p/"runtime/diagnostics"
url="https://api.cryptohftdata.com/v1/download?"+urlencode({"file":f"hyperliquid_futures/{day}/{hh}/{m}_trades.parquet"})
with urlopen(Request(url,headers={"User-Agent":"Alina-Rattrapage-Ticks"}),timeout=15) as rep:
 raw=rep.read((32<<20)+1)
assert 0<len(raw)<=32<<20
sha=hashlib.sha256(raw).hexdigest()
t=pq.read_table(io.BytesIO(raw),columns=["symbol","trade_id","price","quantity","trade_time","is_buyer_maker"])
assert 0<t.num_rows<=600000
archive=[]
for r in t.to_pylist():
 ms=_en_ms(r["trade_time"])
 if a<=ms<b:
  assert r["symbol"]==m and type(r["is_buyer_maker"]) is bool
  archive.append({"coin":m,"tid":int(r["trade_id"]),"exchange_ts_ms":ms,"price":str(r["price"]),"size":str(r["quantity"]),
       "aggressor_side":"SELL" if r["is_buyer_maker"] else "BUY","source":"EXTERNE_CRYPTOHFTDATA"})
base=[]
with f.open("rb") as h:
 size=f.stat().st_size
 lo=0;hi=size
 def probe(offset):
  h.seek(offset)
  if offset:h.readline()
  for _ in range(24):
   s=h.readline()
   if not s:return None
   try:d=json.loads(s)
   except ValueError:continue
   if type(d.get("received_at_ms")) is int:return d["received_at_ms"]
  return None
 while hi-lo>65536:
  mid=(lo+hi)//2
  stamp=probe(mid)
  if stamp is None or stamp>=a-pad:hi=mid
  else:lo=mid
 h.seek(max(0,lo-(2<<20)))
 if h.tell(): h.readline()
 low_seen=False;last=None
 for line in h:
  if h.tell()>=size:break
  try:d=json.loads(line)
  except ValueError:continue
  t=d.get("received_at_ms")
  if type(t) is not int:continue
  if t<a-pad:low_seen=True
  if last is not None and t<last-60_000:raise ValueError("ruban non ordonne")
  last=t
  if t>=b+pad:break
  if d.get("source")=="HYPERLIQUID_TRADES_WS" and d.get("coin")==m and a<=d["exchange_ts_ms"]<b:
   base.append(d)
 assert low_seen and last is not None and last>=b+pad and len(base)>0
prev=plan_native_ticks(base,archive,coin=m,start_ms=a,end_ms=b,source_sha256=sha)
assert prev["matched_ids"]>0
rest=prev["supplement"]
d=source/f"ticks-rattrapage-{day}-{hh}-{m}-{sha[:12]}"
d.mkdir(exist_ok=True)
def immutable(f,payload):
 if not f.exists():
  try:
   with f.open("xb") as h:h.write(payload)
  except FileExistsError:pass
 if f.is_symlink() or f.stat().st_size!=len(payload) or f.read_bytes()!=payload:
  raise ValueError("archive locale differente")
immutable(d/"SOURCE.parquet",raw)
assert hashlib.sha256((d/"SOURCE.parquet").read_bytes()).hexdigest()==sha
immutable(d/"SUPPLEMENT.jsonl",b"".join((json.dumps(x,sort_keys=True)+"\n").encode() for x in rest))
back=[json.loads(line) for line in (d/"SUPPLEMENT.jsonl").read_bytes().splitlines()]
assert back==rest
check=plan_native_ticks([*base,*back],archive,coin=m,start_ms=a,end_ms=b,source_sha256=sha)
assert not check["supplement"]
result={k:v for k,v in prev.items() if k!="supplement"}|{"coin":m,"debut_utc_ms":a,"fin_exclue_utc_ms":b,
"identifiants_recuperes_et_relus":len(back),"source_sha256":sha,"ruban_comparaison":"15 min de marge reception",
"local_after_archive_matches":check["matched_ids"],"dossier":d.name,"publie":False}
immutable(d/"PREUVE.json",json.dumps(result,sort_keys=True).encode())
print(json.dumps(result,sort_keys=True))
