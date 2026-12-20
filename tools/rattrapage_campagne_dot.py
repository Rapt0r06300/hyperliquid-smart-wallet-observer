"""Persistent per-market/per-day ledger for the historical RATTRAPAGE CMD."""
import csv
from datetime import date,timedelta,datetime,UTC
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from urllib.request import Request,urlopen

FAMILIES=("bougies","ticks","secondes","BBO","L2","L3","L4","fills")
ALL_START=date(2026,10,1)
FIRST=date(2026,11,18)
LAST=date(2026,12,17)

def universe():
    url="https://api.hyperliquid.xyz/info"
    req=Request(url,data=b'{"type":"meta"}',headers={"Content-Type":"application/json"})
    with urlopen(req,timeout=12) as res:
        if res.url!=url:raise ValueError("URL inattendue")
        raw=res.read((2<<20)+1)
    if len(raw)>2<<20:raise ValueError("univers trop grand")
    data=json.loads(raw)["universe"]
    result={x["name"]:x.get("isDelisted") is True for x in data}
    if not 200<=len(result)<=400 or len(result)!=len(data) or any(
        not isinstance(m,str) or not re.fullmatch(r"[A-Za-z0-9._:@-]{1,100}",m) for m in result):
        raise ValueError("univers non verifie")
    return result,hashlib.sha256(raw).hexdigest()

def dates(a,b):
    if not ALL_START<=a<=b<=LAST:raise ValueError("date hors campagne")
    return [a+timedelta(days=x) for x in range((b-a).days+1)]

def setup(db, markets, start=FIRST, end=LAST):
    days=dates(start,end)
    if not markets:raise ValueError("univers vide")
    db.executescript("""
      CREATE TABLE IF NOT EXISTS markets (
        symbol TEXT PRIMARY KEY, retired INTEGER NOT NULL
      );
      CREATE TABLE IF NOT EXISTS slots (
        day TEXT NOT NULL, family TEXT NOT NULL, market TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'A_VERIFIER',
        proof_sha TEXT,
        PRIMARY KEY(day,family,market)
      );
      CREATE INDEX IF NOT EXISTS open_scope on slots(family,state,day,market);
    """)
    db.executemany("INSERT INTO markets(symbol,retired) VALUES(?,?) ON CONFLICT(symbol) DO UPDATE SET retired=excluded.retired",sorted(markets.items()))
    db.executemany("INSERT OR IGNORE INTO slots(day,family,market) VALUES(?,?,?)",
                   ((str(day),kind,market) for day in days for kind in FAMILIES for market in sorted(markets)))
    db.commit()

def mark(db, day, family, market, state, proof_sha=None):
    if state not in {"A_VERIFIER","PARTIEL","SOURCE_A_CHERCHER","VERIFIE"} or family not in FAMILIES:
        raise ValueError("statut invalide")
    if state=="VERIFIE" and (not isinstance(proof_sha,str) or not re.fullmatch(r"[a-f0-9]{64}",proof_sha)):
        raise ValueError("aucune preuve")
    cur=db.execute("""UPDATE slots SET state=?,proof_sha=?
                   WHERE day=? AND family=? AND market=? AND
                   (state!='VERIFIE' OR (state=? AND proof_sha=?))""",
                   (state,proof_sha,day,family,market,state,proof_sha))
    if cur.rowcount!=1:raise ValueError("hors perimetre ou preuve immutable")
    db.commit()

def next_batch(db, family, after=None, limit=8):
    if family not in FAMILIES or not 1<=limit<=8:raise ValueError("lot invalide")
    sqlite_args=[family]
    where="family=? AND state IN ('A_VERIFIER','PARTIEL')"
    if after is not None:
        where+=" AND (day,market)>(?,?)";sqlite_args.extend(after)
    head=db.execute(f"SELECT day FROM slots WHERE {where} ORDER BY day,market LIMIT 1",sqlite_args).fetchone()
    if not head:return None
    d=head[0]
    rows=db.execute(f"SELECT market FROM slots WHERE {where} AND day=? ORDER BY market LIMIT ?",[*sqlite_args,d,limit]).fetchall()
    return {"jour":d,"famille":family,"marches":[c[0] for c in rows]}

def initialise(state):
    markets,digest=universe()
    out=state/"CAMPAGNE.sqlite"
    with sqlite3.connect(out,timeout=15) as db:
        setup(db,markets)
        totals={k:n for k,n in db.execute("SELECT family,COUNT(*) FROM slots GROUP BY family")}
        states={k:n for k,n in db.execute("SELECT state,COUNT(*) FROM slots GROUP BY state")}
        scope={"priorite_debut":str(FIRST),"priorite_fin":str(LAST),"periode_totale_debut":str(ALL_START),
        "jours":len(dates(FIRST,LAST)),"jour_final_partiel":True,"marches_perp_natifs":len(markets),
        "retires":sum(markets.values()),"sha256_univers":digest,"cibles_par_famille":totals,
        "etats":states,"prochain_lot_L2":next_batch(db,"L2"),"couverture_complete":False}
    tmp=state/"CAMPAGNE_STATUS.tmp"
    tmp.write_text(json.dumps(scope,sort_keys=True),encoding="utf-8")
    tmp.replace(state/"CAMPAGNE_STATUS.json")
    return scope

