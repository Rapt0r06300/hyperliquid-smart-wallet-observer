"""Régressions sur les conflits distants et la réutilisation des caches cloud."""
import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from tools import collectes_cloud_vers_releases as C


def _sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("données.jsonl", b"verified\n")
    return buf.getvalue()


class GitHubFixture:
    def __init__(self):
        self.data = _zip()
        self.remote = {"wf__42__data.zip": {"digest": _sha(self.data)}}
        self.sent = []

    def runs(self, workflow, depuis):
        return [{"id": 42, "cree": "2026-12-15T00:00:00Z"}]

    def artefacts_du_run(self, run_id):
        return [{"id": 1, "name": "data", "digest": _sha(self.data)}]

    def pieces(self, tag):
        return self.remote

    def telecharger_piece(self, tag, nom, chemin):
        Path(chemin).write_bytes(self.data)

    def envoyer(self, tag, chemin):
        self.sent.append(chemin)


def test_cache_corrompu_refuse_et_preserve(tmp_path):
    gh = GitHubFixture()
    premier = C.rapatrier_fenetre(gh, "wf", depuis="2026-12-01", dossier=tmp_path)
    cache = premier["dossiers"][0]
    (cache / "données.jsonl").write_bytes(b"corrupt!\n")
    second = C.rapatrier_fenetre(gh, "wf", depuis="2026-12-01", dossier=tmp_path)
    assert second["dossiers"] == [] and len(second["refuses"]) == 1
    assert (cache / "données.jsonl").read_bytes() == b"corrupt!\n"


def test_cache_identique_reconnu_et_fichier_supplementaire_refuse(tmp_path):
    gh = GitHubFixture()
    cache = C.rapatrier_fenetre(gh, "wf", depuis="2026-12-01", dossier=tmp_path)["dossiers"][0]
    assert C.rapatrier_fenetre(gh, "wf", depuis="2026-12-01", dossier=tmp_path)["deja"] == 1
    (cache / "intrus.jsonl").write_bytes(b"x")
    assert C.rapatrier_fenetre(gh, "wf", depuis="2026-12-01", dossier=tmp_path)["refuses"]


def test_conflit_distant_n_est_jamais_ecrase(tmp_path):
    gh = GitHubFixture()
    gh.remote["wf__42__data.zip"]["digest"] = _sha(b"other")
    bilan = C.archiver(gh, ["wf"], depuis="2026-12-01", dossier=tmp_path)
    assert not gh.sent
    assert bilan["problemes"][0]["raison"] == "CONFLIT_PIECE_DISTANTE_PRESERVEE"


def test_empreinte_source_absente_ne_vaut_pas_identite(tmp_path):
    gh = GitHubFixture()
    gh.artefacts_du_run = lambda _: [{"id": 1, "name": "data", "digest": None}]
    gh.remote["wf__42__data.zip"]["digest"] = None
    bilan = C.archiver(gh, ["wf"], depuis="2026-12-01", dossier=tmp_path)
    assert not gh.sent and bilan["refuses"] == 1 and bilan["deja"] == 0


def test_rapatrier_ne_remplace_pas_un_fichier_local_different(tmp_path):
    gh = GitHubFixture()
    chemin = tmp_path / "wf__42__data.zip"
    chemin.write_bytes(b"local")
    with pytest.raises(C.PieceRefusee):
        C.rapatrier(gh, "tag", chemin.name, tmp_path)
    assert chemin.read_bytes() == b"local"


def test_archivage_ne_supprime_pas_un_fichier_local_homonyme(tmp_path):
    gh = GitHubFixture()
    gh.remote = None
    gh.creer_release = lambda *args: setattr(gh, "remote", {})
    gh.telecharger_artefact = lambda aid, chemin: chemin.write_bytes(gh.data)
    gh.envoyer = lambda tag, chemin: gh.remote.update({chemin.name: {"digest": _sha(chemin.read_bytes())}})
    local = tmp_path / "wf__42__data.zip"
    local.write_bytes(b"a conserver")
    assert C.archiver(gh, ["wf"], depuis="2026-12-01", dossier=tmp_path)["archives"] == 1
    assert local.read_bytes() == b"a conserver"


def test_cli_github_respecte_le_chemin_demande_sans_clobber(tmp_path, monkeypatch):
    from types import SimpleNamespace

    def run(args, **kwargs):
        assert "--clobber" not in args
        dossier = Path(args[args.index("--dir") + 1])
        (dossier / args[args.index("--pattern") + 1]).write_bytes(b"remote")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(C.subprocess, "run", run)
    cible = tmp_path / "piece.zip.123"
    C.GitHubParGh().telecharger_piece("tag", "piece.zip", cible)
    assert cible.read_bytes() == b"remote"
    with pytest.raises(FileExistsError):
        C.GitHubParGh().telecharger_piece("tag", "piece.zip", cible)
    assert cible.read_bytes() == b"remote"
