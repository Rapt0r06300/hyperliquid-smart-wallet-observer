"""Ouvertures agressives : calcul VAULT PAR VAULT (10/12/2026, chantier n° 354).

66,2 M de fills (57,5 M observés + 8,7 M reconstruits) ne tiennent plus en un bloc : la garde mémoire a arrêté
l'étude à 01:53 puis à 01:58 (pic 12,5 Go), avant la moindre ligne. Préparation, réunion et décisions ont des clés
qui commencent par le vault ; seule la détection des jumeaux (sybil) lit tous les vaults, et elle ne lit que des
triplets (coin, minute, sens). Verrouille : décisions (ordre compris), unités, comptes et rejets IDENTIQUES au
calcul en bloc que faisait ``run_ouvertures`` jusqu'au 10/12, cas limites compris."""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import etude_copiabilite as E  # noqa: E402

# un avertissement de pandas sur les types d'une réunion annonce un résultat qui changera : refusé ici
pytestmark = pytest.mark.filterwarnings("error::FutureWarning")

T0 = 1_795_000_000_000
H = 3_600_000
LAG = 120_000
DEBUT, FIN = T0 + H, T0 + 70 * H
ACHAT = {"Open Long", "Close Short", "Short > Long"}
DIRS = ("Open Long", "Open Short", "Close Long", "Close Short", "Long > Short", "Short > Long")


def _ligne(rng, vault, coin, t, tid, *, obs=None, d=None, crossed=None, snap=False, px=None, sz=None):
    d = d or DIRS[int(rng.integers(0, len(DIRS)))]
    return {"vault": vault, "coin": coin, "time": int(t), "obs": int(t + 20_000 if obs is None else obs),
            "px": float(rng.uniform(10, 100) if px is None else px), "sz": float(rng.uniform(5, 400) if sz is None else sz),
            "signe": 1 if d in ACHAT else -1, "dir": d, "start_pos": float(rng.normal()), "closed_pnl": 0.0,
            "crossed": float(rng.choice([1.0, 1.0, 0.0, np.nan]) if crossed is None else crossed), "fee": 0.1,
            "tid": int(tid), "oid": int(tid // 3), "snap": bool(snap)}


def _en_lots(lignes, tailles):
    """Lots comme les caches réels : vault/coin/dir en catégories, vaults mêlés, ordre d'arrivée."""
    lots, debut = [], 0
    for taille in tailles:
        f = pd.DataFrame(lignes[debut:debut + taille], columns=list(E.cop.FILL_COLUMNS))
        for nom in ("vault", "coin", "dir"):
            f[nom] = f[nom].astype("category")
        lots.append(f)
        debut += taille
    reste = lignes[debut:]
    if reste:
        lots.append(_en_lots(reste, [len(reste)])[0])
    return lots


def _monde(seed=3):
    rng = np.random.default_rng(seed)
    tid = iter(range(10_000, 10**9))
    obs, rec = [], []
    # leaders ordinaires : rafales de 1 à 4 fills (une décision = plusieurs fills), délais réels variés
    for vault in ("0x1f", "0x9b", "0xe4", "0xff"):
        for _ in range(170):
            coin = ("BTC", "ETH", "SOL", "xyz:TSLA")[int(rng.integers(0, 4))]
            t, d, crossed = int(rng.integers(T0, T0 + 72 * H)), DIRS[int(rng.integers(0, 6))], [1.0, 0.0, np.nan][int(rng.integers(0, 3))]
            retard = int(rng.choice([15_000, 90_000, 290_000, 310_000, 2 * H]))
            for k in range(int(rng.integers(1, 5))):
                obs.append(_ligne(rng, vault, coin, t + k * 4_000, next(tid), obs=t + k * 4_000 + retard, d=d, crossed=crossed))
    # 0x0a n'ouvre que SOL et xyz:TSLA : l'ordre d'apparition des coins n'est PAS l'ordre alphabétique
    for _ in range(60):
        t = int(rng.integers(T0 + 2 * H, T0 + 60 * H))
        obs.append(_ligne(rng, "0x0a", ("xyz:TSLA", "SOL")[int(rng.integers(0, 2))], t, next(tid), d="Open Long", crossed=1.0))
    # Historique de jumeaux reçu avant le gel : lui seul peut définir les identités de l'évaluation.
    for i in range(220):
        t = DEBUT - (i + 1) * 60_000
        coin, d = ("BTC", "ETH", "SOL")[i % 3], ("Open Long", "Open Short")[i % 2]
        obs.append(_ligne(rng, "0xc1", coin, t + 1_000, next(tid), d=d, crossed=1.0, sz=200.0))
        obs.append(_ligne(rng, "0xc2", coin, t + 7_000, next(tid), d=d, crossed=1.0, sz=200.0))
    # Des signatures identiques futures n'ont aucun effet sur la carte déjà gelée.
    minutes = rng.choice(np.arange((T0 + 2 * H) // 60_000, (T0 + 60 * H) // 60_000), size=320, replace=False)
    for i, m in enumerate(minutes):
        coin, d = ("BTC", "ETH", "SOL")[i % 3], ("Open Long", "Open Short")[i % 2]
        obs.append(_ligne(rng, "0xc1", coin, m * 60_000 + 1_000, next(tid), d=d, crossed=1.0, sz=200.0))
        obs.append(_ligne(rng, "0xc2", coin, m * 60_000 + 7_000, next(tid), d=d, crossed=1.0, sz=200.0))
        if i % 3 == 0:
            obs.append(_ligne(rng, "0xc3", coin, m * 60_000 + 9_000, next(tid), d=d, crossed=1.0))
    # un vault qui ne fait que fermer en maker (aucune décision), un autre entièrement hors fenêtre
    for _ in range(40):
        obs.append(_ligne(rng, "0x55", "ETH", int(rng.integers(DEBUT, FIN)), next(tid), d="Close Long", crossed=0.0))
        obs.append(_ligne(rng, "0x77", "BTC", int(rng.integers(FIN + H, FIN + 5 * H)), next(tid), d="Open Long"))
    # un vault dans la fenêtre dont TOUTES les lignes sont rejetées (instantanés) : il n'est pas un leader
    for _ in range(25):
        obs.append(_ligne(rng, "0x66", "SOL", int(rng.integers(DEBUT, FIN)), next(tid), snap=True))
    # rejets : instantané non causal, prix nul, direction non directionnelle, observation avant l'événement
    for i in range(30):
        t = int(rng.integers(DEBUT, FIN))
        obs.append(_ligne(rng, "0x9b", "BTC", t, next(tid), snap=i % 4 == 0, px=0.0 if i % 4 == 1 else None,
                          d="Spot Dust Conversion" if i % 4 == 2 else None, obs=t - 10 * H if i % 4 == 3 else None))
    # doublons : le même fill relevé deux fois (le second plus tard), dans un autre lot
    obs.extend({**ligne, "obs": ligne["obs"] + 3 * H} for ligne in obs[::23])
    # reconstruits : copies de fills observés (gardés une fois, version observée), un vault vu seulement après coup
    for ligne in obs[::11]:
        rec.append({**ligne, "obs": ligne["time"] + LAG, "crossed": np.nan if ligne["tid"] % 2 else ligne["crossed"]})
    for _ in range(150):
        t = int(rng.integers(T0, T0 + 72 * H))
        rec.append(_ligne(rng, "0x3d", ("BTC", "ETH")[int(rng.integers(0, 2))], t, next(tid), obs=t + LAG))
    ordre = np.argsort([ligne["obs"] for ligne in obs], kind="stable")
    obs = [obs[i] for i in ordre]
    return _en_lots(obs, [500, 37, 900, 1, 650, 410]), _en_lots(rec, [120, 260])


def _en_bloc(lots_observes, lots_reconstruits):
    """Référence en bloc avec carte d'identités causale gelée à DEBUT."""
    prepares, rejets = [], {}
    baseline = []
    for numero, lots in enumerate((lots_observes, lots_reconstruits)):
        frames = []
        for f in lots:
            f = f.copy()
            for nom in ("vault", "coin", "dir"):
                f[nom] = f[nom].astype(str)
            frames.append(f)
        brut = pd.concat(frames, ignore_index=True)
        if numero == 0:
            avant_gel = (brut["time"] < DEBUT) & (brut["obs"] <= DEBUT)
            passe, _ = E.cop.prepare_fills(brut.loc[avant_gel], E.cop.CopiabilityConfig())
            retard = passe["obs"].to_numpy(dtype=np.int64) - passe["time"].to_numpy(dtype=np.int64)
            direct = passe.loc[retard <= E.evenements.MAX_DELAI_OBSERVATION_DIRECTE_MS].copy()
            direct["post"] = True
            baseline.append(direct)
        brut = E.filtrer_observations_entre_bornes(brut, (brut["time"] >= DEBUT) & (brut["time"] <= FIN))
        prepare, r = E.cop.prepare_fills(brut, E.cop.CopiabilityConfig())
        prepares.append(prepare)
        for raison, n in r.items():
            rejets[raison] = rejets.get(raison, 0) + n
    fills = E.evenements.assembler_fills(prepares[0], prepares[1], assumed_lag_ms=LAG)
    historique = pd.concat(baseline, ignore_index=True) if baseline else pd.DataFrame()
    unites = E.cop.detect_sybil_clusters_as_of(
        historique, freeze_ts_ms=DEBUT, config=E.cop.CopiabilityConfig(),
    )
    return fills, unites, E.evenements.build_events(fills, unites, E.evenements.EventStudyConfig()), rejets


def _par_vault(tmp_path, seuil=97, monde=None):
    observes, reconstruits = monde or _monde()
    return E.evenements_par_vault(iter(observes), iter(reconstruits), debut_ms=DEBUT, fin_ms=FIN, lag_ms=LAG,
                                  travail=tmp_path / "travail", seuil_lignes=seuil)


def test_le_calcul_par_vault_rend_exactement_le_calcul_en_bloc(tmp_path):
    fills, unites, attendu, rejets = _en_bloc(*_monde())
    res = _par_vault(tmp_path)
    pd.testing.assert_frame_equal(res["evenements"], attendu, check_exact=True)
    assert res["unites"] == unites
    assert res["fills"] == len(fills)
    assert res["leaders"] == fills["vault"].nunique()
    assert res["observes_en_direct"] == int(fills["post"].sum())
    assert res["rejets"] == rejets
    assert res["leader_grouping"]["freeze_ts_ms"] == DEBUT
    assert res["leader_grouping"]["baseline_unique_signatures"] >= 440
    assert len(res["leader_grouping"]["unit_map_sha256"]) == 64
    # le monde exerce bien chaque cas : jumeaux fusionnés, rafales, direct et reconstruit, rejets, hors fenêtre
    # 16/12/2026 : 0xc3 n'existe qu'APRÈS le gel, la carte gelée ne le connaît donc pas (signatures futures sans effet) ;
    # il reste sa propre unité dans les événements, sans être fusionné avec 0xc1 malgré des signatures identiques.
    assert unites["0xc2"] == "0xc1" and "0xc3" not in unites and (attendu["unit"] == "0xc3").any()
    assert len(attendu) > 300 and (attendu["n_fills"] > 1).any()
    assert attendu["post"].any() and not attendu["post"].all()
    assert {"snapshot_non_causal", "prix_ou_taille_invalide", "direction_non_directionnelle",
            "observation_avant_evenement", "doublon_identite"} <= set(rejets)
    assert "0x77" not in set(fills["vault"]) and "0x66" not in set(fills["vault"]) and "0x3d" in set(fills["vault"])
    assert list(pd.unique(attendu["coin"][attendu["unit"] == "0x0a"])) == ["SOL", "xyz:TSLA"]
    assert not (tmp_path / "travail").exists()


@pytest.mark.parametrize("seuil", [1, 10_000_000])
def test_la_taille_des_paquets_ecrits_sur_disque_ne_change_rien(tmp_path, seuil):
    attendu = _en_bloc(*_monde(seed=11))[2]
    res = _par_vault(tmp_path, seuil=seuil, monde=_monde(seed=11))
    pd.testing.assert_frame_equal(res["evenements"], attendu, check_exact=True)


def test_des_lots_aux_types_differents_sont_refuses_et_le_dossier_de_travail_est_retire(tmp_path):
    observes, reconstruits = _monde()
    reconstruits[1]["tid"] = reconstruits[1]["tid"].astype(float)
    with pytest.raises(ValueError, match="types"):
        _par_vault(tmp_path, monde=(observes, reconstruits))
    assert not (tmp_path / "travail").exists()


def test_les_textes_restent_les_memes_mais_ne_vivent_qu_une_fois_en_memoire():
    f = pd.DataFrame({"vault": pd.Categorical(["0xa", "0xb", None, "0xa"] * 500),
                      "coin": pd.Categorical(["BTC", "ETH", "BTC", "SOL"] * 500),
                      "dir": pd.Categorical(["Open Long", "Close Long", "Open Long", "Open Short"] * 500)})
    attendu = {nom: f[nom].astype(str) for nom in ("vault", "coin", "dir")}
    reserve: dict[str, str] = {}
    E._textes_partages(f, reserve)
    for nom, serie in attendu.items():
        pd.testing.assert_series_equal(f[nom], serie)
        assert len({id(x) for x in f[nom].to_numpy()}) == serie.nunique()


def test_l_etude_sur_decisions_deja_construites_rend_le_meme_rapport():
    fills, unites, evenements_, _ = _en_bloc(*_monde())
    ts = np.arange(T0 - H, T0 + 80 * H, 300_000, dtype=np.int64)
    coins = ("BTC", "ETH", "SOL", "xyz:TSLA")
    px = 50.0 * np.exp(np.cumsum(np.random.default_rng(5).normal(0, 0.002, (len(ts), len(coins))), axis=0))
    panneaux = {"bougies_5m": (E.cop.PricePanel(ts=ts, px=px, coins=coins, provenance="test", stale_ms=600_000), 300_000)}
    ecarts = {c: 2.0 for c in coins}
    attendu = E.evenements.run_event_study(fills, unites, panneaux, ecarts)
    assert E.evenements.etudier_evenements(evenements_, len(fills), panneaux, ecarts) == attendu


def test_l_etude_des_ouvertures_passe_par_le_calcul_par_vault():
    source = inspect.getsource(E.run_ouvertures)
    assert "evenements_par_vault(" in source and "etudier_evenements(" in source
    assert "load_fills(" not in source and "run_event_study(" not in source


def test_seuls_les_dossiers_de_travail_d_etudes_mortes_sont_retires(tmp_path):
    import os

    mort = tmp_path / f"{E.TRAVAIL_OUVERTURES}999999999-1"
    vivant = tmp_path / f"{E.TRAVAIL_OUVERTURES}{os.getpid()}-2"
    autre = tmp_path / "fills-v1-abc"
    for dossier in (mort, vivant, autre):
        (dossier / "lots").mkdir(parents=True)
        (dossier / "lots" / "x.pkl").write_bytes(b"x")
    E._nettoyer_travaux_abandonnes(tmp_path)
    assert not mort.exists() and vivant.exists() and autre.exists()
