"""L'empreinte d'un fichier AU REPOS n'est calculee qu'une fois par processus (19/12/2026).

MESURE DU 19/12/2026 : la phase 2 reverifiait l'empreinte SHA-256 de chaque tranche a chaque relecture du corpus
(jusqu'a une douzaine de fois ~78 Go avant le premier essai). Un fichier dont la taille, l'heure de modification et
l'identite n'ont pas bouge n'a pas change ; comme git, on ne fait confiance qu'a un fichier modifie au moins 2 s avant
le calcul (une ecriture plus tardive porte forcement une autre heure). Tout le reste est recalcule.
"""
from __future__ import annotations

import builtins
import hashlib
import os
import time
from pathlib import Path

import pytest

from hl_observer.backtesting import copy_vault_labo_serialisation as S


@pytest.fixture(autouse=True)
def _memoire_vide():
    S._EMPREINTES_VUES.clear()
    yield
    S._EMPREINTES_VUES.clear()


def _ouvertures(monkeypatch) -> list[str]:
    vues: list[str] = []
    vrai = builtins.open

    def ouvrir(chemin, *args, **kwargs):
        vues.append(str(chemin))
        return vrai(chemin, *args, **kwargs)

    monkeypatch.setattr(S, "open", ouvrir, raising=False)
    return vues


def _vieillir(chemin: Path, secondes: float = 60.0) -> None:
    passe = time.time() - secondes
    os.utime(chemin, (passe, passe))


def test_un_fichier_au_repos_n_est_lu_qu_une_fois(tmp_path: Path, monkeypatch) -> None:
    f = tmp_path / "carnets.jsonl"
    f.write_bytes(b"x" * 3_000_000)
    _vieillir(f)
    vues = _ouvertures(monkeypatch)
    attendu = hashlib.sha256(b"x" * 3_000_000).hexdigest()
    assert S._empreinte(f) == attendu
    assert S._empreinte(f) == attendu
    assert S._empreinte(Path(str(f))) == attendu
    assert len(vues) == 1


def test_un_fichier_modifie_est_recalcule(tmp_path: Path, monkeypatch) -> None:
    f = tmp_path / "metaordres.jsonl"
    f.write_bytes(b"avant")
    _vieillir(f, 120)
    assert S._empreinte(f) == hashlib.sha256(b"avant").hexdigest()
    f.write_bytes(b"apres")                    # meme taille, contenu different, heure nouvelle
    _vieillir(f, 30)
    assert S._empreinte(f) == hashlib.sha256(b"apres").hexdigest()


def test_un_fichier_remplace_par_un_autre_est_recalcule(tmp_path: Path) -> None:
    f, neuf = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    f.write_bytes(b"un")
    neuf.write_bytes(b"de")
    passe = time.time() - 90
    os.utime(f, (passe, passe))
    os.utime(neuf, (passe, passe))             # meme taille, meme heure : seule l'identite du fichier change
    assert S._empreinte(f) == hashlib.sha256(b"un").hexdigest()
    os.replace(neuf, f)
    assert S._empreinte(f) == hashlib.sha256(b"de").hexdigest()


def test_un_fichier_trop_recent_n_est_jamais_garde(tmp_path: Path, monkeypatch) -> None:
    f = tmp_path / "frais.jsonl"
    f.write_bytes(b"frais")
    vues = _ouvertures(monkeypatch)
    S._empreinte(f)
    S._empreinte(f)
    assert len(vues) == 2
    assert not S._EMPREINTES_VUES


def test_un_fichier_absent_leve_comme_avant(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        S._empreinte(tmp_path / "absent.jsonl")
