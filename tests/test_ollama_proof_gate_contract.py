"""Offline Ollama guard contract; no process or network starts."""
import json
from types import SimpleNamespace
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import labo_ia_locale as ia


class Response:
    def __init__(self, value):
        self.payload = json.dumps(value).encode("utf-8")

    def __enter__(self):
        return SimpleNamespace(read=lambda: self.payload)

    def __exit__(self, *exc):
        return None


VALID = {"model": ia.MODELE, "done": True, "done_reason": "stop", "prompt_eval_count": 16,
         "eval_count": 4, "message": {"role": "assistant", "content": '{"duree":2}'}}


def test_memory_invalid_does_not_authorize_ollama():
    for value in (float("nan"), float("inf"), -1, True):
        assert not ia.place_suffisante(memoire_libre=lambda: value, carte_libre=lambda: 12.0)[0]
        assert not ia.place_suffisante(memoire_libre=lambda: 8.0, carte_libre=lambda: value)[0]
        assert ia.meilleur_modele(carte_libre=lambda: value, installes=lambda: {ia.MODELE_FORT}) == ia.MODELE


def test_response_has_model_completion_and_token_counts():
    report = {}
    assert ia.demander([], {}, ouvrir=lambda *a, **k: Response(VALID), rapport=report) == {"duree": 2}
    assert report["modele_recu"] == ia.MODELE and report["contrat_valide"] is True
    for changes in ({"model": "qwen3:14b"}, {"done": False}, {"done_reason": "length"},
                    {"prompt_eval_count": True}, {"eval_count": None}, {"prompt_eval_count": 8189},
                    {"eval_count": 8192}):
        assert ia.demander([], {}, ouvrir=lambda *a, **k: Response({**VALID, **changes}), rapport=report) is None
        assert report["contrat_valide"] is False


def test_adversarial_json_is_not_an_experiment():
    for bad in ('{"x":1,"x":2}', '{"x":NaN}', '{"x":1e309}', '[{"x":1}]'):
        message = {"role": "assistant", "content": bad}
        assert ia.demander([], {}, ouvrir=lambda *a, **k: Response({**VALID, "message": message})) is None
    opened = []
    assert ia.demander([], {}, ouvrir=lambda *a, **k: opened.append(a), temperature=float("nan")) is None
    assert opened == []
