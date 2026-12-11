"""L'option --workers des études de copiabilité arrive jusqu'aux lectures parallèles (9/12/2026).

Mesuré le 9/12/2026 : ``--replication-paper --workers 2`` a lancé QUATRE processus de lecture des demi-écarts. Les
lectures (demi-écarts, funding) étaient fixées à 4 dans toutes les études, et ``--positions`` comme
``--replication-paper`` ne recevaient pas l'option. Désormais ``--workers`` PLAFONNE ces lectures : une demande plus
basse est respectée ; rien ne dépasse les 4 d'avant (même budget mémoire pour les lancements par défaut). Le nombre de
processus ne change aucun résultat (tests/test_etude_copiabilite_caches.py : lecture directe == en parallèle).
"""
from __future__ import annotations

import ast
import inspect
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import etude_copiabilite as E  # noqa: E402

# un vrai petit panneau : les études en tirent la fenêtre utile du funding (9/12/2026)
_PANNEAU = E.cop.PricePanel(ts=E.np.array([1_795_000_000_000], dtype=E.np.int64), px=E.np.ones((1, 1)),
                            coins=("BTC",), provenance="test", stale_ms=120_000)


class _Arret(Exception):
    pass


def _monter_jusqu_aux_lectures(monkeypatch) -> list[tuple[str, int | None]]:
    vus: list[tuple[str, int | None]] = []
    monkeypatch.setattr(E, "select_shards", lambda *_a, **_k: ({"snapshot": [{"path": "a"}], "book_l2": []}, []))
    monkeypatch.setattr(E, "experiment_identity", lambda *_a, **_k: {})
    monkeypatch.setattr(E, "inclure_sources_dans_identite", lambda identite, _sources: identite)
    monkeypatch.setattr(E, "load_snapshots_portefeuille", lambda _lots: iter(()))
    monkeypatch.setattr(E.replication, "portefeuilles_depuis_instantanes", lambda _f: ({}, {}))
    monkeypatch.setattr(E.replication, "instantanes_complets", lambda _f: ([], {}))
    monkeypatch.setattr(E.cop, "position_events_from_snapshots", lambda _c: (pd.DataFrame({"coin": []}), {}, {}))
    monkeypatch.setattr(E.cop, "alias_legacy_symbols", lambda panneau, _coins: (panneau, None))
    monkeypatch.setattr(E, "_panneau_de_prix", lambda *_a, **_k: (_PANNEAU, "tier", None))
    monkeypatch.setattr(E, "load_half_spreads", lambda *_a, **k: vus.append(("ecarts", k.get("workers"))) or {})
    monkeypatch.setattr(E, "load_funding", lambda *_a, **k: vus.append(("funding", k.get("workers"))) or [])

    def arreter(*_a, **_k):
        raise _Arret

    monkeypatch.setattr(E.cop, "build_funding_rates", arreter)
    return vus


@pytest.mark.parametrize(("demande", "attendu"), [(1, 1), (2, 2), (8, 4)])
def test_les_lectures_des_etudes_de_portefeuilles_respectent_le_plafond(monkeypatch, demande, attendu) -> None:
    for etude in (E.run_replication_paper, E.run_positions):
        vus = _monter_jusqu_aux_lectures(monkeypatch)
        with pytest.raises(_Arret):
            etude(Path("."), price="mids", write=False, workers=demande)
        assert vus == [("ecarts", attendu), ("funding", attendu)], etude.__name__
        monkeypatch.undo()


def test_l_option_workers_arrive_aux_deux_etudes_de_portefeuilles(monkeypatch, tmp_path) -> None:
    (tmp_path / "runtime" / "coffre_certifie").mkdir(parents=True)
    (tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text("{}", encoding="utf-8")
    vus: dict[str, int | None] = {}

    def etude(nom):
        def lancer(_root, **options):
            vus[nom] = options.get("workers")
            return {"status": "ARRET_DU_TEST", "reason": "test"}
        return lancer

    monkeypatch.setattr(E, "run_replication_paper", etude("replication"))
    monkeypatch.setattr(E, "run_positions", etude("positions"))
    assert E._main(["--root", str(tmp_path), "--replication-paper", "--workers", "2"]) == 2
    assert E._main(["--root", str(tmp_path), "--positions", "--workers", "3"]) == 2
    assert vus == {"replication": 2, "positions": 3}


def test_aucune_lecture_parallele_n_ignore_l_option_de_sa_fonction() -> None:
    """Garde de branchement : dans une étude qui reçoit ``workers``, chaque lecture parallèle reçoit ``workers=``."""
    arbre = ast.parse(inspect.getsource(E))
    oublis = []
    for fonction in (n for n in arbre.body if isinstance(n, ast.FunctionDef)):
        if "workers" not in {a.arg for a in fonction.args.args + fonction.args.kwonlyargs}:
            continue
        for appel in (n for n in ast.walk(fonction) if isinstance(n, ast.Call)):
            nom = getattr(appel.func, "id", None)
            if nom in {"load_half_spreads", "load_funding"} and "workers" not in {k.arg for k in appel.keywords}:
                oublis.append(f"{fonction.name}:{appel.lineno} {nom}")
    assert not oublis, oublis
