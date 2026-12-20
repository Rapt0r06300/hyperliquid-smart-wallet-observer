import argparse
from decimal import Decimal
import json
from pathlib import Path
import re

_MAX_OBSERVATIONS=20_000
_SCOPE=("binance_usdm","BTCUSDT","aggTrade")


def _nombre(x):
    if type(x) is int and 0<=x<1<<63:
        return x
    if isinstance(x,str) and re.fullmatch(r"[0-9]{1,19}",x) and int(x)<1<<63:
        return int(x)
    raise ValueError("identifiant invalide")


def _decimal(x):
    if not isinstance(x,(str,int,Decimal)) or isinstance(x,bool) or len(str(x))>64:
        raise ValueError("nombre de tick non exact")
    d=Decimal(x)
    if not d.is_finite() or d<=0:
        raise ValueError("prix ou quantite non positif")
    return d


def _index(rows,scope):
    venue,market,channel,debut,fin=scope
    out={}
    for i,r in enumerate(rows):
        if i>=_MAX_OBSERVATIONS:
            raise ValueError("lot trop grand")
        if (r["venue"],r["market"],r["channel"])!=(venue,market,channel):
            raise ValueError("tick hors flux")
        t=r["exchange_ts_ms"]
        a,f,l=(_nombre(r[k]) for k in ("id","first_trade_id","last_trade_id"))
        if type(t) is not int or not debut<=t<fin or f>l or type(r["maker"]) is not bool:
            raise ValueError("observation invalide")
        record=(t,_decimal(r["price"]),_decimal(r["quantity"]),f,l,r["maker"])
        if a in out and record!=out[a]:
            raise ValueError("doublon contradictoire")
        out[a]=record
    return out


def comparer(local, reference, scope):
    if (len(scope)!=5 or scope[0]!="binance_usdm" or not re.fullmatch(r"[A-Z0-9]{4,24}",scope[1])
            or scope[2]!="aggTrade" or type(scope[3]) is not int or type(scope[4]) is not int or
            not 0<scope[4]-scope[3]<=3_600_000):
        raise ValueError("flux ou fenetre non pris en charge")
    l=_index(local,scope); r=_index(reference,scope)
    if not r:
        raise ValueError("reference absente")
    divergents=sorted(a for a in l.keys()&r.keys() if l[a]!=r[a])
    candidats=sorted(r.keys()-l.keys()) if not divergents else []
    return {"scope":list(scope), "ids_a_rattraper":[str(a) for a in candidats],
            "ids_divergents":[str(a) for a in divergents],
            "ids_locaux_absents_de_la_reference":[str(a) for a in sorted(l.keys()-r.keys())],
            "ids_identiques":len(l.keys()&r.keys())-len(divergents),
            "exhaustivite_prouvee":False,"publication":False,"type_identifiant":"AGGREGATE_TRADE_ID"}


def _lignes(p):
    with p.open(encoding="utf-8-sig") as f:
        while ligne:=f.readline(65537):
            if len(ligne)>65536:raise ValueError("ligne hors budget")
            yield json.loads(ligne)


def main():
    parser=argparse.ArgumentParser(description="Compare ticks Binance agreges sur une fenetre bornee.")
    parser.add_argument("local",type=Path);parser.add_argument("reference",type=Path)
    parser.add_argument("--marche",required=True);parser.add_argument("--debut",type=int,required=True)
    parser.add_argument("--fin",type=int,required=True)
    a=parser.parse_args()
    print(json.dumps(comparer(_lignes(a.local),_lignes(a.reference),
                               ("binance_usdm",a.marche,"aggTrade",a.debut,a.fin)),sort_keys=True))


if __name__=="__main__":
    main()
