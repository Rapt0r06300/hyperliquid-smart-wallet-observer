import gzip
import hashlib
import json

import pytest

from hl_observer.backtesting import coffre_tranches as ct
from hl_observer.backtesting.coffre_index_labo import LecteurCarnetsIndexe


def shard(tmp_path, name, rows):
    path = tmp_path / name
    with gzip.open(path, 'wt', encoding='utf-8') as out:
        for row in rows:
            out.write(json.dumps(row) + '\n')
    return {'shard': name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def quote(coin, ts, complete=True):
    return {'coin': coin, 'exchange_ts_ms': ts, 'bid': 1, 'ask': 2,
            'capacity_usd': 100 if complete else None}


def lire(fn, root, entries, coins):
    audit = {}
    lignes = list(fn(root, entries, famille='book_l2', coins=coins,
                     debut_ms=1, fin_ms=3, compteurs=audit))
    return lignes, audit


def test_reutilise_entre_des_listes_de_marches_et_conserve_ordre_et_compteurs(tmp_path):
    # 10/12/2026 : `quote('BTC', None)` (sans horloge) remplacé par une ligne HORS fenêtre : une ligne sans horloge
    # fait maintenant refuser tout le lot (test suivant).
    e = shard(tmp_path, 'a.gz', [quote('BTC', 3), quote('ETH', 2),
              quote('BTC', 5), quote('ETH', 8), quote('BTC', 1)])
    cache = LecteurCarnetsIndexe()
    for coins in (['ETH'], ['BTC', 'ETH'], ['BTC']):
        assert lire(cache.flux, tmp_path, [e], coins) == lire(ct.flux, tmp_path, [e], coins)
    assert cache.stats['constructions'] == 1
    assert cache.stats['lectures_indexees'] == 2


def test_une_ligne_sans_horloge_n_est_jamais_servie_par_l_index(tmp_path):
    """10/12/2026 : le flux strict refuse tout le lot ; l'index ne doit pas servir les autres lignes à sa place."""
    e = shard(tmp_path, 'a.gz', [quote('BTC', 3), quote('BTC', None), quote('BTC', 1)])
    cache = LecteurCarnetsIndexe()
    for _ in range(3):                      # la 2e lecture construirait l'index
        with pytest.raises(ct.TrancheInvalide):
            lire(cache.flux, tmp_path, [e], ['BTC'])
    with pytest.raises(ct.TrancheInvalide):
        lire(ct.flux, tmp_path, [e], ['BTC'])
    assert cache.stats['lectures_indexees'] == 0


def test_repli_avant_toute_ligne_si_prefixe_fragile_ou_sha_change(tmp_path):
    e = shard(tmp_path, 'a.gz', [quote('BTC', 3, False), quote('BTC', 1)])
    cache = LecteurCarnetsIndexe()
    lire(cache.flux, tmp_path, [e], ['BTC'])
    assert lire(cache.flux, tmp_path, [e], ['BTC']) == lire(ct.flux, tmp_path, [e], ['BTC'])
    assert cache.stats['replis_prefixe'] == 1
    (tmp_path/'a.gz').write_bytes(b'changed')
    assert lire(cache.flux, tmp_path, [e], ['BTC'])[1]['shards_refuses'][0]['motif'] == 'SHA_DIVERGENT'