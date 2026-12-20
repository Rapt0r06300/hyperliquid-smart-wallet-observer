"""Le noyau gaussien garde une taille bornée et un échantillonnage reproductible."""
from hl_observer.backtesting import copy_vault_labo_substitut as S


def test_apprentissage_dense_borne_et_reproductible(monkeypatch):
    domaines = {"a": list(range(10)), "b": list(range(10))}
    essais = [{"parameters": {"a": i % 10, "b": (i // 10) % 10}, "note": float(i % 17)}
              for i in range(S.NOTES_MAX * 3)]
    tailles = []
    distances = S.Substitut._distances

    def observer(self, a, b):
        tailles.append((len(a), len(b)))
        return distances(self, a, b)

    monkeypatch.setattr(S.Substitut, "_distances", observer)
    un, deux = S.Substitut(domaines), S.Substitut(domaines)
    assert un.ajuster(essais)
    assert deux.ajuster(essais)
    assert tailles == [(S.NOTES_MAX, S.NOTES_MAX)] * 2
    assert un.support["notes_valides"] == len(essais)
    assert un.support["notes_utilisees"] == S.NOTES_MAX
    assert un.support["echantillonnage"] == "TEMPOREL_REGULIER"
    assert un.prevoir([{"a": 2, "b": 3}])[0].tolist() == deux.prevoir([{"a": 2, "b": 3}])[0].tolist()
