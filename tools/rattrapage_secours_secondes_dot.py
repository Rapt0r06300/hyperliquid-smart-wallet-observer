"""Recover exactly the residual L2 seconds from the licensed fallback."""
from pathlib import Path
from datetime import datetime,UTC
from urllib.error import HTTPError
import hashlib
import json
import re
import time

def ranges(seconds):
    out=[]
    for s in sorted(seconds):
        if out and out[-1][1]==s:
            out[-1][1]=s+1
        else:
            out.append([s,s+1])
    return out

def as_set(intervals, begin):
    seen=set()
    for a,b in intervals:
        if type(a) is not int or type(b) is not int or not begin<=a<b<=begin+3600:raise ValueError("intervalle hors heure")
        s=set(range(a,b))
        if seen&s:raise ValueError("intervalles superposes")
        seen.update(s)
    return seen

def recover(receipt,destination,fetch,*,budget=30):
    from verifier_complement_0xarchive_dot import relire
    c=receipt["cible"]; m=c["marche"]; j=c["jour"]; h=c["heure"]
    if not re.fullmatch(r"[A-Z0-9_-]{1,32}",m) or not re.fullmatch(r"[01][0-9]|2[0-3]",h):raise ValueError("marche ou heure")
    begin=int(datetime.fromisoformat(j+"T"+h+":00:00+00:00").timestamp())
    if not 1<=budget<=30:raise ValueError("plafond de requetes")
    entire=as_set(c["intervalles"],begin)
    have=as_set(receipt["observees_externes"],begin)
    missing=as_set(receipt["restantes_non_observees"],begin)
    if have&missing or entire!=have|missing or len(missing)!=receipt["secondes_restantes_non_observees"]:
        raise ValueError("recu non reconciliable")
    destination.mkdir(parents=True,exist_ok=True)
    found=set(); chunks=[]; calls=0
    for a in range(begin,begin+3600,120):
        sub={s for s in missing if a<=s<a+120}
        if not sub:continue
        targets=ranges(sub)
        name=destination/f"{a-begin:04d}-{m}.json"
        try:
            if name.exists():
                if name.is_symlink() or name.stat().st_size>8<<20:raise ValueError("cache non admissible")
                raw=name.read_bytes()
            else:
                if calls>=budget:break
                calls+=1
                time.sleep(.15)
                raw=fetch(m,min(sub),max(sub)+1)
            checksum=hashlib.sha256(raw).hexdigest()
            books,proof=relire(raw,checksum,m,targets)
            secs={b["exchange_ts_ms"]//1000 for b in books}
            if not secs<=sub or len(secs)!=proof["secondes_relues"]:raise ValueError("preuve incorrecte")
            if not name.exists():
                with name.open("xb") as f:f.write(raw)
            _,readback=relire(name.read_bytes(),checksum,m,targets)
            if readback!=proof:raise ValueError("relecture divergente")
            found.update(secs)
            chunks.append({"nom":name.name,"preuve":proof,"intervalles":targets})
        except HTTPError as e:
            chunks.append({"debut":a,"http":e.code})
            if e.code in (401,402,403,429):break
        except (ValueError,KeyError,TypeError,OSError,ArithmeticError) as e:
            chunks.append({"debut":a,"motif":type(e).__name__})
    p={"jour":j,"heure":h,"marche":m,"secondes_cibles":len(missing),"secondes_relues":len(found),
       "restantes":len(missing-found),"intervalles_restants":ranges(missing-found),"requêtes":calls,"chunks":chunks,
       "reception_prouvee":False,"continuite_tick_prouvee":False}
    data=json.dumps(p,sort_keys=True).encode()
    file=destination/("PREUVE-"+hashlib.sha256(data).hexdigest()[:16]+".json")
    if not file.exists():
        with file.open("xb") as f:f.write(data)
    if file.read_bytes()!=data:raise ValueError("recu local incoherent")
    return p

