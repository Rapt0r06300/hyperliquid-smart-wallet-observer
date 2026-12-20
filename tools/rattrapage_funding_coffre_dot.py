"""Independent historical funding rate and wallet-cashflow lanes; read-only API."""
from datetime import datetime,UTC
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.request import Request,urlopen

URL="https://api.hyperliquid.xyz/info"
HOUR=3600000
START=int(datetime(2026,11,18,tzinfo=UTC).timestamp()*1000)
END=int(datetime(2026,12,17,19,tzinfo=UTC).timestamp()*1000)
DAY=int(datetime(2026,12,12,tzinfo=UTC).timestamp()*1000)

def fetch(kind,field,symbol,a,b):
    if (kind,field) not in {("fundingHistory","coin"),("userFunding","user")} or not START<=a<b<=END:
        raise ValueError("requete non admissible")
    req=Request(URL,data=json.dumps({"type":kind,field:symbol,"startTime":a,"endTime":b-1}).encode(),
                headers={"Content-Type":"application/json"})
    with urlopen(req,timeout=12) as res:
        if res.url!=URL:raise ValueError("redirection source")
        raw=res.read((2<<20)+1)
    if len(raw)>2<<20:raise ValueError("source trop volumineuse")
    rows=json.loads(raw)
    if not isinstance(rows,list):raise ValueError("reponse inattendue")
    return rows

def funding_rates(m,a,b,reader=fetch):
    rows={}
    for x in range(a,b,240*HOUR):
        stop=min(b,x+240*HOUR)
        data=reader("fundingHistory","coin",m,x,stop)
        if len(data)>=500:raise ValueError("pagination certaine non prouvee")
        for r in data:
            t=r["time"]
            if (r["coin"]!=m or type(t) is not int or not x<=t<stop or t%HOUR>60_000
                or not all(Decimal(str(r[k])).is_finite() for k in ("fundingRate","premium"))):
                raise ValueError("taux, marche ou heure invalide")
            slot=t//HOUR*HOUR
            if slot in rows and rows[slot]!=r:raise ValueError("deux taux differents pour une heure")
            rows[slot]=r
    expected=set(range(a,b,HOUR))
    return [rows[k] for k in sorted(rows)],sorted(expected-rows.keys())

def wallet_flows(wallet,a,b,reader=fetch):
    result={}
    def interval(x,y):
        data=reader("userFunding","user",wallet,x,y)
        if len(data)>=500:
            if y-x<=1:raise ValueError("trop de paiements au meme instant")
            mid=(x+y)//2
            interval(x,mid);interval(mid,y)
            return
        for r in data:
            t=r["time"]; d=r["delta"]; h=r["hash"]
            if (type(t) is not int or not x<=t<y or not re.fullmatch(r"0x[0-9a-fA-F]{64}",h)
                or d.get("type")!="funding" or not isinstance(d.get("coin"),str) or not d["coin"]
                or not all(Decimal(str(d[k])).is_finite() for k in ("usdc","szi","fundingRate"))):
                raise ValueError("paiement non valide")
            key=(t,h,d["coin"])
            if key in result and result[key]!=r:raise ValueError("paiement conflictuel")
            result[key]=r
    interval(a,b)
    return [result[k] for k in sorted(result)]

def save(path,obj):
    data=json.dumps(obj,sort_keys=True,separators=(",",":")).encode()
    if not path.exists():
        with path.open("xb") as h:h.write(data)
    if path.is_symlink() or path.read_bytes()!=data:raise ValueError("relecture divergente")
    return hashlib.sha256(data).hexdigest()

def run(root,state,reader=fetch):
    wallets=json.loads((root/"config/copy_vault_leaders.json").read_bytes())["vaults"]
    if not wallets or not re.fullmatch(r"0x[0-9a-fA-F]{40}",wallets[0]):raise ValueError("wallet suivi indisponible")
    wallet=wallets[0].lower()
    tag=hashlib.sha256(wallet.encode()).hexdigest()[:16]
    dest=state/("funding-pilote-"+tag)
    dest.mkdir(exist_ok=True)
    result={"marches":{},"paiements_wallets":[],"source":URL,"publie":False}
    for market in ("BTC","ETH","SOL","ATOM"):
        rows,missing=funding_rates(market,START,END,reader)
        s=save(dest/(market+"-TAUX.json"),{"coin":market,"fenetre":[START,END],"lignes":rows,"heures_manquantes":missing})
        result["marches"][market]={"heures_relues":len(rows),"heures_manquantes":len(missing),"sha256":s}
    end=DAY+24*HOUR
    reference=wallet_flows(wallet,DAY,end,reader)
    split=wallet_flows(wallet,DAY,DAY+12*HOUR,reader)+wallet_flows(wallet,DAY+12*HOUR,end,reader)
    if reference!=split:raise ValueError("relecture de la fenetre wallet divergente")
    s=save(dest/"PAIEMENTS-UN-WALLET.json",{"wallet_public":wallet,"fenetre":[DAY,end],
                                          "lignes":reference,"relecture_deux_demi_journees_identique":True})
    result["paiements_wallets"].append({"wallets":1,"paiements_relus":len(reference),
                                        "sha256":s,"fenetre_jours":1})
    save(dest/"PREUVE.json",result)
    return result

