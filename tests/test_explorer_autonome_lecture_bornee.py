"""L'explorer autonome ne recharge jamais un ruban entier en memoire (1/12/2026).

INCIDENT. Apres un plantage du terminal a 22 h 13, les rubans n'avaient pas ete deposes au coffre : ``explorer_tx_tape``
pesait 3,86 Go et ``copy_vault_trades_lane`` 15,12 Go. A la relance, le premier cycle de l'explorer repartait de
l'octet 0 et construisait un dictionnaire par ligne : 52,8 Go reserves en dix minutes, la memoire libre a 0,0 Go, des
collecteurs qui tombent. Et comme ``main`` rattrape toute exception, il recommencait a chaque cycle.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("explorer_autonome_teste", RACINE / "tools" / "explorer_autonome.py")
explorer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(explorer)


def _ruban(chemin: Path, lignes: int, *, debut: int = 0) -> None:
    with chemin.open("ab") as h:
        for i in range(debut, debut + lignes):
            h.write((json.dumps({"n": i, "remplissage": "x" * 80}) + "\n").encode("utf-8"))


def test_un_retard_plus_grand_que_la_borne_est_saute_et_compte(tmp_path: Path) -> None:
    ruban = tmp_path / "ruban.jsonl"
    _ruban(ruban, 1000)
    taille = ruban.stat().st_size
    sautes: dict[str, int] = {}
    lignes, position = explorer._lire_depuis(ruban, 0, retard_max=10_000, sautes=sautes)
    assert position == taille
    assert 0 < len(lignes) <= 10_000 // 90, "seules les lignes des derniers octets sont chargees"
    assert [x["n"] for x in lignes] == list(range(1000 - len(lignes), 1000)), "des lignes entieres, les plus recentes, dans l'ordre"
    assert sautes == {ruban.name: taille - sum(len(json.dumps(x)) + 1 for x in lignes)}, "le saut est compte, jamais muet"


def test_sous_la_borne_tout_est_lu_et_rien_n_est_saute(tmp_path: Path) -> None:
    ruban = tmp_path / "ruban.jsonl"
    _ruban(ruban, 50)
    sautes: dict[str, int] = {}
    lignes, position = explorer._lire_depuis(ruban, 0, retard_max=10_000_000, sautes=sautes)
    assert [x["n"] for x in lignes] == list(range(50)) and position == ruban.stat().st_size and sautes == {}


def test_la_suite_d_un_ruban_se_lit_depuis_la_position_rendue(tmp_path: Path) -> None:
    ruban = tmp_path / "ruban.jsonl"
    _ruban(ruban, 5)
    _, position = explorer._lire_depuis(ruban, 0)
    _ruban(ruban, 3, debut=5)
    lignes, suivante = explorer._lire_depuis(ruban, position)
    assert [x["n"] for x in lignes] == [5, 6, 7] and suivante == ruban.stat().st_size


def test_une_ligne_en_cours_d_ecriture_n_est_ni_lue_ni_perdue(tmp_path: Path) -> None:
    ruban = tmp_path / "ruban.jsonl"
    _ruban(ruban, 2)
    complet = ruban.stat().st_size
    with ruban.open("ab") as h:
        h.write(b'{"n": 2, "rempli')                     # le collecteur est au milieu de sa ligne
    lignes, position = explorer._lire_depuis(ruban, 0)
    assert [x["n"] for x in lignes] == [0, 1] and position == complet, "on s'arrete avant la ligne entamee"
    with ruban.open("ab") as h:
        h.write(b'ssage": "y"}\n')
    lignes, _ = explorer._lire_depuis(ruban, position)
    assert lignes == [{"n": 2, "remplissage": "y"}], "la ligne finie est lue en entier au passage suivant"


def test_un_ruban_reecrit_repart_de_son_debut(tmp_path: Path) -> None:
    ruban = tmp_path / "ruban.jsonl"
    _ruban(ruban, 3)
    lignes, position = explorer._lire_depuis(ruban, 10_000_000)
    assert [x["n"] for x in lignes] == [0, 1, 2] and position == ruban.stat().st_size


def test_le_cycle_borne_les_deux_rubans_et_annonce_le_retard_saute(tmp_path: Path, monkeypatch) -> None:
    donnees = tmp_path / "runtime" / "data"
    donnees.mkdir(parents=True)
    _ruban(tmp_path / explorer.TAPE_EXPLORER, 1000)
    _ruban(tmp_path / explorer.TAPE_TRADES, 1000)
    monkeypatch.setattr(explorer, "RETARD_MAX_OCTETS", 10_000)
    monkeypatch.setattr(explorer, "_lancer_collecteurs", lambda *_a, **_k: [])
    monkeypatch.setattr(explorer, "_charger_leaders", lambda _root: set())
    etat: dict = {}
    bilan = explorer.cycle(tmp_path, 0, [], etat)
    assert 0 < bilan["explorer"] <= 111 and 0 < bilan["trades"] <= 111
    assert bilan["octets_sautes"] > 150_000, "le retard saute est rendu au bilan du cycle"
    assert etat["off_exp"] == (tmp_path / explorer.TAPE_EXPLORER).stat().st_size
    suivant = explorer.cycle(tmp_path, 0, [], etat)
    assert suivant["explorer"] == 0 and suivant["trades"] == 0 and suivant["octets_sautes"] == 0, "rien n'est relu"
