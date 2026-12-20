"""Resumable month funding campaign for native markets and configured wallets."""
import hashlib
import json
from email.utils import parsedate_to_datetime
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import time
from urllib.error import HTTPError,URLError
from rattrapage_funding_coffre_dot import URL,HOUR,START,END,funding_rates,wallet_flows,fetch,save

def rate_limit_until(retry_after, now):
    """Wait at least 30 minutes and honor a longer server request."""
    try:
        deadline = now + int(retry_after) if retry_after.isdecimal() else parsedate_to_datetime(retry_after).timestamp()
    except (AttributeError, ValueError, TypeError, OverflowError):
        deadline = now
    return max(int(now) + 1800, int(deadline) + 1)


def run(root,state, max_markets=40,max_wallet_days=24):
    if not 1<=max_markets<=60 or not 1<=max_wallet_days<=48:raise ValueError("budget")
    path=state/"CAMPAGNE.sqlite"
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
        markets=[s for (s,) in db.execute("SELECT symbol FROM markets ORDER BY symbol")]
    leaders=json.loads((root/"config/copy_vault_leaders.json").read_bytes())["vaults"]
    if (not markets or not 1<=len(leaders)<=300 or not all(isinstance(s,str) and re.fullmatch(r"0x[0-9a-fA-F]{40}",s) for s in leaders)):
        raise ValueError("perimetre")
    original={w.lower() for w in leaders}
    watchlist=sorted(state.glob("LEADERS-OBSERVATION-*.json"),key=lambda f:f.stat().st_mtime,reverse=True)
    order=[]
    if watchlist:
        f=watchlist[0]
        if f.is_symlink() or f.stat().st_size>1<<20:raise ValueError("liste observation hors limite")
        report=json.loads(f.read_bytes())
        if (report.get("schema")!="alina.watchlist-leaderboard.v1"
            or report.get("source")!="https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
            or report.get("admissible_pnl_oos") is not False):
            raise ValueError("preuve observation non valide")
        candidates=report["candidats"]
        if not isinstance(candidates,dict) or not 1<=len(candidates)<=600:
            raise ValueError("volume de candidats")
        def rank(addr):
            item=candidates[addr]
            return min(x["rang"] for x in item.values()),item.get("month",{}).get("rang",301),addr
        order=sorted(candidates,key=rank)
        if set(report["wallets_observation"])!=set(order)|original:
            raise ValueError("collision du perimetre des wallets")
    ranked=list(dict.fromkeys([*order,*sorted(original)]))
    if len(ranked)>650 or not all(re.fullmatch(r"0x[0-9a-f]{40}",a) for a in ranked):
        raise ValueError("wallets non conformes")
    wallets={hashlib.sha256(w.encode()).hexdigest()[:16]:w for w in ranked}
    if len(wallets)!=len(ranked):raise ValueError("identifiant ambigu")
    out=state/"funding-mois"
    out.mkdir(exist_ok=True)
    pause=0
    def read(*a):
        nonlocal pause
        time.sleep(max(0,5-(time.monotonic()-pause)))
        pause=time.monotonic()
        return fetch(*a)
    with closing(sqlite3.connect(out/"ETAT.sqlite",timeout=10)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS journal
          (kind TEXT,id TEXT,day INTEGER,status TEXT,rows INTEGER,missing INTEGER,sha TEXT,
          PRIMARY KEY(kind,id,day))""")
        db.execute("CREATE TABLE IF NOT EXISTS api_cooldown (source TEXT PRIMARY KEY, until_unix INTEGER NOT NULL)")
        saved = db.execute("SELECT until_unix FROM api_cooldown WHERE source=?", (URL,)).fetchone()
        if saved and saved[0] > time.time():
            print(json.dumps({"arret": "COOLDOWN_429", "reprise_apres_unix": saved[0], "publie": False}), flush=True)
            return
        db.commit()
        old={(k,i,t):(s,sha) for k,i,t,s,sha in db.execute("SELECT kind,id,day,status,sha FROM journal")}
        days=list(range(START,END,24*HOUR))
        jobs_rates=[("taux",m,START) for m in markets]
        # All active leader candidates get the first day before spending the budget on one wallet.
        jobs_wallet=[("paiement",i,t) for t in days for i in wallets]
        def preceding(kind,i,t):
            prev=old.get((kind,i,t))
            if prev is None:return False
            status,sha=prev
            if sha is None:return status=="NON_VERIFIE"
            f=out/f"{kind}-{hashlib.sha256(i.encode()).hexdigest()[:16]}-{t}.json"
            return f.is_file() and not f.is_symlink() and f.stat().st_size<=5<<20 and hashlib.sha256(f.read_bytes()).hexdigest()==sha
        counts={"taux":0,"paiement":0}
        def task(kind,i,t):
            f=out/f"{kind}-{hashlib.sha256(i.encode()).hexdigest()[:16]}-{t}.json"
            missing=None
            try:
                if kind=="taux":
                    rows,gaps=funding_rates(i,START,END,read)
                    missing=len(gaps);b=END
                    value={"marche":i,"taux":rows,"heures_manquantes":gaps}
                    status="SANS_TROU" if not gaps else "PARTIEL" if rows else "VIDE"
                else:
                    b=min(END,t+24*HOUR)
                    rows=wallet_flows(wallets[i],t,b,read)
                    value={"wallet_public":wallets[i],"paiements":rows}
                    status="PAIEMENTS_RELUS" if rows else "SOURCE_VIDE"
                value.update({"source":URL,"fenetre":[t,b],"nature":kind})
                sha=save(f,value)
                n=len(rows)
            except HTTPError as e:
                if e.code in (401,403,429):raise
                status,n,sha="NON_VERIFIE",0,None
            except (ValueError,TypeError,KeyError,ArithmeticError,URLError,OSError):
                status,n,sha="NON_VERIFIE",0,None
            db.execute("INSERT OR REPLACE INTO journal VALUES(?,?,?,?,?,?,?)",(kind,i,t,status,n,missing,sha))
            db.commit()
            counts[kind]+=1
            if sum(counts.values())%5==0:print(json.dumps({"traites_ce_passage":counts}),flush=True)
        # Import the four already verified pilot rates and the wallet day without a network call.
        for pilot in state.glob("funding-pilote-*"):
            proof_file=pilot/"PREUVE.json"
            if not proof_file.is_file():continue
            pr=json.loads(proof_file.read_bytes())
            for m,expected in pr.get("marches",{}).items():
                if m not in markets or ("taux",m,START) in old:continue
                raw=(pilot/(m+"-TAUX.json")).read_bytes()
                if hashlib.sha256(raw).hexdigest()!=expected["sha256"]:raise ValueError("pilote divergence")
                x=json.loads(raw); gaps=x["heures_manquantes"]; n=len(x["lignes"])
                if x["fenetre"]!=[START,END] or x["coin"]!=m or n!=expected["heures_relues"]:raise ValueError("pilote scope")
                path=out/f"taux-{hashlib.sha256(m.encode()).hexdigest()[:16]}-{START}.json"
                sha=save(path,{"source":URL,"fenetre":[START,END],"nature":"taux","marche":m,"taux":x["lignes"],"heures_manquantes":gaps})
                status="SANS_TROU" if not gaps else "PARTIEL"
                db.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?,?,?,?,?)",("taux",m,START,status,n,len(gaps),sha))
                old["taux",m,START]=(status,sha)
        db.commit()
        rate_todo=(j for j in jobs_rates if not preceding(*j))
        wallet_todo=(j for j in jobs_wallet if not preceding(*j))
        arret=None
        try:
            while counts["taux"]<max_markets or counts["paiement"]<max_wallet_days:
                jobs=[next(rate_todo,None) if counts["taux"]<max_markets else None,
                      next(wallet_todo,None) if counts["paiement"]<max_wallet_days else None]
                if not any(jobs):break
                for j in jobs:
                    if j:task(*j)
        except HTTPError as e:
            arret=f"HTTP_{e.code}"
            if e.code == 429:
                delay = rate_limit_until(e.headers.get("Retry-After") if e.headers else None, time.time())
                db.execute("INSERT OR REPLACE INTO api_cooldown VALUES (?,?)", (URL, delay))
                db.commit()
        saved = db.execute("SELECT until_unix FROM api_cooldown WHERE source=?", (URL,)).fetchone()
        status={k:{s:[n,rows or 0] for s,n,rows in db.execute(
            "SELECT status,COUNT(*),SUM(rows) FROM journal WHERE kind=? GROUP BY status",(k,))} for k in ("taux","paiement")}
        print(json.dumps({"traites_ce_passage":counts,"bilan_cumule":status,"marches_cibles":len(markets),
             "wallets_cibles":len(wallets),"jours_cibles":len(days),"arret":arret,
             "reprise_apres_unix": saved[0] if arret == "HTTP_429" and saved else None,
             "publie":False}),flush=True)

