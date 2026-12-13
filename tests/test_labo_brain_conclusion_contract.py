"""Offline regression for complete and resumable lab lots."""
import ast
import contextlib
import hashlib
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

SOURCE = Path(__file__).resolve().parents[1] / "tools/labo_cerveau.py"


def _isolated():
    selected = {"_essais_plannifies", "_signature_lot", "_memoire_pour_conclusion",
                "_projeter_conclusion", "_ecrire_json", "_conclure_sous_verrou",
                "_lire_etat_dict", "_lots_conclus"}       # 12/12/2026 : lecture stricte du bilan (labo_cerveau)
    # 12/12/2026 : _ecrire_json ecrit desormais par un fichier temporaire unique force sur le disque (tempfile, os,
    # contextlib) ; l'espace isole recoit les memes modules que labo_cerveau.
    state = {"Path": Path, "Any": Any, "hashlib": hashlib, "json": json, "tempfile": tempfile, "os": os,
             "contextlib": contextlib, "LotNonMesurable": type("LotNonMesurable", (ValueError,), {}),
             "Mapping": dict, "Sequence": list, "Callable": __import__("collections").abc.Callable,
             "BILAN": "bilan.json", "CARNET": Path("carnet.md"), "MEMOIRE": Path("memoire.json"),
             "textes": SimpleNamespace(ENTETE="# Carnet\n<!-- lot -->\n", MARQUE="<!-- lot -->")}
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in selected]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "<lab-memory-contract>", "exec"), state)
    return state


def test_lot_requires_each_exact_index_once():
    f = _isolated()["_essais_plannifies"]
    plan = [{"indice": 10, "source": "ia"}, {"indice": 20, "source": "hasard"}]
    a, b = {"sequence_index": 10}, {"sequence_index": 20}
    assert f(plan, [b, a]) == [(plan[0], a), (plan[1], b)]
    assert f(plan, [b]) is None
    # 10/12/2026 (règle de Codex dans labo_cerveau) : un essai relu À L'IDENTIQUE (reprise) compte une seule fois ;
    # un doublon CONTRADICTOIRE du même indice refuse tout le lot.
    assert f(plan, [a, b, a]) == [(plan[0], a), (plan[1], b)]
    assert f(plan, [a, b, {"sequence_index": 10, "net_usd": 1.0}]) is None
    assert f([{"indice": True}], [{"sequence_index": 1}]) is None


def test_projection_after_interruption_does_not_duplicate_carnet():
    state = _isolated()
    project = state["_projeter_conclusion"]
    write = state["_ecrire_json"]
    payload = {"passage": "résultat du lot", "bilan": {"lots_conclus": [1]}}
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)

        def interrupt_after_carnet(*args):
            raise OSError("bilan indisponible")

        state["_ecrire_json"] = interrupt_after_carnet
        try:
            project(root, root / "espace", "lot-a", payload)
        except OSError:
            pass
        else:
            raise AssertionError("l'interruption doit être visible")
        assert not (root / "espace/bilan.json").exists()
        state["_ecrire_json"] = write
        assert project(root, root / "espace", "lot-a", payload) == payload["bilan"]
        assert (root / "carnet.md").read_text(encoding="utf-8").count("résultat du lot") == 1
        assert json.loads((root / "espace/bilan.json").read_text(encoding="utf-8")) == payload["bilan"]


def test_pending_conclusion_is_projected_without_reapplying_memory():
    state = _isolated()
    plan = [{"indice": 10, "source": "ia"}]
    campaign = "campaign-full-id"
    key = hashlib.sha256(f"{campaign}:7".encode()).hexdigest()
    signature = state["_signature_lot"](plan)
    projection = {"bilan": {"lots_conclus": [7]}, "passage": "une seule contribution"}
    with tempfile.TemporaryDirectory() as work:
        root, espace = Path(work), Path(work) / "espace"
        memoire = {"sources": {"ia": {"essais": 1}}, "conclusions_v2": {
            key: {"signature": signature, "projection": projection},
        }}
        state["_ecrire_json"](root / "memoire.json", memoire)
        state.update(lire_le_registre=lambda _: [{"lot": 7, "choix": plan}],
                     _lire_json=lambda _: {}, juge=SimpleNamespace(campagne_de=lambda *_: root / campaign),
                     lire_la_campagne=lambda _: [])
        assert state["_conclure_sous_verrou"](root, espace, domaines={}) == projection["bilan"]
        saved = json.loads((root / "memoire.json").read_text(encoding="utf-8"))
        assert saved["sources"]["ia"]["essais"] == 1
        assert "projection" not in saved["conclusions_v2"][key]
        assert (root / "carnet.md").read_text(encoding="utf-8").count("une seule contribution") == 1
