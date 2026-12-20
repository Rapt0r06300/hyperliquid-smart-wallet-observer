"""Convert only catalog-backed L2 observations into bounded repair work."""
from collections import Counter
import hashlib
import json

from rattrapage_cibles import planifier_lot
from rattrapage_horaire import _fenetre

def planifier_couverture(bilan, recus_relus=None, *, limite=6):
    blocked=Counter()
    windows=bilan["fenetres"]
    if (bilan.get("famille")!="micro_l2" or bilan.get("catalogue_du_jour_recoupe") is not True
            or bilan.get("recu_pieces_absents") != []
            or not bilan.get("sha256_pieces_attendues")):
        return {"etat":"INVENTAIRE_A_COMPLETER","a_traiter":[],"fenetres_bloquees":len(windows)}
    version=hashlib.sha256(json.dumps(
        ["couverture-l2-v1",sorted(bilan["sha256_pieces_attendues"])],
        separators=(",",":")
    ).encode()).hexdigest()
    pending=[]
    for w in windows:
        if w["etat"]=="SECONDES_OBSERVEES":
            continue
        if w["cible_rattrapage_confirmee"] is not True:
            blocked["NON_VERIFIE"]+=1
            continue
        c={k:w[k] for k in ("jour","marche","heure","intervalles","secondes_non_observees")}
        try:
            _fenetre(c)
            if (any(b>next_a for (_,b),(next_a,_) in zip(c["intervalles"],c["intervalles"][1:]))
                    or sum(b-a for a,b in c["intervalles"])!=c["secondes_non_observees"]):
                raise ValueError("intervalles incoherents")
        except (ValueError,TypeError):
            blocked["SOURCE_OU_INTERVALLES_INCOMPATIBLES"]+=1
            continue
        pending.append(c)
    plan=planifier_lot(pending,version,recus_relus or {},limite=limite)
    return {**plan,"etat":"PLAN_HISTORIQUE","version":version,"motifs_blocage":dict(blocked),
            "reparation_executee":False,"continuite_tick_prouvee":False}


def executer_local(plan, destination, *, recuperer=None):
    """Only writes new, verified historical supplements; never publishes."""
    from pathlib import Path
    from rattrapage_horaire import recuperer_lot
    out=Path(destination)
    if out.exists():
        raise FileExistsError(out)
    if plan.get("etat")!="PLAN_HISTORIQUE" or not plan["a_traiter"]:
        return {"etat":"AUCUNE_CIBLE_ADMISSIBLE","resultats":[],"publie":False}
    results=(recuperer or recuperer_lot)(plan["a_traiter"],out)
    if len(results)!=len(plan["a_traiter"]):
        raise ValueError("bilan incomplet")
    return {"etat":"LOT_LOCAL_EXECUTE","resultats":results,"publie":False}
