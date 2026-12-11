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


# --- Version EXÉCUTABLE à 100 USD (pré-enregistrée le 10/12/2026 à 12:10, AVANT toute mesure) ----------------------

def test_le_gel_de_la_version_100_usd_s_ecrit_une_seule_fois(tmp_path, monkeypatch):
    rapports, b0 = _monde(tmp_path, monkeypatch)
    g = Q.geler_100(tmp_path, barre_debut=b0 + 1_400)
    chemin = rapports / Q.GEL_100
    assert chemin.is_file() and g["barre_debut"] == b0 + 1_400 and g["barre_gel_parent"] == b0 + 1_300
    r = g["regle"]
    assert (r["signal"], r["sens"], r["rebalancement"]) == ("volume_surprise", 1, 6)     # recopiés de la cellule gelée
    assert r["large"] is False and r["par_jambe"] == 5 and r["poids_par_ligne"] == pytest.approx(0.1)
    assert g["paper_read_only"] is True and g["real_execution"] is False
    avant = chemin.read_bytes()
    with pytest.raises(SystemExit, match="deja gelee"):
        Q.geler_100(tmp_path, barre_debut=b0 + 1_450)                    # jamais réécrit, même autrement
    assert chemin.read_bytes() == avant


def test_le_suivi_100_usd_separe_la_fenetre_neuve_de_la_fenetre_deja_vue(tmp_path, monkeypatch):
    rapports, b0 = _monde(tmp_path, monkeypatch)
    Q.geler_100(tmp_path, barre_debut=b0 + 1_400)
    s = Q.suivre_100(tmp_path, ecrire=True)
    neuve, vue = s["fenetre_neuve"], s["fenetre_deja_vue"]
    assert 0 < neuve["barres_mesurees"] <= 99                            # barres b0+1401 .. b0+1499 seulement
    assert 0 < vue["barres_mesurees"] <= 100                             # barres b0+1301 .. b0+1400 seulement
    assert vue["non_independante"] is True and "non_independante" not in neuve
    assert neuve["bloc_barres"] == Q.PAR_JOUR and neuve["tirages"] == Q.TIRAGES_100
    assert neuve["ic95_bps_par_jour"][0] <= neuve["net_bps_par_jour"] <= neuve["ic95_bps_par_jour"][1]
    assert s["verdict"] == "MORE_DATA"                                   # 16 jours < 30 : rien ne se décide
    assert s["large_meme_fenetre_neuve"]["barres_mesurees"] > 0
    assert json.loads((rapports / Q.SUIVI_100).read_text(encoding="utf-8"))["verdict"] == "MORE_DATA"


def test_le_suivi_100_usd_rejoue_cinq_longs_et_cinq_courts_puis_la_version_large(tmp_path, monkeypatch):
    _, b0 = _monde(tmp_path, monkeypatch)
    Q.geler_100(tmp_path, barre_debut=b0 + 1_400)
    appels, vrai = [], Q.F.simuler

    def espion(*a, **k):
        appels.append(k)
        return vrai(*a, **k)

    monkeypatch.setattr(Q.F, "simuler", espion)
    Q.suivre_100(tmp_path, ecrire=False)
    assert [k["large"] for k in appels] == [False, True]
    assert appels[0]["protocole"].par_jambe == 5 and appels[0]["sens"] == 1 and appels[0]["rebalancement"] == 6
    assert appels[0]["cout_par_coin"] is not None                         # coûts mesurés par coin, comme la cellule


def test_sans_gel_le_suivi_100_usd_n_invente_rien(tmp_path, monkeypatch):
    rapports, _ = _monde(tmp_path, monkeypatch)
    assert Q.suivre_100(tmp_path, ecrire=False) == {"gel": "ABSENT"}
    assert not (rapports / Q.GEL_100).exists()
    (rapports / "ECHELLE_4H_GEL.json").unlink()
    with pytest.raises(SystemExit, match="aucune cellule candidate"):
        Q.suivre_100(tmp_path, ecrire=True)
    assert not (rapports / Q.GEL_100).exists()


@pytest.mark.parametrize("barres, moyenne, ic, attendu", [
    (0, None, None, "MORE_DATA"),
    (29 * 6, 1.0, [0.1, 2.0], "MORE_DATA"),          # moins de 30 jours : jamais de verdict
    (30 * 6, 1.0, [0.1, 2.0], "PROMISING"),
    (30 * 6, -1.0, [-2.0, -0.1], "REJECTED"),
    (60 * 6, -0.1, [-1.0, 0.5], "MORE_DATA"),
    (90 * 6, -0.1, [-1.0, 0.5], "REJECTED"),         # 90 jours sans moyenne positive : rejetée
    (90 * 6, 0.0, [-1.0, 0.5], "REJECTED"),
    (90 * 6, 0.1, [-1.0, 0.5], "MORE_DATA"),
])
def test_le_verdict_100_usd_suit_la_regle_ecrite_d_avance(barres, moyenne, ic, attendu):
    resume = {"n_jours": barres} if barres == 0 else {"n_jours": barres, "moyenne_bps": moyenne, "ic95": ic}
    assert Q.verdict_100(resume) == attendu


def test_la_ligne_de_commande_suivi_100_sans_ecriture_ne_gele_rien(tmp_path, monkeypatch, capsys):
    rapports, _ = _monde(tmp_path, monkeypatch)
    assert Q.main(["--root", str(tmp_path), "--suivi-100", "--sans-ecriture"]) == 0
    assert json.loads(capsys.readouterr().out) == {"gel": "ABSENT"}
    assert not (rapports / Q.GEL_100).exists()
