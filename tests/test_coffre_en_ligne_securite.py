"""La restauration du coffre ne doit écrire ni hors dépôt ni sur un fichier local."""
from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

from hl_observer.datasets import coffre_en_ligne as coffre


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _archive(path: Path, fichiers: dict[str, bytes]) -> bytes:
    with tarfile.open(path, "w") as archive:
        for nom, contenu in fichiers.items():
            info = tarfile.TarInfo(nom)
            info.size = len(contenu)
            archive.addfile(info, io.BytesIO(contenu))
    return path.read_bytes()


@pytest.mark.parametrize("nom", ["../hors.jsonl", "/hors", "C:/hors", "a\\b", "a//b", ".", "a/CON", "a/..", "a/b."])
def test_extraction_refuse_chemin_non_canonique(tmp_path, nom):
    racine = tmp_path / "repo"
    racine.mkdir()
    archive = tmp_path / "piece.tar"
    _archive(archive, {nom: b"data"})
    with pytest.raises(coffre.PieceRefusee):
        coffre.extraire(racine, archive, {nom: _sha(b"data")}, tag="test", piece="piece.tar")
    assert not list(racine.iterdir())
    assert not (tmp_path / "hors.jsonl").exists()


def test_frere_invalide_refuse_avant_telechargement(tmp_path):
    racine = tmp_path / "repo"
    racine.mkdir()
    fichiers = {"safe/a.jsonl": b"a", "../hors.jsonl": b"b"}
    brut = _archive(tmp_path / "piece.tar", fichiers)
    index = racine / coffre.INDEX
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps({
        "tag": "test", "piece": "piece.tar", "sha256_piece": _sha(brut), "taille_piece": len(brut),
        "fichiers": [{"chemin": n, "sha256": _sha(b), "octets": len(b)} for n, b in fichiers.items()],
    }) + "\n", encoding="utf-8")
    def interdit(*args):
        pytest.fail("aucun téléchargement ne doit commencer")
    bilan = coffre.ramener(racine, ["safe/a.jsonl"], telecharger=interdit)
    assert bilan["refuses"] and not bilan["rendus"]
    assert not (tmp_path / "hors.jsonl").exists()


@pytest.mark.parametrize("contenu", ['{"incomplet":', '{"fichiers": []}\n', 'null\n'])
def test_index_corrompu_refuse_sans_ecriture(tmp_path, contenu):
    index = tmp_path / coffre.INDEX
    index.parent.mkdir(parents=True)
    index.write_text(contenu, encoding="utf-8")
    bilan = coffre.ramener(tmp_path, ["safe/a.jsonl"], telecharger=lambda *args: pytest.fail("réseau interdit"))
    assert bilan["refuses"] and not bilan["rendus"]
    assert not (tmp_path / "safe").exists()


@pytest.mark.parametrize("champ", ["tag", "piece", "morceau"])
def test_nom_de_release_ou_piece_invalide_refuse(tmp_path, champ):
    ligne = {"tag": "test", "piece": "piece.tar", "sha256_piece": "a" * 64, "taille_piece": 1,
             "fichiers": [{"chemin": "safe/a.jsonl", "sha256": "b" * 64, "octets": 1}]}
    if champ == "morceau":
        ligne["morceaux"] = [{"nom": "../hors", "sha256": "c" * 64, "taille": 1}]
    else:
        ligne[champ] = "../hors"
    index = tmp_path / coffre.INDEX
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps(ligne) + "\n", encoding="utf-8")
    bilan = coffre.ramener(tmp_path, ["safe/a.jsonl"], telecharger=lambda *args: pytest.fail("réseau interdit"))
    assert bilan["refuses"] and not bilan["rendus"]


def test_fichier_local_apparu_pendant_publication_preserve(tmp_path, monkeypatch):
    racine = tmp_path / "repo"
    racine.mkdir()
    archive = tmp_path / "piece.tar"
    _archive(archive, {"safe/a.jsonl": b"archive"})
    link = coffre.os.link
    def concurrence(source, cible):
        Path(cible).write_bytes(b"modification locale")
        return link(source, cible)
    monkeypatch.setattr(coffre.os, "link", concurrence)
    with pytest.raises(coffre.PieceRefusee, match="conflit"):
        coffre.extraire(racine, archive, {"safe/a.jsonl": _sha(b"archive")}, tag="test", piece="piece.tar")
    assert (racine / "safe/a.jsonl").read_bytes() == b"modification locale"
    assert list((racine / "safe").iterdir()) == [racine / "safe/a.jsonl"]


def test_fichier_identique_apparu_pendant_publication_accepte_sans_remplacement(tmp_path, monkeypatch):
    racine = tmp_path / "repo"
    racine.mkdir()
    archive = tmp_path / "piece.tar"
    _archive(archive, {"safe/a.jsonl": b"archive"})
    link = coffre.os.link
    def concurrence(source, cible):
        Path(cible).write_bytes(b"archive")
        return link(source, cible)
    monkeypatch.setattr(coffre.os, "link", concurrence)
    assert coffre.extraire(racine, archive, {"safe/a.jsonl": _sha(b"archive")}, tag="test", piece="piece.tar") == []
    assert (racine / "safe/a.jsonl").read_bytes() == b"archive"
