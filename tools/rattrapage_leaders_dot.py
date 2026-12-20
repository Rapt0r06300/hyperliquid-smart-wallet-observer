"""Independent research watchlist derived from public Hyperliquid leaderboard."""
from datetime import datetime,UTC
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
from urllib.request import Request,urlopen

URL="https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
ADDR=re.compile(r"0x[0-9a-f]{40}")
MAX_ROWS=200_000

def pick(rows,limit=250):
    if not isinstance(rows,list) or not 1<=len(rows)<=MAX_ROWS or not 1<=limit<=300:
        raise ValueError("format de classement inconnu")
    unique={}
    counts={}
    for row in rows:
        try:
            a=row["ethAddress"].lower()
            if not ADDR.fullmatch(a):continue
            if row.get("isVault") is True:continue
            if a in unique:raise ValueError("adresse en double dans le classement")
            parts=dict(row["windowPerformances"])
            values={}
            for window in ("month","allTime"):
                if window in parts:
                    v=Decimal(parts[window]["pnl"])
                    if v.is_finite():values[window]=v
            if values:unique[a]=values
        except (AttributeError,ArithmeticError,KeyError,TypeError):
            continue
    chosen={}
    for window in ("month","allTime"):
        eligible=sorted(((v[window],a) for a,v in unique.items() if window in v and v[window]>0),
                        key=lambda r:(-r[0],r[1]))
        counts[window]=min(len(eligible),limit)
        for rank, (p,a) in enumerate(eligible[:limit],1):
            chosen.setdefault(a,{})[window]={"rang":rank,"pnl_declare":str(p)}
    if not all(counts.values()):raise ValueError("donnees PnL non disponibles")
    return chosen,counts

def run(root,state,opener=urlopen):
    from pathlib import Path
    with opener(Request(URL,headers={"Accept":"application/json"}),timeout=30) as res:
        if res.url!=URL:raise ValueError("source divergente")
        raw=res.read((128<<20)+1)
    if len(raw)>128<<20:raise ValueError("classement trop volumineux")
    sha=hashlib.sha256(raw).hexdigest()
    rows=json.loads(raw)["leaderboardRows"]
    chosen,counts=pick(rows)
    leaders=json.loads((root/"config/copy_vault_leaders.json").read_bytes())["vaults"]
    base={s.lower() for s in leaders if isinstance(s,str) and ADDR.fullmatch(s.lower())}
    new=sorted(chosen.keys()-base)
    expected=sorted(base|chosen.keys())
    info={"schema":"alina.watchlist-leaderboard.v1","source":URL,"source_sha256":sha,
          "observe_utc":datetime.now(UTC).isoformat(),"admissible_pnl_oos":False,
          "comptes_source":len(rows),"pnl_windows":counts,"unique_candidates":len(chosen),
          "nouveaux":len(new),"actuels":len(base),"univers_observation":len(expected),
          "limites":"classement Hyperliquid uniquement; PnL declare, pas PnL copiable",
          "candidats":chosen,"nouveaux_wallets":new,"wallets_observation":expected}
    state.mkdir(parents=True,exist_ok=True)
    file=state/f"LEADERS-OBSERVATION-{sha[:16]}.json"
    if not file.exists():
        with file.open("x",encoding="utf-8") as h:json.dump(info,h,sort_keys=True)
    reread=json.loads(file.read_bytes())
    if (reread["schema"]!=info["schema"] or reread["source_sha256"]!=sha
        or reread["wallets_observation"]!=expected):
        raise ValueError("preuve locale differente")
    return {k:v for k,v in reread.items() if k not in ("candidats","nouveaux_wallets","wallets_observation")}

