"""Le banc doit entraîner le substitut sur la même cible que le cerveau."""
from tools import labo_banc_prediction as banc


def test_substitut_recoit_les_notes_normalisees_du_prefixe(monkeypatch):
    essais = [{"sequence_index": i, "parameters": {"x": i % 3, "mise": "petite" if i % 2 else "grande"},
               "note": (1.0 if i % 2 else 10.0) + (i % 3) * 0.01} for i in range(48)]
    domaines = {"x": [0, 1, 2], "mise": ["petite", "grande"]}
    captures = []
    ajuster = banc.S.Substitut.ajuster

    def observer(self, passe):
        captures.append(list(passe))
        return ajuster(self, passe)

    monkeypatch.setattr(banc.S.Substitut, "ajuster", observer)
    banc.evaluer(essais, domaines, strates=("mise",), bloc=24, blocs_d_apprentissage=1)
    attendu, _ = banc._preparer_bloc_causal(essais[:24], essais[24:], ("mise",))
    assert [e["note"] for e in captures[0]] == attendu
    assert attendu != [e["note"] for e in essais[:24]]
