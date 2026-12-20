from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from labo_hypotheses_roadmap_dot import lire_catalogue, verifier_proposition


def catalogue():
    return "### Copy-Vault — 1 000 hypothèses de recherche en simulation\n\n**Famille 01 : Ouverture contre renforcement.**\n- [ ] **HCV-0001** (G/B) : tous les jours ; net.\n"


def proposition():
    return {"hypothese":"Ne copier que si le carnet se reconstitue avant la prochaine action",
            "mecanisme":"Un carnet rouvre une entree executable",
            "temoin":"Copie actuelle sans filtre",
            "falsification":"Net au plus egal au temoin",
            "source":"rapport-1", "fait_id":"essai:1"}


def test_catalogue_refuse_le_doublon():
    s=catalogue()
    with pytest.raises(ValueError,match="identifiants"):
        lire_catalogue(s+s.splitlines()[-1]+"\n", attendu=2)


def test_catalogue_ne_devient_pas_une_liste_fermee():
    c=lire_catalogue(catalogue(), attendu=1)
    assert c[0]["id"]=="HCV-0001"
    assert verifier_proposition(proposition(), c, {"rapport-1":{"essai:1"}})=="NOUVELLE"
    assert verifier_proposition({**proposition(),"hypothese":"OUVERTURE, CONTRE renforcement!"},c,
                                 {"rapport-1":{"essai:1"}})=="DEJA_AU_CATALOGUE"


def test_une_nouveaute_sans_fait_ne_peut_pas_etre_testee():
    c=lire_catalogue(catalogue(), attendu=1)
    assert verifier_proposition({**proposition(),"source":"passee"},c,
                                 {"rapport-1":{"essai:1"}})=="PREUVE_ABSENTE"
