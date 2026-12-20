"""Point d'entree historique du CMD. Aucun ordre, aucun achat, aucun effacement."""
from pathlib import Path
import argparse
from datetime import date
import hashlib
import json
import os
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
PILOT=ROOT/"tools"/"rattrapage_coffre_github"
STATE=ROOT/"runtime"/"diagnostics"/"rattrapage-coffre-github"
MIN_DAY=date(2026,10,1)
MAX_DAY=date(2026,12,17)
REPO="Rapt0r06300/donnees-privees-labo"
FAMILIES=("bougies","ticks natifs","BBO","L2","L3","L4","fills wallets")

def plan(day, markets, hours):
    if not MIN_DAY<=date.fromisoformat(day)<=MAX_DAY:
        raise ValueError("jour hors periode historique")
    if len(set(markets))!=len(markets) or len(set(hours))!=len(hours):
        raise ValueError("perimetre duplique")
    if not 1<=len(markets)<=8 or not 1<=len(hours)<=6:
        raise ValueError("maximum huit marches et six heures par passage")
    return {"debut":MIN_DAY.isoformat(),"fin_incluse":MAX_DAY.isoformat(),
            "familles":FAMILIES,"reprise":{"L2":"recus GitHub puis complement source gratuit",
            "bougies":"collecte officielle separÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬ÃƒÂ¢Ã¢â‚¬Å¾Ã‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€šÃ‚Â ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¾Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¾ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬ÃƒÂ¢Ã¢â‚¬Å¾Ã‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â¦ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â©e en cours ou a relire",
            "ticks natifs":"preuve de sequence encore requise",
            "BBO":"preuve native distincte encore requise","L3":"source native exacte a verifier",
            "L4":"source native exacte a verifier","fills wallets":"reconciliation distincte requise"},
            "jour":day,"marches":markets,"heures":hours,"depot":REPO,"complet":False}

def cmd_json(*args):
    raw=subprocess.check_output(["gh","api",*args],timeout=30)
    return json.loads(raw)

def depot_prive():
    d=cmd_json(f"repos/{REPO}")
    if d.get("private") is not True or d.get("forks_count")!=0 or d["owner"]["login"]!="Rapt0r06300":
        raise RuntimeError("depot prive non confirme")
    for route, expected in (("collaborators",["Rapt0r06300"]),("invitations",[])):
        records=cmd_json(f"repos/{REPO}/{route}?per_page=100")
        if [x.get("login") for x in records]!=expected:
            raise RuntimeError("acces tiers ou invitation detecte")

def cmd_l2(a,destination=None):
    cmd=[sys.executable,"-B",str(PILOT/"rattrapage_couverture_github.py"),"--jour",a.jour]
    for m in a.marches:cmd.extend(("--marche",m))
    for h in a.heures:cmd.extend(("--heure",h))
    cmd.append("--plan-reparation")
    if destination is not None: cmd.extend(("--sortie-locale",str(destination)))
    return json.loads(subprocess.check_output(cmd,cwd=ROOT,timeout=420))

def enregistrer(dir_,name,info):
    path=dir_/name
    with path.open("x",encoding="utf-8") as f:json.dump(info,f,sort_keys=True,ensure_ascii=True)
    return path

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan",action="store_true")
    parser.add_argument("--leaders",action="store_true")
    parser.add_argument("--funding-mois",action="store_true")
    parser.add_argument("--funding",action="store_true")
    parser.add_argument("--secours",action="store_true")
    parser.add_argument("--ticks",action="store_true")
    parser.add_argument("--vague",action="store_true")
    parser.add_argument("--profondeur",action="store_true")
    parser.add_argument("--bougies",action="store_true")
    parser.add_argument("--initialiser",action="store_true")
    parser.add_argument("--lot-campagne",action="store_true")
    parser.add_argument("--reprise",action="store_true")
    parser.add_argument("--jour",default="2026-11-07")
    parser.add_argument("--marches",nargs="+",default=["BTC","ETH","SOL","ATOM"])
    parser.add_argument("--heures",nargs="+",default=["00","06"])
    a=parser.parse_args()
    if a.leaders:
        sys.path.insert(0,str(ROOT/"tools"))
        from rattrapage_leaders_dot import run
        print(json.dumps(run(ROOT,STATE),sort_keys=True),flush=True)
        return 0
    if a.funding_mois:
        import msvcrt
        sys.path.insert(0,str(ROOT/"tools"))
        from rattrapage_funding_mois_dot import run
        with (STATE/"FUNDING_LOCK").open("a+b") as lock:
            lock.seek(0)
            try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:
                print("[ATTENTE] Funding deja actif.",flush=True)
                return 2
            run(ROOT,STATE)
        return 2
    if a.funding:
        sys.path.insert(0,str(ROOT/"tools"))
        from rattrapage_funding_coffre_dot import run
        STATE.mkdir(parents=True,exist_ok=True)
        print(json.dumps(run(ROOT,STATE),sort_keys=True),flush=True)
        return 2
    if a.secours:
        sys.path[:0]=[str(ROOT/"tools"),str(ROOT/"src")]
        from rattrapage_secours_secondes_dot import recover
        from rattrapage_0xarchive_dot import _lecture_api
        choices=[]
        for path in STATE.glob("*/complements/ATOM-00-RECU.json"):
            rec=json.loads(path.read_bytes())
            if rec["cible"]["jour"]=="2026-11-18":
                choices.append(rec)
        if not choices:raise ValueError("recu L2 cible absent")
        if len({c["sha256"] for c in choices})!=1:raise ValueError("sources divergent")
        dest=Path(os.environ["LOCALAPPDATA"])/"Alina"/"archives-internes"/"0xarchive"/"ATOM-2026-11-18-00-l2-secours"
        p=recover(choices[0],dest,_lecture_api(Path.home()/".alina_secrets"/"0xarchive_cle.txt"))
        print(json.dumps({k:v for k,v in p.items() if k not in ("chunks","intervalles_restants")},sort_keys=True),flush=True)
        return 2
    if a.ticks:
        return subprocess.call([sys.executable,"-B",str(ROOT/"tools"/"rattrapage_ticks_reels_dot.py"),str(ROOT)],
                               cwd=ROOT,timeout=240)
    if a.vague:
        import msvcrt
        sys.path.insert(0,str(ROOT/"tools"))
        from rattrapage_vague_dot import wave
        with (STATE/"VAGUE_LOCK").open("a+b") as lock:
            lock.seek(0)
            try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:
                print("[ATTENTE] Vague deja en cours.",flush=True)
                return 2
            wave(ROOT,STATE)
        return 2
    if a.profondeur:
        sys.path[:0]=[str(ROOT/"tools"),str(ROOT/"src")]
        from rattrapage_profondeur_dot import capture
        from urllib.error import HTTPError
        out=Path(os.environ["LOCALAPPDATA"])/"Alina"/"archives-internes"/"0xarchive"/"profondeur-pilote"
        results=[]
        for family in ("L4","L3"):
            try:results.append(capture(family,out))
            except HTTPError as exc:
                results.append({"famille":family,"http":exc.code,"etat":"SOURCE_NON_VERIFIEE"})
                if exc.code in (401,402,403,429):break
            except (ValueError,TypeError,KeyError,OSError,ArithmeticError) as exc:
                results.append({"famille":family,"motif":str(exc),"etat":"SOURCE_NON_VERIFIEE"})
        print(json.dumps(results,sort_keys=True),flush=True)
        return 2
    if a.bougies:
        sys.path.insert(0,str(ROOT/"tools"))
        sys.path.insert(0,str(ROOT/"src"))
        from rattrapage_bougies_coffre_dot import import_candles,publish_verified_candles
        folder=STATE.parent/"dot-bougies1h-20261001-20261217"
        db=STATE/"CAMPAGNE.sqlite"
        result=import_candles(folder,db)
        print(json.dumps({k:v for k,v in result.items() if k!="fichiers"},sort_keys=True),flush=True)
        if not result["collecte_terminee"]:return 2
        from labo_envoi_github import verrou_tenu, VERROU
        from hl_observer.ops import verrou_pid
        if verrou_tenu(ROOT):
            print("[ATTENTE] Envoi precedent toujours actif.",flush=True)
            return 2
        import tempfile
        lock=ROOT/VERROU
        taken,_=verrou_pid.prendre(lock,quoi="un envoi vers GitHub")
        if not taken:return 2
        try:
            depot_prive()
            with tempfile.TemporaryDirectory() as temp:
                release=publish_verified_candles(folder,result,Path(temp)/"hyperliquid-bougies-1h.zip",depot_prive)
            recorded=import_candles(folder,db,published_digest=release["actifs"]["hyperliquid-bougies-1h.zip"])
            enregistrer(STATE,"PUBLICATION_BOUGIES_"+str(time.time_ns())+".json",release)
            print(json.dumps(release,sort_keys=True),flush=True)
            return 0
        finally:
            verrou_pid.rendre(lock)
    if a.initialiser:
        sys.path.insert(0,str(ROOT/"tools"))
        from rattrapage_campagne_dot import initialise
        STATE.mkdir(parents=True,exist_ok=True)
        print(json.dumps(initialise(STATE),sort_keys=True),flush=True)
        return 0
    if a.lot_campagne:
        import sqlite3
        sys.path.insert(0,str(ROOT/"tools"))
        from rattrapage_campagne_dot import next_batch
        database=STATE/"CAMPAGNE.sqlite"
        if not database.is_file():raise ValueError("initialiser la campagne avant le premier lot")
        with sqlite3.connect(database.as_uri()+"?mode=ro",uri=True) as db:
            scope=next_batch(db,"L2",limit=6)
        if scope is None:return 0
        a.jour,a.marches,a.heures=scope["jour"],scope["marches"],["00"]
    task=plan(a.jour,a.marches,a.heures)
    print(json.dumps(task,sort_keys=True),flush=True)
    if a.plan:return 0
    import shutil
    if shutil.disk_usage(ROOT).free<8<<30:
        print("[ATTENTE] Moins de 8 Gio libres; aucun fichier original ne sera retire.",flush=True)
        return 2
    sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tools"),str(PILOT)]
    import msvcrt
    from labo_envoi_github import verrou_tenu, VERROU
    from hl_observer.ops import verrou_pid
    from rattrapage_archiver_coffre_dot import verified_lot,publish_l2
    STATE.mkdir(parents=True,exist_ok=True)
    verrou=STATE/"EN_COURS.json"
    fd=verrou.open("a+b")
    fd.seek(0)
    try:
        msvcrt.locking(fd.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:
        fd.close()
        print("[ATTENTE] Un rattrapage cible est deja actif.",flush=True)
        return 2
    try:
        depot_prive()
        if a.reprise:
            lots=sorted((d for d in STATE.iterdir() if d.is_dir() and (d/"BILAN_L2.json").is_file()
                         and (d/"complements").is_dir() and not (d/"PUBLICATION.json").is_file()),
                        key=lambda d:d.name)
            if not lots:return 0
            lot=lots[0]
            result=json.loads((lot/"BILAN_L2.json").read_bytes())
        else:
            lot=STATE/(time.strftime("%Y%m%d-%H%M%S")+"-"+str(os.getpid()))
            lot.mkdir()
            print("[1/3] Recouper les preuves GitHub et recuperer les complements.",flush=True)
            result=cmd_l2(a,lot/"complements")
            enregistrer(lot,"BILAN_L2.json",result)
        print("[2/3] Relecture a froid par le lecteur natif.",flush=True)
        files,proof=verified_lot(lot/"complements")
        record={"perimetre":task,"couverture_tick_prouvee":False,"complet":False,
                "lots_L2":len(result.get("essai_local",{}).get("resultats",[])),
                "secondes_relues":sum(x["secondes_relues"] for x in (proof or {}).get("cibles",[]))}
        if not files:
            record["publication"]="AUCUN_COMPLEMENT_VERIFIE"
        elif verrou_tenu(ROOT):
            record["publication"]="EN_ATTENTE_ENVOI_EXISTANT"
        else:
            lock=ROOT/VERROU
            taken,_=verrou_pid.prendre(lock,quoi="un envoi vers GitHub")
            if not taken:
                record["publication"]="EN_ATTENTE_ENVOI_EXISTANT"
            else:
                try:
                    record["publication"]=publish_l2(files,proof,depot_prive)
                    enregistrer(lot,"PUBLICATION.json",record["publication"])
                finally:
                    verrou_pid.rendre(lock)
        enregistrer(lot,"BILAN-"+str(time.time_ns())+".json",record)
        print("[3/3] "+str(record["publication"])+"; aucun original efface.",flush=True)
        print(json.dumps(record,sort_keys=True),flush=True)
        return 2
    finally:
        fd.close()

if __name__=="__main__":
    raise SystemExit(main())
