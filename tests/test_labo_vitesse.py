"""15/12/2026 : le labo plus rapide (compte CryptoHFTData de Florent, lu par le programme seul) et visible en direct."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest

from hl_observer.ops import en_direct

RACINE = Path(__file__).resolve().parents[1]
FAUSSE_CLE = "cle-de-test-jamais-la-vraie"


@pytest.fixture
def outil(monkeypatch):
    spec = importlib.util.spec_from_file_location("outil_ldp_vitesse", RACINE / "tools" / "labo_deux_phases.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import cryptohftdata_reseau
    import hydromancer_fills

    class Client:
        def __init__(self, acces=None, **options):
            self.acces, self.options = acces, options
            self.lire = lambda cle: b"x"

    monkeypatch.setattr(cryptohftdata_reseau, "ClientCHD", Client)
    monkeypatch.setattr(hydromancer_fills, "adresses_du_labo", lambda _w: ["0xabc"])
    return module


class FauxAcces:
    def __init__(self, chemin):
        self.chemin, self.jetons = chemin, 0

    def entetes(self):
        self.jetons += 1
        return {"Authorization": "Bearer jeton"}


def test_avec_le_fichier_de_cle_le_labo_lit_en_parallele_avec_le_compte(tmp_path, outil, capsys):
    cle = tmp_path / "cle.txt"
    cle.write_text(FAUSSE_CLE, encoding="utf-8")
    vus = []
    lecteur = outil.lecteur_des_telechargements(tmp_path, fichier_cle=cle,
                                                fabriquer_acces=lambda c: vus.append(FauxAcces(c)) or vus[-1])
    assert lecteur.paralleles > 1 and lecteur.pause_s == 0.0
    assert vus and vus[0].chemin == cle and vus[0].jetons == 1            # jeton demandé tout de suite
    assert lecteur.lire_chd("a") == b"x"
    sortie = capsys.readouterr().out
    assert "compte" in sortie and FAUSSE_CLE not in sortie
    assert not (tmp_path / "runtime/locks/cryptohftdata_rythme.json").exists()   # pas de rythme sans compte


def test_sans_fichier_de_cle_rien_ne_change(tmp_path, outil):
    lecteur = outil.lecteur_des_telechargements(tmp_path, fichier_cle=tmp_path / "absente.txt")
    assert lecteur.paralleles == 1


def test_une_cle_refusee_retombe_sans_compte_et_le_dit_sans_jamais_l_afficher(tmp_path, outil, capsys):
    cle = tmp_path / "cle.txt"
    cle.write_text(FAUSSE_CLE, encoding="utf-8")

    class Refusee(FauxAcces):
        def entetes(self):
            raise RuntimeError(f"HTTP 401 pour {FAUSSE_CLE}")

    lecteur = outil.lecteur_des_telechargements(tmp_path, fichier_cle=cle, fabriquer_acces=Refusee)
    assert lecteur.paralleles == 1
    sortie = capsys.readouterr().out
    assert "sans compte" in sortie and FAUSSE_CLE not in sortie


def test_la_phase_1_reelle_passe_le_fichier_de_cle_de_florent():
    texte = (RACINE / "tools" / "labo_deux_phases.py").read_text(encoding="utf-8")
    assert "lecteur_des_telechargements(workspace, fichier_cle=CLE_CRYPTOHFTDATA" in texte
    assert 'CLE_CRYPTOHFTDATA = Path.home() / ".alina_secrets" / "cryptohftdata_cle.txt"' in texte


def test_en_direct_dit_la_tranche_les_fichiers_le_debit_et_la_fin_estimee(tmp_path):
    t = [1_797_350_000.0]
    suivi = en_direct.Suivi(tmp_path, quoi="Préparation du corpus", total=79, horloge=lambda: t[0])
    suivi.tranche(10, "t010")
    t[0] += 60
    suivi.tranche(11, "t011")
    t[0] += 30
    suivi.fichiers({"etape": "trades", "fait": 840, "total": 1374, "debit_s": 92.0, "paralleles": 64})
    etat = en_direct.lire(tmp_path)
    assert etat["tranche"] == 11 and etat["tranches"] == 79 and etat["duree_tranche_s"] == 60
    assert etat["fin_estimee"] == pytest.approx(1_797_350_000.0 + 60 + 60 * 69)
    ligne = en_direct.ligne(etat, maintenant=t[0])
    assert "tranche 11/79" in ligne and "840/1374" in ligne and "61 %" in ligne and "92 fichiers/s" in ligne
    assert "fin estimée" in ligne
    assert en_direct.ligne(etat, maintenant=t[0] + 3_600) is None                  # périmé : rien n'est affiché
    json.dumps(etat)


def test_en_direct_absent_ou_illisible_ne_casse_rien(tmp_path):
    assert en_direct.lire(tmp_path) is None
    (tmp_path / en_direct.FICHIER).parent.mkdir(parents=True)
    (tmp_path / en_direct.FICHIER).write_text("{pas du json", encoding="utf-8")
    assert en_direct.lire(tmp_path) is None
    assert en_direct.ligne(None, maintenant=0.0) is None


def test_la_fenetre_du_pilote_montre_l_avancement_en_direct_toutes_les_30_s(tmp_path):
    import labo_autonome as pilote

    t = [1_797_350_000.0]
    dits: list[str] = []
    conducteur = pilote.Pilote(tmp_path, lancer=lambda *_a, **_k: {"code": 0}, observer=lambda _e: {},
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=dits.append,
                               heure=lambda: "12:00", candidats=lambda _r: [], horloge=lambda: t[0])
    suivi = en_direct.Suivi(tmp_path, quoi="Préparation du corpus", total=79, horloge=lambda: t[0])
    calcul = os.getpid()                       # le calcul qui écrit EN_DIRECT est celui que le pilote attend
    suivi.tranche(12, "t012")
    suivi.fichiers({"etape": "trades", "fait": 100, "total": 1000, "debit_s": 90.0})
    conducteur.battement_memoire(calcul)
    assert len(dits) == 1 and "tranche 12/79" in dits[0] and "100/1000" in dits[0]
    t[0] += 5
    suivi.fichiers({"etape": "trades", "fait": 550, "total": 1000, "debit_s": 90.0})
    conducteur.battement_memoire(calcul)
    assert len(dits) == 1                                            # pas de rafale
    t[0] += pilote.EN_DIRECT_TOUTES_LES_S
    conducteur.battement_memoire(calcul)
    assert len(dits) == 2 and "550/1000" in dits[1]
    t[0] += pilote.EN_DIRECT_TOUTES_LES_S
    conducteur.battement_memoire(calcul)
    assert len(dits) == 2                                            # rien de neuf : rien de redit


def test_la_fenetre_ne_montre_jamais_l_avancement_d_un_autre_calcul(tmp_path):
    """16/12/2026 04:13, vu à l'écran après la relance : « Préparation du corpus : tranche 81/264 » alors que le pilote
    passait les juges. C'était EN_DIRECT.json du calcul arrêté à 04:12 (moins de 10 min : encore « frais »). Le pilote
    ne montre que l'avancement écrit par le calcul qu'il attend (ou un de ses enfants)."""
    import labo_autonome as pilote

    t = [1_797_390_806.0]
    dits: list[str] = []
    conducteur = pilote.Pilote(tmp_path, lancer=lambda *_a, **_k: {"code": 0}, observer=lambda _e: {},
                               lire_les_essais=lambda _e: None, lire_le_jugement=lambda _e: None, dire=dits.append,
                               heure=lambda: "04:13", candidats=lambda _r: [], horloge=lambda: t[0])
    en_direct.ecrire(tmp_path, {"quoi": "Préparation du corpus", "tranches": 264, "pid": 29584, "tranche": 81,
                                "maj": t[0] - 62, "duree_tranche_s": 1709, "fin_estimee": t[0] + 300_000})
    conducteur.battement_memoire(os.getpid())
    assert not any("tranche 81/264" in d for d in dits), dits
