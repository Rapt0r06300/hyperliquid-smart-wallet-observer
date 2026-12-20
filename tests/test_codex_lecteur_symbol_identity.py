import pyarrow as pa
import pytest

from hl_observer.backtesting.lecteur_telechargements import LecteurTelechargements


def test_reception_d_un_autre_symbole_ne_peut_pas_dater_un_fill(tmp_path):
    lecteur = LecteurTelechargements(tmp_path, vaults={"leader"})
    lecteur.fichier = lambda *_: pa.table({
        "symbol": ["ETH"], "trade_id": [42], "event_time": [1000], "received_time": [1000000001],
    })
    with pytest.raises(ValueError, match="symbole"):
        lecteur._receptions([{"coin": "BTC", "time": 1000}])


def test_le_nom_du_site_insensible_a_la_casse_reste_accepte(tmp_path):
    lecteur = LecteurTelechargements(tmp_path, vaults={"leader"})
    lecteur.fichier = lambda *_: pa.table({
        "symbol": ["KPEPE"], "trade_id": [42], "event_time": [1000], "received_time": [1000000001],
    })
    assert lecteur._receptions([{"coin": "kPEPE", "time": 1000}]) == {42: ("kPEPE", 1000, 1000000001)}


def test_fills_modifies_depuis_le_manifeste_refuses(tmp_path):
    import hashlib
    import json

    from hl_observer.backtesting.lecteur_telechargements import SQD

    dossier = tmp_path / SQD
    dossier.mkdir(parents=True)
    import pyarrow.parquet as pq
    fichier = dossier / "2026-12-01.parquet"
    pq.write_table(pa.table({"time": [1], "user": ["leader"]}), fichier)
    manifeste = {"fichiers": {"comptes_du_labo/2026-12-01.parquet": {
        "statut": "EXTERNAL_VALIDATED", "octets": fichier.stat().st_size, "sha256": hashlib.sha256(b"origine").hexdigest(),
    }}}
    (dossier.parent / "MANIFESTE.json").write_text(json.dumps(manifeste), encoding="utf-8")
    lecteur = LecteurTelechargements(tmp_path, vaults={"leader"})
    with pytest.raises(ValueError, match="(?i)empreinte"):
        lecteur._fills_du_jour("2026-12-01", 0, 1000)


def test_modification_a_taille_et_date_identiques_ne_reutilise_pas_le_sha(tmp_path):
    import hashlib
    import json
    import os

    import pyarrow.parquet as pq

    from hl_observer.backtesting.lecteur_telechargements import SQD

    dossier = tmp_path / SQD
    dossier.mkdir(parents=True)
    fichier = dossier / "2026-12-01.parquet"
    pq.write_table(pa.table({"time": [1], "user": ["leader"]}), fichier)
    brut = fichier.read_bytes()
    preuve = {"statut": "EXTERNAL_VALIDATED", "octets": len(brut), "sha256": hashlib.sha256(brut).hexdigest()}
    (dossier.parent / "MANIFESTE.json").write_text(json.dumps({
        "fichiers": {"comptes_du_labo/2026-12-01.parquet": preuve}
    }), encoding="utf-8")
    lecteur = LecteurTelechargements(tmp_path, vaults={"leader"})
    assert lecteur._fills_du_jour("2026-12-01", 0, 1000)
    stat = fichier.stat()
    fichier.write_bytes(b"X" + brut[1:])
    os.utime(fichier, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with pytest.raises(ValueError, match="(?i)empreinte"):
        lecteur._fills_du_jour("2026-12-01", 0, 1000)


def test_compacte_modifie_pendant_la_tranche_est_refuse(tmp_path):
    import gzip
    import hashlib
    import json

    import pyarrow.parquet as pq

    from hl_observer.backtesting.lecteur_telechargements import COMPACTE

    fichier = tmp_path / COMPACTE / "trades" / "2026-12-01.parquet"
    fichier.parent.mkdir(parents=True)
    pq.write_table(pa.table({"symbol": ["BTC"], "heure_fichier": [0]}), fichier)
    brut = fichier.read_bytes()
    preuve = {"palier": "EXTERNE", "jamais_safe": True, "octets_parquet": len(brut),
              "parquet_sha256": hashlib.sha256(brut).hexdigest()}
    fichier.with_suffix(".manifeste.json.gz").write_bytes(gzip.compress(json.dumps(preuve).encode()))
    lecteur = LecteurTelechargements(tmp_path, vaults={"leader"})
    assert lecteur._depuis_le_compacte("trades", 1796083200000 // 3600000, "BTC").num_rows == 1
    with fichier.open("r+b") as f:
        f.write(b"X")
    with pytest.raises(ValueError, match="modifié pendant la tranche"):
        lecteur.prendre_les_empreintes()


def test_compacte_sans_manifeste_est_refuse(tmp_path):
    from hl_observer.backtesting.lecteur_telechargements import COMPACTE

    fichier = tmp_path / COMPACTE / "trades" / "2026-12-01.parquet"
    fichier.parent.mkdir(parents=True)
    fichier.write_bytes(b"not a verified parquet")
    lecteur = LecteurTelechargements(tmp_path, vaults={"leader"})
    with pytest.raises(ValueError, match="Manifeste compacté"):
        lecteur._depuis_le_compacte("trades", 1796083200000 // 3600000, "BTC")
