"""Publish an immutable, data-only private catalogue and verify remote readback."""
import json
import pathlib
import tempfile

from archiver_collecte_privee_dot import PRIVATE, ROOT, STATE, TAG, shared_lock
from lecteur_ticks_prives_dot import INDEX, native
from migrer_ticks_prive_dot import TARGET_TAG, asset, checked_download, gh, private_only

CATALOG_TAG = "catalogue-ticks-prives-v1"


def rows(root, receipts):
    source = root / INDEX
    if not source.is_file():
        raise ValueError("No verified private index")
    result = {}
    for raw in source.read_bytes().splitlines():
        r = json.loads(raw)
        if r["tag"] != TARGET_TAG or not r["piece"].startswith("ticks-locaux-"):
            raise ValueError("Unexpected migration index route")
        result[(r["tag"], r["piece"])] = r
    for p in sorted(receipts.glob("*.json")):
        r = json.loads(p.read_bytes())
        if (r.get("depot"), r.get("tag"), r.get("cold_read")) != (PRIVATE, TAG, True):
            raise ValueError("New collection receipt is not a cold private proof")
        if not native._nom_piece_sur(r["piece"]) or not r["piece"].startswith("ticks-scelles-"):
            raise ValueError("Unexpected archive name")
        result[(r["tag"], r["piece"])] = {k: r[k] for k in ("tag", "piece", "sha256_piece", "taille_piece", "fichiers")}
    expected_prefix = "runtime/data/market_ticks/"
    for r in result.values():
        members = r["fichiers"]
        if not members:
            raise ValueError("Empty private archive row")
        for m in members:
            if not m["chemin"].startswith(expected_prefix):
                raise ValueError("Catalogue contains material outside the authorized market store")
            native._chemin_fragment(root, m["chemin"])
    return [result[k] for k in sorted(result)]


def run(root=ROOT, receipts=STATE):
    private_only()
    catalogue = rows(root, receipts)
    with tempfile.TemporaryDirectory(prefix="adc-", dir=pathlib.Path.home()) as tmp:
        tmp = pathlib.Path(tmp)
        local = tmp / "source.ndjson"
        local.write_bytes(b"".join((json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n").encode() for r in catalogue))
        sha = native.sha256_fichier(local)
        named = tmp / f"ticks-prives-{sha}.ndjson"
        local.rename(named)
        tags = {r["tagName"] for r in json.loads(gh("release","list","-R",PRIVATE,"--limit","100","--json","tagName"))}
        if CATALOG_TAG not in tags:
            gh("release","create",CATALOG_TAG,"-R",PRIVATE,"--title","Catalogue des archives de ticks privees",
               "--notes","Catalogues immuables identifies par SHA-256. Aucun code ni donnee autre que marche.")
        remote = asset(PRIVATE,CATALOG_TAG,named.name)
        if remote is None:
            gh("release","upload",CATALOG_TAG,"-R",PRIVATE,str(named))
            remote = asset(PRIVATE,CATALOG_TAG,named.name)
        if not remote or remote.get("digest") != "sha256:"+sha or remote.get("size") != named.stat().st_size:
            raise ValueError("Private catalogue identity is not verified")
        checked_download(PRIVATE,CATALOG_TAG,named.name,tmp/"cold.ndjson",sha,named.stat().st_size)
        if [json.loads(x) for x in (tmp/"cold.ndjson").read_bytes().splitlines()] != catalogue:
            raise ValueError("Cold catalogue roundtrip failed")
        return {"archives":len(catalogue),"members":sum(len(r["fichiers"]) for r in catalogue),
                "private_repo":PRIVATE,"release":CATALOG_TAG,"asset":named.name,"asset_id":remote["id"],
                "sha256":sha,"cold_catalogue":True,"normal_lab_cutover":False,"original_deleted":False}


if __name__ == "__main__":
    with shared_lock():
        print(json.dumps(run()), flush=True)
