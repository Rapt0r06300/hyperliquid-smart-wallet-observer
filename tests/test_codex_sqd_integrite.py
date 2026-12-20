from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import sqd_fills as SQ


def test_un_jour_altéré_ne_prouve_pas_la_couverture(tmp_path: Path) -> None:
    rel = "comptes_du_labo/2026-11-24.parquet"
    fichier = tmp_path / SQ.TD.DOSSIER / SQ.SOURCE / rel
    fichier.parent.mkdir(parents=True)
    fichier.write_bytes(b"abc")
    preuve = {"jour": "2026-11-24", "octets": 3, "sha256": hashlib.sha256(b"abc").hexdigest()}
    assert SQ._verifier_fichiers_du_jour(tmp_path, {rel: preuve}) == []
    fichier.write_bytes(b"abd")
    assert SQ._verifier_fichiers_du_jour(tmp_path, {rel: preuve}) == [rel]
    fichier.unlink()
    assert SQ._verifier_fichiers_du_jour(tmp_path, {rel: preuve}) == [rel]


def test_un_chemin_hors_du_manifeste_est_refuse(tmp_path: Path) -> None:
    rel = "comptes_du_labo/../../secret.parquet"
    assert SQ._verifier_fichiers_du_jour(tmp_path, {rel: {"jour": "../../secret"}}) == [rel]


def test_restauration_exacte_sans_ecraser_les_octets_existants(tmp_path: Path, monkeypatch) -> None:
    rel = "comptes_du_labo/2026-11-24.parquet"
    adresses = {"0x123"}
    preuve = {"jour": "2026-11-24", "octets": 3, "sha256": hashlib.sha256(b"abc").hexdigest(),
              "blocs": [1, 2], "adresses_sha256": SQ._empreinte(adresses)}
    monkeypatch.setattr(SQ.HF, "_liste_enregistree", lambda *_: adresses)
    monkeypatch.setattr(SQ.HF, "_assez_de_place", lambda *_: None)

    def reconstruire(root, _client, _jour, _adresses, candidat, _de, _a, _compte):
        chemin = root / SQ.TD.DOSSIER / SQ.SOURCE / candidat
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_bytes(b"abc")
        return {"motifs": []}

    monkeypatch.setattr(SQ, "_un_jour", reconstruire)
    assert SQ._restaurer_absent(tmp_path, None, rel, preuve, {})
    cible = tmp_path / SQ.TD.DOSSIER / SQ.SOURCE / rel
    assert cible.read_bytes() == b"abc"
    assert not SQ._restaurer_absent(tmp_path, None, rel, preuve, {})
    assert cible.read_bytes() == b"abc"


def test_restauration_differente_conserve_le_candidat_sans_admission(tmp_path: Path, monkeypatch) -> None:
    rel = "comptes_du_labo/2026-11-24.parquet"
    adresses = {"0x123"}
    preuve = {"jour": "2026-11-24", "octets": 3, "sha256": hashlib.sha256(b"abc").hexdigest(),
              "blocs": [1, 2], "adresses_sha256": SQ._empreinte(adresses)}
    monkeypatch.setattr(SQ.HF, "_liste_enregistree", lambda *_: adresses)
    monkeypatch.setattr(SQ.HF, "_assez_de_place", lambda *_: None)

    def reconstruire(root, _client, _jour, _adresses, candidat, _de, _a, _compte):
        chemin = root / SQ.TD.DOSSIER / SQ.SOURCE / candidat
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_bytes(b"abd")
        return {"motifs": []}

    monkeypatch.setattr(SQ, "_un_jour", reconstruire)
    assert not SQ._restaurer_absent(tmp_path, None, rel, preuve, {})
    base = tmp_path / SQ.TD.DOSSIER / SQ.SOURCE
    assert not (base / rel).exists()
    assert (base / "reparations" / (preuve["sha256"] + ".parquet")).read_bytes() == b"abd"


def test_le_pilote_reutilise_une_restauration_verifiee(tmp_path: Path, monkeypatch) -> None:
    rel = "comptes_du_labo/2026-11-24.parquet"
    adresses = {"0x123"}
    digest = hashlib.sha256(b"abc").hexdigest()
    preuve = {"jour": "2026-11-24", "statut": SQ.TD.VALIDE, "octets": 3, "sha256": digest,
              "blocs": [1, 2], "adresses_sha256": SQ._empreinte(adresses)}
    base = tmp_path / SQ.TD.DOSSIER / SQ.SOURCE
    candidat = base / "reparations" / (digest + ".parquet")
    candidat.parent.mkdir(parents=True)
    candidat.write_bytes(b"abc")
    monkeypatch.setattr(SQ.TD, "manifeste", lambda *_: {"fichiers": {rel: preuve}})
    monkeypatch.setattr(SQ, "revalider", lambda *_: 0)
    monkeypatch.setattr(SQ, "_appel", lambda *_: SimpleNamespace(json=lambda: {"number": 100}))
    monkeypatch.setattr(SQ.HF, "_liste_enregistree", lambda *_: adresses)
    monkeypatch.setattr(SQ.HF, "_assez_de_place", lambda *_: None)
    resultat = SQ.executer(tmp_path, None, adresses=adresses, depuis="2026-11-24", aujourdhui="2026-11-25")
    assert resultat["restaures"] == 1 and resultat["deja_faits"] == 1
    assert (base / rel).read_bytes() == b"abc"
