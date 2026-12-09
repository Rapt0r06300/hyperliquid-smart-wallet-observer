"""Certification EXTERNE CryptoHFTData : verdicts sur de vrais fichiers Parquet (sain, altere, hors de l'heure, zstd)."""
from __future__ import annotations

import datetime as dt
import io
import json
import sys
import zipfile
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import certifier_externe_cryptohftdata as K  # noqa: E402
import telecharger_cryptohftdata_max as X  # noqa: E402

JOUR = "2026-11-29"


def _parquet(symbole, heure, decalage_ms=0, unite_ns=True):
    h0 = int(dt.datetime.fromisoformat(f"{JOUR}T{heure:02d}:00:00+00:00").timestamp() * 1000) + decalage_ms
    temps = [h0 + 1000 * i for i in range(5)]
    tab = pa.table({"received_time": [t * 1_000_000 if unite_ns else t for t in temps], "symbol": [symbole] * 5,
                    "price": [1.0, 2.0, 3.0, 4.0, 5.0]})
    buf = io.BytesIO()
    pq.write_table(tab, buf)
    return buf.getvalue()


def _jour(tmp_path, lire):
    X.ecrire_jour(tmp_path, "hyperliquid_futures", "trades", JOUR, ["BTC"], lire, en_parallele=2)
    return tmp_path / "hyperliquid_futures" / "trades" / f"{JOUR}.zip"


def _heure(cle):
    return int(cle.split("/")[2])


def test_un_jour_sain_est_certifie_externe_et_jamais_safe(tmp_path):
    chemin = _jour(tmp_path, lambda cle: _parquet("BTC", _heure(cle)))
    ligne = K.certifier_zip(chemin)
    assert ligne["verdict"] == "CERTIFIE_EXTERNE" and ligne["palier"] == "EXTERNE" and ligne["jamais_safe"] is True
    assert ligne["fichiers"] == 24 and not ligne["anomalies"]
    assert ligne["couverture"]["completude_fichiers_du_manifeste"] == "COMPLETE"
    assert ligne["couverture_continue_prouvee"] is False
    assert list(ligne["schemas"]) == ["received_time,symbol,price"]


def test_un_fichier_altere_apres_coup_est_repere(tmp_path):
    chemin = _jour(tmp_path, lambda cle: _parquet("BTC", _heure(cle)))
    with zipfile.ZipFile(chemin) as z:
        membres = {n: z.read(n) for n in z.namelist()}
    nom = next(n for n in membres if n.endswith(".parquet"))
    membres[nom] = _parquet("BTC", 0, decalage_ms=7)                  # autres octets, meme manifeste
    with zipfile.ZipFile(chemin, "w") as z:
        for n, b in membres.items():
            z.writestr(n, b)
    ligne = K.certifier_zip(chemin)
    assert ligne["verdict"] == "ANOMALIES" and ligne["anomalies"].get("EMPREINTE_DIFFERENTE") == 1


def test_des_horodatages_hors_de_l_heure_et_un_autre_symbole_sont_signales(tmp_path):
    def lire(cle):
        h = _heure(cle)
        if h == 3:
            return _parquet("BTC", h, decalage_ms=2 * 3_600_000)      # deux heures trop tard
        if h == 4:
            return _parquet("ETH", h)                                 # mauvais symbole
        return _parquet("BTC", h, unite_ns=False)                     # unite en ms : reconnue
    ligne = K.certifier_zip(_jour(tmp_path, lire))
    assert ligne["anomalies"] == {"HORS_DE_L_HEURE:received_time": 1, "SYMBOLE_INATTENDU": 1}


def test_un_ancien_objet_en_zstd_se_lit(tmp_path):
    def lire(cle):
        brut = _parquet("BTC", _heure(cle))
        puits = pa.BufferOutputStream()
        with pa.CompressedOutputStream(puits, "zstd") as flux:
            flux.write(brut)
        return puits.getvalue().to_pybytes()
    chemin = _jour(tmp_path, lire)
    with zipfile.ZipFile(chemin) as z:
        assert {f["format"] for f in json.loads(z.read("MANIFESTE.json"))["fichiers"]} == {"zstd"}
    assert K.certifier_zip(chemin)["verdict"] == "CERTIFIE_EXTERNE"


def test_l_unite_de_temps_est_reconnue_a_l_ordre_de_grandeur():
    ms = 1_796_000_000_000
    assert K.en_millisecondes(ms // 1000) == ms and K.en_millisecondes(ms) == ms
    assert K.en_millisecondes(ms * 1000) == ms and K.en_millisecondes(ms * 1_000_000) == ms


def test_archive_partielle_distingue_integrite_et_completude(tmp_path):
    ligne = K.certifier_zip(_jour(tmp_path, lambda cle: None if _heure(cle) == 23 else _parquet("BTC", _heure(cle))))
    assert ligne["verdict"] == "CERTIFIE_EXTERNE" and ligne["absents"] == 1
    assert ligne["couverture"]["symboles_24h_sur_24"] == 0
    assert ligne["couverture"]["completude_fichiers_du_manifeste"] == "PARTIELLE"
    assert ligne["couverture_continue_prouvee"] is False


def test_24_entrees_dont_un_doublon_ne_prouvent_pas_24_heures():
    lignes = [{"symbole": "BTC", "heure": h} for h in range(23)]
    lignes.append({"symbole": "btc", "heure": "00"})
    couverture = K.X.couverture({"fichiers": lignes, "absents": [], "erreurs": []})
    assert couverture["symboles_24h_sur_24"] == 0
    assert couverture["heures_dupliquees"] == 1
    assert couverture["completude_fichiers_du_manifeste"] == "PARTIELLE"
