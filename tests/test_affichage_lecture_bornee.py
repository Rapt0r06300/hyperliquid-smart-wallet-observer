"""L'ecran des collecteurs ne charge jamais un ruban en entier (1/12/2026).

INCIDENT. A son demarrage l'ecran lisait chaque ruban de ``runtime/data`` d'un seul ``read()`` puis ``splitlines()``.
Tant que les rubans repartent de zero a chaque session, cela ne coute rien. Le 1/12, apres un plantage du terminal,
ils n'avaient pas ete deposes au coffre : 59,5 Go dans 31 fichiers, dont un de 15,12 Go. L'ecran a lu 33 Go en quatre
minutes, reserve jusqu'a 38 Go, et la memoire libre de la machine est tombee a 0,0 Go a cote des collecteurs.
"""
from __future__ import annotations

import importlib.util
import inspect
import json
import tracemalloc
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("affichage_teste", RACINE / "tools" / "affichage_temps_reel.py")
ecran = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ecran)


def _ruban(chemin: Path, lignes: int, *, largeur: int = 90) -> None:
    with chemin.open("ab") as h:
        for i in range(lignes):
            h.write((f"{i:08d}".ljust(largeur - 1, "x") + "\n").encode("ascii"))


def test_un_gros_ruban_se_compte_en_plusieurs_passages_sans_rien_perdre(tmp_path: Path) -> None:
    ruban = tmp_path / "ruban.jsonl"
    _ruban(ruban, 5000)                                           # 450 000 octets
    position, total, passages = 0, 0, 0
    while True:
        position, lignes, _derniers, rattrape = ecran.lire_nouveautes(ruban, position, budget=100_000, bloc=16_384)
        total += lignes
        passages += 1
        assert position <= ruban.stat().st_size
        if rattrape:
            break
        assert lignes > 0 and passages < 50
    assert total == 5000 and position == ruban.stat().st_size
    assert passages >= 5, "un passage ne lit pas plus que son budget : le reste vient au passage suivant"


def test_la_memoire_d_un_passage_ne_depend_pas_de_la_taille_du_ruban(tmp_path: Path) -> None:
    ruban = tmp_path / "ruban.jsonl"
    _ruban(ruban, 40_000)                                         # 3,6 Mo
    tracemalloc.start()
    try:
        position, lignes, _derniers, rattrape = ecran.lire_nouveautes(ruban, 0, budget=3_600_000 * 2, bloc=65_536)
        _courant, pic = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert lignes == 40_000 and rattrape and position == ruban.stat().st_size
    assert pic < 700_000, f"pic de {pic} octets pour un ruban de 3,6 Mo lu par blocs de 64 Ko"


def test_une_ligne_en_cours_d_ecriture_n_est_ni_comptee_ni_perdue(tmp_path: Path) -> None:
    ruban = tmp_path / "ruban.jsonl"
    _ruban(ruban, 3)
    complet = ruban.stat().st_size
    with ruban.open("ab") as h:
        h.write(b"moitie de li")
    position, lignes, _derniers, rattrape = ecran.lire_nouveautes(ruban, 0)
    assert (position, lignes, rattrape) == (complet, 3, True), "a jour : seule manque la ligne que le collecteur ecrit"
    with ruban.open("ab") as h:
        h.write(b"gne\n")
    position, lignes, _derniers, _ = ecran.lire_nouveautes(ruban, position)
    assert lignes == 1 and position == ruban.stat().st_size


def test_les_dernieres_lignes_sont_rendues_pour_afficher_les_fills(tmp_path: Path) -> None:
    ruban = tmp_path / "fills.jsonl"
    _ruban(ruban, 300, largeur=40)
    _position, lignes, derniers, _ = ecran.lire_nouveautes(ruban, 0, garder_lignes=5, bloc=1024)
    assert lignes == 300
    assert [x[:8] for x in derniers] == ["00000295", "00000296", "00000297", "00000298", "00000299"]
    _position, _lignes, aucun, _ = ecran.lire_nouveautes(ruban, 0, bloc=1024)
    assert aucun == [], "sans demande, aucune ligne n'est gardee en memoire"


def test_la_boucle_de_l_ecran_ne_lit_plus_un_ruban_d_un_seul_coup() -> None:
    source = inspect.getsource(ecran.boucle)
    assert "lire_nouveautes(" in source
    assert "fh.read()" not in source and ".splitlines()" not in source and "read_text" not in source


# ------------------------------------------------------------------ la boucle ENTIERE, pas seulement son lecteur
def test_la_boucle_entiere_tourne_sur_de_gros_rubans_sans_inventer_de_debit_ni_arreter_les_collecteurs(
        tmp_path: Path, monkeypatch, capsys) -> None:
    """Si l'ecran plantait a son demarrage, le lanceur passerait a son nettoyage et ARRETERAIT la collecte.

    On fait donc tourner la vraie boucle, avec un faux clavier : un gros ruban deja la (l'historique d'une session
    plantee), un ruban de fills, un ruban vide. Pendant le rattrapage elle doit le DIRE au lieu d'afficher un debit
    et des « nouveaux » gonfles par l'historique ; une fois a jour, elle affiche le vrai total.
    """
    donnees = tmp_path / "runtime" / "data"
    donnees.mkdir(parents=True)
    _ruban(donnees / "copy_vault_trades_lane.jsonl", 3000)                       # 270 000 octets d'historique
    with (donnees / "vault_fills_live.jsonl").open("ab") as h:
        for i in range(40):
            h.write((json.dumps({"coin": "BTC", "px": "100", "sz": "0.1", "side": "B", "n": i}) + chr(10)).encode("utf-8"))
    (donnees / "ruban_vide.jsonl").write_bytes(b"")
    monkeypatch.setattr(ecran, "BUDGET_PAR_PASSAGE", 100_000)                    # trois passages pour l'historique
    monkeypatch.setattr(ecran, "BLOC_LECTURE", 16_384)
    monkeypatch.setattr(ecran, "_cls", lambda: None)
    arrets: list[Path] = []
    monkeypatch.setattr(ecran, "nettoyer_session", lambda racine: arrets.append(racine))
    trames = {"n": 0}

    def faux_clavier(_duree: float) -> bool:
        trames["n"] += 1
        return trames["n"] >= 5                                                  # « q » a la cinquieme trame

    monkeypatch.setattr(ecran, "_attendre_ou_quitter", faux_clavier)
    assert ecran.boucle(donnees, intervalle=2.0) == 0
    sortie = capsys.readouterr().out
    ecrans = sortie.split("ALINA - ECRAN UNIQUE")[1:]
    assert len(ecrans) == 5
    assert "[lecture de l'historique...]" in ecrans[0] and "(lecture de l'historique...)" in ecrans[0], (
        "premiere trame : l'historique n'est pas fini, l'ecran le dit")
    en_rattrapage = [ligne for ligne in ecrans[0].splitlines() if "[lecture de l'historique...]" in ligne]
    assert len(en_rattrapage) == 1 and "/s)" not in en_rattrapage[0], "aucun debit invente pendant le rattrapage"
    derniere = ecrans[-1]
    assert "3000" in derniere and "[lecture de l'historique...]" not in derniere, "a jour : le vrai total, plus de mention"
    assert "NOUVEAUX cette session :        0" in derniere, "l'historique relu ne compte pas comme du neuf"
    assert arrets == [tmp_path], "l'arret propre n'est appele qu'une fois, a la touche q, jamais par une erreur"
