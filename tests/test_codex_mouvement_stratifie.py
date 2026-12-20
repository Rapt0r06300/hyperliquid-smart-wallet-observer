from tools import codex_etude_mouvement_stratifie as etude


def test_partition_ne_reintrodruit_pas_les_signaux_refuses(monkeypatch):
    def classer(row, index, **kwargs):
        assert kwargs["recul_ms"] == 10_000
        return row["classe"]

    monkeypatch.setattr(etude, "classer", classer)
    rows = [{"coin": "BTC", "classe": c} for c in
            ("ALIGNE", "OPPOSE", "STABLE", "CARNET_INSUFFISANT", "RUPTURE_L2")]
    groupes, comptes = etude.partitionner(rows, {})
    assert [len(groupes[c]) for c in ("ALIGNE", "OPPOSE", "STABLE")] == [1, 1, 1]
    assert comptes == {r["classe"]: 1 for r in rows}
