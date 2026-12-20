"""Bounded depth snapshot validation. No event tape or continuity inferred."""
from datetime import datetime,UTC
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
from urllib.request import build_opener,Request
from urllib.parse import urlencode

ROUTES={"L4":("hyperliquid","orderbook/BTC/l4"),"L3":("lighter","l3orderbook/BTC")}
MAX=8<<20
TARGET=1797138120000

def verify(raw,family,target):
    if not 0<len(raw)<=MAX:raise ValueError("taille source")
    d=json.loads(raw); x=d["data"]
    if not isinstance(x,dict) or x.get("coin")!="BTC":raise ValueError("marche incorrect")
    t=datetime.fromisoformat(x["timestamp"])
    if t.utcoffset()!=UTC.utcoffset(None):raise ValueError("horodatage non UTC")
    ms=int(t.timestamp()*1000)
    if not 0<=target-ms<=60_000:raise ValueError("hors voisinage demande")
    if family=="L4":
        orders=[*x["bids"],*x["asks"]]; field="oid"; size="size"
        if not x["bids"] or not x["asks"]:raise ValueError("carnet incomplet")
        if type(x["last_block_number"]) is not int or x["last_block_number"]<=0:raise ValueError("bloc absent")
    elif family=="L3":
        orders=x["orders"]; field="order_index"; size="remaining_size"
        if not x.get("bid_count") or not x.get("ask_count"):raise ValueError("deux cotes requis")
    else:raise ValueError("famille invalide")
    if not 0<len(orders)<=10000:raise ValueError("absence ou trop d'ordres")
    ids=set()
    for o in orders:
        i=o[field]
        if type(i) is not int or i<0 or i in ids:raise ValueError("identifiant invalide")
        ids.add(i)
        for k in ("price",size):
            n=Decimal(str(o[k]))
            if not n.is_finite() or n<=0:raise ValueError("prix ou taille")
    return {"famille":family,"venue":ROUTES[family][0],"marche":"BTC","ordres_relus":len(ids),
            "heure_source_ms":ms,"sha256":hashlib.sha256(raw).hexdigest(),
            "continuite_prouvee":False,"profondeur_complete_prouvee":False}

def capture(family,destination,*,depth=20,target=TARGET):
    if family not in ROUTES or type(depth) is not int or not 1<=depth<=200:
        raise ValueError("requete bornee requise")
    from rattrapage_0xarchive_dot import _PasDeRedirection
    f=Path.home()/".alina_secrets"/"0xarchive_cle.txt"
    if not f.is_file() or f.stat().st_size>1024:raise ValueError("cle locale absente")
    key=re.fullmatch(r'''(?:[A-Za-z_0-9]+\s*=\s*)?["']?([A-Za-z0-9_=-]{24,120})["']?''',f.read_text(encoding="utf-8-sig").strip())
    if not key:raise ValueError("format de cle non reconnu")
    venue,route=ROUTES[family]
    query=urlencode({"timestamp":target,"depth":depth})
    req=Request(f"https://api.0xarchive.io/v1/{venue}/{route}?{query}",
                headers={"X-API-Key":key[1],"Accept":"application/json"})
    with build_opener(_PasDeRedirection()).open(req,timeout=15) as rep:raw=rep.read(MAX+1)
    proof=verify(raw,family,target)
    destination.mkdir(parents=True,exist_ok=True)
    name=destination/f"{family}-{venue}-BTC-{target}-{proof['sha256'][:16]}.json"
    if not name.exists():
        with name.open("xb") as file:file.write(raw)
    if name.is_symlink() or verify(name.read_bytes(),family,target)!=proof:
        raise ValueError("relecture source differente")
    return proof

