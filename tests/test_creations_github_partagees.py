"""20/12/2026 — LA LIMITE DE GITHUB PARTAGÉE AU PLUS JUSTE.

GitHub accepte environ 500 créations par heure (releases, pièces) pour le compte. Un refus ARRÊTE net l'envoi des
données locales. Jusqu'ici, la copie public → privé ralentissait à une pièce toutes les 24 s dès que l'envoi du labo
tenait son verrou, même pendant ses heures de liste, de vérification ou de retrait, sans aucune création. Mesure de
05:13 : 1 pièce toutes les ~23 s, réseau à 1 Mo/s, et 5 769 releases publiques encore à copier.

Désormais chaque création passe par un journal partagé (``CREATIONS_GITHUB``), écrit par le client GitHub de l'envoi
AVANT chaque tentative. La copie y lit la place qui reste sous un budget prudent (400 par heure, 30 par minute) et ne
garde ses 24 s que si l'envoi qui tient le verrou n'écrit pas ce journal (code d'avant)."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import copier_public_vers_prive as C  # noqa: E402
import donnees_vers_releases as DV  # noqa: E402
import labo_envoi_github as E  # noqa: E402
from test_copier_public_vers_prive import FauxGH, _copier  # noqa: E402

CEL = DV.CEL
PROPRIO = CEL.DEPOT_PRIVE.split("/")[0]


def _api(chemin: str):
    if chemin.endswith("/collaborators?per_page=100"):
        return [{"login": PROPRIO}]
    if chemin.endswith("/invitations?per_page=100"):
        return []
    return {"private": True, "owner": {"login": PROPRIO}, "forks_count": 0}


class Prive:
    depot = CEL.DEPOT_PRIVE

    def __init__(self, panne: bool = False) -> None:
        self.panne, self.appels = panne, []

    def creer_release(self, tag, titre, notes):
        self.appels.append(("release", tag))

    def envoyer(self, tag, chemin):
        self.appels.append(("piece", tag))
        if self.panne:
            raise RuntimeError("HTTP 502 pendant l'envoi")

    def pieces(self, tag):
        return {}


def _journal(root: Path) -> list[dict]:
    chemin = root / DV.CREATIONS_GITHUB
    return [json.loads(x) for x in chemin.read_text(encoding="utf-8").splitlines()] if chemin.exists() else []


# ------------------------------------------------------------------------------- l'envoi écrit chaque création
def test_le_client_de_l_envoi_inscrit_son_debut_puis_chaque_tentative_de_creation(tmp_path) -> None:
    gh = DV.GitHubDeuxDepots(None, Prive(), api=_api, journal=tmp_path / DV.CREATIONS_GITHUB)
    gh.creer_release("tiers-x.prive", "t", "n")
    gh.envoyer("tiers-x.prive", tmp_path / "a.tar")
    gh.pieces("tiers-x.prive")
    lignes = _journal(tmp_path)
    assert [x["quoi"] for x in lignes] == ["debut", "release", "piece"]
    assert {x["pid"] for x in lignes} == {os.getpid()}
    assert all(abs(x["t"] - time.time()) < 60 for x in lignes)


def test_une_tentative_ratee_compte_aussi_car_github_peut_l_avoir_comptee(tmp_path) -> None:
    gh = DV.GitHubDeuxDepots(None, Prive(panne=True), api=_api, journal=tmp_path / DV.CREATIONS_GITHUB)
    with pytest.raises(RuntimeError):
        gh.envoyer("tiers-x.prive", tmp_path / "a.tar")
    assert [x["quoi"] for x in _journal(tmp_path)] == ["debut", "piece"]


def test_sans_journal_le_client_n_ecrit_rien(tmp_path) -> None:
    gh = DV.GitHubDeuxDepots(None, Prive(), api=_api)
    gh.envoyer("tiers-x.prive", tmp_path / "a.tar")
    assert not (tmp_path / DV.CREATIONS_GITHUB).exists()


def test_le_main_de_l_envoi_donne_le_journal_a_son_client(tmp_path, monkeypatch) -> None:
    vus = []
    monkeypatch.setattr(DV, "client_github", lambda seulement, **kw: vus.append(kw.get("journal")) or (_ for _ in ()).throw(SystemExit(0)))
    with pytest.raises(SystemExit):
        DV.main(["--verifier-echantillon", "--seulement", "coffre", "--racine", str(tmp_path)])
    assert vus == [tmp_path / DV.CREATIONS_GITHUB]


# ------------------------------------------------------------------------------------- le budget, au plus juste
def test_sous_le_budget_aucune_attente() -> None:
    assert C.attente_budget([1000.0 - 10 * k for k in range(50)], 1000.0) == 0.0


def test_budget_de_l_heure_plein_on_attend_que_la_plus_vieille_creation_sorte_de_l_heure() -> None:
    maintenant = 10_000.0
    instants = [maintenant - 3590.0 + k for k in range(C.BUDGET_HEURE)]       # la plus vieille a 3 590 s
    assert C.attente_budget(instants, maintenant) == pytest.approx(10.0, abs=0.01)


def test_budget_de_la_minute_plein_on_attend_que_la_minute_se_vide() -> None:
    maintenant = 10_000.0
    instants = [maintenant - 50.0 + k * 0.1 for k in range(C.BUDGET_MINUTE)]   # la plus vieille a 50 s
    assert C.attente_budget(instants, maintenant) == pytest.approx(10.0, abs=0.01)


def test_les_creations_de_plus_d_une_heure_ne_comptent_plus() -> None:
    maintenant = 10_000.0
    assert C.attente_budget([maintenant - 3601.0] * 5000, maintenant) == 0.0


# ------------------------------------------------------------------------------------- la lecture du journal
def test_le_journal_est_lu_par_morceaux_et_garde_les_debuts_meme_anciens(tmp_path) -> None:
    chemin = tmp_path / DV.CREATIONS_GITHUB
    chemin.parent.mkdir(parents=True)
    chemin.write_text(json.dumps({"t": 100.0, "pid": 7, "quoi": "debut"}) + "\npas du json\n"
                      + json.dumps({"t": 5000.0, "pid": 7, "quoi": "piece"}) + "\n" + '{"t": 5001.0, "pid"', encoding="utf-8")
    j = C.JournalCreations(chemin)
    j.lire()
    assert j.connait(7) and not j.connait(8)
    assert j.recentes(6000.0) == [5000.0]                       # la ligne pas finie n'est pas lue
    with open(chemin, "a", encoding="utf-8") as f:
        f.write(': 7, "quoi": "piece"}\n')
    j.lire()
    assert j.recentes(6000.0) == [5000.0, 5001.0]
    assert j.recentes(8600.5) == [5001.0]                       # à 8 600,5 : 5000 a plus d'une heure, 5001 non


def test_un_envoi_qui_tient_le_verrou_sans_ecrire_le_journal_garde_la_prudence_d_avant(tmp_path) -> None:
    (tmp_path / E.VERROU).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / E.VERROU).write_text(json.dumps({"pid": os.getpid(), "ts": time.time()}), encoding="utf-8")
    lire = C.creations_partagees(tmp_path)
    assert lire() is None                                       # envoi du code d'avant : 24 s comme avant
    DV.noter_creation(tmp_path / DV.CREATIONS_GITHUB, "debut")
    DV.noter_creation(tmp_path / DV.CREATIONS_GITHUB, "piece")
    assert len(lire()) == 1                                     # il écrit le journal : ses créations (pas « debut »)


def test_sans_envoi_du_labo_le_journal_suffit(tmp_path) -> None:
    lire = C.creations_partagees(tmp_path)
    assert lire() == []
    DV.noter_creation(tmp_path / DV.CREATIONS_GITHUB, "piece")
    assert len(lire()) == 1


# ------------------------------------------------------------------------------------- la copie s'y règle
def _horloges():
    temps, attentes = [0.0], []

    def dormir(s):
        attentes.append(s)
        temps[0] += s
    return temps, attentes, dormir


def test_envoi_du_labo_sans_creation_la_copie_garde_son_propre_rythme_de_12_s(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A", "b.tar": b"B", "c.tar": b"C"}})
    temps, attentes, dormir = _horloges()
    bilan = _copier(tmp_path, gh, pause_s=12.0, dormir=dormir, horloge=lambda: temps[0],
                    envoi_du_labo=lambda: True, creations=lambda: [], horloge_murale=lambda: 1_000_000.0 + temps[0])
    assert bilan["copies"] == 3 and attentes == [12.0, 12.0]


def test_envoi_du_labo_du_code_d_avant_la_copie_garde_ses_24_s(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A", "b.tar": b"B", "c.tar": b"C"}})
    temps, attentes, dormir = _horloges()
    bilan = _copier(tmp_path, gh, pause_s=12.0, dormir=dormir, horloge=lambda: temps[0],
                    envoi_du_labo=lambda: True, creations=lambda: None, horloge_murale=lambda: 1_000_000.0 + temps[0])
    assert bilan["copies"] == 3 and attentes == [C.PAUSE_PENDANT_ENVOI_S, C.PAUSE_PENDANT_ENVOI_S]


def test_budget_plein_la_copie_attend_la_place_avant_de_creer(tmp_path) -> None:
    gh = FauxGH({"ticks-locaux-x": {"a.tar": b"A"}})
    temps, attentes, dormir = _horloges()
    mur = lambda: 1_000_000.0 + temps[0]                                       # noqa: E731
    plein = [1_000_000.0 - 3595.0 + k for k in range(C.BUDGET_HEURE)]        # la plus vieille sort dans 5 s
    bilan = _copier(tmp_path, gh, pause_s=12.0, dormir=dormir, horloge=lambda: temps[0],
                    envoi_du_labo=lambda: True, creations=lambda: plein, horloge_murale=mur)
    assert bilan["copies"] == 1
    assert sum(attentes) == pytest.approx(5.0, abs=0.05) and gh.envois
