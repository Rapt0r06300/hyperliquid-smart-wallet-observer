"""Deux tours TRAIN sur recus synthetiques et Ollama simule, sans lancer le labo."""
from contextlib import nullcontext
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import labo_cerveau as cerveau
import labo_rapport_experimental as rapport_experimental


CAMPAGNE = "corpus-synthetique-deux-tours"
INITIALE = "La copie rapide conserve son avantage avant et apres couts."
NOUVELLE = "Une abstention quand le prix a deja bouge evite la perte nette du temoin."


def _lot(espace, lot, registre, essais, choix, comparaison, lecture):
    registre.append({"lot": lot, "choix": choix})
    cerveau._ecrire_json(
        espace / cerveau.BILAN,
        {"lot": lot, "campagne": CAMPAGNE[:16], "lots_conclus": list(range(1, lot + 1)),
         "ia": {"comparaison": comparaison, "lecture_rapport": lecture}},
    )
    return cerveau._rapport_precedent(
        espace, CAMPAGNE, registre, set(range(1, lot + 1)), essais, ecrire=True,
    )


def _essai(indice, profil, note, net=-.02, *, complet=True):
    return {"sequence_index": indice, "parameters": {"x": profil}, "note": note,
            "daily_mean_usd_per_active_day": net, "closed_trade_count": 40,
            "gross_train_usd_per_active_day": .05, "data_complete": complet}


def _choix(*indices):
    return [{"indice": i, "source": "ia"} for i in indices]


def _appeler_ollama(monkeypatch, rapport, reponse):
    monkeypatch.setattr(cerveau.ia, "ou_tourner", lambda: ("gpu", None))
    monkeypatch.setattr(cerveau.ia, "serveur_a_la_demande", lambda **_: nullcontext(True))
    monkeypatch.setattr(cerveau.ia, "modele_pour", lambda _: "qwen3:14b")
    monkeypatch.setattr(cerveau.ia, "contexte_pour", lambda _: 4096)

    def demander(consigne, schema, **options):
        assert rapport["rapport_id"] in json.dumps(consigne)
        assert schema["properties"]["rapport_id"]["enum"] == [rapport["rapport_id"]]
        assert options["modele"] == "qwen3:14b"
        return dict(reponse)

    monkeypatch.setattr(cerveau.ia, "demander", demander)
    return cerveau.proposer_avec_ollama(
        lecons={}, noms=["x"], domaines={"x": list(range(1, 9))},
        historique=[], combien=4, graine=2, rapport_train=rapport, dire=lambda _: None,
    )


def _reponse(rapport, fait):
    return {"idee": "Abstention comparee au temoin", "propositions": [{"x": i} for i in (5, 6, 7, 8)],
            "hypothese": NOUVELLE, "falsification": "Le temoin a un resultat net au moins egal.",
            "rapport_id": rapport["rapport_id"], "fait_id": fait["id"], "constat": fait["constat"]}


def test_deux_tours_avec_recu_moteur_et_retour_ollama(tmp_path, monkeypatch):
    registre = []
    choix = _choix(1)
    # Le plan partiel n'est pas le recu moteur : le rapport doit restituer x=2, pas x=1.
    choix[0]["proposition"] = {"x": 1}
    essais = [_essai(1, 2, -8)]
    rapport1 = _lot(tmp_path, 1, registre, essais, choix, None, {"hypothese": INITIALE})
    assert rapport_experimental.verifie(rapport1, CAMPAGNE, 1)
    assert rapport1["essais"][0]["parametres_joues"] == {"x": 2}
    assert rapport1["priorite"] == "VERIFIER_ABSTENTION_ET_COUTS"
    fait = next(f for f in rapport1["faits"] if f["type"] == "MESURE")
    reponse = _reponse(rapport1, fait)
    for faux in ({"rapport_id": "perime"}, {"constat": "8 pb positifs"}, {"hypothese": INITIALE.upper() + "!"}):
        refusee = _appeler_ollama(monkeypatch, rapport1, {**reponse, **faux})
        assert refusee["etat"] == "RAPPORT_NON_EXPLOITE"
        assert not refusee["propositions"]
    admise = _appeler_ollama(monkeypatch, rapport1, reponse)
    assert admise["etat"] == "OK"
    assert admise["lecture_rapport"]["rapport_id"] == rapport1["rapport_id"]
    assert admise["lecture_rapport"]["fait_id"] == fait["id"]
    assert admise["propositions"] == reponse["propositions"]
    assert {"x": 2} not in admise["propositions"]

    # Remplacement du moteur de replay par quatre recus, et non de sa logique de controle.
    indices = [5, 6, 7, 8]
    choix2 = _choix(*indices)
    essais2 = [_essai(i, i, note, net) for i, note, net in
               zip(indices, [-8, -2, 1, -6], [-.02, -.01, .01, -.015], strict=True)]
    joues = cerveau._essais_plannifies(choix2, [*essais, *essais2])
    plan = {"etat": "PLANIFIEE", "indices": indices, "reglages": admise["propositions"]}
    comparaison = cerveau._bilan_comparaison(plan, joues)
    assert comparaison["etat"] == "MESUREE_TRAIN"
    rapport2 = _lot(tmp_path, 2, registre, [*essais, *essais2], choix2, comparaison, admise["lecture_rapport"])
    assert rapport_experimental.verifie(rapport2, CAMPAGNE, 2)
    assert rapport2["rapport_id"] != rapport1["rapport_id"]
    assert rapport2["hypothese_precedente"] == NOUVELLE
    assert rapport2["comparaison"]["ecarts_pb"] == [6, 9, 2]
    assert [e["parametres_joues"] for e in rapport2["essais"]] == admise["propositions"]

    # Meme si un faux rapport conserve l'ancien identifiant, la prochaine lecture
    # repart des recus moteur et restitue le rapport exact.
    chemin = cerveau._fichier_rapport(tmp_path, 2)
    faux_rapport = json.loads(chemin.read_text(encoding="utf-8"))
    faux_rapport["essais"][0]["net_usd_jour_actif"] = 99
    cerveau._ecrire_json(chemin, faux_rapport)
    assert not rapport_experimental.verifie(faux_rapport, CAMPAGNE, 2)
    assert cerveau._rapport_precedent(
        tmp_path, CAMPAGNE, registre, {1, 2}, [*essais, *essais2], ecrire=True,
    ) == rapport2
    assert json.loads(chemin.read_text(encoding="utf-8")) == rapport2


@pytest.mark.parametrize("anomalie", ["temoin_absent", "temoin_incomplet", "autre_reglage",
                                     "notes_inventees", "double_recu_contradictoire"])
def test_pas_de_lecon_comparative_quand_la_preuve_est_incomplete(tmp_path, anomalie):
    indices = [1, 2, 3, 4]
    choix = _choix(*indices)
    essais = [_essai(i, i, -i) for i in indices]
    if anomalie == "temoin_absent":
        essais.pop(0)
    elif anomalie == "temoin_incomplet":
        essais[0]["data_complete"] = False
    elif anomalie == "autre_reglage":
        essais[0]["parameters"] = {"x": 9}
    elif anomalie == "double_recu_contradictoire":
        essais.append(_essai(1, 1, -99))
    joues = cerveau._essais_plannifies(choix, essais)
    if anomalie in {"temoin_absent", "double_recu_contradictoire"}:
        assert joues is None
        assert _lot(tmp_path, 1, [], essais, choix, None, {}) is None
        assert not cerveau._fichier_rapport(tmp_path, 1).exists()
        return
    plan = {"etat": "PLANIFIEE", "indices": indices, "reglages": [{"x": i} for i in indices]}
    comparaison = cerveau._bilan_comparaison(plan, joues)
    if anomalie == "notes_inventees":
        assert comparaison["etat"] == "MESUREE_TRAIN"
        comparaison["notes_pb"][0] = 100
    rapport = _lot(tmp_path, 1, [], essais, choix, comparaison, {})
    assert rapport["comparaison"]["etat"] == "NON_MESURABLE"
    assert rapport["priorite"] == "COMPLETER_COMPARAISON"
    assert not any(f["type"] == "COMPARAISON" for f in rapport["faits"])
    assert not rapport_experimental.reponse_valide(
        _reponse(rapport, {"id": "comparaison:appariee", "constat": "Le temoin est battu de 100 pb."}),
        rapport,
    )
