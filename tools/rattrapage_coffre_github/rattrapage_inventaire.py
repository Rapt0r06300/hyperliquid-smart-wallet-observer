"""Inventorie par morceau L2 immuable, sans utiliser de cle de fournisseur."""
import argparse
from collections import defaultdict
from compression import zstd
from datetime import UTC, datetime
import gzip
import hashlib
import json
import os
import time
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile

PUBLIC = "Rapt0r06300/hyperliquid-smart-wallet-observer"
PRIVE = "Rapt0r06300/donnees-privees-labo"
PLAFOND = 128 << 20
INDEX_MAX = 32 << 20
MARQUE = "inventaire-micro-l2-v3-"
PIECE = re.compile(r"micro_l2__(\d{4}-\d{2}-\d{2})__p[0-9]+\.tar")
DIGEST = re.compile(r"[a-f0-9]{64}")


def repartition(sha, cases):
    if not DIGEST.fullmatch(sha) or type(cases) is not int or not 1<=cases<=8:
        raise ValueError("repartition invalide")
    return int(sha[:8],16)%cases


def prochaine_piece(index, vues, *, case=0, cases=1):
    choix = [e for e in index if isinstance(e,dict)
             and isinstance(e.get("piece"),str) and PIECE.fullmatch(e["piece"])
             and re.fullmatch(r"coffre-local-micro_l2(?:\.suite[0-9]+)?", str(e.get("tag","")))
             and DIGEST.fullmatch(str(e.get("sha256_piece","")))
             and type(e.get("taille_piece")) is int and 0<e["taille_piece"]<=PLAFOND
             and e["sha256_piece"] not in vues
             and repartition(e["sha256_piece"],cases)==case]
    return max(choix,key=lambda e:(e["piece"],e["sha256_piece"]),default=None)


def _sha(f):
    with f.open("rb") as h:
        return hashlib.file_digest(h,"sha256").hexdigest()


def analyser_piece(chemin, e):
    if chemin.stat().st_size != e["taille_piece"] or _sha(chemin)!=e["sha256_piece"]:
        raise ValueError("taille ou SHA de piece incorrect")
    manifest = {f["chemin"]:f for f in e["fichiers"]}
    if not manifest or len(manifest)!=len(e["fichiers"]):
        raise ValueError("manifeste invalide")
    vus=set()
    obs=defaultdict(set)
    lignes=0
    total=0
    rejets=0
    with tarfile.open(chemin,"r:") as t:
        for i in t:
            p=PurePosixPath(i.name)
            if (not i.isfile() or i.name not in manifest or i.name in vus
                    or p.is_absolute() or ".." in p.parts
                    or i.size!=manifest[i.name]["octets"] or i.size>PLAFOND):
                raise ValueError("contenu tar inattendu")
            vus.add(i.name)
            with t.extractfile(i) as h:
                if hashlib.file_digest(h,"sha256").hexdigest()!=manifest[i.name]["sha256"]:
                    raise ValueError("SHA du fragment incorrect")
            with t.extractfile(i) as flux:
                if i.name.endswith(".jsonl.gz"):
                    lecteur=gzip.GzipFile(fileobj=flux)
                elif i.name.endswith(".jsonl.zst"):
                    lecteur=zstd.ZstdFile(flux)
                elif i.name.endswith(".jsonl"):
                    lecteur=flux
                else:
                    raise ValueError("compression non prise en charge")
                with lecteur as h:
                    while ligne:=h.readline(1<<20):
                        total+=len(ligne)
                        if total>2<<30 or len(ligne)>=1<<20 or lignes>=5_000_000:
                            raise ValueError("budget de decompression ou de lignes atteint")
                        lignes+=1
                        x=json.loads(ligne)
                        sec=x.get("exchange_ts_ms")
                        m=x.get("coin")
                        if not isinstance(m,str) or not re.fullmatch(r"[A-Za-z0-9@:_.$-]{1,100}",m) or type(sec) is not int or not 1_500_000_000_000<=sec<=4_000_000_000_000:
                            rejets+=1
                            continue
                        obs[m].add(sec//1000)
    if vus!=manifest.keys() or not obs or rejets:
        raise ValueError("couverture non mesurable sur ce morceau")
    trous=[]
    par_marche={}
    nombre=0
    secondes=0
    for m,secs in sorted(obs.items()):
        s=sorted(secs)
        intervalles=[]
        for a,b in zip(s,s[1:]):
            if b-a>1:
                intervalles.append([a+1,b])
                nombre+=1
                secondes+=b-a-1
                if len(trous)<1000:
                    trous.append({"marche":m,"debut":a+1,"fin_exclue":b})
        if intervalles:
            par_marche[m]=intervalles
    return {"schema":MARQUE.rstrip("-"),"etat":"PIECE_VERIFIEE","piece":e["piece"],
            "sha256_piece":e["sha256_piece"],"octets":e["taille_piece"],
            "fragments_verifies":len(vus),"lignes":lignes,"marches_observes":len(obs),
            "secondes_non_observees_interieures":secondes,"nombre_intervalles":nombre,
            "trous":trous,"trous_apercu":nombre>len(trous),"intervalles_complets_par_marche":par_marche,
            "bornes_par_marche":{m:[min(v),max(v),len(v)] for m,v in sorted(obs.items())},
            "bords_et_marches_non_observes_non_evalues":True,
            "couverture_journee_prouvee":False,"reparation_provee":False}


def _gh(*args):
    return subprocess.check_output(["gh",*args],timeout=45)


def _repo():
    if json.loads(_gh("api",f"repos/{PRIVE}")).get("private") is not True:
        raise ValueError("depot prive requis")


def _asset(repo, asset, output, plafond):
    if type(asset.get("id")) is not int or not 0<asset.get("size",0)<=plafond:
        raise ValueError("taille ou actif invalide")
    digest=asset.get("digest","")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}",digest):
        raise ValueError("SHA GitHub absent")
    with output.open("xb") as h:
        subprocess.run(["gh","api","-H","Accept: application/octet-stream",
                       f"repos/{repo}/releases/assets/{asset['id']}"],
                       stdout=h,check=True,timeout=60)
    if output.stat().st_size!=asset["size"] or _sha(output)!=digest[7:]:
        raise ValueError("actif GitHub modifie")


def _release(repo,tag):
    return json.loads(_gh("api",f"repos/{repo}/releases/tags/{tag}"))


def _unique(rel,nom):
    actifs=[a for a in rel["assets"] if a["name"]==nom]
    if len(actifs)!=1:
        raise ValueError("actif absent ou double")
    return actifs[0]


def traiter_piece(d,piece):
    f=d/"piece.tar"
    _asset(PUBLIC,_unique(_release(PUBLIC,piece["tag"]),piece["piece"]),f,PLAFOND)
    bilan=analyser_piece(f,piece)
    tag=MARQUE+piece["sha256_piece"]
    recu=d/"INVENTAIRE.json.gz"
    recu.write_bytes(gzip.compress((json.dumps(bilan,sort_keys=True,separators=(",",":"))+"\n").encode(),compresslevel=5,mtime=0))
    def retrouver_brouillon():
        listes=json.loads(_gh("api",f"repos/{PRIVE}/releases?per_page=50"))
        eligibles=[r for r in listes if r["tag_name"]==tag and r["draft"] is True
                   and any(x["name"]=="INVENTAIRE.json.gz" for x in r["assets"])]
        return min(eligibles,key=lambda r:r["id"],default=None)

    rel=None
    for delai in (0,2,5):
        time.sleep(delai)
        rel=retrouver_brouillon()
        if rel is not None:
            break
        try:
            _gh("release","create",tag,str(recu),"--repo",PRIVE,"--draft","--target",os.environ["GITHUB_SHA"],
                "--title","Inventaire L2 "+piece["piece"],"--notes","Controle historique par piece, sans donnees brutes.")
        except subprocess.CalledProcessError:
            continue
        rel=retrouver_brouillon()
        if rel is not None:
            break
    if rel is None:
        raise ValueError("publication du recu non confirmee")
    retour=d/"RELECTURE.json"
    _asset(PRIVE,_unique(rel,"INVENTAIRE.json.gz"),retour,32<<20)
    if retour.read_bytes()!=recu.read_bytes():
        raise ValueError("relecture de la preuve incorrecte")
    publie=json.loads(_gh("api","-X","PATCH",f"repos/{PRIVE}/releases/{rel['id']}","-F","draft=false"))
    if publie.get("draft") is not False or publie.get("tag_name")!=tag:
        raise ValueError("recu non publie")
    print(json.dumps({k:v for k,v in bilan.items() if k not in {"trous","intervalles_complets_par_marche","bornes_par_marche"}},sort_keys=True),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases",type=int,default=1)
    parser.add_argument("--case",type=int,default=0)
    parser.add_argument("--pieces",type=int,default=1)
    args=parser.parse_args()
    if not 1<=args.cases<=8 or not 0<=args.case<args.cases or not 1<=args.pieces<=5:
        parser.error("lot invalide")
    _repo()
    with tempfile.TemporaryDirectory() as tmp:
        d=Path(tmp)
        f=d/"index.ndjson"
        _asset(PUBLIC,_unique(_release(PUBLIC,"donnees-en-ligne-index"),"EN_LIGNE.ndjson"),f,INDEX_MAX)
        index=[json.loads(l) for l in f.read_bytes().splitlines() if l.strip()]
        tags=json.loads(_gh("api",f"repos/{PRIVE}/git/matching-refs/tags/{MARQUE}"))
        prefixe="refs/tags/"+MARQUE
        releves={t["ref"][len(prefixe):] for t in tags if t["ref"].startswith(prefixe)}
        traites=0
        erreurs=0
        for _ in range(args.pieces):
            piece=prochaine_piece(index,releves,case=args.case,cases=args.cases)
            if piece is None:
                break
            releves.add(piece["sha256_piece"])
            try:
                with tempfile.TemporaryDirectory(dir=d) as p:
                    traiter_piece(Path(p),piece)
                traites+=1
            except (ValueError,OSError,EOFError,KeyError,zstd.ZstdError,tarfile.TarError,subprocess.SubprocessError) as exc:
                erreurs+=1
                print(json.dumps({"etat":"PIECE_NON_VERIFIEE","piece":piece["piece"],
                                  "type":type(exc).__name__,"detail":str(exc)[:180]}),flush=True)
        print(json.dumps({"etat":"LOT_INVENTAIRE","case":args.case,"pieces_verifiees":traites,
                          "erreurs":erreurs,"reste_dans_case":prochaine_piece(index,releves,case=args.case,cases=args.cases) is not None}),flush=True)
        if erreurs:
            raise SystemExit(2)


if __name__=="__main__":
    main()
