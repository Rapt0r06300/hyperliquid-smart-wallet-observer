from pathlib import Path

from hl_observer.backtesting import copy_vault_labo_deux_phases as labo


def test_preparation_calcule_empreintes_sans_relire_les_rubans(tmp_path: Path, monkeypatch):
    def relecture_interdite(_path):
        raise AssertionError("lecture redondante pendant la preparation")

    with monkeypatch.context() as m:
        m.setattr(labo, "_empreinte", relecture_interdite)
        manifeste = labo.preparer_tranche(
            metaordres=[{"coin": "BTC", "signal_ts_ms": 1000, "label": "café"}],
            carnets={"BTC": [{"ts_ms": 1000, "bid": 100, "ask": 101}]},
            sortie=tmp_path, tranche=(1, 2000),
        )
    for nom, cle in ((labo.FICHIER_METAORDRES, "sha256_metaordres"),
                     (labo.FICHIER_CARNETS, "sha256_carnets")):
        assert manifeste[cle] == labo._empreinte(tmp_path / nom)
    assert (tmp_path / labo.FICHIER_METAORDRES).read_bytes() == (
        b'{"coin":"BTC","label":"caf\\u00e9","signal_ts_ms":1000}\n'
    )
