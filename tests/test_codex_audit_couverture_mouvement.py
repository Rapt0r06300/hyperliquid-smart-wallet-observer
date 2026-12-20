import json

import pytest

from tools.codex_audit_couverture_mouvement import echantillon


def lignes(n=100):
    return [json.dumps({"action": "ADD", "signal_source": "TELECHARGE_RECU_EXTERNE",
                        "signal_ts_ms": 1000 + i, "metaorder_id": str(i)}) for i in range(n)]


def test_echantillon_stable_stratifie_sans_ordre():
    params = {"bins": 5, "par_bin": 3, "sel": "test"}
    rows = lignes()
    a = echantillon(rows, 1000, 1099, params)
    assert a == echantillon(reversed(rows), 1000, 1099, params)
    assert len(a) == 15
    assert all(sum(1000 + 20 * b <= r["signal_ts_ms"] < 1020 + 20 * b for r in a) == 3
               for b in range(5))


def test_echantillon_refuse_identite_dupliquee():
    with pytest.raises(ValueError, match="dupliquee"):
        echantillon([lignes(1)[0]] * 2, 1000, 1099, {"bins": 1, "par_bin": 2, "sel": "test"})


def test_echantillon_refuse_fenetre_et_budget_invalides():
    with pytest.raises(ValueError):
        echantillon([], 2, 1, {"bins": 1, "par_bin": 1, "sel": "test"})
    with pytest.raises(ValueError):
        echantillon([], 1, 2, {"bins": 21, "par_bin": 1, "sel": "test"})
