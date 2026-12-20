"""La présence du processus ne constitue pas un progrès mesuré."""
import threading

import pytest

from hl_observer.ops import en_direct as suivi


def test_presence_ne_modifie_pas_le_dernier_progres(tmp_path, monkeypatch):
    monkeypatch.setattr(suivi, "INTERVALLE_PRESENCE_S", 0.01)
    maintenant = [100.0]
    presence = threading.Event()
    etats = []

    def ecrire(_racine, etat):
        copie = dict(etat)
        etats.append(copie)
        if copie.get("presence") == 125.0 and copie.get("maj") == 100.0:
            presence.set()

    monkeypatch.setattr(suivi, "ecrire", ecrire)
    objet = suivi.Suivi(tmp_path, quoi="Corpus", total=10, horloge=lambda: maintenant[0])
    objet.tranche(2, "t002")
    with objet.surveiller("Reconstruction"):
        maintenant[0] = 125.0
        assert presence.wait(2)
        etat = etats[-1]
        assert etat["maj"] == 100.0 and etat["presence"] == 125.0
        assert "dernier progrès" in suivi.ligne(etat, maintenant=125.0)
        with pytest.raises(RuntimeError, match="déjà active"), objet.surveiller("Autre"):
            pass
    assert "activite" not in etats[-1] and etats[-1]["maj"] == 125.0
    assert not any(t.name == "suivi-labo" for t in threading.enumerate())


def test_affichage_distingue_presence_perimee_et_eta_non_mesurable():
    etat = {"quoi": "Corpus", "tranche": 2, "tranches": 10, "activite": "Reconstruction",
            "presence": 200.0, "maj": 100.0, "fin_estimee": 500.0,
            "fichiers": {"etape": "carnets", "fait": 10, "total": 10, "debit_s": 30}}
    texte = suivi.ligne(etat, maintenant=205.0)
    assert "dernier progrès" in texte and "ETA à recalculer" in texte and "fichiers/s" not in texte
    assert "Suivi périmé" in suivi.ligne(etat, maintenant=211.0)


def test_eta_etape_utilise_uniquement_les_marches_termines():
    etat = {"activite": "Reconstruction", "presence": 120.0, "maj": 120.0,
            "traitement": {"fait": 4, "total": 10, "unite": "marchés", "duree_s": 20.0}}
    assert "étape ~30 s" in suivi.ligne(etat, maintenant=120.0)
    etat["presence"] = 151.0
    assert "ETA étape à recalculer" in suivi.ligne(etat, maintenant=151.0)


def test_erreur_arrete_le_fil_sans_fabriquer_de_progres(tmp_path, monkeypatch):
    monkeypatch.setattr(suivi, "INTERVALLE_PRESENCE_S", 0.01)
    maintenant = [100.0]
    objet = suivi.Suivi(tmp_path, quoi="Corpus", total=1, horloge=lambda: maintenant[0])
    with pytest.raises(ValueError), objet.surveiller("Lecture"):
        maintenant[0] = 150.0
        raise ValueError("échec")
    etat = suivi.lire(tmp_path)
    assert etat["erreur_activite"] == "ValueError" and etat["maj"] == 100.0
    assert "Échec de l’activité" in suivi.ligne(etat, maintenant=150.0)
    assert "activite" not in etat
    assert not any(t.name == "suivi-labo" for t in threading.enumerate())


def test_reconstruction_compte_les_marches_termines_sans_changer_les_lignes(tmp_path, monkeypatch):
    from hl_observer.backtesting import lecteur_telechargements as module

    progres = []
    lecteur = module.LecteurTelechargements(tmp_path, vaults=[], progres=progres.append)

    class Table:
        def select(self, _colonnes):
            return self

    monkeypatch.setattr(lecteur, "precharger", lambda *a, **k: None)
    monkeypatch.setattr(lecteur, "heures_de_carnets", lambda *a: [1])
    monkeypatch.setattr(lecteur, "fichier", lambda _t, _h, coin: Table() if coin == "BTC" else None)
    monkeypatch.setattr(module.pa, "concat_tables", lambda tables: tables[0])
    monkeypatch.setattr(module.TL, "carnets_depuis_table", lambda _t, coin: (
        [{"coin": coin}], {"doublons": 0, "ecartes": {}}))
    lignes = list(lecteur.lignes_carnets(["BTC", "ETH", "SOL"], 1, 2,
                                       instants_par_coin={"BTC": [1], "ETH": [1]}))
    assert lignes == [{"coin": "BTC"}]
    assert progres[0]["fait"] == 0 and progres[-1]["fait"] == 3
    assert progres[-1]["total"] == 3 and progres[-1]["unite"] == "marchés"
