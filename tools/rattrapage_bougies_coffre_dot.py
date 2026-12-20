"""Import verified official hourly candles into the campaign and publish copies."""
from datetime import datetime,UTC,timedelta
from contextlib import closing
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sqlite3

STEP=3_600_000

def digest(data):
    return hashlib.sha256(data).hexdigest()

def validate(m, entry, folder, start, end):
    name=entry.get("nom","")
    if name!=digest(m.encode())[:20]+".jsonl":raise ValueError("nom de fichier inattendu")
    path=folder/name
    if path.is_symlink() or not path.is_file() or path.stat().st_size>2<<20:
        raise ValueError("fichier de bougies invalide")
    raw=path.read_bytes()
    if digest(raw)!=entry.get("sha256"):raise ValueError("empreinte divergente")
    seen=set()
    last=start-STEP
    for line in raw.splitlines():
        c=json.loads(line); t=c["t"]
        if (type(t) is not int or t%STEP or not start<=t<end or t<=last
            or c["T"]!=t+STEP-1 or c["s"]!=m or c["i"]!="1h"):
            raise ValueError("ordre, marche ou intervalle incorrect")
        o,h,l,z,v=map(Decimal,(c["o"],c["h"],c["l"],c["c"],c["v"]))
        if (not all(x.is_finite() for x in (o,h,l,z,v)) or not(0<l<=min(o,z)<=max(o,z)<=h)
            or v<0 or type(c["n"]) is not int or c["n"]<0):
            raise ValueError("OHLCV invalide")
        last=t
        seen.add(t)
    if entry["relues"]!=len(seen) or entry["manquantes"]!=(end-start)//STEP-len(seen):
        raise ValueError("compteurs divergents")
    return path,seen

def import_candles(folder, database, *, published_digest=None):
    if not database.is_file():raise ValueError("campagne absente")
    b=(folder/"BILAN.json")
    if b.is_symlink() or b.stat().st_size>6<<20:raise ValueError("bilan invalide")
    info=json.loads(b.read_bytes())
    if (info["source"]!="https://api.hyperliquid.xyz/info" or info["interval"]!="1h"
        or info["univers"]!="perp natif Hyperliquid"):
        raise ValueError("source du bilan incompatible")
    start,end=info["debut_utc_ms"],info["fin_exclue_utc_ms"]
    if not (type(start) is int and type(end) is int and start<end and start%STEP==end%STEP==0 and (end-start)//STEP<=2000):
        raise ValueError("periode incompatible")
    out={"heure_cloture_utc":datetime.fromtimestamp(end/1000,UTC).isoformat(),
         "collecte_terminee":info["termine"] is True,"marches_attendus":info["marches_attendus"],
         "marches_verifies":0,"fichiers":{},"jours_1h_verifies_localement":0,
         "jours_1h_partiels":0,"cellules_non_evaluees":0,"bougies_lues":0}
    changes=[]
    with closing(sqlite3.connect(database,timeout=30)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS candle_1h (
             market TEXT NOT NULL, day TEXT NOT NULL, hours INTEGER NOT NULL,
             sha TEXT, PRIMARY KEY(market,day)
        )""")
        known={m for (m,) in db.execute("SELECT symbol FROM markets")}
        if not isinstance(info["marches"],dict) or not info["marches"].keys()<=known:
            raise ValueError("univers de bougies inconnu")
        for m,entry in info["marches"].items():
            if "nom" not in entry:continue
            path,seen=validate(m,entry,folder,start,end)
            out["marches_verifies"]+=1
            out["fichiers"][path.name]=entry["sha256"]
            out["bougies_lues"]+=len(seen)
            for (day,) in db.execute("SELECT day FROM slots WHERE market=? AND family='bougies'",(m,)):
                a=int(datetime.fromisoformat(day+"T00:00:00+00:00").timestamp()*1000)
                expected=set(range(a,a+24*STEP,STEP))
                n=len(seen&expected)
                if n==24 and a+24*STEP<=end:
                    out["jours_1h_verifies_localement"]+=1
                    db.execute("""INSERT INTO candle_1h VALUES (?,?,24,?)
                                ON CONFLICT(market,day) DO UPDATE SET sha=COALESCE(excluded.sha,candle_1h.sha)""",
                               (m,day,published_digest))
                    changes.append(("PARTIEL",None,day,m))
                elif n:
                    out["jours_1h_partiels"]+=1
                    changes.append(("PARTIEL",None,day,m))
                else:
                    out["cellules_non_evaluees"]+=1
        db.executemany("UPDATE slots SET state=?,proof_sha=? WHERE day=? AND market=? AND family='bougies' AND state!='VERIFIE'",changes)
        db.commit()
    return out



def pack_candles(folder,result,zip_path):
    import zipfile
    if not result["collecte_terminee"] or not result["fichiers"]:
        raise ValueError("lot non termine ou vide")
    # Keep exact records unchanged and package only the verified candle files.
    with zipfile.ZipFile(zip_path,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
        def add(name,data):
            info=zipfile.ZipInfo(name,date_time=(2026,12,17,0,0,0))
            info.compress_type=zipfile.ZIP_DEFLATED
            z.writestr(info,data,compresslevel=5)
        for name,expected in sorted(result["fichiers"].items()):
            f=folder/name
            if f.is_symlink() or f.stat().st_size>2<<20:raise ValueError("archive unsafe")
            raw=f.read_bytes()
            if digest(raw)!=expected:raise ValueError("bougie modifiee depuis relecture")
            add(name,raw)
        add("PREUVE.json",json.dumps(result,sort_keys=True).encode())
    with zipfile.ZipFile(zip_path) as z:
        if z.testzip() is not None:raise ValueError("archive illisible")
        if any(digest(z.read(n))!=h for n,h in result["fichiers"].items()):raise ValueError("archive divergente")
    return zip_path


def publish_verified_candles(folder, result, destination, guard, *, gh=None):
    """Run the same pack-and-readback path used by RATTRAPAGE, with a bound proof."""
    from rattrapage_archiver_coffre_dot import publish, sha

    asset = pack_candles(folder, result, destination)
    proof = {"nature": "bougies_1h", "actifs": {asset.name: sha(asset)},
             "marches_verifies": len(result["fichiers"])}
    return publish(
        [asset], proof, guard, gh=gh, tag_prefix="hyperliquid-bougies-1h-20261001-20261217",
        title="Bougies 1h Hyperliquid, archive interne",
        notes="Snapshots officiels Hyperliquid. Le recu distingue plein, partiel et absent. Ni ticks ni profondeur.",
    )
