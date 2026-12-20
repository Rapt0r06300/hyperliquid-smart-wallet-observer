"""Controle local du complement L2 0xArchive, sans reception Alina inventee."""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import re

from hl_observer.backtesting.copy_vault_book_index import figer_carnets, index_des_carnets
from hl_observer.backtesting.copy_vault_executable_execution import _refus_horloge_carnet

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _niveau(levels, *, bids):
    if not isinstance(levels,list) or not 1<=len(levels)<=20:
        raise ValueError("nombre de niveaux invalide")
    out=[]
    for l in levels:
        p,q=Decimal(l["px"]),Decimal(l["sz"])
        if not (p.is_finite() and q.is_finite() and p>0 and q>0):
            raise ValueError("niveau invalide")
        out.append((p,q))
    if any((p<=s if bids else p>=s) for (p,_),(s,_) in zip(out,out[1:])):
        raise ValueError("niveaux non ordonnes")
    return out


def _secondes(intervalles):
    result=set()
    for a,b in intervalles:
        if type(a) is not int or type(b) is not int or not 0<a<b or b-a>3600:
            raise ValueError("intervalle invalide")
        s=set(range(a,b))
        if result&s or len(result)+len(s)>3600:
            raise ValueError("intervalles superposes ou hors budget")
        result.update(s)
    if not result or min(result)//3600!=max(result)//3600:
        raise ValueError("une seule heure de marche requise")
    return result


def relire(raw, sha, marche, intervalles):
    if not isinstance(raw,bytes) or not 0<len(raw)<=8<<20 or hashlib.sha256(raw).hexdigest()!=sha:
        raise ValueError("empreinte source invalide")
    if not re.fullmatch(r"[A-Z0-9_-]{1,32}",marche):
        raise ValueError("marche invalide")
    cible=_secondes(intervalles)
    data=json.loads(raw)["data"]
    if isinstance(data,dict):
        data=next((data[k] for k in ("snapshots","rows","items","orderbooks","books") if isinstance(data.get(k),list)),None)
    if not isinstance(data,list) or not 0<len(data)<=1000:
        raise ValueError("nombre de carnets hors budget")
    resultat=[]
    vus=set()
    for r in data:
        if r["coin"]!=marche or r["symbol"]!=marche:
            raise ValueError("carnet hors marche")
        ts=r["timestamp"]
        t=datetime.fromisoformat(ts)
        if t.utcoffset()!=_EPOCH.utcoffset():
            raise ValueError("heure UTC requise")
        d=t-_EPOCH
        ms=(d.days*86400+d.seconds)*1000+d.microseconds//1000
        if ms//1000 not in cible:
            continue
        b,a=_niveau(r["bids"],bids=True),_niveau(r["asks"],bids=False)
        if b[0][0]>=a[0][0] or ms in vus:
            raise ValueError("carnet croise ou timestamp duplique")
        vus.add(ms)
        b5,a5=([[float(p),float(q)] for p,q in levels[:5]] for levels in (b,a))
        cap=min(sum(p*q for p,q in b5),sum(p*q for p,q in a5))
        if not math.isfinite(cap) or cap<=0:
            raise ValueError("capacite invalide")
        resultat.append({"coin":marche,"ts_ms":ms,"exchange_ts_ms":ms,"source_timestamp":ts,
                         "bid":b5[0][0],"ask":a5[0][0],"bids5":b5,"asks5":a5,"capacity_usd":cap,
                         "source":"0XARCHIVE_HYPERLIQUID_L2","data_origin":"REAL_OBSERVED_EXTERNAL",
                         "causal_observation":False,"paper_read_only":True,"real_execution":False})
    livres=figer_carnets(sorted(resultat,key=lambda r:r["ts_ms"]))
    index=index_des_carnets(livres)
    exacts=index.horodatages_de_reference()
    if exacts is None or len(exacts)!=len(resultat):
        raise ValueError("index natif incompatible")
    if any(_refus_horloge_carnet(r,role="ENTRY",signal_ms=r["ts_ms"],preuve_requise=True)
           !="MISSING_ENTRY_RECEIVE_TIME" for r in livres):
        raise ValueError("refus causal non prouve")
    sec_lues={s//1000 for s in exacts}
    return livres,{"secondes_cibles":len(cible),"secondes_relues":len(sec_lues),
                   "secondes_manquantes":len(cible-sec_lues),"carnets_indexes":len(livres),
                   "sha256":sha,"source":"0XARCHIVE_HYPERLIQUID_L2","admissible_causal":False,
                   "publication":False,"couverture_journee_prouvee":False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("recu",type=Path)
    args=parser.parse_args()
    recu=json.loads(args.recu.read_bytes())
    _,preuve=relire(args.archive.read_bytes(),recu["sha256"],"ATOM",recu["intervalles"])
    print(json.dumps(preuve,sort_keys=True))
    return 0 if preuve["secondes_manquantes"]==0 else 2


if __name__=="__main__":
    raise SystemExit(main())
