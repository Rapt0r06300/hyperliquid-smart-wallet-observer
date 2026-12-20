"""Tâche L (15/12/2026) : le seuil de reprise suit les processus en pause ENCORE VIVANTS.

Incident du 15/12/2026 à 21:38 : 7,6 Go libres, seuil de reprise 9,22 Go. Le seuil était figé au moment de la pause
(pause + poids des processus suspendus + marge) ; un processus mort pendant la pause continuait de compter, et le labo
ne reprenait jamais. Le garde recalcule maintenant ce seuil à chaque tour avec les seuls processus encore vivants.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import garde_memoire_labo as G  # noqa: E402


class _Vif:
    """Un processus factice : vivant ou non, de poids connu (Go), comme ``psutil.Process``."""

    def __init__(self, pid, go, *, refuse_status=False, refuse_pause=False):
        self.pid, self.go, self.vivant, self.journal = pid, go, True, []
        self.refuse_status, self.refuse_pause = refuse_status, refuse_pause

    def is_running(self):
        return self.vivant

    def status(self):
        if self.refuse_status:
            raise psutil.AccessDenied(self.pid)
        if not self.vivant:
            raise psutil.NoSuchProcess(self.pid)
        return psutil.STATUS_STOPPED

    def memory_info(self):
        if not self.vivant:
            raise psutil.NoSuchProcess(self.pid)
        return type("M", (), {"rss": int(self.go * 1e9)})()

    def suspend(self):
        if self.refuse_pause:
            raise psutil.AccessDenied(self.pid)
        self.journal.append("pause")

    def resume(self):
        if not self.vivant:
            raise psutil.NoSuchProcess(self.pid)
        self.journal.append("reprise")

    def kill(self):
        self.vivant = False


def _veiller(tmp_path, mesures, descendants, *, avant_lecture=None, pause=2.0, reprise=3.5):
    """``mesures`` : mémoire libre lue à chaque tour ; ``avant_lecture(k)`` agit au tour k (mort, croissance)."""
    tour = {"k": -1}
    lectures = list(mesures)

    def memoire():
        tour["k"] += 1
        if avant_lecture is not None:
            avant_lecture(tour["k"])
        return lectures[tour["k"]]

    vivants = iter([True] * len(lectures) + [False])
    bilan = G.veiller_en_adaptant(
        100, seuil_pause_go=pause, seuil_reprise_go=reprise, periode_s=0.0, journal=tmp_path / "j.ndjson",
        memoire=memoire, dormir=lambda _s: None, vivant=lambda pid: next(vivants),
        descendants=descendants if callable(descendants) else (lambda pid: descendants), rendre=lambda pid: None)
    lignes = [json.loads(x) for x in (tmp_path / "j.ndjson").read_text(encoding="utf-8").splitlines()]
    return bilan, lignes


def _raisons(lignes):
    return [x["raison"] for x in lignes]


# ----------------------------------------------------------------------------------- un processus meurt pendant la pause

def test_incident_du_15_12_un_processus_mort_ne_compte_plus_et_le_labo_reprend(tmp_path):
    """Pause 1,7 / reprise 3,2 ; deux processus de 3,0 et 3,02 Go : seuil 9,22 Go. Le gros meurt : seuil 6,2 Go,
    et 7,6 Go libres (deux lectures) suffisent pour reprendre le survivant."""
    survivant, mort = _Vif(11, 3.0), _Vif(12, 3.02)

    def evenement(k):
        if k == 1:
            mort.vivant = False

    _bilan, lignes = _veiller(tmp_path, [1.0, 7.6, 7.6, 7.6], [survivant, mort], avant_lecture=evenement,
                              pause=1.7, reprise=3.2)
    assert lignes[0]["raison"] == "PAUSE_MEMOIRE_BASSE" and lignes[0]["reprise_a_go"] == 9.22
    recalcul = lignes[1]
    assert recalcul["raison"] == "REPRISE_RECALCULEE" and recalcul["ancien_seuil_go"] == 9.22
    assert recalcul["seuil_go"] == 6.2 and recalcul["en_pause"] == [11] and recalcul["poids_go"] == 3.0
    assert lignes[2]["raison"] == "REPRISE_MEMOIRE_REVENUE" and lignes[2]["seuil_go"] == 6.2
    assert lignes[2]["repris"] == [11], "le mort n'est pas « repris »"
    assert survivant.journal == ["pause", "reprise"] and mort.journal == ["pause"]


class _NumeroReutilise(_Vif):
    """Le numéro existe encore (un AUTRE processus l'a repris) : état et mémoire se lisent, mais ``is_running`` est faux."""

    def status(self):
        return psutil.STATUS_RUNNING

    def memory_info(self):
        return type("M", (), {"rss": int(self.go * 1e9)})()


def test_un_numero_de_processus_reutilise_ne_compte_pas_comme_vivant(tmp_path):
    a, b = _Vif(11, 2.0), _NumeroReutilise(12, 2.0)

    def evenement(k):
        if k == 1:
            b.vivant = False

    _bilan, lignes = _veiller(tmp_path, [1.0, 5.6, 5.6], [a, b], avant_lecture=evenement)
    assert lignes[0]["reprise_a_go"] == 7.5
    assert _raisons(lignes) == ["PAUSE_MEMOIRE_BASSE", "REPRISE_RECALCULEE", "REPRISE_MEMOIRE_REVENUE"]
    assert lignes[1]["seuil_go"] == 5.5


def test_un_processus_disparu_signale_par_son_etat_ne_compte_plus(tmp_path):
    """``is_running`` vrai, mémoire encore lisible, mais l'état répond « n'existe plus » : il est mort."""
    class _Etat(_Vif):
        def is_running(self):
            return True

        def memory_info(self):
            return type("M", (), {"rss": int(self.go * 1e9)})()

    a, b = _Vif(11, 2.0), _Etat(12, 2.0)

    def evenement(k):
        if k == 1:
            b.vivant = False

    _bilan, lignes = _veiller(tmp_path, [1.0, 5.6, 5.6], [a, b], avant_lecture=evenement)
    assert lignes[1]["raison"] == "REPRISE_RECALCULEE" and lignes[1]["seuil_go"] == 5.5


def test_tous_les_processus_en_pause_meurent_le_garde_ne_les_attend_plus(tmp_path):
    """Plus aucun processus vivant : la pause est finie (aucune reprise à faire) et le garde peut de nouveau mettre en
    pause l'étape suivante du labo si la mémoire manque."""
    premier, suivant = _Vif(11, 2.0), _Vif(21, 1.0)
    enfants = {"liste": [premier]}

    def evenement(k):
        if k == 1:
            premier.vivant = False
            enfants["liste"] = [suivant]

    bilan, lignes = _veiller(tmp_path, [1.0, 3.0, 1.0, 9.0, 9.0], lambda pid: enfants["liste"],
                             avant_lecture=evenement)
    assert _raisons(lignes) == ["PAUSE_MEMOIRE_BASSE", "PAUSE_FINIE_PROCESSUS_DISPARUS", "PAUSE_MEMOIRE_BASSE",
                                "REPRISE_MEMOIRE_REVENUE"]
    assert lignes[1]["disparus"] == [11] and lignes[1]["ancien_seuil_go"] == 5.5
    assert lignes[2]["reprise_a_go"] == 4.5, "seuil de la NOUVELLE pause : 2,0 + 1,0 + 1,5"
    assert bilan["pauses"] == 2 and premier.journal == ["pause"] and suivant.journal == ["pause", "reprise"]


def test_un_processus_zombie_est_mort(tmp_path):
    class _Zombie(_Vif):
        def memory_info(self):
            return type("M", (), {"rss": int(self.go * 1e9)})()

        def status(self):
            return psutil.STATUS_ZOMBIE if not self.vivant else psutil.STATUS_STOPPED

        def is_running(self):
            return True

    a, z = _Vif(11, 2.0), _Zombie(12, 2.0)

    def evenement(k):
        if k == 1:
            z.vivant = False

    _bilan, lignes = _veiller(tmp_path, [1.0, 5.6, 5.6], [a, z], avant_lecture=evenement)
    assert lignes[1]["raison"] == "REPRISE_RECALCULEE" and lignes[1]["seuil_go"] == 5.5


# ------------------------------------------------------------------------------- un processus grossit pendant la pause

def test_un_processus_qui_grossit_releve_le_seuil_de_reprise(tmp_path):
    """2,0 Go à la pause (seuil 5,5), 3,0 Go ensuite (seuil 6,5) : 6,0 Go libres ne suffisent plus."""
    p = _Vif(11, 2.0)

    def evenement(k):
        if k == 1:
            p.go = 3.0

    _bilan, lignes = _veiller(tmp_path, [1.0, 6.0, 6.0, 7.0, 7.0], [p], avant_lecture=evenement)
    assert _raisons(lignes) == ["PAUSE_MEMOIRE_BASSE", "REPRISE_RECALCULEE", "REPRISE_MEMOIRE_REVENUE"]
    assert lignes[1]["ancien_seuil_go"] == 5.5 and lignes[1]["seuil_go"] == 6.5
    assert lignes[2]["libre_go"] == 7.0, "pas à 6,0"


def test_une_lecture_haute_sous_l_ancien_seuil_ne_compte_plus_quand_le_seuil_monte(tmp_path):
    """Lecture 5,6 (au-dessus de 5,5), puis le processus grossit (seuil 6,5) : la lecture de 6,6 est la PREMIÈRE
    au-dessus du nouveau seuil ; la suivante (1,0) retombe : pas de reprise."""
    p = _Vif(11, 2.0)

    def evenement(k):
        if k == 2:
            p.go = 3.0

    _bilan, lignes = _veiller(tmp_path, [1.0, 5.6, 6.6, 1.0], [p], avant_lecture=evenement)
    assert _raisons(lignes) == ["PAUSE_MEMOIRE_BASSE", "REPRISE_RECALCULEE"], "aucune reprise sur une seule lecture"


def test_la_memoire_rendue_pendant_la_pause_n_abaisse_pas_le_seuil(tmp_path):
    """En pause, le processus rend sa mémoire physique (son rss chute) ; il la reprendra en revenant. Le seuil garde
    donc son poids d'AVANT la pause."""
    p = _Vif(11, 2.0)

    def evenement(k):
        if k == 1:
            p.go = 0.05

    _bilan, lignes = _veiller(tmp_path, [1.0, 4.0, 4.0, 5.6, 5.6], [p], avant_lecture=evenement)
    assert _raisons(lignes) == ["PAUSE_MEMOIRE_BASSE", "REPRISE_MEMOIRE_REVENUE"]
    assert lignes[1]["libre_go"] == 5.6


# -------------------------------------------------------------------------------------------------- aucun processus

def test_aucun_processus_rien_n_est_mis_en_pause_ni_recalcule(tmp_path):
    bilan, lignes = _veiller(tmp_path, [1.0, 1.0, 9.0], [])
    assert bilan["pauses"] == 0 and _raisons(lignes) == ["MEMOIRE_BASSE_HORS_LABO"]


def test_un_processus_qui_refuse_la_pause_ne_compte_pas_dans_le_poids(tmp_path):
    """Seuls les processus réellement mis en pause comptent : un refus de pause n'alourdit pas le seuil."""
    a, refus = _Vif(11, 2.0), _Vif(12, 4.0, refuse_pause=True)
    _bilan, lignes = _veiller(tmp_path, [1.0, 5.6, 5.6], [a, refus])
    assert lignes[0]["en_pause"] == [11] and lignes[0]["poids_go"] == 2.0 and lignes[0]["reprise_a_go"] == 5.5
    assert _raisons(lignes) == ["PAUSE_MEMOIRE_BASSE", "REPRISE_MEMOIRE_REVENUE"]


def test_acces_refuse_a_l_etat_le_processus_reste_compte(tmp_path):
    """Prudence : un état illisible (accès refusé) ne fait pas tomber le seuil ; la reprise attend comme avant."""
    p = _Vif(11, 2.0, refuse_status=True)
    _bilan, lignes = _veiller(tmp_path, [1.0, 5.4, 5.4, 5.6, 5.6], [p])
    assert _raisons(lignes) == ["PAUSE_MEMOIRE_BASSE", "REPRISE_MEMOIRE_REVENUE"] and lignes[1]["libre_go"] == 5.6


def test_seuil_stable_aucune_ligne_de_recalcul(tmp_path):
    """Le recalcul n'écrit au journal que si le seuil change : pas une ligne par seconde."""
    p = _Vif(11, 2.0)
    _bilan, lignes = _veiller(tmp_path, [1.0, 4.0, 4.0, 4.0, 5.6, 5.6], [p])
    assert _raisons(lignes) == ["PAUSE_MEMOIRE_BASSE", "REPRISE_MEMOIRE_REVENUE"]


def test_si_la_fenetre_se_ferme_le_survivant_est_repris_le_mort_ignore(tmp_path):
    a, b = _Vif(11, 2.0), _Vif(12, 2.0)

    def evenement(k):
        if k == 1:
            b.vivant = False

    _bilan, _lignes = _veiller(tmp_path, [1.0, 1.0], [a, b], avant_lecture=evenement)
    assert a.journal == ["pause", "reprise"] and b.journal == ["pause"]


def test_une_seconde_pause_repart_des_poids_de_ses_seuls_processus(tmp_path):
    """Après une reprise, la pause suivante ne garde rien des poids de la précédente."""
    premier, second = _Vif(11, 3.0), _Vif(12, 1.0)
    enfants = {"liste": [premier]}

    def evenement(k):
        if k == 3:
            enfants["liste"] = [second]

    _bilan, lignes = _veiller(tmp_path, [1.0, 7.0, 7.0, 1.0, 1.0, 5.0, 5.0], lambda pid: enfants["liste"],
                              avant_lecture=evenement)
    assert _raisons(lignes) == ["PAUSE_MEMOIRE_BASSE", "REPRISE_MEMOIRE_REVENUE", "PAUSE_MEMOIRE_BASSE",
                                "REPRISE_MEMOIRE_REVENUE"]
    assert lignes[2]["reprise_a_go"] == 4.5 and lignes[3]["seuil_go"] == 4.5


def test_un_processus_qui_disparait_entre_deux_lectures_ne_compte_plus(tmp_path):
    """``is_running`` encore vrai, mais le processus a disparu au moment de lire sa mémoire : il est mort."""
    class _Fuyant(_Vif):
        def is_running(self):
            return True

        def status(self):
            return psutil.STATUS_STOPPED

    a, f = _Vif(11, 2.0), _Fuyant(12, 2.0)

    def evenement(k):
        if k == 1:
            f.vivant = False

    _bilan, lignes = _veiller(tmp_path, [1.0, 5.6, 5.6], [a, f], avant_lecture=evenement)
    assert lignes[1]["raison"] == "REPRISE_RECALCULEE" and lignes[1]["seuil_go"] == 5.5 and lignes[1]["en_pause"] == [11]
