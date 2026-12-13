"""Un outil LOURD du labo cède le disque aux collecteurs (12/12/2026).

Mesure du 12/12/2026 00:45 : les juges du labo (priorité CPU « inactive ») écrivaient 32 Mo/s de fichiers
temporaires avec une priorité DISQUE normale ; le collecteur natif, dont chaque manifeste finit par un fsync,
est tombé à 0,6 s par manifeste et a cessé de battre pendant plus de dix minutes. Sous Windows, la classe de
priorité CPU n'abaisse pas la priorité d'entrées-sorties : il faut la poser à part, sur tout l'arbre.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import psutil
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import labo_autonome_machine as machine  # noqa: E402

pytestmark = pytest.mark.skipif(os.name != "nt", reason="priorité disque Windows")

SONDE = (
    "import os, subprocess, sys, time, psutil\n"
    "petit = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(3)'])\n"
    "time.sleep(1.5)\n"
    "print(psutil.Process().ionice(), psutil.Process(petit.pid).ionice(), flush=True)\n"
    "petit.wait()\n"
)


def test_un_outil_lourd_et_ses_enfants_passent_en_priorite_disque_tres_basse(tmp_path):
    sortie = tmp_path / "sonde.txt"

    bilan = machine.lancer_un_outil([sys.executable, "-c", SONDE], lourd=True, sortie=sortie, racine=tmp_path,
                                    periode_s=0.2)

    assert bilan["code"] == 0
    assert sortie.read_text(encoding="utf-8").split() == [str(psutil.IOPRIO_VERYLOW)] * 2


def test_un_outil_leger_garde_sa_priorite_disque(tmp_path):
    sortie = tmp_path / "sonde.txt"

    machine.lancer_un_outil([sys.executable, "-c", SONDE], lourd=False, sortie=sortie, racine=tmp_path, periode_s=0.2)

    assert sortie.read_text(encoding="utf-8").split() == [str(psutil.IOPRIO_NORMAL)] * 2
