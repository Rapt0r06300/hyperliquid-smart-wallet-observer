"""Applique un plan de trous L2 a 0xArchive, usage historique interne uniquement."""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from tools.verifier_complement_0xarchive_dot import _secondes, relire

MAX_BRUT = 8 << 20
MAX_CIBLES = 8


def _json(b):
    return json.dumps(b,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def charger_plan(plan):
    if not isinstance(plan,list) or not 1<=len(plan)<=MAX_CIBLES:
        raise ValueError("lot de une a huit cibles requis")
    result=[]
    vus=set()
    for r in plan:
        if not isinstance(r,dict):
            raise ValueError("cible non structuree")
        c=r.get("cible",r)
        j,m,base=c["jour"],c["marche"],c["intervalles"]
        secs=_secondes(base)
        if not re.fullmatch(r"[A-Z0-9_-]{1,32}",m) or datetime.fromtimestamp(min(secs),UTC).date().isoformat()!=j:
            raise ValueError("jour UTC ou marche invalide")
        h=datetime.fromtimestamp(min(secs),UTC).strftime("%H")
        if c.get("heure",h)!=h or (j,h,m) in vus:
            raise ValueError("heure invalide ou cible dupliquee")
        vus.add((j,h,m))
        iv=base
        if r.get("etat")=="COMPLEMENT_HISTORIQUE_VERIFIE":
            iv=r["restantes_non_observees"]
            restantes=_secondes(iv) if iv else set()
            obs=r["observees_externes"]
            observees=_secondes(obs) if obs else set()
            if (restantes & observees or restantes | observees != secs
                    or r["secondes_externes_nouvelles"]!=len(observees)
                    or r["secondes_restantes_non_observees"]!=len(restantes)):
                raise ValueError("bilan source incoherent")
            if not restantes:
                continue
        if max(b for a,b in iv)-min(a for a,b in iv)>180:
            raise ValueError("fenetre trop longue, fractionner le lot")
        result.append({"jour":j,"heure":h,"marche":m,"intervalles":iv})
    return result


def _verifier_copie(d,prefixe,c):
    for recu in sorted(d.glob(prefixe+"*.recu.json"),reverse=True)[:20]:
        f=recu.with_name(recu.name.removesuffix(".recu.json")+".json")
        if recu.is_symlink() or f.is_symlink() or not f.is_file() or recu.stat().st_size>65536 or f.stat().st_size>MAX_BRUT:
            continue
        try:
            r=json.loads(recu.read_bytes())
            if r.get("intervalles")!=c["intervalles"] or r.get("secondes_manquantes",r.get("secondes_restantes"))!=0:
                continue
            _,p=relire(f.read_bytes(),r["sha256"],c["marche"],c["intervalles"])
            if p["secondes_manquantes"]==0:
                return p
        except (ValueError,TypeError,KeyError,OSError,ArithmeticError):
            continue
    return None


def executer(plan, dossier, lecture):
    cibles=charger_plan(plan)
    d=Path(dossier)
    d.mkdir(parents=True,exist_ok=True)
    bilan=[]
    for c in cibles:
        prefixe=f'{c["marche"]}-{c["jour"]}-{c["heure"]}-'
        try:
            p=_verifier_copie(d,prefixe,c)
            etat="DEJA_RELU"
            if p is None:
                iv=c["intervalles"]
                b=lecture(c["marche"], min(a for a,_ in iv), max(b for _,b in iv))
                sha=hashlib.sha256(b).hexdigest()
                _,p=relire(b,sha,c["marche"],iv)
                f=d/(prefixe+sha[:16]+".json")
                # Une copie corrompue ne doit jamais etre ecrasee sans preuve.
                if f.exists() and (f.is_symlink() or f.stat().st_size>MAX_BRUT or f.read_bytes()!=b):
                    ident=hashlib.sha256(_json(c)).hexdigest()[:12]
                    f=d/(prefixe+sha[:16]+"-retabli-"+ident+".json")
                if not f.exists():
                    with f.open("xb") as h:h.write(b)
                if f.is_symlink() or f.stat().st_size>MAX_BRUT:
                    raise ValueError("copie locale non sure")
                _,p=relire(f.read_bytes(),sha,c["marche"],iv)
                etat="PARTIEL" if p["secondes_manquantes"] else "VERIFIE_HISTORIQUE"
                recu=f.with_suffix(".recu.json")
                payload=_json({**p,**c})
                if not recu.exists():
                    with recu.open("xb") as h:h.write(payload)
            bilan.append({**c,**p,"etat":etat})
        except HTTPError as exc:
            bilan.append({**c,"etat":"REFUSE_SOURCE","http":exc.code})
            if exc.code in {401,402,403,429}:
                bilan.extend({**reste,"etat":"NON_TENTE_SOURCE"} for reste in cibles[len(bilan):])
                break
        except (ValueError,TypeError,KeyError,OSError,ArithmeticError):
            bilan.append({**c,"etat":"NON_VERIFIE"})
    return bilan


class _PasDeRedirection(HTTPRedirectHandler):
    def redirect_request(self,*a,**kw):
        return None


def _lecture_api(fichier_cle):
    cle=None
    def lire(m,a,b):
        nonlocal cle
        if cle is None:
            if not fichier_cle.is_file() or fichier_cle.stat().st_size>1024:
                raise ValueError("fichier de cle inaccessible")
            raw=fichier_cle.read_text(encoding="utf-8-sig").strip()
            valeur=re.fullmatch(r'(?:[A-Za-z_0-9]+\s*=\s*)?["\']?([A-Za-z0-9_=-]{24,120})["\']?',raw)
            if not valeur:raise ValueError("format de cle invalide")
            cle=valeur[1]
        q=urlencode({"start":a*1000,"end":b*1000,"limit":1000,"depth":20})
        req=Request("https://api.0xarchive.io/v1/hyperliquid/orderbook/"+m+"/history?"+q,
                    headers={"X-API-Key":cle,"Accept":"application/json"})
        with build_opener(_PasDeRedirection()).open(req,timeout=18) as rep:
            b=rep.read(MAX_BRUT+1)
        if len(b)>MAX_BRUT or (json.loads(b).get("meta") or {}).get("next_cursor"):
            raise ValueError("reponse hors budget ou partielle")
        return b
    return lire


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan",type=Path)
    parser.add_argument("--cle-fichier",type=Path)
    parser.add_argument("--hors-ligne",action="store_true")
    args=parser.parse_args()
    repertoire=Path(os.environ["LOCALAPPDATA"])/"Alina"/"archives-internes"/"0xarchive"
    def interdit(*_):raise ValueError("pas de reseau autorise")
    if not args.hors_ligne and args.cle_fichier is None:
        parser.error("fichier de cle ou mode hors ligne obligatoire")
    if args.plan.stat().st_size>65536:
        parser.error("plan hors budget")
    try:
        # executer valide le fichier une fois et sait relire les recus sans cle.
        result=executer(json.loads(args.plan.read_bytes()),repertoire,
                        interdit if args.hors_ligne else _lecture_api(args.cle_fichier))
    except (ValueError,TypeError,KeyError,ArithmeticError):
        parser.exit(2,"Plan invalide. Aucun telechargement.\n")
    print(json.dumps(result,sort_keys=True))
    return 0 if all(r["etat"] in {"DEJA_RELU","VERIFIE_HISTORIQUE"} for r in result) else 2


if __name__=="__main__":
    raise SystemExit(main())
