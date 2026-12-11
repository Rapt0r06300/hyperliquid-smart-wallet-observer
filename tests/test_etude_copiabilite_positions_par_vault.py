"""Portefeuilles observés : calcul COMPTE PAR COMPTE (10/12/2026, chantier n° 354).

L'étude des positions a monté à 13,3 Go pendant la lecture des 1 042 lots d'instantanés (arrêtée par le système à
03:0x) : la fusion des dex gardait l'état de TOUS les comptes avant d'en rendre un seul. Fusion des dex et conversion
en changements de position ne regardent jamais qu'un compte (adresse en minuscules) et rendent les comptes triés.
Verrouille : changements, instants vus, rejets et nombre d'instantanés complets IDENTIQUES au calcul d'un bloc."""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import etude_copiabilite as E  # noqa: E402

pytestmark = pytest.mark.filterwarnings("error::FutureWarning")

T0 = 1_795_000_000_000
M = 60_000


def _instantanes(seed=4):
    rng = np.random.default_rng(seed)
    lignes = []
    for _ in range(400):
        compte = ("0xAa", "0xaa", "0x0b", "0xc3", "0xFF")[int(rng.integers(0, 5))]  # 0xAa et 0xaa : un seul compte
        ts = T0 + int(rng.integers(0, 600)) * M
        dex = "" if rng.random() < 0.8 or compte == "0x0b" else ("xyz", "flx")[int(rng.integers(0, 2))]
        positions = [{"coin": c, "szi": str(round(float(rng.normal()), 3))}
                     for c in ("BTC", "ETH", "SOL", "xyz:TSLA") if rng.random() < 0.6]
        lignes.append({"vault": compte, "ts_ms": ts, "dex": dex, "nav_usd": float(rng.uniform(1e3, 1e5)),
                       "positions": positions})
    # cas limites : compte vide, instant invalide, positions illisibles, doublon d'instant, compte sans dex principal
    lignes += [{"vault": None, "ts_ms": T0, "dex": "", "positions": []},
               {"vault": "0xc3", "ts_ms": -5, "dex": "", "positions": []},
               {"vault": "0xc3", "ts_ms": T0 + 7 * M, "dex": "", "positions": "rien"},
               {"vault": "0xc3", "ts_ms": T0 + 8 * M, "dex": "", "positions": [{"coin": "BTC", "szi": "nan"}]},
               {"vault": "0xc3", "ts_ms": T0 + 9 * M, "dex": "", "positions": [{"coin": "", "szi": "1"}]},
               {"vault": "0x99", "ts_ms": T0 + 3 * M, "dex": "xyz", "positions": [{"coin": "xyz:TSLA", "szi": "2"}]}]
    lignes.append(dict(lignes[3]))
    ordre = rng.permutation(len(lignes))
    return [lignes[i] for i in ordre]


def _en_bloc(lignes):
    complets, rejets_fusion = E.replication.instantanes_complets(iter([dict(x) for x in lignes]))
    evenements, vus, rejets = E.cop.position_events_from_snapshots(complets)
    for raison, n in rejets_fusion.items():
        rejets[raison] = rejets.get(raison, 0) + n
    return evenements, vus, rejets, len(complets)


def _par_compte(tmp_path, lignes, seuil=37):
    return E.positions_par_compte(iter([dict(x) for x in lignes]), travail=tmp_path / "travail", seuil_lignes=seuil)


@pytest.mark.parametrize("seuil", [1, 37, 10_000_000])
def test_le_calcul_compte_par_compte_rend_exactement_le_calcul_en_bloc(tmp_path, seuil):
    lignes = _instantanes()
    evenements, vus, rejets, n = _en_bloc(lignes)
    res = _par_compte(tmp_path, lignes, seuil)
    pd.testing.assert_frame_equal(res["evenements"], evenements, check_exact=True)
    assert list(res["vus"]) == list(vus)
    for compte, instants in vus.items():
        np.testing.assert_array_equal(res["vus"][compte], instants)
        assert res["vus"][compte].dtype == instants.dtype
    assert res["rejets"] == rejets
    assert res["complets"] == n
    # le monde exerce chaque cas : majuscules réunies, dex HIP-3, périmètre, rejets
    assert "0xaa" in vus and "0xAa" not in vus and len(evenements) > 100
    assert {"instantane_invalide", "position_illisible", "compte_sans_dex_principal",
            "perimetre_change_sans_evenement"} <= set(rejets)
    assert not (tmp_path / "travail").exists()


def test_aucun_instantane_rend_le_meme_vide(tmp_path):
    evenements, vus, rejets, n = _en_bloc([])
    res = _par_compte(tmp_path, [])
    pd.testing.assert_frame_equal(res["evenements"], evenements)
    assert (res["vus"], res["rejets"], res["complets"]) == (vus, rejets, n)


def test_le_dossier_de_travail_est_retire_meme_en_cas_d_erreur(tmp_path):
    def flux():
        yield {"vault": "0xaa", "ts_ms": T0, "dex": "", "positions": []}
        raise RuntimeError("lot illisible")

    with pytest.raises(RuntimeError):
        E.positions_par_compte(flux(), travail=tmp_path / "travail", seuil_lignes=1)
    assert not (tmp_path / "travail").exists()


def test_l_etude_des_positions_passe_par_le_calcul_compte_par_compte():
    source = inspect.getsource(E.run_positions)
    assert "positions_par_compte(" in source
    assert "instantanes_complets(" not in source and "position_events_from_snapshots(" not in source


def test_les_dossiers_de_travail_des_positions_d_etudes_mortes_sont_retires(tmp_path):
    import os

    mort, vivant = tmp_path / f"{E.TRAVAIL_POSITIONS}999999999-1", tmp_path / f"{E.TRAVAIL_POSITIONS}{os.getpid()}-2"
    for dossier in (mort, vivant):
        dossier.mkdir()
    E._nettoyer_travaux_abandonnes(tmp_path)
    assert not mort.exists() and vivant.exists()


def test_la_lecture_et_le_traitement_ne_sont_jamais_muets(tmp_path, capsys):
    """« Aucun écran ne doit bug » : lire 1 042 lots dure des minutes ; une ligne d'avancement au plus par intervalle."""
    lignes = _instantanes()
    E.positions_par_compte(iter(lignes), travail=tmp_path / "travail", seuil_lignes=50, intervalle_s=0)
    sortie = capsys.readouterr().out
    assert f"[positions] instantanés lus : {len(lignes):,}" in sortie
    assert "[positions] comptes traités : " in sortie
    E.positions_par_compte(iter(lignes), travail=tmp_path / "travail", seuil_lignes=50)
    assert "[positions] instantanés lus" not in capsys.readouterr().out     # par défaut : au plus toutes les 30 s
