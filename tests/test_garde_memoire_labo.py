"""Garde memoire d'un passage du labo : n'arrete que les descendants de la fenetre donnee, seulement sous le seuil."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import garde_memoire_labo as G  # noqa: E402


class _Faux:
    def __init__(self, pid):
        self.pid, self.tue = pid, False

    def kill(self):
        self.tue = True


def test_sous_le_seuil_seuls_les_descendants_de_la_fenetre_sont_arretes(tmp_path):
    enfants = [_Faux(11), _Faux(12)]
    mesures = iter([8.0, 5.0, 1.4])
    bilan = G.veiller(100, seuil_go=2.0, periode_s=0.0, journal=tmp_path / "j.ndjson", memoire=lambda: next(mesures),
                      dormir=lambda _s: None, vivant=lambda pid: True, descendants=lambda pid: enfants if pid == 100 else [])
    assert bilan["raison"] == "MEMOIRE_BASSE" and bilan["arretes"] == [11, 12] and all(e.tue for e in enfants)
    ligne = json.loads((tmp_path / "j.ndjson").read_text(encoding="utf-8"))
    assert ligne["libre_go"] == 1.4 and ligne["seuil_go"] == 2.0


def test_tant_que_la_memoire_suffit_rien_n_est_touche_et_le_garde_finit_avec_la_fenetre(tmp_path):
    enfants = [_Faux(11)]
    tours = iter([True, True, True, False])
    bilan = G.veiller(100, seuil_go=2.0, periode_s=0.0, journal=tmp_path / "j.ndjson", memoire=lambda: 6.5,
                      dormir=lambda _s: None, vivant=lambda pid: next(tours), descendants=lambda pid: enfants)
    assert bilan["raison"] == "FENETRE_FERMEE" and bilan["plus_bas_go"] == 6.5
    assert not enfants[0].tue and not (tmp_path / "j.ndjson").exists()


def test_le_garde_ne_cherche_personne_par_son_nom():
    """Il ne connait que le PID qu'on lui donne : un collecteur ne peut pas etre vise par erreur."""
    source = Path(G.__file__).read_text(encoding="utf-8")
    assert "process_iter" not in source and "cmdline" not in source


# --------------------------------------------------------------------------- 1/12 (soir) : le garde branche au lanceur

import os  # noqa: E402

import psutil  # noqa: E402


class _Proc:
    """Faux processus : nom, memoire (Mo) et enfants, comme psutil les donne."""

    def __init__(self, pid, nom="python.exe", mo=10, enfants=()):
        self.pid, self._nom, self._mo, self._enfants, self.tue = pid, nom, mo, list(enfants), False

    def name(self):
        return self._nom

    def memory_info(self):
        return type("M", (), {"rss": int(self._mo * 1e6)})()

    def children(self, recursive=False):
        if not recursive:
            return list(self._enfants)
        tout = []
        for e in self._enfants:
            tout.append(e)
            tout.extend(e.children(recursive=True))
        return tout

    def kill(self):
        self.tue = True


def test_seule_l_etape_qui_pese_est_arretee_avec_tout_son_arbre():
    moteur, ouvrier = _Proc(31, mo=6700), _Proc(32, mo=160)
    console = _Proc(30, mo=60, enfants=[moteur, ouvrier])
    surveillant, garde = _Proc(20, mo=20), _Proc(21, mo=15)
    fenetre = _Proc(10, nom="cmd.exe", mo=5, enfants=[surveillant, garde, console])
    a_arreter = G.etapes_lourdes(10, rss_min_mo=300, moi=21, processus=lambda pid: fenetre)
    # la console du labo et tout son arbre ; ni le surveillant de fermeture, ni le garde lui-meme
    assert sorted(p.pid for p in a_arreter) == [30, 31, 32]
    assert G.etapes_lourdes(10, rss_min_mo=300, moi=30, processus=lambda pid: fenetre) == []      # jamais soi-meme


def test_en_mode_continu_le_garde_veille_encore_apres_une_intervention(tmp_path):
    lots = [[_Faux(11)], [_Faux(12)]]
    mesures = iter([1.0, 8.0, 1.0, 8.0])
    tours = iter([True, True, True, True, False])
    bilan = G.veiller(100, seuil_go=3.0, periode_s=0.0, journal=tmp_path / "j.ndjson", memoire=lambda: next(mesures),
                      dormir=lambda _s: None, vivant=lambda pid: next(tours),
                      descendants=lambda pid: lots.pop(0) if lots else [], continuer=True)
    assert bilan["raison"] == "FENETRE_FERMEE" and bilan["interventions"] == 2
    lignes = [json.loads(x) for x in (tmp_path / "j.ndjson").read_text(encoding="utf-8").splitlines()]
    assert [x["arretes"] for x in lignes if x["raison"] == "MEMOIRE_BASSE"] == [[11], [12]]


def test_le_marqueur_dit_en_clair_ce_qui_s_est_passe(tmp_path):
    marqueur = tmp_path / "m.txt"
    G.veiller(100, seuil_go=3.0, periode_s=0.0, journal=tmp_path / "j.ndjson", memoire=lambda: 1.3,
              dormir=lambda _s: None, vivant=lambda pid: True, descendants=lambda pid: [_Faux(11)], marqueur=marqueur)
    texte = marqueur.read_text(encoding="utf-8")
    assert "[MEMOIRE]" in texte and "1.3 Go" in texte and "collecteurs" in texte and "Rien n'est casse" in texte


def test_memoire_basse_sans_etape_lourde_rien_n_est_arrete_ni_annonce(tmp_path):
    tours = iter([True] * 50 + [False])
    bilan = G.veiller(100, seuil_go=3.0, periode_s=0.0, journal=tmp_path / "j.ndjson", memoire=lambda: 1.0,
                      dormir=lambda _s: None, vivant=lambda pid: next(tours), descendants=lambda pid: [],
                      marqueur=tmp_path / "m.txt", horloge=lambda: 0.0, continuer=True)
    assert bilan["raison"] == "FENETRE_FERMEE" and bilan["interventions"] == 0
    assert not (tmp_path / "m.txt").exists()                      # le labo n'y est pour rien : aucun message d'arret
    lignes = (tmp_path / "j.ndjson").read_text(encoding="utf-8").splitlines()
    assert len(lignes) == 1 and json.loads(lignes[0])["raison"] == "MEMOIRE_BASSE_HORS_LABO"     # note une fois, pas 50


def test_un_pid_reutilise_n_est_pas_pris_pour_la_fenetre():
    ne_a = lambda instant: (lambda pid: type("P", (), {"create_time": lambda self: instant})())    # noqa: E731
    origine = G.identite(12345, processus=ne_a(111.0))
    assert G.meme_fenetre(12345, origine, processus=ne_a(111.0)) is True
    assert G.meme_fenetre(12345, origine, processus=ne_a(999.0)) is False       # meme numero, autre processus

    def disparu(pid):
        raise psutil.NoSuchProcess(pid)

    assert G.meme_fenetre(12345, origine, processus=disparu) is False


def test_le_mode_parent_surveille_la_fenetre_qui_a_lance_le_garde(tmp_path, monkeypatch):
    vus = {}
    monkeypatch.setattr(G, "veiller", lambda pid, **k: vus.update(pid=pid, **k) or {"raison": "FENETRE_FERMEE"})
    monkeypatch.setattr(G, "identite", lambda pid, **k: 1.0)
    monkeypatch.setattr(G, "fenetre_appelante", lambda: 4242)
    assert G.main(["--parent", "--root", str(tmp_path), "--marqueur", str(tmp_path / "m.txt")]) == 0
    assert vus["pid"] == 4242 and vus["continuer"] is True and vus["seuil_go"] == 3.0
    demarrage = json.loads((tmp_path / G.JOURNAL).read_text(encoding="utf-8").splitlines()[0])
    assert demarrage["raison"] == "DEMARRAGE" and demarrage["fenetre"] == 4242 and demarrage["garde"] == os.getpid()


def test_sans_fenetre_cmd_le_garde_ne_garde_rien(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "fenetre_appelante", lambda: None)
    monkeypatch.setattr(G, "veiller", lambda *a, **k: (_ for _ in ()).throw(AssertionError("rien a surveiller")))
    assert G.main(["--parent", "--root", str(tmp_path)]) == 0
    assert not (tmp_path / G.JOURNAL).exists()


def test_le_garde_remonte_jusqu_a_la_fenetre_cmd_meme_derriere_un_relais():
    class P:
        def __init__(self, pid, nom, parent):
            self.pid, self._nom, self._parent = pid, nom, parent

        def name(self):
            return self._nom

        def parent(self):
            return self._parent

    cmd = P(10, "cmd.exe", P(1, "explorer.exe", None))
    relais = P(20, "py.exe", cmd)
    assert G.fenetre_appelante(P(30, "python.exe", relais)) == 10          # python lance par le relais « py »
    assert G.fenetre_appelante(P(31, "python.exe", cmd)) == 10             # cas normal : enfant direct de la fenetre
    assert G.fenetre_appelante(P(32, "python.exe", P(2, "explorer.exe", None))) is None     # aucune fenetre cmd
