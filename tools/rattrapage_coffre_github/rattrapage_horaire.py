"""Récupération bornée d'un parquet marché-heure, sans combler par interpolation."""
from datetime import UTC, datetime
import hashlib
import io
import json
from pathlib import Path
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from rattrapage_cibles import effets_observes

PLAFOND = 32 * 1024 * 1024
BASE = "https://api.cryptohftdata.com/v1/download"


def _fenetre(c):
    d = datetime.fromisoformat(c["jour"]).date()
    h = c["heure"]
    m = c["marche"]
    if (d.isoformat()!=c["jour"] or not re.fullmatch(r"[01][0-9]|2[0-3]", h)
            or not re.fullmatch(r"[A-Z0-9_-]{1,32}",m)):
        raise ValueError("jour, heure ou marche hors pilote")
    debut = int(datetime(d.year,d.month,d.day,int(h),tzinfo=UTC).timestamp())
    if not c["intervalles"] or any(not debut<=a<b<=debut+3600 for a,b in c["intervalles"]):
        raise ValueError("intervalle hors heure")
    return debut


def evaluer_archive(cible, octets):
    import pyarrow as pa
    import pyarrow.parquet as pq

    debut = _fenetre(cible)
    if not octets or len(octets)>PLAFOND:
        raise ValueError("taille parquet hors budget")
    f = pq.ParquetFile(io.BytesIO(octets))
    requis = {"event_time","side","price","quantity"}
    if not requis.issubset(f.schema_arrow.names) or not 0<f.metadata.num_rows<=1_000_000:
        raise ValueError("schema ou volume de carnet inattendu")
    typ = f.schema_arrow.field("event_time").type
    unites = {"s":1,"ms":1000,"us":1_000_000,"ns":1_000_000_000}
    if not (pa.types.is_timestamp(typ) or pa.types.is_integer(typ)):
        raise ValueError("horodatage parquet inattendu")
    vus=set()
    hors_heure=0
    facteur=None
    for lot in f.iter_batches(batch_size=16384, columns=["event_time"]):
        colonne=lot.column(0)
        if pa.types.is_timestamp(typ):
            colonne=colonne.cast(pa.int64())
        for n in colonne.to_pylist():
            if type(n) is not int:
                raise ValueError("horodatage manquant")
            if pa.types.is_timestamp(typ):
                e=n//unites[typ.unit]
            else:
                possibles=[k for k in unites.values() if debut-86400<=n//k<debut+90000]
                if len(possibles)!=1 or (facteur is not None and possibles[0]!=facteur):
                    raise ValueError("horodatage hors heure ou ambigu")
                facteur=possibles[0]
                e=n//facteur
            if not debut<=e<debut+3600:
                hors_heure+=1
                continue
            vus.add(e)
    if not vus or hors_heure*10 > f.metadata.num_rows:
        raise ValueError(f"archive hors heure : {hors_heure}/{f.metadata.num_rows} lignes")
    effets=effets_observes(cible,vus)
    nouvelles=sum(b-a for a,b in effets["observees_externes"])
    return {"schema":"alina.reparation.historique.v1", "cible":cible,
            "source":"CryptoHFTData / hyperliquid_futures / orderbook",
            "horloge":"event_time_source", "lignes":f.metadata.num_rows,
            "lignes_hors_heure":hors_heure,
            "secondes_externes_nouvelles":nouvelles,
            "secondes_restantes_non_observees":sum(b-a for a,b in cible["intervalles"])-nouvelles,
            **effets, "continuite_prouvee":False, "reception_alina_restituee":False,
            "octets":len(octets), "sha256":hashlib.sha256(octets).hexdigest()}


def recuperer(cible, sortie):
    _fenetre(cible)
    relatif = f"hyperliquid_futures/{cible['jour']}/{cible['heure']}/{cible['marche']}_orderbook.parquet"
    url = BASE+"?"+urlencode({"file":relatif})
    try:
        bloc=bytearray()
        debut=time.monotonic()
        with urlopen(Request(url, headers={"User-Agent":"Alina-Rattrapage-Pilote"}),timeout=15) as rep:
            if urlsplit(rep.geturl()).scheme != "https":
                raise ValueError("source non HTTPS")
            while len(bloc)<=PLAFOND:
                if time.monotonic()-debut>60:
                    raise ValueError("budget de lecture atteint")
                x=rep.read(min(65536,PLAFOND+1-len(bloc)))
                if not x:
                    break
                bloc.extend(x)
    except HTTPError as e:
        if e.code==404:
            return {"etat":"SOURCE_ABSENTE","cible":cible}
        raise
    preuve=evaluer_archive(cible, bytes(bloc))
    preuve["cle_source"]=relatif
    if not preuve["secondes_externes_nouvelles"]:
        return {**preuve,"etat":"AUCUN_RECOUVREMENT"}
    sortie=Path(sortie)
    sortie.mkdir(parents=True,exist_ok=False)
    (sortie/"carnet.parquet").write_bytes(bloc)
    preuve["etat"]="COMPLEMENT_HISTORIQUE_VERIFIE"
    (sortie/"RECU.json").write_text(json.dumps(preuve,sort_keys=True)+"\n",encoding="utf-8")
    return preuve

def recuperer_lot(cibles, sortie, *, chercher=recuperer, attendre=time.sleep):
    """Lot unique borné ; les cas absents restent au reçu, sans fausse pièce."""
    import shutil
    import tempfile
    if not 1<=len(cibles)<=6:
        raise ValueError("un a six couples marche-heure par lot")
    for c in cibles:
        _fenetre(c)
    noms=[f"{c['marche']}-{c['heure']}" for c in cibles]
    if len(set(noms))!=len(noms) or len({c["jour"] for c in cibles})!=1:
        raise ValueError("cibles dupliquees ou jours differents")
    sortie=Path(sortie)
    if sortie.exists():
        raise FileExistsError(sortie)
    resultats=[]
    quota=False
    with tempfile.TemporaryDirectory(prefix="alina-complement-") as q:
        for i,(c,nom) in enumerate(zip(cibles,noms,strict=True)):
            if quota:
                resultats.append({"etat":"ATTENTE_QUOTA","cible":c})
                continue
            if i:
                attendre(1.05)
            candidat=Path(q)/nom
            try:
                resultat=chercher(c,candidat)
            except HTTPError as e:
                quota=e.code in (403,429)
                resultat={"etat":"ATTENTE_QUOTA" if quota else "SOURCE_REFUSEE","http":e.code}
            except (OSError,ValueError) as e:
                resultat={"etat":"ARCHIVE_NON_VALIDEE","raison":str(e)[:200]}
            resultat={**resultat,"cible":c}
            if (resultat.get("etat")=="COMPLEMENT_HISTORIQUE_VERIFIE"
                    and resultat.get("secondes_externes_nouvelles",0)>0):
                if not sortie.exists():
                    sortie.mkdir()
                for nom_source in ("carnet.parquet","RECU.json"):
                    with (sortie/f"{nom}-{nom_source}").open("xb") as dest:
                        with (candidat/nom_source).open("rb") as src:
                            shutil.copyfileobj(src,dest)
            resultats.append(resultat)
    if sortie.exists():
        with (sortie/"BILAN.json").open("x",encoding="utf-8") as f:
            json.dump(resultats,f,ensure_ascii=False,sort_keys=True)
    return resultats

def signature_publication(sortie):
    """Identité de contenu, indépendante du chemin temporaire et du numéro du job."""
    dossier=Path(sortie)
    fichiers=sorted(dossier.iterdir())
    noms={p.name for p in fichiers}
    if not 2<=len(noms)<=13:
        raise ValueError("lot sans donnees ou recu")
    data=set()
    recus=set()
    estampilles={}
    for p in fichiers:
        if p.is_symlink() or not p.is_file() or not 0<p.stat().st_size<=PLAFOND:
            raise ValueError("piece de publication invalide")
        if p.name != "BILAN.json":
            nom=re.fullmatch(r"(?:(?P<p>[A-Z0-9_-]{1,32}-[0-2][0-9])-)?(?P<k>carnet\.parquet|RECU\.json)",p.name)
            if not nom:
                raise ValueError("nom de publication invalide")
            (data if nom["k"]=="carnet.parquet" else recus).add(nom["p"] or "")
        with p.open("rb") as f:
            estampilles[p.name]=hashlib.file_digest(f,"sha256").hexdigest()
    if not data or data!=recus:
        raise ValueError("piece sans recu correspondant")
    return hashlib.sha256(json.dumps(estampilles,sort_keys=True,separators=(",",":")).encode()).hexdigest()
