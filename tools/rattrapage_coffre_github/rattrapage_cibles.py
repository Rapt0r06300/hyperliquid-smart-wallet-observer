"""Cibles strictes intra-jour par marche; une observation ne vaut pas continuite."""
from collections import defaultdict
from datetime import UTC, date, datetime
import re


def cibles_interieures(par_marche, jour, *, seuil_s=60):
    d=date.fromisoformat(jour)
    if d.isoformat() != jour or type(seuil_s) is not int or seuil_s < 1:
        raise ValueError("jour UTC canonique et seuil positif requis")
    debut=int(datetime(d.year,d.month,d.day,tzinfo=UTC).timestamp())
    if len(par_marche)>8:
        raise ValueError("pilote limite a huit marches")
    cibles=defaultdict(list)
    for marche, secondes in par_marche.items():
        if not isinstance(marche,str) or not re.fullmatch(r"[A-Za-z0-9@:_.$-]{1,100}", marche):
            raise ValueError("marche invalide")
        pts=sorted({s for s in secondes if type(s) is int and debut<=s<debut+86400})
        for a,b in zip(pts,pts[1:]):
            if b-a-1 < seuil_s:
                continue
            curseur=a+1
            while curseur<b:
                heure=(curseur-debut)//3600
                fin=min(b,debut+(heure+1)*3600)
                cibles[(marche,heure)].append((curseur,fin))
                curseur=fin
    return [{"jour":jour,"marche":m,"heure":f"{h:02d}","intervalles":intervalles,
             "secondes_non_observees":sum(b-a for a,b in intervalles)}
            for (m,h),intervalles in sorted(cibles.items())]


def secondes_horodatees(cible, observations):
    """Compte seulement les secondes reelles dans les intervalles non observes."""
    fenetres=tuple(cible["intervalles"])
    return len({s for s in observations if type(s) is int and any(a<=s<b for a,b in fenetres)})

def observations_echange(records, marches, jour):
    """N'utilise jamais les heures d'arrivee pour mesurer des secondes de marche."""
    d=date.fromisoformat(jour)
    if d.isoformat() != jour or not 1<=len(marches)<=8:
        raise ValueError("jour UTC canonique et un a huit marches requis")
    debut=int(datetime(d.year,d.month,d.day,tzinfo=UTC).timestamp())
    obs={m:set() for m in marches}
    compte={"lignes_du_perimetre":0,"horloge_echange_absente":0,"hors_jour":0}
    for r in records:
        if not isinstance(r,dict):
            raise ValueError("ligne illisible")
        m=r.get("coin")
        if not isinstance(m,str) or m not in obs:
            continue
        compte["lignes_du_perimetre"]+=1
        e=r.get("exchange_ts_ms")
        if type(e) is not int:
            compte["horloge_echange_absente"]+=1
            continue
        if debut<=e//1000<debut+86400:
            obs[m].add(e//1000)
        else:
            compte["hors_jour"]+=1
    return obs,compte

def planifier_lot(cibles, version_coffre, recus_relus, *, priorites=(), limite=4):
    """Plan pur. Les recus fournis doivent provenir du catalogue prive relu."""
    import hashlib
    import json
    if not re.fullmatch(r"[a-f0-9]{64}",version_coffre) or type(limite) is not int or not 1<=limite<=8:
        raise ValueError("version ou limite de lot invalide")
    priorites = set(priorites)
    identifiants=set()
    a_faire=[]
    deja=0
    for cible in cibles:
        canon=json.dumps([version_coffre,cible],sort_keys=True,separators=(",",":"),allow_nan=False)
        ident=hashlib.sha256(canon.encode()).hexdigest()
        if ident in identifiants:
            raise ValueError("cible dupliquee")
        identifiants.add(ident)
        r=recus_relus.get(ident,{})
        if (isinstance(r,dict) and r.get("etat")=="PUBLIE_RELU" and r.get("relecture_exacte") is True
                and r.get("version") == version_coffre
                and type(r.get("secondes_restantes_non_observees")) is int
                and r["secondes_restantes_non_observees"] == 0 and re.fullmatch(r"[a-f0-9]{64}",str(r.get("sha256")))):
            deja+=1
        else:
            a_faire.append({**cible,"id":ident})
    a_faire.sort(key=lambda c:(c["marche"] not in priorites,-c["secondes_non_observees"],
                              c["jour"],c["heure"],c["marche"]))
    return {"a_traiter":a_faire[:limite],"restantes":max(0,len(a_faire)-limite),"deja_verifies":deja}

def effets_observes(cible, observations):
    """Intervalles demi-ouverts ; aucune seconde non observee n'est inventee."""
    intervalles=tuple(tuple(i) for i in cible["intervalles"])
    if (any(type(a) is not int or type(b) is not int or not a<b for a,b in intervalles)
            or any(b>c for (_,b),(c,_) in zip(intervalles,intervalles[1:]))
            or sum(b-a for a,b in intervalles)>3600):
        raise ValueError("intervalles incompatibles avec une heure")
    observes={s for s in observations if type(s) is int}
    present=[]
    manque=[]
    for a,b in intervalles:
        for seconde in range(a,b):
            groupe=present if seconde in observes else manque
            if groupe and groupe[-1][1]==seconde:
                groupe[-1][1]=seconde+1
            else:
                groupe.append([seconde,seconde+1])
    return {"observees_externes":present, "restantes_non_observees":manque}


def perimetre_reparation(jour, famille, heures, marches):
    """Validation avant tout acces aux archives ou au fournisseur."""
    hs, ms = heures.split(","), marches.split(",")
    if (date.fromisoformat(jour).isoformat() != jour or famille != "micro_l2"
            or not 1 <= len(hs) <= 6 or len(set(hs)) != len(hs)
            or not 1 <= len(ms) <= 8 or len(set(ms)) != len(ms)
            or any(not re.fullmatch(r"[01][0-9]|2[0-3]", h) for h in hs)
            or any(not re.fullmatch(r"[A-Z0-9_-]{1,32}", m) for m in ms)):
        raise ValueError("jour UTC, famille micro_l2, heures et marches distincts requis")
    return set(hs), set(ms)
