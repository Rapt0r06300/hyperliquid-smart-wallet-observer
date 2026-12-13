"""Historique EXTERNE (CryptoHFTData, Hyperliquid) en barres à la minute pour le banc des hypothèses (4/12/2026).

Florent, le 4/12/2026 : « J'ai l'impression qu'on utilise pas toutes les données que l'on a en notre possession ». Le
banc ne lisait que 3 à 4 semaines de NOS collectes ; le coffre externe porte 1,2 milliard de transactions Hyperliquid
sur 302 jours. Règle du projet : une source externe se range à part et ne se fait jamais passer pour un historique reçu.
"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import magasin_externe as X  # noqa: E402

MS = 60_000
T0 = 1_769_904_000_000                   # 1/02/2026 00:00 UTC, en millisecondes (comme les vraies données)
M0 = T0 // MS


def _jour(racine: Path, nom: str, lignes: list[tuple[str, int, str, str, bool]]) -> Path:
    dossier = racine / X.SOURCE_TRADES
    dossier.mkdir(parents=True, exist_ok=True)
    table = pa.table({"symbol": [x[0] for x in lignes], "trade_time": [x[1] for x in lignes], "price": [x[2] for x in lignes],
                      "quantity": [x[3] for x in lignes], "is_buyer_maker": [x[4] for x in lignes]})
    chemin = dossier / f"{nom}.parquet"
    pq.write_table(table, chemin)
    return chemin


def test_les_barres_d_un_jour_gardent_le_dernier_prix_et_separent_les_agresseurs() -> None:
    table = pa.table({"symbol": ["BTC", "BTC", "BTC", "ETH"], "trade_time": [T0 + 10 * MS + 9, T0 + 10 * MS + 1, T0 + 11 * MS, T0 + 10 * MS],
                      "price": ["101", "100", "102", "10"], "quantity": ["2", "1", "1", "5"],
                      "is_buyer_maker": [False, True, False, True]})
    b = X.barres_d_un_jour(table)
    cle = {(str(b["coins"][c]), int(m)): i for i, (c, m) in enumerate(zip(b["coin"], b["minute"], strict=True))}
    i = cle[("BTC", M0 + 10)]
    # is_buyer_maker = vrai : l'acheteur attendait, l'AGRESSEUR est le vendeur
    assert (b["cloture"][i], b["achat_usd"][i], b["vente_usd"][i], b["gros_usd"][i], b["n"][i]) == (101.0, 202.0, 100.0, 202.0, 2)
    assert b["cloture"][cle[("BTC", M0 + 11)]] == 102.0 and b["vente_usd"][cle[("ETH", M0 + 10)]] == 50.0


def test_la_production_est_incrementale_et_ne_melange_jamais_les_sources(tmp_path: Path) -> None:
    _jour(tmp_path, "2026-02-01", [("BTC", T0 + 10 * MS, "100", "1", False)])
    _jour(tmp_path, "2026-02-02", [("BTC", T0 + 1440 * MS + 10 * MS, "101", "1", True)])
    b1 = X.produire(tmp_path, dire=lambda _t: None, memoire_libre=lambda: 9.0)
    assert (b1["nouveaux"], b1["deja_faits"]) == (2, 0)
    assert X.produire(tmp_path, dire=lambda _t: None, memoire_libre=lambda: 9.0)["nouveaux"] == 0
    assert all("externe" in str(p) for p in (tmp_path / X.MAGASIN_EXTERNE).glob("*.npz")), "rangé à part"
    _jour(tmp_path, "2026-02-03", [("BTC", T0 + 2880 * MS, "102", "1", True)])
    bas = X.produire(tmp_path, dire=lambda _t: None, memoire_libre=lambda: 1.0)
    assert bas.get("arret") and bas["nouveaux"] == 0, "mémoire basse : il s'arrête sans rien écrire"


def test_les_marches_se_regroupent_un_fichier_par_marche_dans_l_ordre_du_temps(tmp_path: Path) -> None:
    _jour(tmp_path, "2026-02-02", [("BTC", T0 + 1445 * MS, "101", "1", False), ("ETH", T0 + 1440 * MS, "10", "1", True)])
    _jour(tmp_path, "2026-02-01", [("BTC", T0 + 7 * MS, "100", "1", False)])
    X.produire(tmp_path, dire=lambda _t: None, memoire_libre=lambda: 9.0)
    X.regrouper_par_marche(tmp_path, dire=lambda _t: None, par_lot=1)
    btc = np.load(tmp_path / X.PAR_MARCHE / "BTC.npz")
    assert list(btc["minute"]) == [M0 + 7, M0 + 1445] and list(btc["cloture"]) == [100.0, 101.0]
    assert (tmp_path / X.PAR_MARCHE / "ETH.npz").is_file()


def test_le_funding_horaire_vient_du_coffre_sans_doublon(tmp_path: Path) -> None:
    coffre = tmp_path / "runtime" / "coffre_certifie"
    (coffre / "local").mkdir(parents=True)
    lignes = [{"coin": "SOL", "ts_ms": 3_600_000 * 10 + 37, "funding": 1e-5, "premium": -0.0006},
              {"coin": "SOL", "ts_ms": 3_600_000 * 10 + 99, "funding": 1e-5, "premium": -0.0006},
              {"coin": "SOL", "ts_ms": 3_600_000 * 11 + 5, "funding": 2e-5, "premium": 0.0004}]
    (coffre / "local" / "f.jsonl.gz").write_bytes(gzip.compress("\n".join(json.dumps(x) for x in lignes).encode()))
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [
        {"famille": "funding_history", "shard": "runtime/coffre_certifie/local/f.jsonl.gz", "sha256": "a" * 64}]}), encoding="utf-8")
    f = X.funding_horaire(tmp_path)
    heures, taux, prime = f["SOL"]
    assert list(heures) == [600, 660] and list(taux) == [1e-5, 2e-5], "une valeur par heure (minute de l'heure pile)"
    assert list(prime) == [-6.0, 4.0], "prime en pb"


def test_le_funding_horaire_ne_lit_de_l_index_que_la_liste_des_shards(tmp_path: Path) -> None:
    """12/12/2026 : LOCAL_INDEX.json pèse 2,7 Go, dont 37 Mo de shards ; la suite (historique du dédoublonnage) n'est
    jamais lue : ici elle est illisible, le résultat ne change pas."""
    coffre = tmp_path / "runtime" / "coffre_certifie"
    (coffre / "local").mkdir(parents=True)
    lignes = [{"coin": "SOL", "ts_ms": 3_600_000 * 10 + 37, "funding": 1e-5, "premium": -0.0006}]
    (coffre / "local" / "f.jsonl.gz").write_bytes(gzip.compress("\n".join(json.dumps(x) for x in lignes).encode()))
    texte = json.dumps({"schema": "v1", "shards": [
        {"famille": "funding_history", "shard": "runtime/coffre_certifie/local/f.jsonl.gz", "sha256": "a" * 64}],
        "historique_dedoublonnage": [{"lot": 1}]}, indent=2).encode()
    coupe = texte.index(b'"historique_dedoublonnage"')
    (coffre / "LOCAL_INDEX.json").write_bytes(texte[:coupe] + b"\x00" * 32)
    heures, taux, _prime = X.funding_horaire(tmp_path)["SOL"]
    assert list(heures) == [600] and list(taux) == [1e-5]
