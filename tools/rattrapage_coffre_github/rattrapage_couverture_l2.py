"""Reconcile L2 inventory receipts against explicitly requested UTC windows."""
import argparse
from datetime import datetime, UTC, date
import gzip
import json
from pathlib import Path
import re

DIGEST = re.compile(r"[a-f0-9]{64}")
MARKET = re.compile(r"[A-Za-z0-9@:_.$-]{1,100}")
SCHEMA = "inventaire-micro-l2-v3"

def require(ok, message):
    if not ok:
        raise ValueError(message)

def union(ranges):
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1]:
            out[-1][1] = max(b, out[-1][1])
        else:
            out.append([a, b])
    return out

def inverse(ranges, start, end):
    cursor = start
    for a, b in ranges:
        if cursor < a:
            yield [cursor, a]
        cursor = b
    if cursor < end:
        yield [cursor, end]

def receipt_ranges(receipt):
    bounds = receipt["bornes_par_marche"]
    gaps = receipt["intervalles_complets_par_marche"]
    require(isinstance(bounds, dict) and bounds and isinstance(gaps, dict)
            and gaps.keys() <= bounds.keys(), "perimetre de recu incoherent")
    require(receipt["marches_observes"] == len(bounds), "compte marches incoherent")
    require(type(receipt["lignes"]) is int and receipt["lignes"] > 0, "lignes invalides")
    gap_count = seconds = observations = 0
    result = {}
    for market, (a, b, count) in bounds.items():
        require(MARKET.fullmatch(market) and all(type(n) is int for n in (a, b, count))
                and 1_500_000_000 <= a <= b <= 4_000_000_000 and count >= 1, "bornes invalides")
        holes = gaps.get(market, [])
        prev = a
        for c, d in holes:
            require(type(c) is int and type(d) is int and prev < c < d <= b, "trous invalides")
            prev = d
        gap_count += len(holes)
        missing = sum(d-c for c,d in holes)
        seconds += missing
        require(b+1-a-missing == count, "cardinalite incoherente")
        observations += count
        result[market] = list(inverse(holes, a, b+1))
    require(observations <= receipt["lignes"]
            and seconds == receipt["secondes_non_observees_interieures"]
            and gap_count == receipt["nombre_intervalles"], "totaux incoherents")
    return result

def catalogue_du_jour(lines, day):
    pattern = re.compile(rf"micro_l2__{re.escape(day)}__p[0-9]+\.tar")
    seen = {}
    for raw in lines:
        require(len(raw) <= 16<<20, "entree de catalogue trop large")
        if not raw.strip():
            continue
        entry = json.loads(raw)
        piece = entry.get("piece")
        if not isinstance(piece,str) or not pattern.fullmatch(piece):
            continue
        sha = entry.get("sha256_piece")
        require(isinstance(sha,str) and DIGEST.fullmatch(sha)
                and isinstance(entry.get("tag"),str)
                and re.fullmatch(r"coffre-local-micro_l2(?:\.suite[0-9]+)?",entry["tag"]),
                "catalogue L2 incoherent")
        require(piece not in seen or seen[piece] == sha, "versions de morceau contradictoires")
        seen[piece] = sha
    require(seen and len(set(seen.values())) == len(seen), "catalogue L2 ambigu ou vide")
    return set(seen.values())

def reconcile(plan, receipts, index=None):
    day = date.fromisoformat(plan["jour"])
    require(day.isoformat() == plan["jour"], "jour UTC invalide")
    require(plan["famille"] == "micro_l2", "famille non prise en charge")
    base = int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp())
    shas = plan["sha256_pieces_attendues"]
    require(isinstance(shas,list) and shas and len(shas) <= 256
            and all(isinstance(s,str) and DIGEST.fullmatch(s) for s in shas)
            and len(set(shas)) == len(shas), "inventaire attendu invalide ou vide")
    catalogue_verifie = index is not None
    if catalogue_verifie:
        require(set(shas) == catalogue_du_jour(index,day.isoformat()),
                "plan divergent du catalogue L2 du jour")
    windows = plan["fenetres"]
    require(isinstance(windows,list) and 1 <= len(windows) <= 1024, "fenetres invalides")
    by_market = {}
    seen = set()
    for r in receipts:
        sha = r["sha256_piece"]
        require(sha in shas and sha not in seen and r["schema"] == SCHEMA
                and r["etat"] == "PIECE_VERIFIEE"
                and re.fullmatch(rf"micro_l2__{day.isoformat()}__p[0-9]+\.tar",r["piece"]),
                "recu hors perimetre, duplique ou non verifie")
        seen.add(sha)
        for market, ranges in receipt_ranges(r).items():
            by_market.setdefault(market, []).extend(ranges)
    absent = sorted(set(shas) - seen)
    merged = {m:union(ranges) for m,ranges in by_market.items()}
    output = []
    window_ids=set()
    for w in windows:
        market, hour = w["marche"], w["heure"]
        require(isinstance(market,str) and MARKET.fullmatch(market)
                and isinstance(hour,str) and re.fullmatch(r"(?:[01][0-9]|2[0-3])",hour)
                and (market,hour) not in window_ids, "fenetre invalide ou dupliquee")
        window_ids.add((market,hour))
        start=base+3600*int(hour)
        end=start+3600
        observed=[[max(a,start),min(b,end)] for a,b in merged.get(market,[]) if a<end and b>start]
        gaps=list(inverse(observed,start,end))
        n=sum(b-a for a,b in gaps)
        state=("INVENTAIRE_INCOMPLET" if absent else "SECONDES_OBSERVEES"
               if not n else "MARCHE_HEURE_NON_OBSERVE" if not observed else "SECONDES_NON_OBSERVEES")
        output.append({"jour":day.isoformat(),"marche":market,"heure":hour,"etat":state,
                       "secondes_observees":3600-n,"secondes_non_observees":n,
                       "intervalles":gaps,"cible_rattrapage_confirmee":bool(n and not absent and catalogue_verifie)})
    return {"famille":"micro_l2","recu_pieces_absents":absent,"recu_pieces_valides":len(seen),
            "catalogue_du_jour_recoupe":catalogue_verifie,"sha256_pieces_attendues":sorted(shas),
            "couverture_tick_prouvee":False,"reparation_prouvee":False,
            "fenetres":sorted(output,key=lambda w:(w["heure"],w["marche"]))}

def load(path):
    with (gzip.open(path,"rb") if path.suffix==".gz" else path.open("rb")) as source:
        data=source.read((64<<20)+1)
    require(len(data)<=64<<20,"document trop volumineux")
    return json.loads(data)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan",type=Path,required=True)
    parser.add_argument("--index",type=Path,help="Catalogue NDJSON GitHub prealablement verifie par empreinte")
    parser.add_argument("recus",nargs="*",type=Path)
    args=parser.parse_args()
    require(len(args.recus)<=256,"trop de recus")
    plan=load(args.plan)
    receipts=(load(p) for p in args.recus)
    if args.index:
        with args.index.open("rb") as h:
            index=iter(lambda:h.readline((16<<20)+1),b"")
            result=reconcile(plan,receipts,index)
    else:
        result=reconcile(plan,receipts)
    print(json.dumps(result,sort_keys=True))

if __name__ == "__main__":
    main()
