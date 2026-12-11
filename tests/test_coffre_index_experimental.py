import gzip
import hashlib
import json

import pytest

from hl_observer.backtesting import coffre_tranches
from hl_observer.backtesting.coffre_index_experimental import IndexCarnets, IndexRefuse


def _ecrire(tmp_path, rows):
    p = tmp_path / "carnets.gz"
    p.write_bytes(gzip.compress("".join(json.dumps(row) + "\n" for row in rows).encode()))
    return p, {"shard": p.name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}


def test_index_equivalent_multi_marche_doublons_bornes_et_audit(tmp_path):
    donnees = [
        {"coin": "ETH", "exchange_ts_ms": 130, "bid": 10},
        {"coin": "BTC", "exchange_ts_ms": 150, "bid": 14},
        {"coin": "SOL", "exchange_ts_ms": 120, "bid": 11},
        {"coin": "BTC", "exchange_ts_ms": 100, "bid": 15},
        {"coin": "BTC", "exchange_ts_ms": 150, "bid": 16},
    ]   # 10/12/2026 : plus de ligne sans horloge ici — elle fait désormais refuser TOUT le lot (voir le test suivant)
    _, entree = _ecrire(tmp_path, donnees)
    coins = ("BTC", "ETH")
    index = IndexCarnets.construire(tmp_path, entree, famille="book_l2", coins=coins)
    for debut, fin in [(100, 150), (150, 150), (99, 99), (None, None)]:
        audit = {}
        ref = list(coffre_tranches.flux(tmp_path, [entree], famille="book_l2", coins=coins,
                                        debut_ms=debut, fin_ms=fin, compteurs=audit))
        assert index.lire(debut, fin) == (ref, audit)


def test_une_ligne_sans_horloge_fait_refuser_le_lot_comme_le_flux_strict(tmp_path):
    """10/12/2026 : `coffre_tranches.flux` refuse tout le lot dès qu'une ligne n'a pas d'horloge ; l'index aussi."""
    _, entree = _ecrire(tmp_path, [{"coin": "BTC", "exchange_ts_ms": 100, "bid": 1}, {"coin": "ETH", "bid": 12}])
    with pytest.raises(coffre_tranches.TrancheInvalide):
        list(coffre_tranches.flux(tmp_path, [entree], famille="book_l2", coins=("BTC", "ETH")))
    with pytest.raises(IndexRefuse, match="HORLOGE_NON_ATTRIBUABLE"):
        IndexCarnets.construire(tmp_path, entree, famille="book_l2", coins=("BTC", "ETH"))


def test_refuse_source_changee_et_gzip_incomplet_meme_si_sha_declare(tmp_path):
    p, entree = _ecrire(tmp_path, [{"coin": "BTC", "exchange_ts_ms": 100}])
    index = IndexCarnets.construire(tmp_path, entree, famille="book_l2", coins=("BTC",))
    p.write_bytes(p.read_bytes()[:-6])
    with pytest.raises(IndexRefuse, match="SHA"):
        index.lire(100, 100)
    entree["sha256"] = hashlib.sha256(p.read_bytes()).hexdigest()
    with pytest.raises(IndexRefuse, match="LECTURE_INTERROMPUE"):
        IndexCarnets.construire(tmp_path, entree, famille="book_l2", coins=("BTC",))


def test_limite_et_retour_isole(tmp_path):
    row = {"coin": "BTC", "exchange_ts_ms": 100, "bid": 12}
    _, entree = _ecrire(tmp_path, [row, row])
    with pytest.raises(IndexRefuse, match="LIMITE"):
        IndexCarnets.construire(tmp_path, entree, famille="book_l2", coins=("BTC",), max_lignes=1)
    index = IndexCarnets.construire(tmp_path, entree, famille="book_l2", coins=("BTC",), max_lignes=2)
    resultat, _ = index.lire(100, 100)
    resultat[0]["bid"] = -1
    assert index.lire(100, 100)[0] == [row, row]
