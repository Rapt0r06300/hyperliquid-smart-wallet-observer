"""Effets aléatoires : sans vraie dispersion tau vaut zéro et tout est ramené à la moyenne ; avec, elle est retrouvée."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import habilete_des_leaders as H  # noqa: E402


def test_sans_vraie_dispersion_le_meilleur_leader_observe_n_est_que_du_bruit():
    rng = np.random.default_rng(7)
    erreurs = np.full(200, 20.0)
    moyennes = rng.normal(0.0, 20.0, 200)                              # aucune habileté : seulement le bruit de mesure
    r = H.effets_aleatoires(moyennes, erreurs)
    assert r["tau"] < 6.0 and moyennes.max() > 40.0                    # le « meilleur » observé dépasse +40 bps...
    assert r["retrecies"].max() < 6.0                                  # ... mais sa meilleure estimation honnête est presque nulle


def test_une_vraie_dispersion_est_retrouvee_et_les_leaders_bien_mesures_sont_peu_retrecis():
    rng = np.random.default_rng(8)
    vraie = rng.normal(0.0, 30.0, 400)
    erreurs = np.where(np.arange(400) % 2 == 0, 5.0, 40.0)             # un leader sur deux est bien mesuré
    moyennes = vraie + rng.normal(0.0, erreurs)
    r = H.effets_aleatoires(moyennes, erreurs)
    assert 24.0 < r["tau"] < 36.0 and r["i2"] > 0.8
    bien, mal = np.arange(400) % 2 == 0, np.arange(400) % 2 == 1
    assert np.abs(r["retrecies"][bien] - moyennes[bien]).mean() < np.abs(r["retrecies"][mal] - moyennes[mal]).mean()


def test_la_moyenne_par_leader_retire_le_marche_du_jour_et_exige_assez_de_jours():
    jours = np.tile(np.arange(12), 3)
    leaders = np.repeat(["a", "b", "c"], 12)
    marche = np.tile(np.linspace(-200.0, 200.0, 12), 3)               # le marché du jour domine tout
    alea = np.random.default_rng(3).normal(0.0, 1.0, 36)
    valeurs = marche + np.repeat([10.0, 0.0, -10.0], 12) + alea
    noms, m, e, n = H.par_leader(valeurs, leaders, jours, jours_min=10)
    assert noms.tolist() == ["a", "b", "c"] and abs(m[0] - 10.0) < 1.5 and abs(m[2] + 10.0) < 1.5 and (e < 1.0).all()
    assert H.par_leader(valeurs[:20], leaders[:20], jours[:20], jours_min=10)[0].tolist() == ["a"]    # b n'a que 8 jours


def _table(jours_par_leader=14, seed=4):
    import pandas as pd

    rng = np.random.default_rng(seed)
    lignes = []
    for k, (nom, biais) in enumerate([("bon", 60.0), ("moyen1", 0.0), ("moyen2", 0.0), ("mauvais", -60.0)] * 3):
        for j in range(jours_par_leader):
            for _ in range(4):
                lignes.append({"unit": f"{nom}{k // 4}", "jour": 100 + j, "action": "OPEN", "signe": 1.0 if rng.random() < 0.5 else -1.0,
                               "brut_24h": biais + rng.normal(0, 30.0), "net_suivre_24h": biais - 12.0 + rng.normal(0, 30.0)})
    return pd.DataFrame(lignes)


def test_le_gel_s_ecrit_une_seule_fois_et_le_suivi_ne_lit_que_les_jours_d_apres(tmp_path):
    cache = tmp_path / H.D.CACHE
    cache.mkdir(parents=True)
    (tmp_path / H.GEL).parent.mkdir(parents=True, exist_ok=True)
    _table().to_parquet(cache / "table_a.parquet")
    gel = H.geler(tmp_path, now=1.0)
    assert gel["dernier_jour_utilise"] == 113 and gel["leaders_notes"] == 12
    assert all(x.startswith("bon") for x in gel["meilleurs"]) and all(x.startswith("mauvais") for x in gel["pires"])
    assert H.suivre(tmp_path)["jours_depuis_le_gel"] == 0                      # rien après le gel : rien à mesurer, rien d'inventé
    plus = _table(jours_par_leader=60, seed=5)                                 # la table a grandi : jours 100 à 159
    plus.to_parquet(cache / "table_b.parquet")
    import os
    os.utime(cache / "table_b.parquet", (2e9, 2e9))
    assert H.geler(tmp_path, now=9.0)["gele_a"] == 1.0                         # le gel n'est jamais réécrit
    s = H.suivre(tmp_path)
    assert s["jours_depuis_le_gel"] == 45 and s["etat"] == "A JUGER"           # jours 115 à 159 : le jour 114 est écarté (débordement)
    assert s["meilleurs"]["moyenne_bps"] > 30 and s["pires"]["moyenne_bps"] < -50
