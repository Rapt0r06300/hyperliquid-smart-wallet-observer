"""Read-only GitHub entry point for scoped L2 gap discovery."""
import argparse
from datetime import date
import json
from pathlib import Path
import tempfile
import sys

# The portable Windows Python does not add the script directory.
if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))

from rattrapage_couverture_l2 import catalogue_du_jour, load, reconcile, require
from rattrapage_inventaire import (
    INDEX_MAX, MARQUE, PRIVE, PUBLIC, _asset, _gh, _release, _repo, _unique,
)

MAX_PIECES = 24
MAX_RECU = 8 << 20

def report(day, windows, directory, fetch_index, fetch_receipt, *, max_pieces=MAX_PIECES):
    require(date.fromisoformat(day).isoformat()==day, "jour non canonique")
    require(type(max_pieces) is int and 1<=max_pieces<=MAX_PIECES, "budget invalide")
    index_path = directory/"index.ndjson"
    fetch_index(index_path)
    with index_path.open("rb") as h:
        hashes=sorted(catalogue_du_jour(iter(lambda:h.readline((16<<20)+1),b""),day))
    require(len(hashes)<=max_pieces,"budget de recus insuffisant : couverture non evaluee")
    errors={}
    def receipts():
        for sha in hashes:
            path=directory/(sha+".json.gz")
            problem=fetch_receipt(sha,path)
            if problem is not None:
                errors[sha]=problem
                continue
            yield load(path)
    plan={"jour":day,"famille":"micro_l2","fenetres":windows,"sha256_pieces_attendues":hashes}
    with index_path.open("rb") as h:
        result=reconcile(plan,receipts(),iter(lambda:h.readline((16<<20)+1),b""))
    result["motifs_recus_absents"]=errors
    result["lecture_seule"]=True
    return result

def cli():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--jour",required=True)
    p.add_argument("--marche",action="append",required=True)
    p.add_argument("--heure",action="append",required=True)
    p.add_argument("--max-pieces",type=int,default=MAX_PIECES)
    p.add_argument("--plan-reparation",action="store_true")
    p.add_argument("--sortie-locale",type=Path,help="Active le complement historique dans un nouveau dossier")
    args=p.parse_args()
    require(len(args.marche)*len(args.heure)<=1024,"trop de fenetres")
    windows=[{"marche":m,"heure":h} for m in args.marche for h in args.heure]
    _repo()
    def fetch_index(output):
        rel=_release(PUBLIC,"donnees-en-ligne-index")
        _asset(PUBLIC,_unique(rel,"EN_LIGNE.ndjson"),output,INDEX_MAX)
    # List the exact published receipt namespace. API or authentication errors
    # propagate rather than being presented as absent observations.
    tags=json.loads(_gh("api",f"repos/{PRIVE}/git/matching-refs/tags/{MARQUE}"))
    names={ref["ref"] for ref in tags}
    def fetch_receipt(sha,output):
        tag=MARQUE+sha
        if "refs/tags/"+tag not in names:
            return "TAG_ABSENT"
        rel=_release(PRIVE,tag)
        require(rel.get("draft") is False and rel.get("tag_name")==tag,"recu non publie ou inattendu")
        _asset(PRIVE,_unique(rel,"INVENTAIRE.json.gz"),output,MAX_RECU)
        return None
    with tempfile.TemporaryDirectory() as d:
        result=report(args.jour,windows,Path(d),fetch_index,fetch_receipt,max_pieces=args.max_pieces)
    if args.plan_reparation or args.sortie_locale:
        from rattrapage_plan_couverture import planifier_couverture
        from rattrapage_reprise import lire_recus_github
        plan=planifier_couverture(result)
        if plan.get("a_traiter"):
            recus=lire_recus_github(args.jour,plan["version"])
            plan=planifier_couverture(result,recus)
        result["plan_reparation"]=plan
        if args.sortie_locale:
            from rattrapage_plan_couverture import executer_local
            result["essai_local"]=executer_local(plan,args.sortie_locale)
            result["lecture_seule"]=False
    print(json.dumps(result,sort_keys=True))

if __name__=="__main__":
    cli()
