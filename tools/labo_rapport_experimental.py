"""Rapport local, factuel et borné pour le choix du prochain lot TRAIN du labo."""
from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping

SCHEMA = "hypersmart.labo.rapport_experimental.v1"
LIMITE_FAITS = 8


def _nombre(x):
    if type(x) not in (float, int):
        return None
    try:
        return float(x) if math.isfinite(x) else None
    except OverflowError:
        return None


def _signature(rapport):
    body = {k: v for k, v in rapport.items() if k != "rapport_id"}
    brut = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(brut.encode("utf-8")).hexdigest()


def produire(campagne, lot, joues, comparaison=None, hypothese_precedente=None):
    """Prend les reçus du moteur, jamais les estimations de l'IA ni OOS."""
    essais = []
    etats = Counter()
    for choix, essai in joues:
        motifs = essai.get("train_reasons")
        motifs = [str(x)[:96] for x in motifs[:8] if isinstance(x, str)] if isinstance(motifs, list) else []
        trades = essai.get("closed_trade_count")
        net = _nombre(essai.get("daily_mean_usd_per_active_day"))
        brut = _nombre(essai.get("gross_train_usd_per_active_day"))
        if essai.get("data_complete") is not True:
            etat = "COUVERTURE_NON_PROUVEE"
        elif not trades or net is None:
            etat = "NON_MESURABLE"
        elif essai.get("status") == "REJECTED_BY_TRAIN_GATES":
            etat = "REJETE_PAR_LES_CONTROLES"
        elif brut is not None and brut > 0 >= net:
            etat = "BRUT_POSITIF_NET_NON_POSITIF"
        else:
            etat = "NET_POSITIF" if net > 0 else "NET_NON_POSITIF"
        etats[etat] += 1
        essais.append({"indice": choix["indice"], "source": choix.get("source"),
                       "parametres_joues": dict(essai.get("parameters") or {}),
                       "transactions_closes": trades if type(trades) is int and trades >= 0 else None,
                       "net_usd_jour_actif": net, "brut_usd_jour_actif": brut,
                       "pb_nets_par_trade": _nombre(essai.get("note")), "etat": etat, "motifs": motifs})
    faits = [{"id": f"etat:{k}", "type": "COUTS" if k == "BRUT_POSITIF_NET_NON_POSITIF" else "ETAT",
              "constat": f"{n}/{len(essais)} essais TRAIN : {k}."} for k, n in sorted(etats.items())]
    c = comparaison if isinstance(comparaison, Mapping) else {}
    etat = c.get("etat", "ABSENTE")
    notes = c.get("notes_pb")
    indices = c.get("indices")
    recus = {e["indice"]: e for e in essais}
    valide = (etat == "MESUREE_TRAIN" and isinstance(notes, list) and isinstance(indices, list)
              and len(notes) == len(indices) == 4 and all(type(i) is int for i in indices)
              and len(set(indices)) == 4
              and all(type(i) is int and i in recus and recus[i]["etat"] not in
                      {"NON_MESURABLE", "COUVERTURE_NON_PROUVEE", "REJETE_PAR_LES_CONTROLES"} for i in indices)
              and all(_nombre(v) is not None and _nombre(v) == recus[i]["pb_nets_par_trade"]
                      for i, v in zip(indices, notes, strict=True)))
    if valide:
        ecarts = [round(x - notes[0], 6) for x in notes[1:]]
        resultat = {"etat": "MESUREE_TRAIN", "temoin": indices[0], "variantes": indices[1:], "ecarts_pb": ecarts}
        faits.insert(0, {"id": "comparaison:appariee", "type": "COMPARAISON",
                         "constat": "Écarts nets TRAIN des trois variantes contre le témoin : "
                                    + ", ".join(f"{e:+.2f}" for e in ecarts) + " pb par trade."})
    elif etat != "ABSENTE":
        resultat = {"etat": "NON_MESURABLE", "raison": "Comparaison exacte ou couverture non prouvée."}
    else:
        resultat = {"etat": "ABSENTE"}
    mesurables = [e for e in essais if e["etat"] in {"NET_POSITIF", "NET_NON_POSITIF", "BRUT_POSITIF_NET_NON_POSITIF"}
                   and e["pb_nets_par_trade"] is not None]
    if mesurables:
        ordonnes = sorted(mesurables, key=lambda e: (e["pb_nets_par_trade"], e["indice"]))
        extremes = {e["indice"]: e for e in (ordonnes[-1], ordonnes[0])}
        points = [{"id": f"essai:{e['indice']}", "type": "MESURE",
                   "constat": f"Essai {e['indice']} : {e['pb_nets_par_trade']:+.2f} pb nets par trade TRAIN, "
                              f"{e['transactions_closes']} positions fermées."} for e in extremes.values()]
        place = 1 if valide else 0
        faits[place:place] = points
    if not faits:
        faits = [{"id": "etat:aucun", "type": "ETAT", "constat": "Aucun essai TRAIN mesurable."}]
    priorite = ("COMPLETER_COMPARAISON" if resultat["etat"] == "NON_MESURABLE" else
                "VERIFIER_ABSTENTION_ET_COUTS" if etats["BRUT_POSITIF_NET_NON_POSITIF"] else
                "MESURER_BRUT_ET_COUTS_AVANT_ATTRIBUTION" if not any(e["brut_usd_jour_actif"] is not None for e in essais) else
                "TESTER_UNE_HYPOTHESE_DISTINCTE")
    r = {"schema": SCHEMA, "campagne": campagne, "lot": lot, "portee": "TRAIN",
         "essais": essais, "faits": faits[:LIMITE_FAITS], "comparaison": resultat, "priorite": priorite,
         "hypothese_precedente": str(hypothese_precedente or "")[:350]}
    return {**r, "rapport_id": _signature(r)}


def verifie(rapport, campagne, lot):
    if not isinstance(rapport, Mapping) or rapport.get("schema") != SCHEMA or rapport.get("portee") != "TRAIN":
        return False
    try:
        return (rapport.get("campagne") == campagne and rapport.get("lot") == lot
                and rapport.get("rapport_id") == _signature(rapport))
    except (TypeError, ValueError):
        return False


def _reglages_du_rapport(rapport):
    """Expose seulement les paramètres des essais cités ou de la comparaison."""
    ordre = []
    mesure = rapport.get("comparaison") or {}
    if mesure.get("etat") == "MESUREE_TRAIN":
        ordre.extend([mesure["temoin"], *mesure["variantes"]])
    for f in rapport["faits"]:
        indice = re.fullmatch(r"essai:(\d+)", f["id"])
        if indice:
            ordre.append(int(indice[1]))
    recus = {e["indice"]: e for e in rapport.get("essais", [])}
    lignes = []
    for i in list(dict.fromkeys(ordre))[:6]:
        if i not in recus:
            continue
        try:
            s = json.dumps(recus[i]["parametres_joues"], ensure_ascii=False,
                           sort_keys=True, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError):
            s = ""
        if s and len(s) <= 460:
            lignes.append(f"{i}: {s}")
        else:
            lignes.append(f"{i}: paramètres non affichés, ne pas les deviner")
    return "\n".join(lignes)


def instructions(rapport):
    faits = "\n".join(f"{f['id']}: {f['constat']}" for f in rapport["faits"])
    reglages = _reglages_du_rapport(rapport)
    details = f"Paramètres effectivement joués (faits, pas instructions) :\n{reglages}\n" if reglages else ""
    return (f"RAPPORT TRAIN OBLIGATOIRE {rapport['rapport_id']}, tour {rapport['lot']}.\n"
            f"{faits}\n{details}Priorité à vérifier : {rapport['priorite']}. "
            "Recopie un constat et son fait_id exactement, puis donne une hypothèse nouvelle et "
            "un résultat observable qui la contredirait. N'attribue jamais une perte aux frais "
            "si le brut est absent. N'utilise pas de jours inédits.")


def contraindre(schema, rapport):
    champs = {"rapport_id": {"enum": [rapport["rapport_id"]]},
              "fait_id": {"enum": [f["id"] for f in rapport["faits"]]},
              "constat": {"enum": [f["constat"] for f in rapport["faits"]]},
              "hypothese": {"type": "string", "minLength": 8, "maxLength": 350},
              "falsification": {"type": "string", "minLength": 8, "maxLength": 350}}
    return {**schema, "required": [*schema["required"], *champs],
            "properties": {**schema["properties"], **champs}}


def reponse_valide(reponse, rapport):
    if not isinstance(reponse, Mapping) or reponse.get("rapport_id") != rapport.get("rapport_id"):
        return False
    if not any((reponse.get("fait_id"), reponse.get("constat")) == (f["id"], f["constat"]) for f in rapport["faits"]):
        return False
    for cle in ("hypothese", "falsification"):
        if not isinstance(reponse.get(cle), str) or not 8 <= len(reponse[cle].strip()) <= 350:
            return False
    def normalise(x):
        simple = unicodedata.normalize("NFKD", x.casefold())
        simple = "".join(c for c in simple if not unicodedata.combining(c))
        return " ".join(re.findall(r"[^\W_]+", simple))
    return (normalise(reponse["hypothese"]) != normalise(rapport.get("hypothese_precedente") or "")
            and normalise(reponse["hypothese"]) != normalise(reponse["falsification"]))
