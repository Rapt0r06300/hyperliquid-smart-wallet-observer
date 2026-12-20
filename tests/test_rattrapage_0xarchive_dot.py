import json
from pathlib import Path

import pytest

from tools.rattrapage_0xarchive_dot import charger_plan, executer

A = 1797062589
JOUR = "2026-12-12"

def _cible():
    return {"jour":JOUR,"marche":"ATOM","intervalles":[[A,A+2]]}

def _donnees():
    return json.dumps({"data":[{"coin":"ATOM","symbol":"ATOM","timestamp":"2026-12-12T08:03:09Z",
                   "bids":[{"px":"2","sz":"3"}],"asks":[{"px":"3","sz":"4"}]}]}).encode()

def test_lit_uniquement_le_reste_du_bilan_github():
    c=_cible()
    r={"etat":"COMPLEMENT_HISTORIQUE_VERIFIE","cible":c,"observees_externes":[[A,A+1]],
       "restantes_non_observees":[[A+1,A+2]],"secondes_externes_nouvelles":1,"secondes_restantes_non_observees":1}
    plan=charger_plan([r])
    assert plan[0]["intervalles"] == [[A+1,A+2]]
    r["restantes_non_observees"]=[[A+2,A+3]]
    with pytest.raises(ValueError):charger_plan([r])

def test_reprise_revalide_copie_locale_sans_reseau(tmp_path):
    cible={**_cible(),"intervalles":[[A,A+1]]}
    appels=[]
    def f(*args):
        appels.append(args)
        return _donnees()
    assert executer([cible],tmp_path,f)[0]["etat"]=="VERIFIE_HISTORIQUE"
    assert executer([cible],tmp_path,f)[0]["etat"]=="DEJA_RELU"
    assert len(appels)==1
    next(p for p in tmp_path.glob("*.json") if not p.name.endswith(".recu.json")).write_text("corrompu")
    assert executer([cible],tmp_path,f)[0]["etat"]=="VERIFIE_HISTORIQUE"
    assert len(appels)==2

def test_partiel_n_est_jamais_un_succes(tmp_path):
    bilan=executer([_cible()],tmp_path,lambda *_:_donnees())
    assert bilan[0]["etat"]=="PARTIEL"
    assert bilan[0]["secondes_manquantes"]==1

def test_plan_refuse_doublon_et_marche_non_canonique():
    with pytest.raises(ValueError):charger_plan([_cible(),_cible()])
    with pytest.raises(ValueError):charger_plan([{**_cible(),"marche":"../ATOM"}])
