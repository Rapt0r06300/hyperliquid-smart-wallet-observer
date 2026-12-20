"""Offline benchmark of equivalent TAR packing. No network or original-file writes."""
import hashlib
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tools")]
from donnees_vers_releases import Paquet, emballer


class HashingReader:
    def __init__(self, stream):
        self.stream, self.digest = stream, hashlib.sha256()

    def read(self, size):
        block = self.stream.read(size)
        self.digest.update(block)
        return block


def one_pass(root, packet, output):
    files = []
    with tarfile.open(output, "w", format=tarfile.PAX_FORMAT) as tar:
        for rel in packet.fichiers:
            path = root / rel
            with path.open("rb") as stream:
                before = path.stat()
                info = tarfile.TarInfo(rel)
                info.size, info.mtime, info.mode = before.st_size, int(before.st_mtime), 0o644
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                reader = HashingReader(stream)
                tar.addfile(info, reader)
                after = path.stat()
                if (before.st_size,before.st_mtime_ns,before.st_ino) != (after.st_size,after.st_mtime_ns,after.st_ino):
                    raise ValueError("File changed during packing.")
            files.append({"chemin":rel,"octets":info.size,"sha256":reader.digest.hexdigest()})
    with output.open("rb") as src:
        sha = hashlib.file_digest(src,"sha256").hexdigest()
    return {"sha256":sha,"taille":output.stat().st_size,"fichiers":files}


def bench(tranche):
    paths=["MANIFESTE.json","carnets.jsonl","PROVENANCE_TELECHARGEMENTS.json"]
    size=sum((tranche/f).stat().st_size for f in paths)
    p=Paquet("test", "lot.tar",paths,size)
    times=[]
    with tempfile.TemporaryDirectory() as work:
        for i in range(2):
            stamp={}
            results={}
            functions=(("native",emballer),("lecture_unique",one_pass))
            for name,fn in (functions if i==0 else functions[::-1]):
                output=Path(work)/f"{name}-{i}.tar"
                t=time.perf_counter()
                results[name]=fn(tranche,p,output)
                stamp[name]=round(time.perf_counter()-t,4)
            if results["native"]!=results["lecture_unique"]:
                raise ValueError("Archive or digest discrepancy")
            times.append(stamp)
    return {"entree_octets":size,"repetitions":times,"archives_et_empreintes_identiques":True,
            "reseau":False,"deploiement":False}


if __name__=="__main__":
    print(json.dumps(bench(Path(sys.argv[1]))))
