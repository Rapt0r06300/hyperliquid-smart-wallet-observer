"""Intégration locale du téléchargement exclusif avec la restauration du coffre."""
import hashlib
from pathlib import Path
from types import SimpleNamespace

from hl_observer.datasets import coffre_en_ligne as coffre
from tools import collectes_cloud_vers_releases as github


def test_telechargement_coffre_avec_destination_temporaire_existante(tmp_path, monkeypatch):
    donnees = [b"premiere partie", b"seconde partie"]
    noms = ["piece.tar.001", "piece.tar.002"]

    def sha(data):
        return hashlib.sha256(data).hexdigest()

    def lancer(args, **kwargs):
        dossier = Path(args[args.index("--dir") + 1])
        nom = args[args.index("--pattern") + 1]
        (dossier / nom).write_bytes(donnees[noms.index(nom)])
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(github.subprocess, "run", lancer)
    morceaux = [{"nom": nom, "sha256": sha(data)} for nom, data in zip(noms, donnees, strict=True)]
    cible = tmp_path / "assemble.tar"
    coffre.telecharger_piece_entiere(github.GitHubParGh().telecharger_piece, "tag", "piece.tar", morceaux,
                                    sha(b"".join(donnees)), cible)
    assert cible.read_bytes() == b"".join(donnees)


def test_telechargement_coffre_refuse_morceau_corrompu_et_nettoie(tmp_path, monkeypatch):
    import pytest

    def lancer(args, **kwargs):
        dossier = Path(args[args.index("--dir") + 1])
        (dossier / args[args.index("--pattern") + 1]).write_bytes(b"corrompu")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(github.subprocess, "run", lancer)
    attendu = hashlib.sha256(b"original").hexdigest()
    cible = tmp_path / "assemble.tar"
    with pytest.raises(coffre.PieceRefusee):
        coffre.telecharger_piece_entiere(github.GitHubParGh().telecharger_piece, "tag", "piece.tar",
                                        [{"nom": "piece.tar.001", "sha256": attendu}], attendu, cible)
    assert list(tmp_path.iterdir()) == []


def test_verification_echantillon_reelle_avec_client_gh_simule(tmp_path, monkeypatch):
    import io
    import tarfile

    from tools import donnees_vers_releases as dvr

    contenu = b"donnees du coffre"
    tampon = io.BytesIO()
    with tarfile.open(fileobj=tampon, mode="w") as archive:
        fichier = tarfile.TarInfo("runtime/data/exemple.jsonl")
        fichier.size = len(contenu)
        archive.addfile(fichier, io.BytesIO(contenu))
    piece = tampon.getvalue()
    def sha(data):
        return hashlib.sha256(data).hexdigest()
    index = {("tag", "piece.tar"): {"sha256_piece": sha(piece),
              "morceaux": [{"nom": "piece.tar", "sha256": sha(piece)}],
              # 16/12 14:5x : la vérification relit aussi la TAILLE (« octets », toujours écrite par l'envoi : 0 absente
              # sur 1,34 M de fichiers lus du vrai index) ; ce test d'avant le contrôle de 14:30 ne la donnait pas.
              "fichiers": [{"chemin": fichier.name, "sha256": sha(contenu), "octets": len(contenu)}]}}

    def lancer(args, **kwargs):
        dossier = Path(args[args.index("--dir") + 1])
        (dossier / args[args.index("--pattern") + 1]).write_bytes(piece)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(github.subprocess, "run", lancer)
    monkeypatch.setattr(dvr, "_pieces_de_l_index", lambda *args: index)
    bilan = dvr.verifier_echantillon(github.GitHubParGh(), tmp_path, tmp_path / "tmp", graine=1)
    assert bilan == {"verifiees": 1, "ecarts": [], "total_pieces": 1}
    assert dvr.derniere_verification(tmp_path)["pieces"] == ["tag/piece.tar"]
