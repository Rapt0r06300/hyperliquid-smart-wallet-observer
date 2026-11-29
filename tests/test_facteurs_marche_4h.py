"""Échelle 4 heures : le regard hors échantillon est unique, journalisé avant lecture, et borné entre verrou et gel."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import facteurs_marche_4h as Q  # noqa: E402

PAS = Q.PAS_MS
VERROU_JOUR = 20_600                                        # dernier jour de la période de sélection (fictif)
BARRES = 1_500


def _monde(tmp_path, monkeypatch):
    """30 coins, 1 500 barres de 4 h ; verrou après la barre 900, gel à la barre 1 300."""
    b0 = (VERROU_JOUR + 1) * Q.PAR_JOUR - 900
    rng = np.random.default_rng(11)
    bougies = []
    for i in range(30):
        prix = 100.0 * np.exp(np.cumsum(rng.normal(0, 0.01, BARRES)))
        volume = rng.uniform(5e4, 5e5, BARRES)
        for k in range(BARRES):
            t = (b0 + k) * PAS
            bougies.append({"coin": f"C{i:02d}", "interval": "4h", "t_ms": int(t), "c": float(prix[k]), "v": float(volume[k] / prix[k] * 10),
                            "recv_ms": int(t + PAS)})
    jour0 = b0 // Q.PAR_JOUR
    n_j = BARRES // Q.PAR_JOUR + 2
    funding = {"jour0": int(jour0), "coins": [f"C{i:02d}" for i in range(30)], "somme": np.zeros((30, n_j)),
               "heures": np.full((30, n_j), 24.0)}
    monkeypatch.setattr(Q, "bougies_4h", lambda root: iter(bougies))
    monkeypatch.setattr(Q.T, "funding", lambda root: funding)
    monkeypatch.setattr(Q.T, "cout_par_coin", lambda gel, coins, protocole: np.full(len(coins), 5e-4))
    rapports = tmp_path / Q.T.RAPPORTS
    rapports.mkdir(parents=True)
    (rapports / "PROTOCOLE_GELE_V8.json").write_text(json.dumps({"coupes": {"fin_valid": VERROU_JOUR}}), encoding="utf-8")
    (rapports / "ECHELLE_4H_GEL.json").write_text(json.dumps({
        "gele_a": 1.0, "barre_gel": b0 + 1_300,
        "cellule": {"id": "volume_surprise|haut|6", "signal": "volume_surprise", "sens": 1, "rebalancement": 6,
                    "net_bps_par_jour": 8.59}}), encoding="utf-8")
    return rapports, b0


def test_le_regard_est_unique_journalise_et_borne_entre_le_verrou_et_le_gel(tmp_path, monkeypatch):
    rapports, b0 = _monde(tmp_path, monkeypatch)
    r = Q.oos(tmp_path)
    regards = (rapports / "REGARDS_OOS.ndjson").read_text(encoding="utf-8").strip().splitlines()
    assert len(regards) == 1 and json.loads(regards[0])["elu"] == "volume_surprise|haut|6"
    assert (rapports / "OOS_4H.json").is_file()
    # seules les barres après le verrou (899) et jusqu'au gel (1 300) comptent : 401 au plus, jamais les 199 suivantes
    assert 300 <= r["oos"]["n_jours"] <= 401
    assert r["periode"][0] == Q.T._jour(VERROU_JOUR + 1)
    assert isinstance(r["oos"]["prouve"], bool) and "p_un_cote" in r["oos"]
    with pytest.raises(SystemExit, match="deja ete regarde"):
        Q.oos(tmp_path)                                                    # un second regard est refusé
    assert len((rapports / "REGARDS_OOS.ndjson").read_text(encoding="utf-8").strip().splitlines()) == 1


def test_sans_candidate_gelee_l_oos_reste_ferme_et_rien_n_est_journalise(tmp_path, monkeypatch):
    rapports, _ = _monde(tmp_path, monkeypatch)
    (rapports / "ECHELLE_4H_GEL.json").unlink()
    with pytest.raises(SystemExit, match="aucune cellule candidate"):
        Q.oos(tmp_path)
    assert not (rapports / "REGARDS_OOS.ndjson").exists()
