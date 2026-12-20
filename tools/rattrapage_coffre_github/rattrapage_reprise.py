"""Reprise par bilan relu, sans retélécharger les Parquets déjà publiés."""
import hashlib
import json
import re
import subprocess

DEPOT = "Rapt0r06300/donnees-privees-labo"
PLAFOND_BILAN = 65536


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _actifs(release, jour):
    if (release.get("draft") is not False
            or not re.fullmatch(r"rattrapage-"+re.escape(jour)+r"-(?:[0-2][0-9]-)?[a-f0-9]{24}",
                                release.get("tag_name", ""))):
        return {}
    liste = release.get("assets", [])
    if not 3 <= len(liste) <= 13:
        return {}
    actifs = {}
    for a in liste:
        nom = a.get("name", "")
        digest = a.get("digest")
        taille = a.get("size")
        if (nom in actifs or type(taille) is not int or not 0 < taille <= 32 << 20
                or not isinstance(digest, str) or not re.fullmatch(r"sha256:[a-f0-9]{64}", digest)):
            return {}
        actifs[nom] = a
    suffixe = _sha(_canon({n: a["digest"][7:] for n,a in actifs.items()}))[:24]
    return actifs if release["tag_name"].endswith("-"+suffixe) else {}


def extraire_recus(release, brut, jour, version):
    actifs = _actifs(release, jour)
    bilan = actifs.get("BILAN.json", {})
    if not 0 < len(brut) <= PLAFOND_BILAN or (len(brut), "sha256:"+_sha(brut)) != (bilan.get("size"), bilan.get("digest")):
        return {}
    lignes = json.loads(brut)
    if not isinstance(lignes, list) or not 1 <= len(lignes) <= 6:
        return {}
    resultat = {}
    for r in lignes:
        if not isinstance(r,dict) or r.get("etat") != "COMPLEMENT_HISTORIQUE_VERIFIE":
            continue
        cible = r.get("cible", {})
        m,h = cible.get("marche",""),cible.get("heure","")
        if (cible.get("jour") != jour or not re.fullmatch(r"[A-Z0-9_-]{1,32}",m)
                or not re.fullmatch(r"[01][0-9]|2[0-3]",h)):
            continue
        fenetres = cible.get("intervalles")
        total = cible.get("secondes_non_observees")
        if (not fenetres or type(total) is not int or not 0 < total <= 3600
                or r.get("schema") != "alina.reparation.historique.v1"
                or r.get("observees_externes") != fenetres or r.get("restantes_non_observees") != []
                or r.get("secondes_externes_nouvelles") != total
                or type(r.get("secondes_restantes_non_observees")) is not int
                or r["secondes_restantes_non_observees"] != 0):
            continue
        ident = _sha(_canon([version,{k:v for k,v in cible.items() if k != "id"}]))
        if cible.get("id") != ident:
            continue
        recu = (json.dumps(r,sort_keys=True)+"\n").encode()
        mr = actifs.get(f"{m}-{h}-RECU.json",{})
        mp = actifs.get(f"{m}-{h}-carnet.parquet",{})
        digest = r.get("sha256")
        if (not isinstance(digest,str) or not re.fullmatch(r"[a-f0-9]{64}",digest)
                or (len(recu),"sha256:"+_sha(recu)) != (mr.get("size"),mr.get("digest"))
                or (r.get("octets"),"sha256:"+digest) != (mp.get("size"),mp.get("digest"))):
            continue
        resultat[ident] = {"etat":"PUBLIE_RELU", "relecture_exacte":True,"version":version,
                           "sha256":digest,"secondes_restantes_non_observees":0}
    return resultat


def lire_recus_github(jour, version):
    def gh(*args):
        return subprocess.check_output(["gh","api",*args], timeout=20)
    if json.loads(gh(f"repos/{DEPOT}")).get("private") is not True:
        raise ValueError("depot prive de reprise introuvable")
    resultat = {}
    for release in json.loads(gh(f"repos/{DEPOT}/releases?per_page=50")):
        a = _actifs(release, jour).get("BILAN.json",{})
        ident = a.get("id")
        if type(ident) is int and ident > 0 and a["size"] <= PLAFOND_BILAN:
            brut = gh("-H","Accept: application/octet-stream",f"repos/{DEPOT}/releases/assets/{ident}")
            resultat.update(extraire_recus(release,brut,jour,version))
    return resultat
