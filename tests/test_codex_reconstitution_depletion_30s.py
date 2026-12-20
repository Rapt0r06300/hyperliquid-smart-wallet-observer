import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "tools") not in sys.path:
    sys.path.insert(0, str(RACINE / "tools"))

import codex_etude_reconstitution_depletion_30s as variante  # noqa: E402


def test_fenetre_limitee_au_rejeu_et_restauree_en_cas_erreur(monkeypatch, tmp_path):
    original = variante.etude.PARAMETRES

    def echec(_):
        assert variante.etude.PARAMETRES == variante.PARAMETRES
        assert variante.etude.PARAMETRES["avant_ms"] == 30_000
        raise ValueError("corpus invalide")

    monkeypatch.setattr(variante.etude, "etudier", echec)
    with pytest.raises(ValueError, match="corpus invalide"):
        variante.etudier(tmp_path)
    assert variante.etude.PARAMETRES is original
