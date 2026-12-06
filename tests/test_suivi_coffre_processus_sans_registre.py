"""Le suivi doit confirmer le rattrapage avant la création de son registre de tâches."""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

_MOD = Path(__file__).resolve().parents[1] / "tools" / "suivi_coffre.py"
_SPEC = importlib.util.spec_from_file_location("suivi_coffre_processus_sans_registre", _MOD)
sc = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(sc)


def test_processus_confirme_meme_avant_creation_du_registre(tmp_path, monkeypatch):
    class Processus:
        def __init__(self, _pid):
            pass

        def cmdline(self):
            return ["python.exe", str(tmp_path / "tools" / "rattrapage_complet.py")]

    monkeypatch.setitem(sys.modules, "psutil", types.SimpleNamespace(Process=Processus))

    etat = sc.lire_etat_taches_rattrapage(tmp_path, pid_rattrapage=41248)

    assert etat["registre_absent"] is True
    assert etat["processus_confirme"] is True
    lignes = "\n".join(sc.lignes_etat_taches_rattrapage(etat, 1_790_000_000_000))
    assert "pas encore créé" in lignes
    assert "activité métier non prouvée" in lignes
