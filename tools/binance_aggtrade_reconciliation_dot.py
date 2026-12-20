"""Rapprochement borne de carnets de transactions AGGREGEES, jamais de trades individuels."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import urllib.parse
import urllib.request

from tools.tick_reconciliation_dot import comparer

URL = "https://fapi.binance.com/fapi/v1/aggTrades"
SYMBOLE = "BTCUSDT"
BUDGET = 2_000_000


def normaliser(p):
    for k in ("a", "f", "l", "T"):
        if type(p[k]) is not int or p[k] < 0:
            raise ValueError(f"{k} doit etre un entier positif")
    return {"venue":"binance_usdm", "market":SYMBOLE, "channel":"aggTrade",
            "id":p["a"], "first_trade_id":p["f"], "last_trade_id":p["l"],
            "exchange_ts_ms":p["T"], "price":p["p"], "quantity":p["q"], "maker":p["m"]}


def enveloppe(e):
    if (e.get("venue"), e.get("source_id"), e.get("channel"), e.get("instrument")) != (
            "binance", "binance_usdm_public_readonly", "trades", "BTC"
    ) or e.get("read_only") is not True or e.get("real_execution") is not False:
        raise ValueError("Enveloppe hors flux Binance USD-M BTC")
    raw = e["raw_payload"]
    if hashlib.sha256(raw.encode()).hexdigest() != e["raw_sha256"]:
        raise ValueError("Empreinte du payload incorrecte")
    wrapped = json.loads(raw)
    p = wrapped.get("data", wrapped)
    if ("stream" in wrapped and wrapped["stream"] != "btcusdt@aggTrade") or (
            p.get("s"), p.get("e"), p.get("T")) != (SYMBOLE, "aggTrade", e["exchange_ts_ms"]):
        raise ValueError("Message natif incoherent")
    return normaliser(p)


def rapprochement(local, raw_ref, debut, fin):
    if type(debut) is not int or type(fin) is not int or not 1 <= fin-debut <= 999:
        raise ValueError("Bornes inclusives invalides")
    ref = [normaliser(p) for p in raw_ref]
    if [p["id"] for p in ref] != list(range(debut, fin+1)):
        raise ValueError("La page officielle ne couvre pas exactement tous les ID bornes")
    if debut not in {p["id"] for p in local} or fin not in {p["id"] for p in local}:
        raise ValueError("Ancres locales manquantes")
    temps = [p["exchange_ts_ms"] for p in ref + local]
    resultat = comparer(local, ref, ("binance_usdm",SYMBOLE,"aggTrade",min(temps),max(temps)+1))
    if resultat["ids_divergents"] or resultat["ids_locaux_absents_de_la_reference"]:
        raise ValueError("La source officielle diverge de l'archive pour les identifiants communs")
    ids = set(resultat["ids_a_rattraper"])
    return {"comparison":resultat,"complements":[
        {**p,"received_ts_ms":None,"reception_alina_restituee":False,"provenance":"binance_usdm_official_rest"}
        for p in ref if str(p["id"]) in ids
    ]}


def lire_archive(path, debut, fin):
    m = json.loads(Path(str(path)+".manifest.json").read_bytes())
    if m.get("schema_version")!="alina.tick_shard_manifest.v2" or m.get("file_name")!=path.name:
        raise ValueError("Manifeste inattendu")
    if path.stat().st_size != m["bytes"] or path.stat().st_size > 32_000_000:
        raise ValueError("Taille d'archive inattendue")
    with path.open("rb") as f:
        digest=hashlib.file_digest(f,"sha256").hexdigest()
    if digest!=m["sha256"]:
        raise ValueError("SHA-256 du shard incorrect")
    rows=[]; count=0
    with gzip.open(path,"rt",encoding="utf-8") as f:
        while ligne := f.readline(65_537):
            if len(ligne)>65_536 or count>=150_000:
                raise ValueError("Budget d'archive depasse")
            count+=1
            r=enveloppe(json.loads(ligne))
            if debut<=r["id"]<=fin:
                rows.append(r)
    if count!=m["event_count"]:
        raise ValueError("Nombre de messages different du manifeste")
    return rows,digest


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives",type=Path,nargs="+")
    parser.add_argument("--debut",type=int,required=True)
    parser.add_argument("--fin",type=int,required=True)
    parser.add_argument("--preuve",type=Path,help="Nouveau fichier autonome; jamais d'ecrasement")
    a=parser.parse_args()
    if not 0<=a.debut<a.fin<=2**63-1 or a.fin-a.debut>=1000 or len(a.archives)>4:
        parser.error("Budget invalide")
    local=[]; sources={}
    for path in a.archives:
        rows,digest=lire_archive(path,a.debut,a.fin)
        local.extend(rows); sources[path.name]=digest
    url=URL+"?"+urllib.parse.urlencode({"symbol":SYMBOLE,"fromId":a.debut,"limit":a.fin-a.debut+1})
    with urllib.request.urlopen(url,timeout=12) as res:
        if res.url!=url: raise ValueError("Redirection REST interdite")
        payload=res.read(BUDGET+1)
    if len(payload)>BUDGET: raise ValueError("Budget de reference depasse")
    reference=json.loads(payload)
    if not isinstance(reference,list): raise ValueError("Reference REST invalide")
    resultat=rapprochement(local,reference,a.debut,a.fin)
    resultat.update({"url_reference":url, "sha256_reference":hashlib.sha256(payload).hexdigest(),
                     "shards_controles":sources})
    if a.preuve and resultat["complements"]:
        with a.preuve.open("x",encoding="utf-8") as f:
            json.dump({**resultat,"reference_officielle_brute_utf8":payload.decode("utf-8")},f,indent=2)
    print(json.dumps({k:v for k,v in resultat.items() if k != "complements"},sort_keys=True))


if __name__=="__main__":
    main()
