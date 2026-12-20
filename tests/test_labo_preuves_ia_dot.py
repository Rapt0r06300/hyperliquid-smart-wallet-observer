from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import labo_rapport_experimental as rapport


def base(notes, hypothese=None):
    joues = [({"indice": i}, {"data_complete": True, "closed_trade_count": 40,
                              "daily_mean_usd_per_active_day": -.10, "note": -i})
             for i in range(1,5)]
    return rapport.produire("a", 1, joues,
        {"etat":"MESUREE_TRAIN", "indices":[1,2,3,4], "notes_pb":notes}, hypothese)


def test_refuse_un_ecart_absent_des_recus():
    r = base([-1, 200, -3, -4])
    assert r["comparaison"]["etat"] == "NON_MESURABLE"
    assert not any(f["type"]=="COMPARAISON" for f in r["faits"])


def test_refuse_une_hypothese_repetee_avec_ponctuation():
    r = base([-1,-2,-3,-4], "Tester l’entrée après signal.")
    f = r["faits"][0]
    propose = dict(rapport_id=r["rapport_id"], fait_id=f["id"], constat=f["constat"],
                    hypothese="TESTER l entree apres signal !",
                    falsification="Le temoin gagne apres les frais.")
    assert not rapport.reponse_valide(propose, r)

def test_consigne_montre_les_parametres_effectivement_joues():
    r=rapport.produire("a",1,[({"indice":7,"source":"ia","parametres":{"x":1}},
                             {"data_complete":True,"closed_trade_count":40,"note":3,
                              "daily_mean_usd_per_active_day":.1,"parameters":{"x":2}})])
    texte=rapport.instructions(r)
    assert '"x":2' in texte
    assert '"x":1' not in texte
    assert "effectivement" in texte
