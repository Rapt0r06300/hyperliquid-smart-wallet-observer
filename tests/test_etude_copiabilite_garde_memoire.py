"""Les etudes lourdes de copiabilite s'arretent proprement quand la memoire manque (30/11/2026)."""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import etude_copiabilite as E  # noqa: E402


def _faux_psutil(monkeypatch, libre_go):
    faux = types.SimpleNamespace(virtual_memory=lambda: types.SimpleNamespace(available=libre_go * 1e9))
    monkeypatch.setitem(sys.modules, "psutil", faux)


def test_la_garde_coupe_sous_la_reserve_et_laisse_passer_au_dessus(monkeypatch):
    monkeypatch.setenv("ALINA_RESERVE_MEMOIRE_GO", "1.2")
    _faux_psutil(monkeypatch, 8.0)
    E._garde_memoire("essai")                                     # assez de memoire : rien
    _faux_psutil(monkeypatch, 0.5)
    with pytest.raises(E.MemoireInsuffisante):
        E._garde_memoire("essai")


def test_main_rend_le_code_3_sans_trace(monkeypatch, capsys):
    def manque(argv=None):
        raise E.MemoireInsuffisante("chargement des fills : 0.5 Go libres")
    monkeypatch.setattr(E, "_main", manque)
    assert E.main([]) == 3
    assert "[MEMOIRE]" in capsys.readouterr().out
