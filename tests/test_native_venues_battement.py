"""Le battement du collecteur natif survit à un lecteur qui tient le fichier ouvert (12/12/2026).

Incident du 12/12/2026 00:38:22 : une surveillance lisait `native_venues_heartbeat.json` à l'instant où le
collecteur le remplaçait. Sous Windows, `os.replace` vers un fichier ouvert par un autre processus échoue
(PermissionError, WinError 5) ; l'exception est sortie de la boucle de contrôle et le collecteur est passé dans
son chemin d'arrêt : plus aucune collecte, et une mémoire qui gonflait. Le module partagé `heartbeat_collecteur`
réessayait déjà ; le collecteur natif avait sa propre écriture, sans nouvelle tentative.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import collecter_native_venues as natif  # noqa: E402


@pytest.mark.skipif(os.name != "nt", reason="verrou de lecture propre à Windows")
def test_un_lecteur_qui_tient_le_battement_ouvert_ne_fait_pas_tomber_l_ecriture(tmp_path):
    chemin = tmp_path / "battement.json"
    chemin.write_text("{}", encoding="utf-8")
    lecteur = subprocess.Popen([sys.executable, "-c",
                                f"f = open({str(chemin)!r}); import time; print('ouvert', flush=True); time.sleep(0.15)"],
                               stdout=subprocess.PIPE, text=True)
    assert lecteur.stdout.readline().strip() == "ouvert"

    ecrit = natif._atomic_json(chemin, {"etat": "neuf"})
    lecteur.wait(timeout=10)

    assert ecrit is True
    assert json.loads(chemin.read_text(encoding="utf-8")) == {"etat": "neuf"}


def test_un_refus_qui_dure_rend_faux_sans_lever(tmp_path, monkeypatch):
    chemin = tmp_path / "battement.json"
    appels = {"n": 0}

    def toujours_refuse(_src, _dst):
        appels["n"] += 1
        raise PermissionError(13, "Accès refusé")

    monkeypatch.setattr(natif.os, "replace", toujours_refuse)
    debut = time.monotonic()

    assert natif._atomic_json(chemin, {"etat": "neuf"}) is False
    assert appels["n"] == 8
    assert time.monotonic() - debut < 1.0          # la boucle de contrôle n'attend jamais plus d'un instant


def test_une_ecriture_ordinaire_rend_vrai(tmp_path):
    chemin = tmp_path / "sous" / "battement.json"

    assert natif._atomic_json(chemin, {"a": 1}) is True
    assert json.loads(chemin.read_text(encoding="utf-8")) == {"a": 1}
