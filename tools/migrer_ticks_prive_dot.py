"""Copy verified raw tick assets into the private vault. Never deletes remote or local originals."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

ROOT=Path(__file__).resolve().parents[1]
PUBLIC="Rapt0r06300/hyperliquid-smart-wallet-observer"
PRIVATE="Rapt0r06300/donnees-privees-labo"
TARGET_TAG="migration-ticks-public-2026-12-18"


def gh(*argv):
    # Retry only metadata GET forms used here. Never retry an ambiguous upload.
    get_args = tuple(argv[1:-1])
    metadata_get = (
        len(argv) >= 2 and argv[0] == "api" and argv[-1].startswith("repos/")
        and get_args in ((), ("--paginate", "--slurp"))
    )
    if not metadata_get:
        return subprocess.check_output(["gh",*argv],text=True,encoding="utf-8",timeout=900)
    transient = ("tls handshake timeout", "connection reset by peer",
                 "http 502", "http 503", "http 504")
    for attempt in range(3):
        try:
            return subprocess.check_output(
                ["gh",*argv], text=True, encoding="utf-8", timeout=60, stderr=subprocess.PIPE)
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or "").lower()
            reason = next((token for token in transient if token in detail), None)
            if reason is None or attempt == 2:
                if reason is not None:
                    exc.add_note("GitHub metadata GET: " + reason)
                raise
            time.sleep(2 ** attempt)


def api(path):
    return json.loads(gh("api",path))


def private_only():
    repo=api(f"repos/{PRIVATE}")
    if (repo.get("private") is not True or repo["owner"]["login"]!="Rapt0r06300"
            or repo.get("forks_count")!=0):
        raise ValueError("Le coffre prive exclusif n'est pas confirme.")
    for route, expected in (("collaborators",["Rapt0r06300"]),("invitations",[])):
        records=api(f"repos/{PRIVATE}/{route}?per_page=100")
        if [x.get("login") for x in records]!=expected:
            raise ValueError("Acces tiers non autorise.")


def asset(repo, tag, name):
    pages=gh("api","--paginate","--slurp",f"repos/{repo}/releases/tags/{tag}")
    release,=json.loads(pages)
    assets=json.loads(gh("api","--paginate","--slurp",
        f"repos/{repo}/releases/{release['id']}/assets?per_page=100"))
    found=[x for page in assets for x in page if x["name"]==name]
    if len(found)>1:
        raise ValueError("Piece non unique.")
    return found[0] if found else None


def checked_download(repo, tag, name, path, sha, n):
    gh("release","download",tag,"-R",repo,"--pattern",name,"--output",str(path))
    with path.open("rb") as f:
        got=hashlib.file_digest(f,"sha256").hexdigest()
    if got!=sha or path.stat().st_size!=n:
        raise ValueError("Taille ou empreinte divergente.")


def copy(tag,name):
    if (not re.fullmatch(r"ticks-locaux-[a-zA-Z0-9._-]{1,100}",tag)
            or not re.fullmatch(r"[a-zA-Z0-9_%.-][a-zA-Z0-9_%._-]{0,150}\.tar(?:\.\d+)?",name)
            or ".." in name):
        raise ValueError("Seuls les paquets de donnees de ticks sont acceptes.")
    private_only()
    src=asset(PUBLIC,tag,name)
    if not src or src.get("state")!="uploaded" or not re.fullmatch(r"sha256:[0-9a-f]{64}",src.get("digest") or ""):
        raise ValueError("Empreinte publique non fournie.")
    n=src["size"]
    sha=src["digest"].split(":",1)[1]
    d=ROOT/"runtime"/"diagnostics"/"migration-ticks-prive-dot"
    d.mkdir(exist_ok=True)
    evidence=d/f"{tag}--{name}.json"
    remote=f"{tag}--{name}"
    if evidence.exists():
        r=json.loads(evidence.read_bytes())
        dst=asset(PRIVATE,TARGET_TAG,remote)
        if (dst is not None and dst.get("digest")==src["digest"]
                and dst.get("size")==n and r["sha256"]==sha and r["relu_depuis_prive"] is True):
            return r
        raise ValueError("Recu precedent non reconciliable.")
    # The migration release is pre-provisioned. A failed read is not permission to create it.
    dst=asset(PRIVATE,TARGET_TAG,remote)
    if shutil.disk_usage(d).free < n*2 + 5_000_000_000:
        raise ValueError("Espace disque insuffisant pour la copie et sa relecture.")
    work=d/(str(time.time_ns()))
    work.mkdir()
    if dst is None:
        local=work/remote
        checked_download(PUBLIC,tag,name,local,sha,n)
        private_only()
        gh("release","upload",TARGET_TAG,"-R",PRIVATE,str(local))
        dst=asset(PRIVATE,TARGET_TAG,remote)
    if not dst or dst.get("digest")!=src["digest"] or dst.get("size")!=n:
        raise ValueError("Piece privee absente ou differente; aucun ecrasement.")
    checked_download(PRIVATE,TARGET_TAG,remote,work/("relecture--"+remote),sha,n)
    r={"tag_source":tag,"asset_source":name,"id_source":src["id"],"id_prive":dst["id"],
       "destination":PRIVATE,"release":TARGET_TAG,"asset":remote,"sha256":sha,"octets":n,
       "relu_depuis_prive":True,"relu_par_labo":False,"public_supprime":False}
    with evidence.open("x",encoding="utf-8") as f:
        json.dump(r,f,indent=2)
    # Only the two scratch downloads made by this run, never an original.
    for scratch in (work/remote, work/("relecture--"+remote)):
        scratch.unlink(missing_ok=True)
    return r


def run_batch(limit):
    import msvcrt
    if not 1<=limit<=24:
        raise ValueError("Lot de 1 a 24 pieces attendu.")
    d=ROOT/"runtime"/"diagnostics"/"migration-ticks-prive-dot"
    d.mkdir(exist_ok=True)
    plan=json.loads((d.parent/"migration-ticks-prive-dot-plan.json").read_bytes())
    if plan.get("etat")!="PLAN_A_RECONCILIER":
        raise ValueError("Plan inconnu.")
    with (d/"migration.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        done=0
        for row in plan["cibles"]:
            tag,name=row["tag"],row["nom"]
            if (d/f"{tag}--{name}.json").exists():
                continue
            r=copy(tag,name)
            done+=1
            print(json.dumps(r),flush=True)
            if done==limit:
                break
        print(json.dumps({"ce_lot_relu_prive":done,
                          "recus_persistants":len(list(d.glob("ticks-locaux-*.json"))),
                          "candidats":len(plan["cibles"]),"relu_par_labo":False}),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source-tag",default="ticks-locaux-binance_usdm_public")
    p.add_argument("--asset",default="instrument_metadata__sans-date__p4.tar")
    p.add_argument("--lot",type=int)
    args=p.parse_args()
    if args.lot is not None:
        run_batch(args.lot)
    else:
        print(json.dumps(copy(args.source_tag,args.asset)),flush=True)
