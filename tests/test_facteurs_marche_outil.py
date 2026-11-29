"""L'outil des facteurs de marche, de bout en bout sur un faux coffre : gel, verrou, regard OOS unique, suivi."""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pytest

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import facteurs_marche as T  # noqa: E402

from hl_observer.backtesting import facteurs_marche as F  # noqa: E402

J0, N_JOURS, N_COINS = 20_000, 380, 25


@pytest.fixture(scope="module")
def coffre(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("coffre_facteurs")
    rng = np.random.default_rng(3)
    derive = np.linspace(-0.01, 0.01, N_COINS)                     # tendance par coin : un elu existera
    prix = 100.0 * np.cumprod(1.0 + rng.normal(0.0, 0.02, (N_JOURS, N_COINS)) + derive, axis=0)
    dossier = root / "runtime" / "coffre_certifie" / "local" / "shards"
    (dossier / "candle").mkdir(parents=True)
    (dossier / "funding_history").mkdir(parents=True)
    bougies, funding = dossier / "candle" / "lot__candles_1d.jsonl.gz", dossier / "funding_history" / "lot__funding_1h.jsonl.gz"
    with gzip.open(bougies, "wt", encoding="utf-8") as h:
        for j in range(N_JOURS):
            t = (J0 + j) * F.JOUR_MS
            for i in range(N_COINS):
                h.write(json.dumps({"coin": f"C{i:02d}", "t_ms": t, "c": float(prix[j, i]), "v": 5e6 / float(prix[j, i]),
                                    "interval": "1d", "source": "REST_BACKFILL_1D",
                                    "recv_ms": (J0 + N_JOURS + 1) * F.JOUR_MS}) + chr(10))
        h.write(json.dumps({"coin": "xyz:ACTION", "t_ms": J0 * F.JOUR_MS, "c": 1.0, "v": 1.0, "interval": "1d",
                            "recv_ms": (J0 + N_JOURS) * F.JOUR_MS}) + chr(10))
    with gzip.open(funding, "wt", encoding="utf-8") as h:
        for j in range(N_JOURS):
            for i in range(N_COINS):
                for heure in range(24):
                    h.write(json.dumps({"coin": f"C{i:02d}", "ts_ms": (J0 + j) * F.JOUR_MS + heure * 3_600_000,
                                        "funding": 1e-6, "interval": "1h"}) + chr(10))
    index = {"shards": [
        {"famille": "candle", "shard": bougies.relative_to(root).as_posix(), "sha256": "a" * 64},
        {"famille": "funding_history", "shard": funding.relative_to(root).as_posix(), "sha256": "b" * 64},
        {"famille": "candle", "shard": "runtime/absent__externe_ironflow_candles_1d.jsonl.gz", "sha256": "c" * 64}]}
    (root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text(json.dumps(index), encoding="utf-8")
    return root


def _lire(root: Path, nom: str):
    return json.loads((root / T.RAPPORTS / nom).read_text(encoding="utf-8"))


def test_la_chaine_complete_gel_campagne_regard_unique_suivi(coffre, capsys):
    racine = ["--root", str(coffre)]
    with pytest.raises(SystemExit, match="non gele"):
        T.main([*racine, "--campagne"])                            # rien ne se mesure avant le gel
    assert T.main([*racine, "--geler"]) == 0
    gel = _lire(coffre, "PROTOCOLE_GELE.json")
    couverture = _lire(coffre, "COUVERTURE.json")
    assert couverture["rendements_lus"] is False and couverture["rejets"]["espace_de_noms"] == 1
    assert gel["n_cellules"] == 56 and gel["coupes"]["fin_valid"] < gel["coupes"]["fin"]
    with pytest.raises(SystemExit, match="deja gele"):
        T.main([*racine, "--geler"])                               # un protocole gele ne se reecrit pas
    with pytest.raises(SystemExit, match="la campagne d'abord"):
        T.main([*racine, "--oos"])

    assert T.main([*racine, "--campagne", "--tirages", "3"]) == 0
    campagne = _lire(coffre, "CAMPAGNE.json")
    assert campagne["dernier_jour_lu"] == gel["coupes_dates"]["fin_valid"]          # LE VERROU : rien apres
    assert campagne["n_essais"] == 56 and campagne["elu_oos"]
    assert _lire(coffre, "ELU.json")["choisi_sans_voir_l_oos"] is True

    assert T.main([*racine, "--oos"]) == 0                         # le regard unique
    oos = _lire(coffre, "OOS.json")
    assert oos["cellule"]["id"] == campagne["elu_oos"] and oos["oos"]["n_jours"] > 30
    assert oos["periode_oos"][0] > gel["coupes_dates"]["fin_valid"]
    regards = (coffre / T.RAPPORTS / "REGARDS_OOS.ndjson").read_text(encoding="utf-8").splitlines()
    assert len(regards) == 1
    with pytest.raises(SystemExit, match="deja ete regarde"):
        T.main([*racine, "--oos"])                                 # et il ne se rouvre pas

    assert T.main([*racine, "--rapport"]) == 0
    rapport = (coffre / T.RAPPORTS / "RAPPORT.md").read_text(encoding="utf-8")
    assert "Hors echantillon (regard unique)" in rapport and "ELU OOS" in rapport and "PROUVE" not in rapport

    assert T.main([*racine, "--geler", "--vague", "2"]) == 0
    assert T.main([*racine, "--campagne", "--vague", "2", "--tirages", "2"]) == 0
    v2 = _lire(coffre, "CAMPAGNE_V2.json")
    assert v2["n_essais"] == 60 and v2["dernier_jour_lu"] == gel["coupes_dates"]["fin_valid"]
    with pytest.raises(SystemExit, match="deja ete regarde"):
        T.main([*racine, "--oos", "--vague", "2"])                 # un seul regard pour TOUTES les vagues

    assert T.main([*racine, "--suivi"]) == 0
    suivi = _lire(coffre, "SUIVI.json")
    assert suivi["jours_de_suivi_possibles"] == 0 and all(c["suivi"]["n_jours"] == 0 for c in suivi["cellules"])

    assert T.main([*racine, "--predictibilite", "--tirages", "2"]) == 0
    pred = _lire(coffre, "PREDICTIBILITE.json")
    assert pred["n_essais"] == 28 and pred["dernier_jour_lu"] == gel["coupes_dates"]["fin_valid"]
    assert _lire(coffre, "PROTOCOLE_GELE_V3.json")["vague"] == 3
    # vague 4 : uniquement les signaux declares predictifs par la vague 3, a tampon et equilibres en beta
    assert T.main([*racine, "--geler", "--vague", "4"]) == 0
    gel4 = _lire(coffre, "PROTOCOLE_GELE_V4.json")
    predictifs = {x["signal"] for x in pred["resultats"] if x["predictif"]}
    nouvelles = gel4["cellules"][60:]
    assert len(nouvelles) == 4 * len(predictifs) and {c["signal"] for c in nouvelles} == predictifs
    assert all(c.get("tampon") == 15 or c.get("equilibre_beta") is True for c in nouvelles)
    assert T.main([*racine, "--campagne", "--vague", "4", "--tirages", "2"]) == 0
    v4 = _lire(coffre, "CAMPAGNE_V4.json")
    assert v4["n_essais"] == 60 + len(nouvelles) and v4["dernier_jour_lu"] == gel["coupes_dates"]["fin_valid"]
    evenements = [json.loads(x)["evenement"] for x in
                  (coffre / T.RAPPORTS / "REGISTRE.ndjson").read_text(encoding="utf-8").splitlines()]
    assert evenements.index("PRE_ENREGISTREMENT") < evenements.index("CAMPAGNE")   # pre-enregistre AVANT la mesure
    capsys.readouterr()


def test_un_protocole_modifie_apres_gel_refuse_de_mesurer(coffre):
    chemin = coffre / T.RAPPORTS / "PROTOCOLE_GELE.json"
    if not chemin.is_file():
        T.main(["--root", str(coffre), "--geler"])
    original = chemin.read_text(encoding="utf-8")
    gel = json.loads(original)
    try:
        for cle, valeur in (("empreinte_protocole", "0" * 24), ("cellules", gel["cellules"][1:])):
            chemin.write_text(json.dumps({**gel, cle: valeur}), encoding="utf-8")   # regles ou grille changees
            with pytest.raises(SystemExit, match="ne correspond plus"):
                T.main(["--root", str(coffre), "--campagne", "--tirages", "1"])
    finally:
        chemin.write_text(original, encoding="utf-8")


def test_les_vagues_suivantes_gardent_les_dates_du_premier_gel(coffre):
    """Une bougie de plus ne doit JAMAIS deplacer le verrou : un jour d'OOS entrerait dans la selection."""
    racine = ["--root", str(coffre)]
    if not (coffre / T.RAPPORTS / "PROTOCOLE_GELE.json").is_file():
        T.main([*racine, "--geler"])
    premier = _lire(coffre, "PROTOCOLE_GELE.json")
    bougies = coffre / "runtime" / "coffre_certifie" / "local" / "shards" / "candle" / "lot__candles_1d.jsonl.gz"
    with gzip.open(bougies, "at", encoding="utf-8") as h:          # dix jours de bougies de plus pour tous les coins
        for j in range(N_JOURS, N_JOURS + 10):
            for i in range(N_COINS):
                h.write(json.dumps({"coin": f"C{i:02d}", "t_ms": (J0 + j) * F.JOUR_MS, "c": 100.0 + i, "v": 5e4,
                                    "interval": "1d", "recv_ms": (J0 + N_JOURS + 40) * F.JOUR_MS}) + chr(10))
    (coffre / T.RAPPORTS / "DEMI_ECARTS_MESURES.json").write_text(
        json.dumps({"demi_ecart_bps": {f"C{i:02d}": 1.5 for i in range(N_COINS)}}), encoding="utf-8")
    if not (coffre / T.RAPPORTS / "PREDICTIBILITE.json").is_file():
        T.main([*racine, "--predictibilite", "--tirages", "2"])
    assert T.main([*racine, "--geler", "--vague", "6"]) == 0
    gel6 = _lire(coffre, "PROTOCOLE_GELE_V6.json")
    assert gel6["coupes"] == premier["coupes"] and gel6["coupes_dates"] == premier["coupes_dates"]
    assert gel6["demi_ecarts_bps"]["C00"] == 1.5 and all(c["couts"] == "mesures" for c in gel6["cellules"])
    assert T.main([*racine, "--campagne", "--vague", "6", "--tirages", "2"]) == 0
    v6 = _lire(coffre, "CAMPAGNE_V6.json")
    assert v6["dernier_jour_lu"] == premier["coupes_dates"]["fin_valid"] and "mesure" in v6["modele_de_cout"]
