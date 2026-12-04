"""Remplacer un fichier sous Windows sans tomber quand un autre programme le lit (4/12/2026).

Trace du Certificateur à 07:34:18 : PermissionError [WinError 5] « Accès refusé » au renommage LOCAL_INDEX.json.partial
-> LOCAL_INDEX.json. Sous Windows, un fichier ouvert par un lecteur (le labo relit l'index à chaque tranche ; l'antivirus)
ne peut pas être remplacé à cet instant. Trois passages en sont morts. Toute la chaîne du Certificateur passe désormais
par ``remplacer`` : il réessaie, puis rend l'erreur d'origine si le fichier reste tenu.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

from hl_observer.ops import remplacement_patient as R


def test_le_remplacement_attend_que_le_lecteur_lache_le_fichier(tmp_path: Path) -> None:
    cible, source = tmp_path / "INDEX.json", tmp_path / "INDEX.json.tmp"
    cible.write_text("ancien", encoding="utf-8")
    source.write_text("nouveau", encoding="utf-8")
    lecteur = cible.open("rb")
    threading.Timer(0.8, lecteur.close).start()
    R.remplacer(source, cible)
    assert cible.read_text(encoding="utf-8") == "nouveau" and not source.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="le verrou de lecture n'existe que sous Windows")
def test_un_fichier_tenu_trop_longtemps_rend_l_erreur_et_garde_l_ancien(tmp_path: Path) -> None:
    cible, source = tmp_path / "INDEX.json", tmp_path / "INDEX.json.tmp"
    cible.write_text("ancien", encoding="utf-8")
    source.write_text("nouveau", encoding="utf-8")
    attentes: list[float] = []
    with cible.open("rb"), pytest.raises(PermissionError):
        R.remplacer(source, cible, essais=4, dormir=attentes.append)
    assert cible.read_text(encoding="utf-8") == "ancien" and source.exists()
    assert attentes == [0.25, 0.5, 0.75], "attentes croissantes entre les essais, aucune après le dernier"


def test_les_etapes_du_certificateur_passent_toutes_par_le_remplacement_patient() -> None:
    racine = Path(__file__).resolve().parents[1]
    for rel in ("tools/sceller_coffre_local.py", "tools/catalogue_labo.py", "tools/cryptohftdata_compacteur.py",
                "tools/rattrapage_complet.py", "src/hl_observer/ops/rattrapage_coffre.py"):
        texte = (racine / rel).read_text(encoding="utf-8")
        nus = [ligne.strip() for ligne in texte.splitlines()
               if "os.replace(" in ligne and "remplacement_patient" not in ligne and not ligne.strip().startswith("#")]
        assert not nus, f"{rel} remplace encore un fichier sans patience : {nus}"
