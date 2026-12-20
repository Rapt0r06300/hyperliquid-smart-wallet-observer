"""Prepare a sealed TAR locally; this command never contacts GitHub."""
import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from bench_archive_lecture_dot import Paquet, one_pass
from checkpoint_tranche_dot import FIELDS
import hashlib

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / "runtime/labo_deux_phases_20261215_200026/phase1/t145_1796428800000_1796435999999"


def prepare(tranche, output):
    if output.exists() or output.with_suffix(".receipt.json").exists():
        raise FileExistsError("Sortie deja presente.")
    original = (tranche / "MANIFESTE.json").read_bytes()
    m = json.loads(original)
    expected = dict(FIELDS)
    if m.get("source_du_corpus") == "TELECHARGEMENTS":
        expected["PROVENANCE_TELECHARGEMENTS.json"] = "sha256_provenance_telechargements"
    archive = Paquet("local-only", output.name, ["MANIFESTE.json", *expected])
    with NamedTemporaryFile(dir=output.parent, delete=False, suffix=".partial") as f:
        temp = Path(f.name)
    try:
        r = one_pass(tranche, archive, temp)
        files = {f["chemin"]: f["sha256"] for f in r["fichiers"]}
        if (files["MANIFESTE.json"] != hashlib.sha256(original).hexdigest()
                or any(files[n] != m.get(k) for n,k in expected.items())):
            raise ValueError("Empreinte de contenu differente du manifeste.")
        output.hardlink_to(temp)
        r.update({"publie":False,"destination":"locale","tranche":tranche.name})
        with output.with_suffix(".receipt.json").open("x", encoding="utf-8") as f:
            json.dump(r,f,indent=2)
        return r
    finally:
        temp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tranche",type=Path,default=DEFAULT)
    parser.add_argument("--sortie",type=Path,default=ROOT/"runtime/diagnostics/tranche145-local-dot.tar")
    args=parser.parse_args()
    print(json.dumps(prepare(args.tranche,args.sortie)),flush=True)
