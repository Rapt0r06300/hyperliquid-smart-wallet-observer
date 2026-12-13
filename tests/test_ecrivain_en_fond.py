"""13/12/2026 : l'écrivain en fond du lead-lag fantôme (collecteur BBO).

Mesure sur le collecteur vivant (13/12 00:54-00:57) : le fil principal restait jusqu'à 20 s d'affilée dans
l'ouverture du journal de décisions du lead-lag (disque saturé) ; toute la boucle s'arrêtait et la file brute
débordait (30 à 54 % de lignes jetées par minute). Ces tests fixent le contrat de l'écrivain qui sort ces écritures
du fil principal : ordre conservé, rien de perdu tant que la file a de la place, pertes COMPTÉES sinon, instantanés
fusionnés (seul le dernier compte), et un disque bloqué ne bloque plus l'appelant.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from hl_observer.runtime.ecrivain_en_fond import EcrivainEnFond


class _EcrivainBloque(EcrivainEnFond):
    """Disque « bloqué » : chaque écriture attend que le test ouvre la vanne."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.vanne = threading.Event()

    def _ecrire_ajout(self, chemin: Path, texte: str) -> None:
        self.vanne.wait(10)
        super()._ecrire_ajout(chemin, texte)

    def _ecrire_instantane(self, chemin: Path, texte: str) -> None:
        self.vanne.wait(10)
        super()._ecrire_instantane(chemin, texte)


def test_les_ajouts_sont_ecrits_dans_l_ordre_et_le_dossier_est_cree(tmp_path: Path) -> None:
    e = EcrivainEnFond()
    journal = tmp_path / "sous" / "dossier" / "journal.jsonl"
    for i in range(500):
        assert e.ajouter(journal, f"{i}\n") is True
    assert e.vider(10) is True
    assert journal.read_text(encoding="utf-8").splitlines() == [str(i) for i in range(500)]
    assert e.etat()["ajouts_ecrits"] == 500 and e.etat()["ajouts_perdus"] == 0
    e.fermer()


def test_un_disque_bloque_ne_bloque_plus_l_appelant(tmp_path: Path) -> None:
    e = _EcrivainBloque()
    journal, etat = tmp_path / "j.jsonl", tmp_path / "etat.json"
    debut = time.perf_counter()
    for i in range(2_000):
        e.ajouter(journal, f"{i}\n")
        e.instantane(etat, f'{{"n": {i}}}')
    assert time.perf_counter() - debut < 2.0          # l'appelant ne voit jamais le disque
    assert not journal.exists() or journal.read_text(encoding="utf-8") == ""
    e.vanne.set()
    assert e.vider(10) is True
    assert journal.read_text(encoding="utf-8").splitlines() == [str(i) for i in range(2_000)]
    assert etat.read_text(encoding="utf-8") == '{"n": 1999}'   # le DERNIER instantané, jamais un ancien
    e.fermer()


def test_les_instantanes_sont_fusionnes_et_ecrits_apres_les_ajouts_qui_les_precedent(tmp_path: Path) -> None:
    e = _EcrivainBloque()
    journal, etat = tmp_path / "j.jsonl", tmp_path / "etat.json"
    ordre: list[str] = []
    original_a, original_i = e._ecrire_ajout, e._ecrire_instantane
    e._ecrire_ajout = lambda c, t: (ordre.append("A:" + t.strip().replace("\n", ",")), original_a(c, t))[1]
    e._ecrire_instantane = lambda c, t: (ordre.append("I:" + t), original_i(c, t))[1]
    e.instantane(etat, "v1")
    e.ajouter(journal, "d1\n")
    e.instantane(etat, "v2")
    e.instantane(etat, "v3")
    e.vanne.set()
    assert e.vider(10) is True
    # v1 et v2 sont remplacés par v3, écrit APRÈS d1 (la décision qu'il reflète est déjà au journal)
    assert ordre[-1] == "I:v3" and "A:d1" in ordre and ordre.index("A:d1") < ordre.index("I:v3")
    assert "I:v1" not in ordre or ordre.index("I:v1") < ordre.index("A:d1")
    assert etat.read_text(encoding="utf-8") == "v3"
    assert e.etat()["instantanes_fusionnes"] >= 1
    e.fermer()


def test_file_pleine_les_ajouts_perdus_sont_comptes_et_le_dernier_instantane_reste_ecrit(tmp_path: Path) -> None:
    e = _EcrivainBloque(capacite=5)
    journal, etat = tmp_path / "j.jsonl", tmp_path / "etat.json"
    acceptes = sum(e.ajouter(journal, f"{i}\n") for i in range(50))
    for i in range(20):
        e.instantane(etat, f"etat-{i}")
    e.vanne.set()
    assert e.vider(10) is True
    ecrits = journal.read_text(encoding="utf-8").splitlines()
    assert len(ecrits) == acceptes and acceptes < 50
    assert e.etat()["ajouts_perdus"] == 50 - acceptes            # perte COMPTÉE, jamais silencieuse
    assert ecrits == [str(i) for i in range(acceptes)]           # les premiers, dans l'ordre
    assert etat.read_text(encoding="utf-8") == "etat-19"
    e.fermer()


def test_une_erreur_d_ecriture_est_comptee_et_rappelee_sans_tuer_l_ecrivain(tmp_path: Path) -> None:
    e = EcrivainEnFond()
    rappels: list[object] = []
    bloque = tmp_path / "fichier"
    bloque.write_text("x", encoding="utf-8")
    e.instantane(bloque / "impossible.json", "{}", rappel=rappels.append)   # parent = un fichier : OSError
    e.instantane(tmp_path / "ok.json", "{}", rappel=rappels.append)
    assert e.vider(10) is True
    assert isinstance(rappels[0], OSError) and rappels[1] is None
    assert e.etat()["erreurs"] == 1 and "impossible" not in (tmp_path / "ok.json").read_text(encoding="utf-8")
    e.ajouter(tmp_path / "apres.jsonl", "encore\n")                        # le fil vit toujours
    assert e.vider(10) is True
    assert (tmp_path / "apres.jsonl").read_text(encoding="utf-8") == "encore\n"
    e.fermer()


def test_fermer_ecrit_ce_qui_reste_puis_arrete_le_fil(tmp_path: Path) -> None:
    e = EcrivainEnFond(nom="ecrivain-test-fermeture")
    for i in range(100):
        e.ajouter(tmp_path / "j.jsonl", f"{i}\n")
    e.fermer(10)
    assert (tmp_path / "j.jsonl").read_text(encoding="utf-8").count("\n") == 100
    assert not any(t.name == "ecrivain-test-fermeture" and t.is_alive() for t in threading.enumerate())
