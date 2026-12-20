"""Bounded progression over the monthly campaign; invalid lots stay open."""
from pathlib import Path
import json
import sqlite3
import subprocess
import sys
import time

def wave(root,state,days_max=4):
    if not 1<=days_max<=4:raise ValueError("limite invalide")
    log=state/"VAGUES.sqlite"
    core=root/"tools"/"rattrapage_coffre_github.py"
    source=state/"CAMPAGNE.sqlite"
    with sqlite3.connect(source.as_uri()+"?mode=ro",uri=True) as catalog:
        universe=[r[0] for r in catalog.execute("SELECT symbol FROM markets ORDER BY symbol")]
        days=[r[0] for r in catalog.execute("SELECT DISTINCT day FROM slots WHERE family='L2' ORDER BY day")]
    if not universe or not days:raise ValueError("campagne vide")
    now=int(time.time())
    with sqlite3.connect(log,timeout=10) as queue:
        queue.execute("""CREATE TABLE IF NOT EXISTS waves(
            day TEXT, hour TEXT, groupid INTEGER, state TEXT, updated INTEGER, readback INTEGER,
            PRIMARY KEY(day,hour,groupid))""")
        saved={(a,b,c):(d,e) for a,b,c,d,e in queue.execute("SELECT day,hour,groupid,state,updated FROM waves")}
        output=[]
        slots=((day,f"{h:02d}",g) for day in days for h in range(24) for g in range(0,len(universe),6))
        for day,h,g in slots:
            if len(output)>=days_max:break
            old=saved.get((day,h,g))
            if old and (old[0]=="IN_PROGRESS" and now-old[1]<1800 or old[0]!="IN_PROGRESS"):continue
            if (state/"EN_COURS.json").is_file():
                pass  # The worker owns an OS lock, not the mere existence of its marker.
            queue.execute("INSERT OR REPLACE INTO waves VALUES(?,?,?,'IN_PROGRESS',?,0)",(day,h,g,now))
            queue.commit()
            cmd=[sys.executable,"-B",str(core),"--jour",day,"--marches",*universe[g:g+6],"--heures",h]
            p=subprocess.run(cmd,cwd=root,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=550)
            if b"[ATTENTE] Un rattrapage cible est deja actif." in p.stdout:
                queue.execute("DELETE FROM waves WHERE day=? AND hour=? AND groupid=? AND state='IN_PROGRESS'",(day,h,g))
                queue.commit()
                break
            result=None
            for line in reversed(p.stdout.splitlines()):
                try: value=json.loads(line)
                except (TypeError,ValueError):continue
                if isinstance(value,dict) and "secondes_relues" in value:result=value;break
            state_name="SOURCE_A_REVOIR" if result is None else "PARTIEL_A_REVOIR"
            secs=0 if result is None else result["secondes_relues"]
            # The sweep cursor moves, but no coverage slot is declared complete.
            queue.execute("UPDATE waves SET state=?,updated=?,readback=? WHERE day=? AND hour=? AND groupid=?",
                          (state_name,int(time.time()),secs,day,h,g))
            queue.commit()
            msg={"date":day,"heure":h,"marches":universe[g:g+6],"etat":state_name,"secondes_relues":secs}
            print(json.dumps(msg,sort_keys=True),flush=True)
            output.append(msg)
        return output

