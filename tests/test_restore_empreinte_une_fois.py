"""AlinaSync : une seule empreinte SHA-256 par fichier et par passage (5/12/2026).

Mesuré le 5/12 : `sync_complete_clone.py` = 2 h 04 sur 2 h 28 d'AlinaSync, sans rien télécharger (`downloaded = 0`) ;
chaque asset (21 407, 160,5 Go) était haché DEUX fois dans le même processus : au scan EXACT_SHA puis à la restauration
(SKIPPED_VERIFIED). Florent : « accélère tout » … « sans casser les données ».

Verrouille : l'empreinte rendue est TOUJOURS celle des octets du fichier ; la seconde demande sur un fichier inchangé ne
le relit pas ; un fichier modifié (même taille) est relu ; l'empreinte d'un fichier modifié PENDANT la lecture n'est pas
retenue.
"""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import restore_alina as R  # noqa: E402


def _compter_lectures(monkeypatch) -> list[str]:
    lus: list[str] = []
    vrai = Path.open

    def ouvrir(self, *a, **k):
        if a and "b" in str(a[0]) and "r" in str(a[0]):
            lus.append(self.name)
        return vrai(self, *a, **k)

    monkeypatch.setattr(Path, "open", ouvrir)
    return lus


def test_l_empreinte_est_celle_des_octets_et_n_est_calculee_qu_une_fois(tmp_path: Path, monkeypatch) -> None:
    R._EMPREINTES_DU_PROCESSUS.clear()
    f = tmp_path / "asset.zip"
    f.write_bytes(os.urandom(3 * 1024 * 1024 + 17))
    lus = _compter_lectures(monkeypatch)
    attendu = hashlib.sha256(f.read_bytes()).hexdigest()
    lus.clear()
    assert R._sha256(f) == attendu
    assert R._sha256(f) == attendu
    assert lus == ["asset.zip"], "le second appel ne relit pas un fichier inchangé"


def test_un_fichier_modifie_est_relu(tmp_path: Path) -> None:
    R._EMPREINTES_DU_PROCESSUS.clear()
    f = tmp_path / "asset.zip"
    f.write_bytes(b"a" * 1000)
    premier = R._sha256(f)
    f.write_bytes(b"b" * 1000)                                          # même taille
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert R._sha256(f) == hashlib.sha256(b"b" * 1000).hexdigest() != premier


def test_une_empreinte_prise_pendant_une_modification_n_est_pas_retenue(tmp_path: Path, monkeypatch) -> None:
    R._EMPREINTES_DU_PROCESSUS.clear()
    f = tmp_path / "asset.zip"
    f.write_bytes(b"x" * 5000)
    vrai_stat = Path.stat
    appels = {"n": 0}

    def stat_qui_bouge(self, *a, **k):
        st = vrai_stat(self, *a, **k)
        appels["n"] += 1
        if self.name == "asset.zip" and appels["n"] == 2:              # le fichier « change » pendant la lecture
            os.utime(self, ns=(st.st_atime_ns, st.st_mtime_ns + 7_000_000_000))
            return vrai_stat(self, *a, **k)
        return st

    monkeypatch.setattr(Path, "stat", stat_qui_bouge)
    R._sha256(f)
    assert str(R._windows_io_path(f)) not in R._EMPREINTES_DU_PROCESSUS
