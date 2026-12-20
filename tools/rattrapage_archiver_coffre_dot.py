"""Verify native historical L2 readback and archive unchanged files privately."""
from pathlib import Path
import tempfile
import subprocess
import datetime as dt
import hashlib
import json
import re

REPO="Rapt0r06300/donnees-privees-labo"
TERMS="https://www.cryptohftdata.com/terms"

def sha(p):
    with p.open("rb") as h:
        return hashlib.file_digest(h,"sha256").hexdigest()

def verified_lot(directory, *, reader_factory=None):
    if not directory.is_dir():
        return [],None
    from rattrapage_horaire import evaluer_archive
    if reader_factory is None:
        from hl_observer.backtesting import lecteur_telechargements as l
        reader_factory=next(v for v in vars(l).values() if isinstance(v,type)
                     and v.__module__==l.__name__ and hasattr(v,"lignes_carnets"))
    batch=directory/"BILAN.json"
    if batch.is_symlink() or batch.stat().st_size>4<<20:raise ValueError("bilan invalide")
    results=json.loads(batch.read_bytes())
    if not isinstance(results,list) or not 1<=len(results)<=6:raise ValueError("bilan hors limites")
    approved=[batch]
    proof=[]
    seen=set()
    for result in results:
        if result.get("etat")!="COMPLEMENT_HISTORIQUE_VERIFIE":continue
        c=result["cible"]; m=c["marche"]; h=c["heure"]; j=c["jour"]
        if not re.fullmatch(r"[A-Z0-9_-]{1,32}",m) or not re.fullmatch(r"[01][0-9]|2[0-3]",h):raise ValueError("scope")
        name=f"{m}-{h}"
        if name in seen:raise ValueError("duplicate")
        seen.add(name)
        raw,rec=(directory/f"{name}-{s}" for s in ("carnet.parquet","RECU.json"))
        if any(f.is_symlink() or not f.is_file() for f in (raw,rec)):raise ValueError("fichier absent")
        if not 0<raw.stat().st_size<=32<<20 or not 0<rec.stat().st_size<=4<<20:raise ValueError("taille invalide")
        cert=json.loads(rec.read_bytes())
        payload=raw.read_bytes()
        check=evaluer_archive(c,payload)
        if (cert.get("sha256")!=check["sha256"] or result.get("sha256")!=check["sha256"]
            or result["secondes_externes_nouvelles"]!=check["secondes_externes_nouvelles"]
            or check["secondes_externes_nouvelles"]<=0):
            raise ValueError("recu divergent")
        begin=int(dt.datetime.fromisoformat(j+"T"+h+":00:00+00:00").timestamp()*1000)
        def fetch(path):
            if not path.endswith(f"/{j}/{h}/{m}_orderbook.parquet"):raise ValueError("source hors perimetre")
            return payload
        with tempfile.TemporaryDirectory() as isolated:
            reader=reader_factory(isolated,vaults=[],lire_chd=fetch,pause_s=0)
            books=list(reader.lignes_carnets([m],begin,begin+3599999))
        secs={b["exchange_ts_ms"]//1000 for b in books if type(b.get("exchange_ts_ms")) is int}
        wanted={s for a,b in c["intervalles"] for s in range(a,b)}
        from_receipt={s for a,b in check["observees_externes"] for s in range(a,b)}
        if secs&wanted != from_receipt:raise ValueError("relecture labo divergente")
        proof.append({"marche":m,"heure":h,"jour":j,"secondes_relues":len(from_receipt),
                      "secondes_restantes":len(wanted-from_receipt),"sha256":check["sha256"]})
        approved.extend([raw,rec])
    if not proof:return [],None
    if len({x["jour"] for x in proof})!=1:raise ValueError("jours multiples")
    result={"licence":TERMS,"source":"CryptoHFTData REST","preuve_tick":False,
            "reception_alina_restituee":False,"cibles":proof,
            "actifs":{p.name:sha(p) for p in approved}}
    path=directory/"RELECTURE_LABO.json"
    data=json.dumps(result,sort_keys=True,separators=(",",":")).encode()
    if not path.exists():
        with path.open("xb") as f:f.write(data)
    if path.is_symlink() or path.read_bytes()!=data:raise ValueError("preuve locale differente")
    return [*approved,path],result

def publish(files,proof,guard,*,gh=None,tag_prefix=None,title=None,notes=None,readback_verify=None):
    if not files or not proof:raise ValueError("no content")
    gh=gh or (lambda *a:subprocess.check_output(["gh",*a],timeout=120))
    manifest={f.name:sha(f) for f in files}
    expected=proof.get("actifs")
    if expected is not None and (not isinstance(expected,dict) or not expected
            or any(manifest.get(n)!=digest for n,digest in expected.items())):
        raise ValueError("actifs modifies depuis la preuve locale")
    if proof.get("nature")=="bougies_1h" and expected!=manifest:
        raise ValueError("archive 1h sans preuve exacte")
    guard()
    prefix=tag_prefix or ("rattrapage-interne-"+proof["cibles"][0]["jour"])
    if not re.fullmatch(r"[a-z0-9-]{1,70}",prefix):raise ValueError("nom de publication invalide")
    tag=prefix+"-"+hashlib.sha256(
        json.dumps(manifest,sort_keys=True).encode()).hexdigest()[:20]
    def metadata():
        return json.loads(gh("release","view",tag,"-R",REPO,"--json","isDraft,assets,url"))
    try: current=metadata()
    except subprocess.CalledProcessError:
        gh("release","create",tag,*map(str,files),"-R",REPO,"--draft","--target","main",
           "--title",title or ("Rattrapage historique L2 "+proof["cibles"][0]["jour"]),
           "--notes",notes or ("Recherche interne. Fichiers source inchanges. Ni preuve au tick ni reception Alina. "+TERMS))
        current=metadata()
    def readback(info):
        if sorted(x["name"] for x in info["assets"])!=sorted(manifest):
            raise ValueError("actifs GitHub inattendus")
        with tempfile.TemporaryDirectory() as q:
            for n,digest in manifest.items():
                gh("release","download",tag,"-R",REPO,"--pattern",n,"--dir",q)
                if sha(Path(q)/n)!=digest:raise ValueError("relecture GitHub divergente")
            if readback_verify is not None:
                readback_verify(Path(q))
    readback(current)
    if current["isDraft"]:
        guard()
        gh("release","edit",tag,"-R",REPO,"--draft=false","--latest=false")
        current=metadata()
        if current["isDraft"]:raise ValueError("publication non confirmee")
        readback(current)
    out={"etat":"PUBLIE_RELU","tag":tag,"url":current["url"],"actifs":manifest}
    if readback_verify is not None:
        out["relecture_labo_depuis_github"]=True
    return out


def publish_l2(files, proof, guard, *, gh=None):
    """Run the native lab reader on the downloaded release in a fresh directory."""
    def replay(download_dir):
        _, replayed = verified_lot(download_dir)
        if replayed != proof:
            raise ValueError("relecture du labo depuis GitHub divergente")
    return publish(files, proof, guard, gh=gh, readback_verify=replay)

