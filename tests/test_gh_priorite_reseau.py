"""20/12/2026 06:05 — LES « gh » (RÉSEAU SEULEMENT) PASSENT UN CRAN AU-DESSUS DES CALCULS.

Mesure sur le PC (processeur à 99 % sur 16 cœurs, collecteurs et envois en priorité basse) : le « gh release download »
de l'envoi tirait 0,4 puis 0,1 Mo/s en priorité basse, et 2,4 Mo/s en sous-normale pour 3 % d'un cœur. Il n'est pas
limité par le réseau mais par l'ordonnanceur. Chaque « gh » lancé par ``GitHubParGh`` part donc en priorité
sous-normale (Windows) ; les Python qui calculent (empreintes, tar) restent en basse. Hors Windows : rien ne change."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import collectes_cloud_vers_releases as CC  # noqa: E402

ATTENDU = int(getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))


class Rendu:
    returncode, stdout, stderr = 0, '{"id": 1}', ""


@pytest.fixture
def appels(monkeypatch):
    vus = []

    def faux_run(args, **kw):
        vus.append((args, kw))
        if "download" in args:
            dossier = Path(args[args.index("--dir") + 1])
            (dossier / args[args.index("--pattern") + 1]).write_bytes(b"x")
        return Rendu()

    monkeypatch.setattr(CC.subprocess, "run", faux_run)
    return vus


def test_chaque_gh_part_un_cran_au_dessus_des_calculs(appels, tmp_path) -> None:
    gh = CC.GitHubParGh("Rapt0r06300/donnees-privees-labo")
    gh.creer_release("t.prive", "t", "n")
    gh.envoyer("t.prive", tmp_path / "a.tar")
    gh.telecharger_piece("t.prive", "a.tar", tmp_path / "sortie" / "a.tar")
    gh._api("repos/x/releases/tags/t")
    gh.renommer_piece(5, "b.tar")
    with open(tmp_path / "z.zip", "wb"):
        pass
    gh.telecharger_artefact(7, tmp_path / "art.zip")
    assert len(appels) == 6
    assert all(kw.get("creationflags", 0) == ATTENDU for _args, kw in appels)


@pytest.mark.skipif(sys.platform != "win32", reason="classes de priorité Windows")
def test_sous_windows_c_est_bien_la_priorite_sous_normale() -> None:
    assert CC.PRIORITE_GH == subprocess.BELOW_NORMAL_PRIORITY_CLASS != 0
