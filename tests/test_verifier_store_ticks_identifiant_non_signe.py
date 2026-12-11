"""10/12/2026 — 4 « anomalies » du magasin de ticks revenaient à CHAQUE passage (SHA_CHANGED_DURING_READ,
manifest_changed_during_read, INVENTORY_CHANGED_DURING_SCAN) alors que rien n'écrivait et que SHA et taille étaient
justes. Cause : le listage NTFS lisait l'identifiant de fichier (FileId) comme un entier SIGNÉ, ``os.stat`` le rend
NON SIGNÉ ; pour un identifiant dont le bit de poids fort vaut 1 (numéro de séquence NTFS ≥ 0x8000), les deux
empreintes différaient de 2**64 : « a changé pendant la lecture », à chaque fois, sur un fichier intact."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))

import verifier_store_ticks as V  # noqa: E402

pytestmark = pytest.mark.skipif(os.name != "nt", reason="listage NTFS : Windows seulement")


def _structure_du_listage(tmp_path: Path):
    (tmp_path / "f").write_text("x", encoding="utf-8")
    assert V._snapshot_repertoire_ntfs(tmp_path) is not None          # construit l'API une fois
    return V._snapshot_repertoire_ntfs._api[1]


def test_un_identifiant_au_bit_de_poids_fort_reste_le_meme_entier_que_os_stat(tmp_path):
    entree = _structure_du_listage(tmp_path)()
    identifiant = 16_256_868_754_900_768_326                          # vu sur un vrai lot du magasin (> 2**63)
    entree.FileId = identifiant
    assert int(entree.FileId) == identifiant


def test_le_listage_et_le_fichier_donnent_la_meme_empreinte(tmp_path):
    for i in range(20):
        (tmp_path / f"lot{i}.jsonl.gz").write_bytes(b"x" * (i + 1))
    entrees, _empreinte_dossier, _complet = V._snapshot_repertoire_ntfs(tmp_path)
    for i in range(20):
        nom = f"lot{i}.jsonl.gz"
        assert entrees[nom][2] == V._empreinte_fichier(tmp_path / nom)


def test_la_taille_d_un_dossier_tenue_en_retard_par_ntfs_ne_fait_pas_croire_a_un_changement(tmp_path, monkeypatch):
    """10/12/2026 : `bitget_public_ws/ticker/AAOIUSDT/shards`, rien n'écrivant, a vu sa « taille » passer de 0 à
    12 845 056 entre deux listages à une seconde d'écart (donnée de dossier tenue en retard par NTFS) : « dossier changé
    pendant le parcours » à chaque passe. Un ajout, un retrait ou un renommage change l'heure d'écriture et l'heure de
    changement du dossier : ce sont elles qui comptent."""
    (tmp_path / "lot.jsonl.gz").write_bytes(b"x")
    _entrees, avant, _ = V._snapshot_repertoire_ntfs(tmp_path)
    vrai_stat = Path.stat

    def stat_taille_gonflee(self, *a, **k):
        resultat = vrai_stat(self, *a, **k)
        if self != tmp_path:
            return resultat

        class TailleGonflee:                                         # tout le vrai résultat, sauf st_size
            st_size = 12_845_056

            def __getattr__(self, nom):
                return getattr(resultat, nom)

        return TailleGonflee()

    monkeypatch.setattr(Path, "stat", stat_taille_gonflee)
    _entrees, apres, _ = V._snapshot_repertoire_ntfs(tmp_path)
    assert apres == avant


def test_un_lot_ajoute_change_bien_l_empreinte_du_dossier(tmp_path):
    import time

    (tmp_path / "lot1.jsonl.gz").write_bytes(b"x")
    _e, avant, _ = V._snapshot_repertoire_ntfs(tmp_path)
    time.sleep(0.05)
    (tmp_path / "lot2.jsonl.gz").write_bytes(b"y")
    _e, apres, _ = V._snapshot_repertoire_ntfs(tmp_path)
    assert apres != avant
