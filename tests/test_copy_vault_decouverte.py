"""Moteur de decouverte CopyVault et champion/challenger PAPER (27/11/2026) : causalite, garde-fous, verite connue."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.backtesting import copy_vault_champion_challenger as CC  # noqa: E402
from hl_observer.backtesting import copy_vault_decouverte as D  # noqa: E402
from hl_observer.backtesting import copy_vault_decouverte_banc as B  # noqa: E402
from hl_observer.backtesting.copy_vault_copiability_entrees import build_candle_panel  # noqa: E402

H, J = D.HEURE_MS, D.JOUR_MS
CAL = {"par_horizon": {str(h): {"sd_jour": 40.0, "sd_jour_unite": 40.0, "sd_decision": 120.0}
                       for h in D.DecouverteConfig().horizons_h}}
T0 = 20_000 * J


def _episode(i, vault="0xA", coin="BTC", action="OPEN", ts=T0, signe=1, usd=5_000.0):
    return {"fill_id": f"f{i}", "vault": vault, "coin": coin, "action": action, "ts_ms": ts, "fill_sign": signe,
            "taille_usd": usd}


def test_decisions_regroupe_dedoublonne_et_date_le_suivi():
    eps = [_episode(1), _episode(1), _episode(2, ts=T0 + 60_000), _episode(3, ts=T0 + 600_000),
           _episode(4, action="ADD", ts=T0 + 30_000), _episode(5, usd=10.0, ts=T0 + 5 * H),
           {"fill_id": "x", "action": "OPEN"}]
    dec, rejets = D.decisions_depuis_episodes(eps, entree_suivi_ms={"0xa": T0 + J})
    assert rejets["doublon"] == 1 and rejets["illisible"] == 1 and rejets["decision_sous_le_seuil"] == 1
    assert len(dec) == 3                                            # 1+2 regroupes ; 3 (10 min plus tard) ; ADD a part
    premiere = dec[(dec["action"] == "OPEN") & (dec["t0"] == T0)].iloc[0]
    assert premiere["n_fills"] == 2 and premiere["notional"] == 10_000.0
    assert premiere["t_available"] == premiere["t_last"] + D.DecouverteConfig().gap_ms + D.DecouverteConfig().retard_observation_ms
    assert (dec["entree_suivi"] == T0 + J).all() and (dec["unit"] == "0xa").all()


def _panel(prix_par_heure: dict[str, list[float]], debut=T0):
    bougies = [(coin, debut + k * H, px) for coin, serie in prix_par_heure.items() for k, px in enumerate(serie)]
    return build_candle_panel(bougies, interval_ms=H)


def test_enrichir_entre_apres_l_observation_et_paie_le_funding():
    prix = [100.0] * 30 + [110.0] * 60                                 # saut a la cloture de la 30e bougie
    panel = _panel({"BTC": prix})
    dec = pd.DataFrame({"unit": ["u"], "coin": ["BTC"], "signe": [1], "action": ["OPEN"],
                        "t0": [T0 + 30 * H - 30_000], "notional": [5e3], "n_fills": [1], "entree_suivi": [-1]})
    funding = {("BTC", int((T0 + 31 * H) // H) + k): 1e-4 for k in range(-2, 30)}
    out, _ = D.enrichir(dec, panel, bar_ms=H, funding=funding, demi_ecarts={"BTC": 1.0},
                        config=D.DecouverteConfig(horizons_h=(4,)))
    r = out.iloc[0]
    assert r["entree"] == T0 + 31 * H                                  # jamais avant t0 + 60 s + 60 s, arrondi a la bougie
    assert r["brut_4h"] == pytest.approx(0.0)                          # le saut etait deja publie : pas de faux gain
    cout = 2 * (D.DecouverteConfig().taker_bps + 1.0 + 1.0)
    assert r["net_suivre_4h"] == pytest.approx(-cout - 4 * 1e-4 * 1e4)  # long, funding positif : il paie 4 heures
    assert r["net_contrer_4h"] == pytest.approx(-cout + 4 * 1e-4 * 1e4)
    assert r["funding"] == "inconnu" and r["tendance"] == "stable"
    assert r["mouvement_24h_entree_bps"] == pytest.approx(1_000.0)


def test_tendance_est_figee_a_la_disponibilite_et_non_au_prix_d_entree():
    prix = [100.0] * 80
    prix[30] = 101.0
    prix[31] = 102.0
    panel = _panel({"BTC": prix})
    dec = pd.DataFrame({"unit": ["u"], "coin": ["BTC"], "signe": [1], "action": ["OPEN"],
                        "t0": [T0 + 29 * H + 54 * 60_000], "notional": [5e3], "n_fills": [1]})
    out, _ = D.enrichir(dec, panel, bar_ms=H, funding={}, demi_ecarts={"BTC": 1.0},
                        config=D.DecouverteConfig(horizons_h=(4,)))
    r = out.iloc[0]
    assert r["entree"] == T0 + 31 * H
    assert r["mouvement_24h_bps"] == pytest.approx(0.0)
    assert r["mouvement_24h_entree_bps"] == pytest.approx(100.0)
    assert r["tendance"] == "stable"
    altered_entry = prix.copy()
    altered_entry[30] = 105.0
    alternative, _ = D.enrichir(dec, _panel({"BTC": altered_entry}), bar_ms=H, funding={}, demi_ecarts={"BTC": 1.0},
                                 config=D.DecouverteConfig(horizons_h=(4,)))
    assert alternative.iloc[0]["mouvement_24h_bps"] == pytest.approx(r["mouvement_24h_bps"])
    assert alternative.iloc[0]["tendance"] == r["tendance"]


def test_entree_sur_bougie_manquante_attend_le_prochain_close_disponible():
    prix = [100.0] * 80
    prix[30] = None  # le close à l'heure cible n'existe pas pour ce coin
    prix[31] = 102.0
    panel = _panel({"BTC": prix})
    dec = pd.DataFrame({"unit": ["u"], "coin": ["BTC"], "signe": [1], "action": ["OPEN"],
                        "t0": [T0 + 29 * H + 54 * 60_000], "notional": [5e3], "n_fills": [1]})
    out, _ = D.enrichir(dec, panel, bar_ms=H, funding={}, demi_ecarts={"BTC": 1.0},
                        config=D.DecouverteConfig(horizons_h=(4,)))
    r = out.iloc[0]
    assert r["entree_cible"] == T0 + 31 * H
    assert r["entree"] == T0 + 32 * H
    assert r["mouvement_24h_bps"] == pytest.approx(0.0)
    assert r["mouvement_24h_entree_bps"] == pytest.approx(200.0)


@pytest.mark.parametrize(("signed_move", "expected"), [(100.0, "avec"), (-100.0, "contre"), (0.0, "stable")])
def test_classes_tendance_avec_contre_et_stable(signed_move, expected):
    prix = [100.0] * 80
    prix[5] = 100.0 - signed_move / 100.0
    panel = _panel({"BTC": prix})
    dec = pd.DataFrame({"unit": ["u"], "coin": ["BTC"], "signe": [1], "action": ["OPEN"],
                        "t0": [T0 + 29 * H + 54 * 60_000], "notional": [5e3], "n_fills": [1]})
    out, _ = D.enrichir(dec, panel, bar_ms=H, funding={}, demi_ecarts={"BTC": 0.0},
                        config=D.DecouverteConfig(horizons_h=(4,)))
    assert out.iloc[0]["tendance"] == expected
    assert out.iloc[0]["ecart_mesure"]


def test_mouvement_inconnu_si_le_prix_de_reference_est_absent():
    prix = [None] * 30 + [100.0] * 50
    panel = _panel({"BTC": prix})
    dec = pd.DataFrame({"unit": ["u"], "coin": ["BTC"], "signe": [1], "action": ["OPEN"],
                        "t0": [T0 + 29 * H + 54 * 60_000], "notional": [5e3], "n_fills": [1]})
    out, _ = D.enrichir(dec, panel, bar_ms=H, funding={}, demi_ecarts={},
                        config=D.DecouverteConfig(horizons_h=(4,)))
    assert out.iloc[0]["tendance"] == "inconnue"


def test_funding_partiel_est_visible_mais_ne_devient_pas_un_net_complet():
    panel = _panel({"BTC": [100.0] * 80})
    dec = pd.DataFrame({"unit": ["long", "short"], "coin": ["BTC", "BTC"], "signe": [1, -1],
                        "action": ["OPEN", "OPEN"], "t0": [T0 + 2 * H, T0 + 12 * H],
                        "notional": [5e3, 5e3], "n_fills": [1, 1]})
    taux = {("BTC", T0 // H + hour): 1e-3 for hour in (5, 6, 7, 15, 16, 17)}
    out, _ = D.enrichir(dec, panel, bar_ms=H, funding=taux, demi_ecarts={"BTC": 1.0},
                        config=D.DecouverteConfig(horizons_h=(4,), couverture_funding_min=0.5))
    assert out["funding_statut_4h"].tolist() == ["partiel_non_impute", "partiel_non_impute"]
    assert out["funding_couverture_4h"].tolist() == pytest.approx([0.75, 0.75])
    assert out["funding_seuil_diagnostic_atteint_4h"].tolist() == [True, True]
    assert out["funding_cumule_observe_bps_4h"].tolist() == pytest.approx([30.0, 30.0])
    assert out["net_suivre_4h"].isna().all() and out["net_contrer_4h"].isna().all()


@pytest.mark.parametrize(("bad_hour", "net_complet"), [(2, True), (5, False), (20, True)])
@pytest.mark.parametrize("bad_rate", [float("nan"), float("inf"), -float("inf")])
def test_funding_invalide_ne_contamine_pas_les_autres_heures(bad_hour, net_complet, bad_rate):
    panel = _panel({"BTC": [100.0] * 80})
    dec = pd.DataFrame({"unit": ["u"], "coin": ["BTC"], "signe": [1], "action": ["OPEN"],
                        "t0": [T0 + 2 * H], "notional": [5e3], "n_fills": [1]})
    funding = {("BTC", T0 // H + hour): 1e-4 for hour in range(4, 8)}
    funding[("BTC", T0 // H + bad_hour)] = bad_rate
    out, rejets = D.enrichir(dec, panel, bar_ms=H, funding=funding, demi_ecarts={"BTC": 1.0},
                             config=D.DecouverteConfig(horizons_h=(4,)))
    if net_complet:
        assert out.iloc[0]["net_suivre_4h"] == pytest.approx(-2 * (D.DecouverteConfig().taker_bps + 2.0) - 4.0)
    else:
        assert np.isnan(out.iloc[0]["net_suivre_4h"])
        assert out.iloc[0]["funding_statut_4h"] == "partiel_non_impute"
    assert rejets["funding_taux_ou_heure_invalide"] == 1


@pytest.mark.parametrize(("spread", "expected_status", "expected_cost"), [
    (0.0, "mesure_fournie_non_horodatee", 2 * (D.DecouverteConfig().taker_bps + 1.0)),
    (-15.0, "defaut_declare_mesure_invalide", 2 * (D.DecouverteConfig().taker_bps + 9.0)),
    (float("nan"), "defaut_declare_mesure_invalide", 2 * (D.DecouverteConfig().taker_bps + 9.0)),
])
def test_demi_spread_invalide_ne_peut_pas_reduire_artificiellement_les_couts(spread, expected_status, expected_cost):
    panel = _panel({"BTC": [100.0] * 80})
    dec = pd.DataFrame({"unit": ["u"], "coin": ["BTC"], "signe": [1], "action": ["OPEN"],
                        "t0": [T0 + 2 * H], "notional": [5e3], "n_fills": [1]})
    funding = {("BTC", T0 // H + hour): 0.0 for hour in range(80)}
    out, rejets = D.enrichir(dec, panel, bar_ms=H, funding=funding, demi_ecarts={"BTC": spread},
                             config=D.DecouverteConfig(horizons_h=(4,), demi_ecart_defaut_bps=8.0))
    assert out.iloc[0]["demi_ecart_statut"] == expected_status
    assert out.iloc[0]["cout_bps"] == pytest.approx(expected_cost)
    assert out.iloc[0]["net_suivre_4h"] == pytest.approx(-expected_cost)
    assert rejets["demi_ecart_invalide_defaut"] == int(not np.isfinite(spread) or spread < 0)


@pytest.mark.parametrize("bad_component", [float("nan"), float("inf"), -1.0])
def test_configuration_de_cout_invalide_bloque_le_net(bad_component):
    panel = _panel({"BTC": [100.0] * 80})
    dec = pd.DataFrame({"unit": ["u"], "coin": ["BTC"], "signe": [1], "action": ["OPEN"],
                        "t0": [T0 + 2 * H], "notional": [5e3], "n_fills": [1]})
    out, rejets = D.enrichir(dec, panel, bar_ms=H, funding={}, demi_ecarts={"BTC": 1.0},
                             config=D.DecouverteConfig(horizons_h=(4,), glissement_bps=bad_component))
    assert np.isnan(out.iloc[0]["cout_bps"])
    assert np.isnan(out.iloc[0]["net_suivre_4h"])
    assert rejets["configuration_cout_invalide"] == 1


def test_pnl_non_fini_est_inconnu_et_ne_peut_pas_entrer_dans_une_cellule():
    prix = [100.0] * 80
    prix[2] = 1e-300
    prix[6] = 1e300
    panel = _panel({"BTC": prix})
    dec = pd.DataFrame({"unit": ["u"], "coin": ["BTC"], "signe": [1], "action": ["OPEN"],
                        "t0": [T0 + 2 * H], "notional": [5e3], "n_fills": [1]})
    funding = {("BTC", T0 // H + hour): 0.0 for hour in range(80)}
    out, rejets = D.enrichir(dec, panel, bar_ms=H, funding=funding, demi_ecarts={"BTC": 1.0},
                             config=D.DecouverteConfig(horizons_h=(4,)))
    assert np.isnan(out.iloc[0]["brut_4h"])
    assert np.isnan(out.iloc[0]["net_suivre_4h"])
    assert np.isnan(out.iloc[0]["net_contrer_4h"])
    assert rejets["net_inconnu_4h"] == 1


def test_funding_nul_observe_est_neutre_et_distinct_d_un_funding_absent():
    panel = _panel({"BTC": [100.0] * 80})
    dec = pd.DataFrame({"unit": ["zero", "absent"], "coin": ["BTC", "BTC"], "signe": [1, -1],
                        "action": ["OPEN", "OPEN"], "t0": [T0 + 2 * H, T0 + 10 * H],
                        "notional": [5e3, 5e3], "n_fills": [1, 1]})
    funding = {("BTC", T0 // H + 2): 0.0}
    out, _ = D.enrichir(dec, panel, bar_ms=H, funding=funding, demi_ecarts={"BTC": 1.0},
                        config=D.DecouverteConfig(horizons_h=(4,)))
    assert out["funding"].tolist() == ["inconnu", "inconnu"]
    assert out["funding_statut_pre_entree"].tolist() == ["observe", "absent"]
    assert out.loc[0, "funding_heure_pre_entree"] == T0 // H + 2
    assert out.loc[0, "funding_taux_pre_entree"] == 0.0
    assert np.isnan(out.loc[1, "funding_taux_pre_entree"])


def test_funding_complet_est_impute_avec_le_signe_correct_pour_les_deux_sens():
    panel = _panel({"BTC": [100.0] * 80})
    dec = pd.DataFrame({"unit": ["long", "short"], "coin": ["BTC", "BTC"], "signe": [1, -1],
                        "action": ["OPEN", "OPEN"], "t0": [T0 + 2 * H, T0 + 12 * H],
                        "notional": [5e3, 5e3], "n_fills": [1, 1]})
    funding = {("BTC", T0 // H + hour): 1e-4 for hour in range(80)}
    out, _ = D.enrichir(dec, panel, bar_ms=H, funding=funding, demi_ecarts={"BTC": 1.0},
                        config=D.DecouverteConfig(horizons_h=(4,)))
    assert out["funding_statut_4h"].tolist() == ["complet", "complet"]
    assert out["net_suivre_4h"].tolist() == pytest.approx([-17.0, -9.0])
    assert out["net_contrer_4h"].tolist() == pytest.approx([-9.0, -17.0])


def test_dimensions_recherche_exposent_les_classes_neutres():
    assert "stable" in D.DIMENSIONS["tendance"][0]
    assert "neutre" in D.DIMENSIONS["funding"][0]
    config = D.DecouverteConfig()
    cellules = D.generer_cellules(D.Methode(profondeur=1), config)
    assert any(("tendance", "stable") in cellule["predicats"] for cellule in cellules)
    assert any(("funding", "neutre") in cellule["predicats"] for cellule in cellules)
    n_categories = sum(len(values) for values, _ in D.DIMENSIONS.values())
    assert len(cellules) == 2 * len(config.horizons_h) * (1 + n_categories)
    assert len(cellules) - 2 * len(config.horizons_h) * (1 + n_categories - 2) == 16
    assert D.DecouverteConfig().as_dict()["causal_features_version"] == "copy-vault-causal-features.v7"


def _table_brute(rows):
    df = pd.DataFrame(rows, columns=["unit", "coin", "signe", "t0", "notional"])
    config = D.DecouverteConfig()
    df["entree"] = df["t0"] + config.gap_ms + config.retard_observation_ms + config.reaction_ms
    df["net_suivre_4h"] = 1.0
    return df


def test_consensus_opposition_et_historique_ne_lisent_que_le_passe():
    cfg = D.DecouverteConfig(horizons_h=(4,), historique_min=1, historique_a_priori=0.0, taille_min_historique=2)
    rows = [("a", "BTC", 1, T0, 1e3), ("b", "BTC", 1, T0 + H, 1e3), ("a", "BTC", 1, T0 + 2 * H, 1e3),
            ("c", "BTC", -1, T0 + 3 * H, 1e3), ("b", "BTC", 1, T0 + 9 * H, 9e3), ("a", "BTC", 1, T0 + 20 * H, 1e3)]
    df = _table_brute(rows)
    D._predicats_causaux(df, cfg)
    assert df["consensus"].tolist()[:2] == ["seul", "accompagne"]      # b voit a ; a ne voit pas b (posterieur)
    assert df.loc[2, "consensus"] == "accompagne"                      # a voit b, pas lui-meme
    assert df.loc[3, "opposition"] == "oui" and df.loc[3, "consensus"] == "seul"
    assert df.loc[4, "consensus"] == "seul"                            # la fenetre de 4 h a oublie les autres
    assert df.loc[0, "historique_4h"] == "inconnu"
    assert df.loc[2, "historique_4h"] == "inconnu"                     # la 1re decision de a n'est pas encore denouee
    assert df.loc[5, "historique_4h"] == "gagnant"                     # denouees : comptees
    assert df.loc[4, "taille"] == "inconnue" and df.loc[5, "taille"] == "normale"


def test_populations_exploration_validation_exclue():
    df = pd.DataFrame({"t0": [T0, T0 + 10 * J, T0 + 20 * J, T0 + 21 * J], "entree": [T0, T0 + 10 * J, T0 + 20 * J, T0 + 21 * J],
                       "entree_suivi": [T0 + 10 * J, T0 + 10 * J, T0 + 30 * J, T0 + 10 * J],
                       "mouvement_24h_bps": [10.0, -50.0, 5.0, np.nan]})
    out = D.attribuer_populations(df, coupure_ms=None, config=D.DecouverteConfig())
    assert out["population"].tolist() == ["exploration", "exclue", "exclue", "exclue"]
    assert out["volatilite"].tolist()[3] == "inconnue"
    sans_dates = D.attribuer_populations(df.assign(entree_suivi=-1), coupure_ms=None)
    assert set(sans_dates["population"]) == {"exploration"}            # aucune validation fabriquee


def _table(seed=0, n_units=8, n_jours=80, par_jour=6, plantee=None, delta=0.0):
    rng = np.random.default_rng(seed)
    n = n_units * n_jours * par_jour
    jour = np.repeat(np.arange(n_jours), n_units * par_jour) + 20_000
    df = pd.DataFrame({"unit": np.tile(np.repeat([f"u{i}" for i in range(n_units)], par_jour), n_jours),
                       "coin": rng.choice(["BTC", "ETH", "SOL"], n), "signe": rng.choice([1, -1], n),
                       "t0": jour * J + rng.integers(0, J // 2, n)})
    df["t_last"] = df["t0"]
    df["obs"] = df["t0"]
    df["aggregation_closed_at_ms"] = df["t0"] + D.DecouverteConfig().gap_ms
    df["t_available"] = df["aggregation_closed_at_ms"]
    df["entree"] = df["t_available"] + H
    df["jour"] = df["entree"] // J
    df["notional"] = 5e3
    df["cout_bps"] = 12.0
    df["entree_suivi"] = (20_000 + 55) * J
    df["observe_en_direct"] = True  # fixture synthetique explicitement marquee; une provenance absente reste exclue.
    df["mouvement_24h_bps"] = rng.normal(0, 100, n)
    nouvelles = {"inversion_recente", "repetition_recente", "activite_autre_actif", "taille_premier_fill_relative"}
    rng_nouvelles = np.random.default_rng(seed + 100_000)
    for dim, (valeurs, _) in D.DIMENSIONS.items():
        if dim != "historique":
            df[dim] = (rng_nouvelles if dim in nouvelles else rng).choice(valeurs, n)
    for h in D.DecouverteConfig().horizons_h:
        df[f"historique_{h}h"] = rng.choice(["gagnant", "perdant"], n)
    out = D.attribuer_populations(df, coupure_ms=None)
    for dim in ("volatilite",):
        out[dim] = df[dim]
    return B.monde_synthetique(out, D.DecouverteConfig(), graine=seed, calibrage=CAL, plantee=plantee, delta_bps=delta)


def test_generer_cellules_deterministe_et_dans_la_grammaire():
    m, cfg = D.Methode(), D.DecouverteConfig()
    a, b = D.generer_cellules(m, cfg, graine=3), D.generer_cellules(m, cfg, graine=3)
    assert [c["id"] for c in a] == [c["id"] for c in b]
    assert all(len({p[0] for p in c["predicats"]}) == len(c["predicats"]) for c in a)
    un = D.generer_cellules(D.Methode(profondeur=1), cfg)
    assert len(un) == 2 * len(cfg.horizons_h) * (1 + len(D.predicats_disponibles())) and len(a) > len(un)


def test_une_methode_qui_affaiblit_un_garde_fou_est_refusee():
    assert not D.Methode(dsr_seuil=0.9).respecte_les_garde_fous()
    assert all(v.respecte_les_garde_fous() for v in B.voisines(D.Methode()))
    with pytest.raises(ValueError):
        D.juger_campagne(_table(), [], D.Methode(pbo_max=0.8))


def test_un_avantage_plante_est_gele_et_un_monde_nul_ne_gele_rien():
    plantee = D._cellule("suivre", 4, (("consensus", "accompagne"),))
    table = _table(seed=1, plantee=plantee, delta=150.0)
    cfg, m = D.DecouverteConfig(), D.Methode()
    cellules = D.generer_cellules(m, cfg)
    r = D.juger_campagne(table, cellules, m, cfg)
    assert plantee["id"] in {g["id"] for g in r["geles"]}
    assert D.verdict_campagne(r)["status"] == "MORE_DATA"              # une campagne ne prouve jamais rien
    nul = D.juger_campagne(_table(seed=2), cellules, m, cfg)
    assert nul["geles"] == []
    # plus d'essais anterieurs = DSR plus severe pour la meme cellule
    plus = D.juger_campagne(table, cellules, m, cfg, essais_anterieurs=100_000)
    d1 = next(x["dsr"] for x in r["resultats"] if x["id"] == plantee["id"])
    d2 = next(x["dsr"] for x in plus["resultats"] if x["id"] == plantee["id"])
    assert d2 < d1


def test_memoire_retient_ce_qui_aide_et_oriente_les_croisements():
    plantee = D._cellule("suivre", 4, (("taille", "grosse"),))
    r = D.juger_campagne(_table(seed=4, plantee=plantee, delta=150.0), D.generer_cellules(D.Methode(profondeur=1),
                         D.DecouverteConfig()), D.Methode(profondeur=1))
    memo = D.mettre_a_jour_memoire(None, r, campagne="c1")
    assert memo["predicats"]["suivre|taille=grosse"]["aide"] >= 1
    assert D.choisir_croisements(memo, "suivre", 3, 5) == D.choisir_croisements(memo, "suivre", 3, 5)
    assert len(memo["campagnes"]) == 1 and plantee["id"] in memo["cellules"]


def test_banc_a_verite_connue_et_amelioration_sans_affaiblissement():
    table = _table(seed=5)
    cfg = D.DecouverteConfig(tirages=200)
    plantees = B.tirer_plantees(B.cellules_reference(table, cfg), [1, 2, 3])
    e = B.evaluer_methode(table, D.Methode(), cfg, graines=[1, 2, 3], plantees=plantees, calibrage=CAL,
                          delta_bps=300.0)
    assert e["rappel"] >= 2 / 3 and e["mondes_nuls_avec_faux"] <= 1 / 3
    dec = B.ameliorer_methode(table, D.Methode(profondeur=1), cfg, version_banc=1, mondes=2, calibrage=CAL)
    # toutes les methodes affrontent les MEMES mondes : une seule liste de cellules plantees, tiree d'une reference fixe
    assert len(dec["cellules_plantees"]) == 2
    assert all(len(v["banc"]["touches_par_monde"]) == 2 * 2 for v in dec["variantes"])     # 2 mondes x 2 tailles
    assert dec["decision"] in {"CONSERVEE", "ADOPTEE", "RETOUR_ARRIERE", "AUCUNE_VARIANTE_SURE",
                               "CONSERVEE_GAIN_NON_SIGNIFICATIF"}
    assert D.Methode(**dec["methode_retenue"]).respecte_les_garde_fous()


def test_benjamini_hochberg():
    assert D.benjamini_hochberg({"a": 0.001, "b": 0.02, "c": 0.04, "d": 0.5}, 0.10) == {"a", "b", "c"}
    assert D.benjamini_hochberg({"a": 0.2, "b": 0.3}, 0.10) == set()


# --------------------------------------------------------------------------- champion / challenger

def _suivi(gel_jour, n_jours, moyenne, seed=0, cellule=None):
    rng = np.random.default_rng(seed)
    lignes = []
    for d in range(n_jours):
        for u in range(4):
            t0 = (gel_jour + 1 + d) * J + 1000 * u
            fermeture = t0 + D.DecouverteConfig().gap_ms
            lignes.append({"unit": f"u{u}", "coin": "BTC", "signe": 1, "t0": t0, "t_last": t0,
                           "obs": t0, "t_available": fermeture, "aggregation_closed_at_ms": fermeture,
                           "entree": t0 + H,
                           "jour": (t0 + H) // J, "entree_suivi": 1, "consensus": "accompagne",
                           "net_suivre_4h": moyenne + rng.normal(0, 5), "observe_en_direct": True})
    return pd.DataFrame(lignes)


def _gele(id_="c1", predicats=(("consensus", "accompagne"),)):
    return {"id": id_, "direction": "suivre", "horizon_h": 4, "predicats": predicats,
            "exploration": {"moyenne_bps": 20.0, "ecart_bps": 5.0}, "dsr": 0.97}


def test_gel_garde_sa_date_et_suivi_apres_gel_seulement():
    etat = CC.enregistrer_geles(CC.etat_initial(), [_gele()], gel_ms=100 * J, campagne="c1", methode_version=1)
    etat = CC.enregistrer_geles(etat, [_gele()], gel_ms=200 * J, campagne="c2", methode_version=1)
    assert etat["challengers"]["c1"]["gel_ms"] == 100 * J
    table = pd.concat([_suivi(90, 5, 50.0), _suivi(100, 3, 20.0)])
    jours, x = CC.serie_de_suivi(table, etat["challengers"]["c1"], now_ms=200 * J)
    assert len(jours) == 3 and abs(x.mean() - 20.0) < 5                 # les jours d'avant le gel ne comptent pas


def test_promotion_puis_invalidation_et_retour_arriere():
    etat = CC.enregistrer_geles(CC.etat_initial(), [_gele()], gel_ms=100 * J, campagne="c1", methode_version=1)
    etat, ev = CC.evaluer(etat, _suivi(100, 35, 20.0), now_ms=200 * J)
    assert etat["champion"] == CC.AUCUN_TRADE
    assert etat["research_leader"] == "c1"
    assert ev[-1]["evenement"] == "EXECUTABLE_REPLAY_REQUIRED"
    assert etat["challengers"]["c1"]["economic_validation"]["verdict"] == "MORE_DATA"
    assert etat["recommandation_paper"]["applique_au_moteur"] is False
    perdant = pd.concat([_suivi(100, 35, 20.0), _suivi(135, 20, -30.0, seed=1)])
    etat, ev = CC.evaluer(etat, perdant, now_ms=300 * J)
    assert etat["challengers"]["c1"]["etat"] == "INVALIDE"
    assert etat["champion"] == CC.AUCUN_TRADE
    assert etat["research_leader"] is None
    assert any(e["evenement"] == "RESEARCH_LEADER_INVALIDATED" for e in ev)


def test_invalidation_ne_restaure_pas_un_ancien_champion_sans_revalidation():
    etat = CC.enregistrer_geles(CC.etat_initial(), [_gele()], gel_ms=100 * J, campagne="c1", methode_version=1)
    etat["champion"] = "c1"
    etat["challengers"]["c1"]["etat"] = "CHAMPION"
    etat["pile_champions"] = ["ancien-perime"]
    etat["challengers"]["ancien-perime"] = {"id": "ancien-perime", "etat": "DETRONE"}

    resultat, evenements = CC.evaluer(etat, _suivi(100, 35, -30.0), now_ms=200 * J)

    assert resultat["champion"] == CC.AUCUN_TRADE
    assert resultat["research_leader"] is None
    assert resultat["challengers"]["ancien-perime"]["etat"] == "DETRONE"
    assert any(e["evenement"] == "CHAMPION_RECLASSIFIED_RESEARCH_ONLY" for e in evenements)
    assert any(e["evenement"] == "RESEARCH_LEADER_INVALIDATED" for e in evenements)


def test_reference_champion_absente_ne_valide_pas_un_challenger():
    challenger = _gele()
    challenger["id"] = "nouveau"
    jours = np.arange(40, dtype=np.int64)
    series = {"nouveau": (jours, np.full(40, 20.0))}

    assert not CC._bat_le_champion(challenger, {"champion": "reference-absente"}, series, D.DecouverteConfig())


def test_un_challenger_qui_perd_est_invalide_sans_jamais_etre_promu():
    etat = CC.enregistrer_geles(CC.etat_initial(), [_gele()], gel_ms=100 * J, campagne="c1", methode_version=1)
    etat, _ = CC.evaluer(etat, _suivi(100, 12, -25.0), now_ms=200 * J)
    assert etat["challengers"]["c1"]["etat"] == "INVALIDE" and etat["champion"] == CC.AUCUN_TRADE


def test_page_hinkley_detecte_un_decrochage():
    assert not CC.page_hinkley([20.0] * 30, reference=20.0, ecart=5.0)["alarme"]
    assert CC.page_hinkley([20.0] * 10 + [0.0] * 10, reference=20.0, ecart=5.0)["alarme"]


def test_un_progres_de_methode_doit_etre_significatif_sur_les_memes_mondes():
    assert B.p_apparie([True] * 6 + [False] * 2, [False] * 8) == pytest.approx(1 / 64)
    assert B.p_apparie([True, False] * 4, [False, True] * 4) == pytest.approx(0.6367, abs=1e-3)   # 4 contre 4 : rien
    assert B.p_apparie([False] * 5, [False] * 5) == 1.0


def test_puissance_dit_ce_que_le_labo_sait_voir():
    table = _table(seed=6)
    p = B.puissance(table, D.Methode(profondeur=1), D.DecouverteConfig(), graines=[1, 2], deltas=(20.0, 400.0),
                    calibrage=CAL)
    assert p["courbe"]["400"]["rappel"] >= p["courbe"]["20"]["rappel"]
    assert p["effet_minimal_detectable_bps"] in (None, 20.0, 400.0)


# --------------------------------------------------------------------------- juge v2 (relecture du 27/11)

def test_une_copie_deja_tenue_n_est_pas_comptee_deux_fois():
    panel = _panel({"BTC": [100.0 + k for k in range(80)]})
    dec = pd.DataFrame({"unit": ["u", "u", "u"], "coin": ["BTC"] * 3, "signe": [1, 1, 1], "action": ["OPEN", "ADD", "OPEN"],
                        "t0": [T0 + 2 * H, T0 + 3 * H, T0 + 9 * H], "notional": [5e3] * 3, "n_fills": [1] * 3,
                        "entree_suivi": [-1] * 3})
    funding = {("BTC", T0 // H + k): 1e-5 for k in range(80)}           # funding connu : sinon net inconnu (voulu)
    out, rejets = D.enrichir(dec, panel, bar_ms=H, funding=funding, demi_ecarts={"BTC": 1.0},
                             config=D.DecouverteConfig(horizons_h=(4,)))
    nets = out["net_suivre_4h"].tolist()
    assert np.isnan(nets[1]) and not np.isnan(nets[0]) and not np.isnan(nets[2])      # la 2e arrive copie tenue
    assert rejets["chevauchement_4h"] == 1


def test_pbo_par_direction_et_horizon():
    r = D.juger_campagne(_table(seed=7), D.generer_cellules(D.Methode(profondeur=1), D.DecouverteConfig()),
                         D.Methode(profondeur=1), D.DecouverteConfig())
    assert set(r["pbo_par_groupe"]) == {f"{d}_{h}h" for d in D.DIRECTIONS for h in D.DecouverteConfig().horizons_h}
    assert r["juge_version"] == D.JUGE_VERSION and r["jours_selection"] > r["jours_exploration"]


def test_pbo_groupe_refuse_une_cellule_incomplete_au_lieu_de_la_supprimer():
    cfg = D.DecouverteConfig()
    table = _table(seed=15)
    cellules = D.generer_cellules(D.Methode(profondeur=1), cfg)
    jours = np.sort(table.loc[table["population"].isin(("exploration", "validation")), "jour"].unique())
    premier_bloc = np.array_split(jours, cfg.blocs_pbo)[0]
    incomplet = table["consensus"].eq("accompagne") & table["jour"].isin(premier_bloc)
    assert incomplet.any()
    table.loc[incomplet, "net_suivre_4h"] = np.nan

    rapport = D.juger_campagne(table, cellules, D.Methode(profondeur=1), cfg)

    assert rapport["pbo_par_groupe"]["suivre_4h"]["pbo"] is None


def test_jamais_refutee_sur_des_couts_supposes():
    table = _table(seed=8)
    for h in D.DecouverteConfig().horizons_h:
        table[f"net_suivre_{h}h"] = table[f"net_suivre_{h}h"] - 300.0       # nettement perdant partout
    cellules = D.generer_cellules(D.Methode(profondeur=1), D.DecouverteConfig())
    suppose = D.juger_campagne(table, cellules, D.Methode(profondeur=1), D.DecouverteConfig())
    assert not any(r["statut"] == "REFUTEE" for r in suppose["resultats"])
    non_horodate = D.juger_campagne(table.assign(ecart_mesure=True, cout_statut="mesure_fournie_non_horodatee"),
                                   cellules, D.Methode(profondeur=1), D.DecouverteConfig())
    assert not any(r["statut"] == "REFUTEE" for r in non_horodate["resultats"])
    # Statut causal simulé pour tester uniquement la porte de jugement.
    mesure = D.juger_campagne(table.assign(cout_statut="observe_causal"), cellules, D.Methode(profondeur=1),
                             D.DecouverteConfig())
    assert any(r["statut"] == "REFUTEE" and r["direction"] == "suivre" for r in mesure["resultats"])


def test_memes_donnees_la_memoire_ne_recompte_rien():
    r = D.juger_campagne(_table(seed=9), D.generer_cellules(D.Methode(profondeur=1), D.DecouverteConfig()),
                         D.Methode(profondeur=1))
    m1 = D.mettre_a_jour_memoire(None, r, campagne="c1", cle_donnees="k")
    m2 = D.mettre_a_jour_memoire(m1, r, campagne="c2", cle_donnees="k")
    assert m2 == m1
    m3 = D.mettre_a_jour_memoire(m1, r, campagne="c3", cle_donnees="k2")
    assert len(m3["campagnes"]) == 2


def test_le_calibrage_reproduit_l_ecart_type_journalier_reel():
    table = _table(seed=10)
    cfg = D.DecouverteConfig()
    cal = B.calibrer_banc(table, cfg)
    verif = B.verifier_calibrage(table, cfg, cal)
    for h in [str(x) for x in D.DecouverteConfig().horizons_h]:
        assert 0.75 <= verif[h]["synthetique"] / verif[h]["reel"] <= 1.25          # recale sur le reel


def test_les_recus_du_depot_sont_emis():
    etat = CC.enregistrer_geles(CC.etat_initial(), [_gele()], gel_ms=100 * J, campagne="c1", methode_version=1)
    etat, _ = CC.evaluer(etat, _suivi(100, 12, 20.0), now_ms=200 * J)
    recus = etat["challengers"]["c1"]["recus"]
    assert recus["forward_freeze"]["verdict"] == "FORWARD_AFTER_FREEZE"
    assert recus["champion_drift"]["verdict"] in ("STABLE", "DEGRADED")


# --------------------------------------------------------------------------- juge v3 : reperage puis confirmation

def test_la_surveillance_repere_mais_ne_promeut_jamais_sans_suivi():
    cfg = D.DecouverteConfig()
    r = D.juger_campagne(_table(seed=2), D.generer_cellules(D.Methode(), cfg), D.Methode(), cfg)
    assert r["geles"] == [] and 0 < len(r["surveillance"]) <= cfg.max_surveillance     # monde nul : reperees au hasard
    assert all(x["statut"] == "SURVEILLANCE" and x["selection"]["moyenne_bps"] > 0 for x in r["surveillance"])
    assert D.verdict_campagne(r)["status"] == "MORE_DATA"
    # suivi d'esperance nulle : jamais promu
    etat = CC.enregistrer_geles(CC.etat_initial(), [_gele()], gel_ms=100 * J, campagne="c1", methode_version=1,
                                palier="SURVEILLANCE")
    etat, ev = CC.evaluer(etat, _suivi(100, 40, 0.0, seed=3), now_ms=300 * J)
    assert etat["champion"] == CC.AUCUN_TRADE and not any(e["evenement"] == "PROMOTION" for e in ev)
    assert etat["challengers"]["c1"]["palier"] == "SURVEILLANCE"



def test_essais_effectifs_li_ji():
    rng = np.random.default_rng(0)
    jours = np.arange(60)
    base = rng.normal(0, 1, 60)
    identiques = [(jours, base.copy()) for _ in range(10)]                # 10 copies d'une meme serie : 1 essai
    assert D.essais_effectifs_li_ji(identiques, jours) == pytest.approx(1.0, abs=1e-6)
    independantes = [(jours, rng.normal(0, 1, 60)) for _ in range(10)]    # independantes : pres de 10
    assert 7.0 <= D.essais_effectifs_li_ji(independantes, jours) <= 10.0
    r = D.juger_campagne(_table(seed=11), D.generer_cellules(D.Methode(profondeur=1), D.DecouverteConfig()),
                         D.Methode(profondeur=1, essais_effectifs=True), D.DecouverteConfig())
    assert r["essais_effectifs_li_ji"] is not None and r["n_essais_dsr"] <= r["n_cellules"]


def test_li_ji_refuse_series_journalieres_non_alignees_au_lieu_de_imputer_la_moyenne():
    jours = np.arange(12)
    rng = np.random.default_rng(27)
    complet = rng.normal(size=jours.size)
    partiel = rng.normal(size=jours.size - 2)

    assert D.essais_effectifs_li_ji([(jours, complet), (jours[:-2], partiel)], jours) is None


def test_li_ji_ne_supprime_pas_silencieusement_une_cellule_constante():
    jours = np.arange(12)
    rng = np.random.default_rng(28)
    series = [(jours, rng.normal(size=12)), (jours, rng.normal(size=12)), (jours, np.ones(12))]

    assert D.essais_effectifs_li_ji(series, jours) is None


def test_essais_effectifs_ne_reduit_jamais_les_essais_historiques(monkeypatch):
    cfg = D.DecouverteConfig(horizons_h=(4,))
    cellules = [D._cellule("suivre", 4, ()), D._cellule("suivre", 4, (("consensus", "accompagne"),))]
    monkeypatch.setattr(D, "essais_effectifs_li_ji", lambda *_args: 1.1)
    methode = D.Methode(profondeur=1, essais_effectifs=True)

    courant = D.juger_campagne(_table(seed=13), cellules, methode, cfg, rapide=True)
    avec_historique = D.juger_campagne(_table(seed=13), cellules, methode, cfg,
                                       essais_anterieurs=100, rapide=True)

    assert courant["n_essais_dsr"] == 2  # l'arrondi doit être conservateur
    assert avec_historique["n_essais_dsr"] == courant["n_essais_dsr"] + 100


@pytest.mark.parametrize("essais_anterieurs", [-1, 1.5, True])
def test_nombre_essais_historique_invalide_est_refuse(essais_anterieurs):
    with pytest.raises(ValueError, match="essais_anterieurs"):
        D.juger_campagne(_table(seed=14), [], D.Methode(), essais_anterieurs=essais_anterieurs, rapide=True)


def test_dsr_ne_plafonne_pas_la_variance_historique():
    cfg = D.DecouverteConfig(horizons_h=(4,))
    cellules = [D._cellule("suivre", 4, ()), D._cellule("suivre", 4, (("consensus", "accompagne"),))]
    methode = D.Methode(profondeur=1)
    table = _table(seed=13)
    courant = D.juger_campagne(table, cellules, methode, cfg, rapide=True)
    historique = D.juger_campagne(table, cellules, methode, cfg, essais_anterieurs=3,
                                  sharpes_anterieurs=[-10.0, 0.0, 10.0], rapide=True)
    mesures = [r for r in historique["resultats"] if "var_sr_utilisee" in r]
    assert mesures
    assert all(r["var_sr_utilisee"] >= 100.0 for r in mesures)
    reference = {r["id"]: r["dsr"] for r in courant["resultats"]}
    assert all(r["dsr"] <= reference[r["id"]] for r in mesures if r["dsr"] is not None)


@pytest.mark.parametrize("valeur", [float("nan"), float("inf"), True, "1", 10 ** 400])
def test_dsr_refuse_un_sharpe_historique_invalide(valeur):
    with pytest.raises(ValueError, match="sharpes_anterieurs"):
        D.juger_campagne(_table(seed=14), [], D.Methode(), sharpes_anterieurs=[valeur], rapide=True)



def test_confirmation_d_une_seule_variante_annoncee():
    table = _table(seed=12)
    cfg = D.DecouverteConfig(tirages=200)
    var = [D.Methode(profondeur=1, essais_effectifs=True, version=2)]
    dec = B.ameliorer_methode(table, D.Methode(profondeur=1), cfg, version_banc=3, mondes=2, calibrage=CAL, variantes=var)
    assert len(dec["variantes"]) == 1 and dec["variantes"][0]["methode"]["essais_effectifs"] is True
    with pytest.raises(ValueError):
        B.ameliorer_methode(table, D.Methode(), cfg, version_banc=3, mondes=1, calibrage=CAL,
                            variantes=[D.Methode(dsr_seuil=0.5)])



# --------------------------------------------------------------------------- sources : fills des collecteurs

def test_action_du_fill():
    from hl_observer.backtesting import copy_vault_decouverte_sources as S

    assert S.action_du_fill("Open Long", 0.0, 1.0) == "OPEN" and S.action_du_fill("Open Long", 2.0, 1.0) == "ADD"
    assert S.action_du_fill("Close Short", -1.0, 1.0) == "CLOSE" and S.action_du_fill("Close Long", 3.0, 1.0) == "REDUCE"
    assert S.action_du_fill("Long > Short", 1.0, 2.0) == "OPEN" and S.action_du_fill("Liquidation", 1.0, 1.0) is None


def _cadre(**colonnes):
    n = len(colonnes["time"])
    base = {"coin": ["BTC"] * n, "px": [100.0] * n, "sz": [20.0] * n, "snap": [False] * n, "crossed": [0.0] * n}
    return pd.DataFrame({**base, **colonnes})


def test_un_trade_vu_deux_fois_compte_une_fois_dans_sa_version_observee():
    from hl_observer.backtesting import copy_vault_decouverte_sources as S

    cadre = _cadre(vault=["0xA", "0xA", "0xB"], time=[T0, T0 + 1000, T0], obs=[T0 + 2000, T0 + 3000, T0 + 500],
                   signe=[1, 1, -1], dir=["Open Long", "Open Long", "Open Short"], start_pos=[0.0, 20.0, 0.0],
                   crossed=[1.0, 0.0, 0.0], tid=[7, 8, 9], snap=[False, False, True])
    compact = S.compacter_cadre(cadre)
    assert compact["vaults"].tolist() == ["0xa", "0xb"] and len(compact["t"]) == 2      # l'instantane de 0xB est ecarte
    episodes = S.compacter_episodes([{"action": "OPEN", "ts_ms": T0, "vault": "0xA", "coin": "BTC", "fill_sign": 1,
                                      "taille_usd": 2000.0, "tid": 7}])
    dec, rejets = S.decisions_depuis_parties([episodes, compact], ["0xa", "0xb"], entree_suivi_ms={"0xa": T0 - J})
    assert rejets["doublon"] == 1 and len(dec) == 2 and set(dec["action"]) == {"OPEN", "ADD"}
    ouverture = dec[dec["action"] == "OPEN"].iloc[0]
    assert ouverture["obs"] == T0 + 2000 and bool(ouverture["observe_en_direct"]) and ouverture["crossed"] == 1.0
    assert ouverture["unit"] == "0xa" and ouverture["entree_suivi"] == T0 - J


def test_decision_agregee_n_est_disponible_qu_apres_le_dernier_fill_observe():
    from hl_observer.backtesting import copy_vault_decouverte_sources as S

    cadre = _cadre(vault=["0xA", "0xA"], time=[T0, T0 + 60_000],
                   obs=[T0 + 2_000, T0 + 2 * H], signe=[1, 1],
                   dir=["Open Long", "Open Long"], start_pos=[0.0, 0.0], tid=[7, 8])
    dec, _ = S.decisions_depuis_parties([S.compacter_cadre(cadre)], ["0xa"], entree_suivi_ms={})

    assert len(dec) == 1
    decision = dec.iloc[0]
    assert decision["t0"] == T0
    assert decision["t_last"] == T0 + 60_000
    assert decision["obs"] == T0 + 2 * H
    assert decision["t_available"] == T0 + 2 * H
    assert not bool(decision["observe_en_direct"])

    table, _ = D.enrichir(dec, _panel({"BTC": [100.0] * 40}), bar_ms=H, funding={}, demi_ecarts={},
                          config=D.DecouverteConfig(horizons_h=(4,)))
    assert table.iloc[0]["entree"] >= T0 + 2 * H


def test_direct_agrege_verifie_le_delai_de_reception_de_chaque_fill():
    from hl_observer.backtesting import copy_vault_decouverte_sources as S

    cadre = _cadre(vault=["0xA", "0xA"], time=[T0, T0 + 4 * 60_000],
                   obs=[T0 + 1_000, T0 + 4 * 60_000 + 1_000], signe=[1, 1],
                   dir=["Open Long", "Open Long"], start_pos=[0.0, 0.0], tid=[17, 18])
    dec, _ = S.decisions_depuis_parties([S.compacter_cadre(cadre)], ["0xa"], entree_suivi_ms={})

    assert len(dec) == 1
    assert dec.iloc[0]["t_available"] == T0 + 4 * 60_000 + D.DecouverteConfig().gap_ms + D.DecouverteConfig().retard_observation_ms
    assert bool(dec.iloc[0]["observe_en_direct"])


def test_predicats_ordonnes_par_disponibilite_agregee_et_non_par_premier_fill():
    cfg = D.DecouverteConfig(horizons_h=(4,), historique_min=1, historique_a_priori=0.0)
    dec = pd.DataFrame({
        "unit": ["agrege", "opposition"], "coin": ["BTC", "BTC"], "signe": [1, -1],
        "t0": [T0, T0 + 10 * 60_000], "t_last": [T0 + 60_000, T0 + 10 * 60_000],
        "t_available": [T0 + 2 * H, T0 + 10 * 60_000], "notional": [4_000.0, 2_000.0],
        "entree": [T0 + 3 * H, T0 + H], "net_suivre_4h": [0.0, 0.0],
    })

    D._predicats_causaux(dec, cfg)

    assert dec.loc[0, "opposition"] == "oui"


def test_decision_historique_sans_observation_directe_ne_peut_pas_valider():
    table = pd.DataFrame({"t0": [T0 + 20 * J], "t_last": [T0 + 20 * J],
                          "t_available": [T0 + 20 * J + 60_000], "entree": [T0 + 20 * J + H],
                          "entree_suivi": [T0 + 10 * J], "mouvement_24h_bps": [10.0]})

    resultat = D.attribuer_populations(table, coupure_ms=T0 + 15 * J,
                                       config=D.DecouverteConfig(horizons_h=(4,)))

    assert resultat.loc[0, "population"] != "validation"


def test_un_agregat_devient_forward_a_son_observation_apres_le_gel():
    gel = 100 * J
    decision_disponible = gel + D.DecouverteConfig().gap_ms
    candidat = _gele()
    candidat["gel_ms"] = gel
    table = pd.DataFrame({
        "unit": ["u"], "coin": ["BTC"], "signe": [1], "t0": [gel - 60_000],
        "t_last": [gel - 30_000], "t_available": [decision_disponible], "obs": [decision_disponible],
        "aggregation_closed_at_ms": [decision_disponible],
        "notional": [4_000.0], "entree_suivi": [1], "entree": [gel + H], "jour": [(gel + H) // J],
        "consensus": ["accompagne"], "net_suivre_4h": [10.0], "observe_en_direct": [True],
    })

    masque = CC.masque_de_suivi(table, candidat, now_ms=gel + 10 * J)

    assert masque.tolist() == [True]  # la clôture de l'agrégat, pas le premier fill, détermine le forward.
    etat = CC.enregistrer_geles(CC.etat_initial(), [candidat], gel_ms=gel, campagne="causal", methode_version=1)
    etat, _ = CC.evaluer(etat, table, now_ms=gel + 10 * J)
    assert etat["challengers"][candidat["id"]]["recus"]["forward_freeze"]["verdict"] == "FORWARD_AFTER_FREEZE"


def test_meme_tid_autre_instant_n_est_jamais_jete_en_silence():
    from hl_observer.backtesting import copy_vault_decouverte_sources as S

    cadre = _cadre(vault=["0xA", "0xA"], time=[T0, T0 + 9 * H], obs=[T0 + 10, T0 + 9 * H + 10], signe=[1, 1],
                   dir=["Open Long", "Open Long"], start_pos=[0.0, 0.0], tid=[7, 7])
    dec, rejets = S.decisions_depuis_parties([S.compacter_cadre(cadre)], ["0xa"], entree_suivi_ms={})
    assert len(dec) == 2 and rejets["doublon"] == 0 and rejets["meme_tid_autre_instant_ou_sens_gardes"] == 1


def test_compacter_sans_chaine_par_ligne_et_par_groupes():
    from hl_observer.backtesting import copy_vault_decouverte_sources as S

    rng = np.random.default_rng(0)
    n = 4000
    vaults = rng.choice(["0xA", "0xB", "0xC", "0xD"], n)
    cadre = _cadre(vault=pd.Categorical(vaults), coin=pd.Categorical(rng.choice(["BTC", "ETH"], n)),
                   time=(T0 + np.arange(n) * 400_000).tolist(), obs=(T0 + np.arange(n) * 400_000 + 50).tolist(),
                   signe=rng.choice([1, -1], n).tolist(),
                   dir=pd.Categorical(rng.choice(["Open Long", "Close Short", "Liquidation", "Long > Short"], n)),
                   start_pos=rng.choice([0.0, 5.0, 20.0], n).tolist(), tid=list(range(n)))
    compact = S.compacter_cadre(cadre)
    assert compact["action"].min() >= 0 and len(compact["t"]) < n                 # les liquidations sont ecartees
    tout, _ = S.decisions_depuis_parties([compact], ["0xa", "0xb", "0xc", "0xd"], entree_suivi_ms={})
    par_groupes = pd.concat([S.decisions_depuis_parties([compact], g, entree_suivi_ms={})[0]
                             for g in (["0xa", "0xc"], ["0xb", "0xd"])], ignore_index=True)
    cles = ["unit", "coin", "signe", "action", "t0", "notional", "n_fills"]
    a = tout[cles].sort_values(cles).reset_index(drop=True)
    b = par_groupes[cles].sort_values(cles).reset_index(drop=True)
    pd.testing.assert_frame_equal(a, b)                                           # le decoupage ne change rien
    # memes actions que la regle ligne a ligne
    attendu = [
        S.action_du_fill(d, s, 20.0)
        for d, s in zip(cadre["dir"].astype(str), cadre["start_pos"], strict=True)
    ]
    assert sum(x is not None for x in attendu) == len(compact["t"])


def test_la_preuve_exige_une_observation_en_direct():
    df = pd.DataFrame({"t0": [T0 + 20 * J, T0 + 20 * J], "entree": [T0 + 20 * J + H] * 2, "entree_suivi": [T0 + 10 * J] * 2,
                       "t_last": [T0 + 20 * J] * 2, "obs": [T0 + 20 * J + 1_000] * 2,
                       "t_available": [T0 + 20 * J + D.DecouverteConfig().gap_ms] * 2,
                       "aggregation_closed_at_ms": [T0 + 20 * J + D.DecouverteConfig().gap_ms] * 2,
                       "mouvement_24h_bps": [10.0, 10.0], "observe_en_direct": [True, False]})
    out = D.attribuer_populations(df, coupure_ms=T0 + 10 * J, config=D.DecouverteConfig())
    assert out["population"].tolist() == ["validation", "exclue"]
    etat = CC.enregistrer_geles(CC.etat_initial(), [_gele()], gel_ms=100 * J, campagne="c1", methode_version=1)
    table = _suivi(100, 6, 20.0)
    table["observe_en_direct"] = table["unit"] != "u0"                            # u0 n'est jamais vu a temps
    m = CC.masque_de_suivi(table, etat["challengers"]["c1"], now_ms=200 * J)
    assert m.sum() == (table["unit"] != "u0").sum()


def test_suivi_sans_colonne_observation_directe_refuse_toutes_les_lignes():
    etat = CC.enregistrer_geles(
        CC.etat_initial(), [_gele()], gel_ms=100 * J, campagne="c1", methode_version=1
    )
    table = _suivi(100, 6, 20.0).drop(columns=["observe_en_direct"], errors="ignore")

    masque = CC.masque_de_suivi(table, etat["challengers"]["c1"], now_ms=200 * J)

    assert not masque.any()


def test_suivi_exige_un_booleen_vrai_explicite_pour_l_observation_directe():
    etat = CC.enregistrer_geles(
        CC.etat_initial(), [_gele()], gel_ms=100 * J, campagne="c1", methode_version=1
    )
    table = _suivi(100, 6, 20.0)
    table["observe_en_direct"] = [1, "true", None, False, 0, ""] * 4

    masque = CC.masque_de_suivi(table, etat["challengers"]["c1"], now_ms=200 * J)

    assert not masque.any()


def test_un_challenger_gele_sur_d_autres_sources_est_perime_puis_regele():
    etat = CC.enregistrer_geles(CC.etat_initial(), [_gele()], gel_ms=100 * J, campagne="c1", methode_version=1)
    etat = CC.perimer_challengers(etat, sources="sources-v2", ts_ms=150 * J)
    assert "c1" not in etat["challengers"] and etat["challengers"]["c1@sources-v1"]["etat"] == "PERIME_SOURCES"
    etat = CC.enregistrer_geles(etat, [_gele()], gel_ms=150 * J, campagne="c2", methode_version=1, sources="sources-v2")
    assert etat["challengers"]["c1"]["gel_ms"] == 150 * J and etat["challengers"]["c1"]["sources"] == "sources-v2"
    assert CC.perimer_challengers(etat, sources="sources-v2", ts_ms=160 * J)["challengers"].keys() == etat["challengers"].keys()


def test_l_entree_suit_l_observation_reelle_et_agressif_est_un_predicat():
    panel = _panel({"BTC": [100.0] * 80})
    dec = pd.DataFrame({"unit": ["u", "u"], "coin": ["BTC", "BTC"], "signe": [1, 1], "action": ["OPEN", "OPEN"],
                        "t0": [T0 + 2 * H, T0 + 20 * H], "notional": [5e3, 5e3], "n_fills": [1, 1],
                        "entree_suivi": [-1, -1], "obs": [T0 + 4 * H + 10, -1], "crossed": [1.0, float("nan")]})
    funding = {("BTC", T0 // H + k): 1e-5 for k in range(80)}
    out, _ = D.enrichir(dec, panel, bar_ms=H, funding=funding, demi_ecarts={"BTC": 1.0},
                        config=D.DecouverteConfig(horizons_h=(4,)))
    assert out.loc[0, "entree"] == T0 + 5 * H                           # apres l'observation REELLE (4 h plus tard)
    assert out.loc[1, "entree"] == T0 + 21 * H                          # sans observation : t0 + 60 s + 60 s
    assert out["agressif"].tolist() == ["oui", "inconnu"] and "agressif" in D.DIMENSIONS



# --------------------------------------------------------------------------- jugement accelere : identique au bit

def test_index_jours_rend_exactement_la_serie_journaliere():
    from hl_observer.backtesting.copy_vault_decouverte_stats import IndexJours

    rng = np.random.default_rng(3)
    n = 5000
    jour = rng.integers(20_000, 20_060, n)
    unite = rng.integers(0, 37, n)
    valeurs = rng.standard_t(3, n) * 150.0
    valeurs[rng.random(n) < 0.2] = np.nan
    index = IndexJours(jour, unite)
    for _ in range(25):
        masque = rng.random(n) < rng.uniform(0.01, 0.9)
        j1, x1 = D.serie_journaliere(valeurs, jour, unite, masque)
        j2, x2 = index.serie(valeurs, masque)
        assert np.array_equal(j1, j2) and np.array_equal(x1, x2)          # egalite EXACTE, pas approchee
    vide = index.serie(valeurs, np.zeros(n, dtype=bool))
    assert vide[0].size == 0 and vide[1].size == 0


def test_le_banc_ne_modifie_jamais_la_table_d_origine():
    table = _table(seed=13)
    avant = {c: table[c].to_numpy().copy() for c in table.columns}
    cfg = D.DecouverteConfig()
    plantee = D._cellule("suivre", 4, (("consensus", "accompagne"),))
    monde = B.monde_synthetique(table, cfg, graine=1, calibrage=CAL, plantee=plantee, delta_bps=500.0)
    assert not np.array_equal(monde["net_suivre_4h"].to_numpy(), table["net_suivre_4h"].to_numpy())
    B.evaluer_methode(table, D.Methode(profondeur=1), cfg, graines=[1, 2], calibrage=CAL, delta_bps=100.0,
                      plantees=B.tirer_plantees(B.cellules_reference(table, cfg), [1, 2]))
    assert all(np.array_equal(table[c].to_numpy(), v) if v.dtype == object else
               np.array_equal(table[c].to_numpy(), v, equal_nan=True) for c, v in avant.items())



# --------------------------------------------------------------------------- regime de marche : l'exces sur le meme sens

def test_l_exces_retire_le_regime_de_marche():
    from hl_observer.backtesting.copy_vault_decouverte_stats import IndexJours, exces_meme_sens

    rng = np.random.default_rng(4)
    n = 6000
    jour = np.repeat(np.arange(60), 100) + 20_000
    unite = rng.integers(0, 12, n)
    cote = rng.choice([1, -1], n)
    net = cote * -80.0 + rng.normal(0, 30, n)                 # marche baissier : toute vente gagne 80, tout achat perd 80
    doue = rng.random(n) < 0.2
    net[doue] += 40.0                                          # un vrai avantage, independant du sens
    tout = np.ones(n, dtype=bool)
    exces = exces_meme_sens(net, jour, unite, cote, tout)
    index = IndexJours(jour, unite)
    ventes = index.serie(net, cote < 0)[1].mean()
    assert ventes > 70                                         # « ne faire que des ventes » parait excellent...
    assert abs(index.serie(exces, cote < 0)[1].mean()) < 1e-9  # ...mais son exces sur les autres ventes est nul
    assert index.serie(exces, doue)[1].mean() > 25             # le vrai avantage, lui, reste visible
    assert np.isnan(exces_meme_sens(net, jour, unite, cote, np.zeros(n, dtype=bool))).all()


def test_un_gagnant_de_regime_n_est_pas_gele_quand_l_exces_est_exige(monkeypatch):
    # Ce test garde le jeu de categories historique pour isoler la porte "exces" de l'ajout stable/neutre.
    for dim, nouvelles in (("tendance", {"stable"}), ("funding", {"neutre"})):
        valeurs, raison = D.DIMENSIONS[dim]
        monkeypatch.setitem(D.DIMENSIONS, dim, (tuple(v for v in valeurs if v not in nouvelles), raison))
    table = _table(seed=14)
    rng = np.random.default_rng(14)
    signe = table["signe"].to_numpy(dtype=float)
    table["funding"] = np.where(signe > 0, "paie", "recoit")             # predicat aligne sur le sens de la position
    for h in D.DecouverteConfig().horizons_h:
        table[f"net_suivre_{h}h"] = -signe * 80.0 + rng.normal(0, 40, len(table))     # marche baissier, aucun talent
        table[f"net_contrer_{h}h"] = signe * 80.0 + rng.normal(0, 40, len(table))
    cfg = D.DecouverteConfig()
    cellules = D.generer_cellules(D.Methode(profondeur=1), cfg)
    sans = D.juger_campagne(table, cellules, D.Methode(profondeur=1), cfg)
    assert any(["funding", "recoit"] in g["predicats"] and g["direction"] == "suivre" for g in sans["geles"])
    avec = D.juger_campagne(table, cellules, D.Methode(profondeur=1, exiger_exces=True), cfg)
    retenus = avec["geles"] + avec["surveillance"]
    assert not any(p[0] == "funding" for x in retenus for p in x["predicats"])        # les gagnants de regime sont ecartes
    regime = next(r for r in avec["resultats"] if r["direction"] == "suivre" and r["horizon_h"] == 4
                  and r["predicats"] == [["funding", "recoit"]])
    assert regime["selection"]["moyenne_bps"] > 60 and abs(regime["exces_meme_sens_bps"]) < 1e-6


def test_les_mondes_du_banc_ont_un_facteur_de_marche_signe():
    table = _table(seed=15)
    cfg = D.DecouverteConfig()
    cal = {"par_horizon": {str(h): {"sd_jour": 0.0, "sd_jour_unite": 0.0, "sd_decision": 1.0, "sd_marche": 200.0}
                           for h in cfg.horizons_h}}
    monde = B.monde_synthetique(table, cfg, graine=3, calibrage=cal)
    signe = table["signe"].to_numpy(dtype=float)
    par_jour = pd.DataFrame({"j": table["jour"], "m": monde["net_suivre_4h"].to_numpy() * signe}).groupby("j")["m"].mean()
    assert par_jour.std() > 100                                # le marche du jour pousse achats et ventes en sens opposes
    somme = monde["net_suivre_4h"].to_numpy() + monde["net_contrer_4h"].to_numpy()
    assert np.abs(somme).mean() < 5                            # le MEME marche, de signe oppose, pour « contrer »
    assert any(v.exiger_exces for v in B.voisines(D.Methode()))
    sans_marche = B.monde_synthetique(table, cfg, graine=3, calibrage=CAL)        # sd_marche absent : mondes inchanges
    assert np.array_equal(sans_marche["net_suivre_4h"].to_numpy(),
                          B.monde_synthetique(table, cfg, graine=3, calibrage=CAL)["net_suivre_4h"].to_numpy())



# --------------------------------------------------------------------------- selection sur la population de preuve

def _table_preuve_precise(seed, plantee=None, delta=0.0):
    """55 jours d'exploration TRES bruites (peu de leaders) puis 25 jours de preuve precis : comme le reel."""
    table = _table(seed=seed)
    rng = np.random.default_rng(seed)
    explo = (table["population"] == "exploration").to_numpy()
    for h in D.DecouverteConfig().horizons_h:
        for d in D.DIRECTIONS:
            net = np.where(explo, rng.normal(0, 600, len(table)), rng.normal(0, 25, len(table)))
            if plantee is not None and plantee["horizon_h"] == h and plantee["direction"] == d:
                net = net + np.where(D.masque_cellule(table, plantee), delta, 0.0)
            table[f"net_{d}_{h}h"] = net
    return table


def test_selection_sur_la_preuve_seulement_avec_assez_de_jours():
    cfg = D.DecouverteConfig()
    plantee = D._cellule("suivre", 4, (("consensus", "accompagne"),))
    table = _table_preuve_precise(21, plantee, 30.0)
    cellules = D.generer_cellules(D.Methode(profondeur=1), cfg)
    large = D.juger_campagne(table, cellules, D.Methode(profondeur=1), cfg)
    preuve = D.juger_campagne(table, cellules, D.Methode(profondeur=1, selection_preuve=True), cfg)
    assert large["selection_sur_la_preuve"] is False and preuve["selection_sur_la_preuve"] is True
    assert preuve["jours_selection"] == preuve["jours_validation"] >= 20
    d_large = next(r["dsr"] for r in large["resultats"] if r["id"] == plantee["id"])
    d_preuve = next(r["dsr"] for r in preuve["resultats"] if r["id"] == plantee["id"])
    assert d_preuve > d_large                                  # +30 bps noyes dans l'exploration, nets sur la preuve
    assert plantee["id"] in {g["id"] for g in preuve["geles"]} and plantee["id"] not in {g["id"] for g in large["geles"]}
    # pas assez de jours de preuve : l'option ne change RIEN (le garde-fou des 20 jours n'est jamais contourne)
    court = table[(table["population"] != "validation") | (table["jour"] < table.loc[table["population"] == "validation", "jour"].min() + 10)]
    court = court.reset_index(drop=True)
    a = D.juger_campagne(court, cellules, D.Methode(profondeur=1), cfg, rapide=True)
    b = D.juger_campagne(court, cellules, D.Methode(profondeur=1, selection_preuve=True), cfg, rapide=True)
    assert b["selection_sur_la_preuve"] is False
    assert [r["dsr"] for r in a["resultats"]] == [r["dsr"] for r in b["resultats"]]


def test_un_monde_nul_ne_gele_rien_meme_en_selection_sur_la_preuve():
    cfg = D.DecouverteConfig()
    cellules = D.generer_cellules(D.Methode(), cfg)
    for seed in (31, 32, 33):
        table = _table_preuve_precise(seed)
        # Une cellule observée sur deux jours rend sa série incomplète sur le calendrier commun.
        table["inversion_recente"] = "inconnue"
        table.loc[table["jour"] == table["jour"].min(), "inversion_recente"] = "oui"
        r = D.juger_campagne(table, cellules, D.Methode(selection_preuve=True, essais_effectifs=True),
                             cfg, rapide=True)
        assert r["selection_sur_la_preuve"] is True and r["geles"] == []
        assert r["essais_effectifs_li_ji"] is None              # séries clairsemées : multiplicité brute, pas d'imputation
        assert r["n_essais_dsr"] == r["n_cellules"]
    assert any(v.selection_preuve for v in B.voisines(D.Methode()))



# --------------------------------------------------------------------------- juge v6 : la statistique lit l'exces

CAL_MARCHE = {"par_horizon": {str(h): {"sd_jour": 0.0, "sd_jour_unite": 0.0, "sd_decision": 60.0, "sd_marche": 400.0}
                              for h in D.DecouverteConfig().horizons_h}}


def test_juger_sur_l_exces_retrouve_un_avantage_noye_dans_le_marche():
    """Mesure du 27/11 sur 12 mondes (marche a 400 bps par jour) : +25 bps plantes trouves 0 fois sur 12 par le net,
    11 fois sur 12 par l'exces, sans gel parasite. Ici 6 mondes, memes graines."""
    cfg = D.DecouverteConfig()
    plantee = D._cellule("suivre", 4, (("consensus", "accompagne"),))
    cellules = D.generer_cellules(D.Methode(profondeur=1), cfg)
    par_net = par_exces = parasites = 0
    for seed in range(41, 47):
        monde = B.monde_synthetique(_table(seed=seed), cfg, graine=seed, calibrage=CAL_MARCHE, plantee=plantee, delta_bps=25.0)
        net = D.juger_campagne(monde, cellules, D.Methode(profondeur=1), cfg, rapide=True)
        exces = D.juger_campagne(monde, cellules, D.Methode(profondeur=1, juger_sur_exces=True), cfg, rapide=True)
        assert net["statistique_sur_l_exces"] is False and exces["statistique_sur_l_exces"] is True
        par_net += plantee["id"] in {g["id"] for g in net["geles"]}
        par_exces += plantee["id"] in {g["id"] for g in exces["geles"]}
        parasites += sum(g["id"] != plantee["id"] for g in exces["geles"])
        for g in exces["geles"]:
            assert g["selection"]["moyenne_bps"] > 0             # la condition ECONOMIQUE reste sur le net
    assert par_exces >= 4 and par_net <= 1 and parasites == 0


def test_juger_sur_l_exces_ne_gele_rien_dans_un_monde_nul_ni_une_cellule_perdante():
    cfg = D.DecouverteConfig()
    cellules = D.generer_cellules(D.Methode(), cfg)
    m = D.Methode(juger_sur_exces=True, essais_effectifs=True)
    for seed in (42, 43, 44):
        nul = B.monde_synthetique(_table(seed=seed), cfg, graine=seed, calibrage=CAL_MARCHE)
        assert D.juger_campagne(nul, cellules, m, cfg, rapide=True)["geles"] == []
    # une cellule qui fait MIEUX que les autres mais PERD de l'argent (tout le monde perd 100 bps) n'est jamais gelee
    plantee = D._cellule("suivre", 4, (("consensus", "accompagne"),))
    monde = B.monde_synthetique(_table(seed=45), cfg, graine=45, calibrage=CAL_MARCHE, plantee=plantee, delta_bps=40.0)
    for h in cfg.horizons_h:
        monde[f"net_suivre_{h}h"] = monde[f"net_suivre_{h}h"] - 100.0
    r = D.juger_campagne(monde, cellules, m, cfg, rapide=True)
    assert plantee["id"] not in {g["id"] for g in r["geles"]}
    assert next(x["dsr"] for x in r["resultats"] if x["id"] == plantee["id"]) > 0.95     # l'information est la, pas le gain


def test_un_gel_n_est_faux_que_sans_avantage_reel():
    n = 1000
    plantee = np.zeros(n, dtype=bool)
    plantee[:400] = True
    def gel(a, b):
        m = np.zeros(n, dtype=bool)
        m[a:b] = True
        return m
    assert B.classer_gel(gel(0, 380), plantee, True) == "TROUVE"          # presque la meme cellule
    assert B.classer_gel(gel(0, 60), plantee, True) == "PARTIEL"          # sous-ensemble : avantage REEL, pas un faux
    assert B.classer_gel(gel(300, 460), plantee, True) == "PARTIEL"       # 62 % de ses decisions portent l'avantage
    assert B.classer_gel(gel(0, 1000), plantee, True) == "FAUX"           # dilue : 40 % seulement
    assert B.classer_gel(gel(600, 900), plantee, True) == "FAUX"          # sans rapport
    assert B.classer_gel(gel(0, 380), plantee, False) == "FAUX"           # autre direction ou autre horizon
    assert any(v.juger_sur_exces for v in B.voisines(D.Methode()))
def test_compacter_episodes_refuse_les_valeurs_non_numeriques_ambigues() -> None:
    from hl_observer.backtesting.copy_vault_decouverte_sources import compacter_episodes

    base = {
        "action": "OPEN",
        "ts_ms": T0,
        "vault": "0xA",
        "coin": "BTC",
        "fill_id": "invalid-fill",
    }
    invalid_rows = (
        {**base, "fill_sign": True, "taille_usd": 5_000.0},
        {**base, "fill_id": "bool-size", "fill_sign": 1, "taille_usd": True},
        {**base, "fill_id": "text-size", "fill_sign": 1, "taille_usd": "5000.0"},
        {**base, "fill_id": "float-sign", "fill_sign": 1.0, "taille_usd": 5_000.0},
    )

    for row in invalid_rows:
        assert compacter_episodes([row])["t"].size == 0
    assert compacter_episodes([None])["t"].size == 0
def test_decisions_depuis_episodes_refuse_les_coercitions_de_signe_et_de_taille() -> None:
    invalid_rows = (
        _episode(201, signe=True),
        _episode(202, usd=True),
        _episode(203, usd="5000.0"),
        _episode(204, signe=1.0),
    )

    decisions, rejects = D.decisions_depuis_episodes(invalid_rows, entree_suivi_ms={})

    assert decisions.empty
    assert rejects["illisible"] == 4


def test_decisions_depuis_episodes_exige_une_identite_native_hashable() -> None:
    sans_identite = _episode(205)
    sans_identite.pop("fill_id")
    identite_ambigue = _episode(206)
    identite_ambigue["fill_id"] = {"unexpected": "object"}

    decisions, rejects = D.decisions_depuis_episodes(
        [None, sans_identite, identite_ambigue], entree_suivi_ms={}
    )

    assert decisions.empty
    assert rejects["identite_absente"] == 2
    assert rejects["illisible"] == 1
