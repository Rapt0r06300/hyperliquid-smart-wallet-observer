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


# ------------------------------------------------------------------ attendre que la memoire revienne (1/12/2026)
class _Horloge:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def dormir(self, secondes):
        self.t += secondes


def test_l_attente_finit_quand_la_memoire_tient_au_dessus_du_seuil_deux_lectures_de_suite():
    """Une seule lecture haute ne suffit pas : le 1/12 la memoire oscillait entre 0,0 et 12 Go en dix secondes."""
    h = _Horloge()
    mesures = iter([0.4, 5.0, 0.3, 4.6, 4.9, 9.9])
    assert G.attendre_memoire(4.5, memoire=lambda: next(mesures), dormir=h.dormir, horloge=h, periode_s=10.0) is True
    assert h.t == 40.0, "quatre attentes de 10 s : la reprise vient a la cinquieme lecture, deuxieme haute de suite"


def test_l_attente_rend_faux_passe_le_delai_et_ne_touche_a_aucun_processus():
    h = _Horloge()
    assert G.attendre_memoire(4.5, max_s=60.0, memoire=lambda: 0.4, dormir=h.dormir, horloge=h, periode_s=10.0) is False
    assert 60.0 <= h.t <= 70.0


def test_l_attente_dit_pourquoi_elle_attend_une_fois_par_minute_pas_a_chaque_lecture():
    h = _Horloge()
    dits: list[str] = []
    G.attendre_memoire(4.5, max_s=150.0, memoire=lambda: 1.2, dormir=h.dormir, horloge=h, periode_s=10.0, dire=dits.append)
    assert len(dits) == 3 and all("1.2 Go" in d and "4.5 Go" in d and "collecteurs" in d for d in dits)


def test_la_commande_d_attente_rend_0_quand_la_memoire_est_la_et_3_passe_le_delai(monkeypatch, capsys):
    monkeypatch.setattr(G, "attendre_memoire", lambda seuil, **k: seuil <= 4.5)
    assert G.main(["--attendre-go", "4.5"]) == 0
    assert G.main(["--attendre-go", "6.0", "--max-min", "1"]) == 3
    capsys.readouterr()


# --------------------------------------------------------------------------- 2/12/2026 : le garde s'ADAPTE a la memoire
#
# Florent, le 2/12/2026 : « Enleve la limite des 8 Go. Adapte-toi toujours a ma RAM. » Sa machine tourne en permanence
# entre 1,5 et 7 Go libres sur 34 : un seuil fixe n'est jamais atteint, et le labo arrete sous 3 Go rechargeait son
# corpus pendant cinq minutes pour etre arrete de nouveau. Le garde adapte ne refuse plus et n'arrete plus : sous son
# seuil il met le labo EN PAUSE et lui fait RENDRE sa memoire ; quand la memoire revient, il le reprend ou il en etait.


class _Pausable:
    def __init__(self, pid):
        self.pid, self.journal, self.tue = pid, [], False

    def suspend(self):
        self.journal.append("pause")

    def resume(self):
        self.journal.append("reprise")

    def kill(self):
        self.tue = True


def _adapter(tmp_path, mesures, enfants, *, tours=None, rendus=None, marqueur=None):
    lectures, vivants = iter(mesures), iter(tours if tours is not None else [True] * len(mesures) + [False])
    return G.veiller_en_adaptant(
        100, seuil_pause_go=2.0, seuil_reprise_go=3.5, periode_s=0.0, journal=tmp_path / "j.ndjson",
        memoire=lambda: next(lectures), dormir=lambda _s: None, vivant=lambda pid: next(vivants),
        descendants=lambda pid: enfants, rendre=(rendus.append if rendus is not None else (lambda pid: None)),
        marqueur=marqueur)


def test_sous_le_seuil_le_labo_est_mis_en_pause_et_rend_sa_memoire_au_lieu_d_etre_arrete(tmp_path):
    enfants, rendus = [_Pausable(11), _Pausable(12)], []
    bilan = _adapter(tmp_path, [8.0, 1.2, 1.4, 4.0, 4.0, 6.0], enfants, rendus=rendus, marqueur=tmp_path / "m.txt")
    assert all(e.journal == ["pause", "reprise"] and not e.tue for e in enfants), "une pause, une reprise, jamais d'arret"
    assert rendus == [11, 12], "chaque processus mis en pause rend sa memoire"
    assert bilan["raison"] == "FENETRE_FERMEE" and bilan["pauses"] == 1 and bilan["plus_bas_go"] == 1.2
    raisons = [json.loads(x)["raison"] for x in (tmp_path / "j.ndjson").read_text(encoding="utf-8").splitlines()]
    assert raisons == ["PAUSE_MEMOIRE_BASSE", "REPRISE_MEMOIRE_REVENUE"]
    texte = (tmp_path / "m.txt").read_text(encoding="utf-8")
    assert "en pause" in texte and "reprend" in texte and "1.2 Go" in texte


class _Pesant(_Pausable):
    """Un processus dont on connait la memoire (en Mo), comme ``psutil.Process.memory_info``."""

    def __init__(self, pid, mo):
        super().__init__(pid)
        self.mo = mo

    def memory_info(self):
        return type("M", (), {"rss": int(self.mo * 1e6)})()


def test_seuls_les_processus_lourds_sont_mis_en_pause_le_pilote_reste_eveille(tmp_path):
    """2/12/2026 : le garde suspendait tout l'arbre, pilote compris (30 Mo). Suspendu, le pilote ne pouvait plus dire a
    Florent que le labo etait en pause : son bilan affichait « je prepare un corpus » pendant que rien n'avancait.
    Mettre en pause 30 Mo ne rend rien : seuls les processus d'au moins ``poids_min_mo`` sont suspendus."""
    pilote, moteur, rendus = _Pesant(11, 30.0), _Pesant(12, 1600.0), []
    lectures, vivants = iter([8.0, 1.2, 4.0, 4.0, 6.0]), iter([True] * 5 + [False])
    G.veiller_en_adaptant(100, seuil_pause_go=2.0, seuil_reprise_go=3.5, periode_s=0.0, journal=tmp_path / "j.ndjson",
                          memoire=lambda: next(lectures), dormir=lambda _s: None, vivant=lambda pid: next(vivants),
                          descendants=lambda pid: [pilote, moteur], rendre=rendus.append, poids_min_mo=300.0)
    assert pilote.journal == [] and moteur.journal == ["pause", "reprise"] and rendus == [12]
    pause = json.loads((tmp_path / "j.ndjson").read_text(encoding="utf-8").splitlines()[0])
    assert pause["raison"] == "PAUSE_MEMOIRE_BASSE" and pause["en_pause"] == [12] and pause["poids_go"] == 1.6


def test_si_rien_de_lourd_ne_tourne_encore_le_garde_ne_met_rien_en_pause(tmp_path):
    """Un moteur qui vient de demarrer pese encore peu : il sera mis en pause quand il aura grossi, pas avant."""
    lectures, vivants = iter([1.2, 1.2]), iter([True, True, False])
    leger = _Pesant(12, 120.0)
    bilan = G.veiller_en_adaptant(100, seuil_pause_go=2.0, seuil_reprise_go=3.5, periode_s=0.0, journal=tmp_path / "j.ndjson",
                                  memoire=lambda: next(lectures), dormir=lambda _s: None, vivant=lambda pid: next(vivants),
                                  descendants=lambda pid: [leger], rendre=lambda pid: None, poids_min_mo=300.0)
    assert leger.journal == [] and bilan["pauses"] == 0


def test_une_seule_lecture_haute_ne_suffit_pas_a_reprendre(tmp_path):
    """La memoire de cette machine oscille : il faut deux lectures de suite au-dessus du seuil de reprise."""
    enfant = _Pausable(11)
    _adapter(tmp_path, [1.0, 5.0, 1.0, 5.0], [enfant])
    assert enfant.journal[:1] == ["pause"] and enfant.journal.count("pause") == 1, "deja en pause : pas de seconde pause"
    encore = _Pausable(12)
    _adapter(tmp_path, [1.0, 5.0, 5.0, 9.0], [encore])
    assert encore.journal == ["pause", "reprise"]


def test_la_reprise_attend_que_la_memoire_libre_couvre_aussi_le_poids_du_labo(tmp_path):
    """Un labo en pause a rendu sa memoire : elle PARAIT libre. Le reprendre des le seuil de reprise le ferait revenir
    la prendre et retomber aussitot sous le seuil de pause. La reprise attend donc seuil de pause + poids du labo +
    marge (ici 2,0 + 2,0 + 1,5 = 5,5 Go)."""
    class _Lourd(_Pausable):
        def memory_info(self):
            return type("M", (), {"rss": int(2.0e9)})()

    enfant = _Lourd(11)
    _adapter(tmp_path, [1.0, 4.0, 4.0, 4.0, 5.4, 5.6, 5.6, 9.0], [enfant], marqueur=tmp_path / "m.txt")
    assert enfant.journal == ["pause", "reprise"]
    lignes = [json.loads(x) for x in (tmp_path / "j.ndjson").read_text(encoding="utf-8").splitlines()]
    assert lignes[0]["raison"] == "PAUSE_MEMOIRE_BASSE" and lignes[0]["poids_go"] == 2.0 and lignes[0]["reprise_a_go"] == 5.5
    assert lignes[1]["raison"] == "REPRISE_MEMOIRE_REVENUE" and lignes[1]["libre_go"] == 5.6, "pas a 4,0 ni a 5,4"
    assert "5.5 Go" in (tmp_path / "m.txt").read_text(encoding="utf-8")


def test_si_la_fenetre_se_ferme_pendant_une_pause_le_labo_est_repris(tmp_path):
    """Un processus laisse en pause par un garde qui s'en va resterait fige pour toujours."""
    enfant = _Pausable(11)
    bilan = _adapter(tmp_path, [1.0, 1.0], [enfant], tours=[True, True, False])
    assert enfant.journal == ["pause", "reprise"] and bilan["raison"] == "FENETRE_FERMEE"


def test_memoire_basse_sans_etape_lourde_rien_n_est_mis_en_pause(tmp_path):
    bilan = _adapter(tmp_path, [1.0, 1.0, 1.0], [])
    assert bilan["pauses"] == 0
    raisons = [json.loads(x)["raison"] for x in (tmp_path / "j.ndjson").read_text(encoding="utf-8").splitlines()]
    assert raisons == ["MEMOIRE_BASSE_HORS_LABO"], "dit une fois par minute, pas a chaque lecture"


def test_les_seuils_suivent_la_memoire_de_la_machine():
    """Pause sous 5 % de la RAM (jamais moins de 1,5 Go), reprise 1,5 Go plus haut : aucun chiffre fixe a 8 Go."""
    assert G.seuils_adaptes(40.0) == (2.0, 3.5)
    assert G.seuils_adaptes(16.0) == (1.5, 3.0)
    assert G.seuils_adaptes(64.0) == (3.2, 4.7)


def test_le_mode_adapte_se_choisit_par_l_option_ou_par_l_environnement(tmp_path, monkeypatch):
    appels = []
    monkeypatch.setattr(G, "identite", lambda pid, **_k: 1.0)
    monkeypatch.setattr(G, "veiller", lambda pid, **k: appels.append("arreter") or {"raison": "x"})
    monkeypatch.setattr(G, "veiller_en_adaptant", lambda pid, **k: appels.append(("adapter", k["seuil_pause_go"] < k["seuil_reprise_go"])) or {"raison": "x"})
    monkeypatch.delenv("ALINA_LAB_GARDE_ADAPTE", raising=False)
    assert G.main(["--pid", "4242", "--root", str(tmp_path)]) == 0
    assert G.main(["--pid", "4242", "--root", str(tmp_path), "--adapter"]) == 0
    monkeypatch.setenv("ALINA_LAB_GARDE_ADAPTE", "1")
    assert G.main(["--pid", "4242", "--root", str(tmp_path)]) == 0
    assert appels == ["arreter", ("adapter", True), ("adapter", True)]
