"""Le banc compare les mêmes observations futures sans les utiliser pour ajuster."""
import pytest

from tools import codex_echantillonnage_fenetres as banc


def test_futur_reserve_a_la_mesure(monkeypatch):
    ajustements, predictions = [], []

    class Modele:
        support = {}

        def __init__(self, _domaines):
            pass

        def ajuster(self, essais):
            ajustements.append([e["parameters"]["i"] for e in essais])
            return True

        def prevoir(self, reglages):
            predictions.append([r["i"] for r in reglages])
            return [0.0] * len(reglages), None

    monkeypatch.setattr(banc.substitut, "NOTES_MAX", 3)
    monkeypatch.setattr(banc.substitut, "Substitut", Modele)
    essais = [{"parameters": {"i": i}, "note": float(i)} for i in range(8)]
    mesures = banc.comparer_fenetre(essais, {"i": list(range(8))}, n_train=5, graines=[0, 1])
    assert len(ajustements[0]) == 5
    assert all(len(a) == 3 and max(a) < 5 for a in ajustements[1:])
    assert predictions == [[5, 6, 7]] * 3
    assert all(m["mae_futur"] == 6 for m in mesures.values())


def test_fenetre_sans_futur_refusee(monkeypatch):
    monkeypatch.setattr(banc.substitut, "NOTES_MAX", 3)
    with pytest.raises(ValueError):
        banc.comparer_fenetre([{}] * 4, {}, n_train=4, graines=[0])
