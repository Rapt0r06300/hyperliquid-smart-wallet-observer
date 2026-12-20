import pandas as pd

from hl_observer.backtesting import copy_vault_decouverte as decouverte
from hl_observer.backtesting.copy_vault_decouverte_causal_features import (
    HEURE_MS,
    DecouverteConfig,
    _predicats_causaux,
)


def test_historique_ne_connait_pas_le_pnl_entre_decision_et_entree():
    cfg = DecouverteConfig(horizons_h=(1,), gap_ms=0, retard_observation_ms=0, historique_min=1)
    df = pd.DataFrame({
        "unit": ["a", "a", "a"], "coin": ["BTC"] * 3, "signe": [1] * 3,
        "notional": [1000.0] * 3,
        "t0": [1000, HEURE_MS + 1500, HEURE_MS + 3000],
        "entree": [2000, HEURE_MS + 4000, HEURE_MS + 5000],
        "net_suivre_1h": [10.0, -10.0, 0.0],
    })
    _predicats_causaux(df, cfg)
    assert df["historique_1h"].tolist() == ["inconnu", "inconnu", "gagnant"]


def test_inversion_recente_exige_un_add_oppose_direct_anterieur():
    cfg = DecouverteConfig(horizons_h=(1,), gap_ms=0, retard_observation_ms=0)
    t = [1000, 1000, 2000, 3000, 4000, 1_802_000, 1_802_001, 5000]
    df = pd.DataFrame({
        "unit": ["a", "a", "a", "b", "a", "a", "a", "a"],
        "coin": ["BTC", "BTC", "BTC", "BTC", "ETH", "BTC", "BTC", "BTC"],
        "signe": [1, -1, -1, -1, -1, 1, 1, 1], "action": ["ADD"] * 8,
        "t0": t, "t_last": t, "obs": t, "t_available": t, "aggregation_closed_at_ms": t,
        "observe_en_direct": [True, True, True, True, True, True, True, False],
        "notional": [1000.0] * 8, "entree": t, "net_suivre_1h": [0.0] * 8,
    })
    df["vault"] = df["unit"]
    _predicats_causaux(df, cfg)
    assert df["inversion_recente"].tolist() == [
        "inconnue", "inconnue", "oui", "inconnue", "inconnue", "oui", "inconnue", "inconnue",
    ]
    assert any(("inversion_recente", "oui") in c["predicats"]
               for c in decouverte.generer_cellules(decouverte.Methode(profondeur=1), cfg))


def test_inversion_ignore_add_non_clos_et_ouvertures_meme_si_l_evenement_est_ancien():
    cfg = DecouverteConfig(horizons_h=(1,), gap_ms=0, retard_observation_ms=0)
    df = pd.DataFrame({
        "unit": ["a"] * 4, "coin": ["BTC"] * 4, "signe": [-1, -1, 1, 1],
        "action": ["OPEN", "ADD", "ADD", "ADD"],
        "t0": [1000, 1100, 2000, 4000], "t_last": [1000, 1100, 2000, 4000],
        "obs": [1000, 3000, 2000, 4000], "t_available": [1000, 3000, 2000, 4000],
        "aggregation_closed_at_ms": [1000, 3000, 2000, 4000], "observe_en_direct": [True] * 4,
        "notional": [1000.0] * 4, "entree": [1000, 3000, 2000, 4000], "net_suivre_1h": [0.0] * 4,
    })
    df["vault"] = df["unit"]
    _predicats_causaux(df, cfg)
    # L'ADD retardé voit l'ADD positif déjà reçu à 2000, jamais l'ouverture à 1000.
    assert df["inversion_recente"].tolist() == ["inconnue", "oui", "inconnue", "oui"]


def test_inversion_ne_confond_pas_les_vaults_d_un_meme_operateur():
    cfg = DecouverteConfig(horizons_h=(1,), gap_ms=0, retard_observation_ms=0)
    t = [1000, 2000]
    df = pd.DataFrame({
        "unit": ["operateur"] * 2, "vault": ["vault-a", "vault-b"], "coin": ["BTC"] * 2,
        "signe": [-1, 1], "action": ["ADD"] * 2, "t0": t, "t_last": t, "obs": t,
        "t_available": t, "aggregation_closed_at_ms": t, "observe_en_direct": [True] * 2,
        "notional": [1000.0] * 2, "entree": t, "net_suivre_1h": [0.0] * 2,
    })
    _predicats_causaux(df, cfg)
    assert df["inversion_recente"].tolist() == ["inconnue", "inconnue"]
    df.drop(columns="vault", inplace=True)
    _predicats_causaux(df, cfg)
    assert df["inversion_recente"].tolist() == ["inconnue", "inconnue"]

def test_historiques_add_egalent_reference_naive_avec_retards_et_simultaneite():
    import numpy as np

    cfg = DecouverteConfig(horizons_h=(1,), gap_ms=0, retard_observation_ms=0,
                          fenetre_inversion_ms=1800, fenetre_activite_ms=300)
    rng = np.random.default_rng(42)
    n = 250
    t = rng.integers(1, 25, size=n) * 100
    df = pd.DataFrame({
        "unit": ["operateur"] * n, "vault": rng.choice(["a", "b", "c"], size=n),
        "coin": rng.choice(["BTC", "ETH", "SOL"], size=n), "signe": rng.choice([-1, 1], size=n),
        "action": rng.choice(["ADD", "OPEN", "REDUCE"], size=n, p=[0.8, 0.1, 0.1]),
        "t0": t, "t_last": t, "obs": t, "t_available": t, "aggregation_closed_at_ms": t,
        "observe_en_direct": rng.choice([True, False], size=n, p=[0.9, 0.1]),
        "notional": [1000.0] * n, "entree": t, "net_suivre_1h": [0.0] * n,
    })
    attendu = {k: [] for k in ("inversion_recente", "repetition_recente", "activite_autre_actif")}
    for ligne in df.itertuples():
        historique = df[
            (df["vault"] == ligne.vault) & (df["action"] == "ADD") & df["observe_en_direct"]
            & (df["t_available"] < ligne.t_available)
        ]
        admissible = ligne.action == "ADD" and ligne.observe_en_direct
        age = ligne.t_available - historique["t_available"]
        conditions = {
            "inversion_recente": (historique["coin"] == ligne.coin) & (historique["signe"] != ligne.signe) & (age <= 1800),
            "repetition_recente": (historique["coin"] == ligne.coin) & (historique["signe"] == ligne.signe) & (age <= 300),
            "activite_autre_actif": (historique["coin"] != ligne.coin) & (age <= 300),
        }
        for nom, condition in conditions.items():
            attendu[nom].append("oui" if admissible and condition.any() else "inconnue")
    _predicats_causaux(df, cfg)
    for nom, valeurs in attendu.items():
        assert df[nom].tolist() == valeurs
    cellules = decouverte.generer_cellules(decouverte.Methode(), cfg)
    for nom in attendu:
        assert any((nom, "oui") in c["predicats"] for c in cellules)
        assert not any({("action", "ADD"), (nom, "oui")} <= set(c["predicats"]) for c in cellules)

def test_taille_relative_utilise_seulement_les_add_precedents_sans_ordonner_les_ex_aequo():
    import numpy as np

    cfg = DecouverteConfig(horizons_h=(1,), gap_ms=0, retard_observation_ms=0,
                          taille_fenetre_add=3, taille_min_add=2)
    t = np.array([1000, 2000, 3000, 3000, 4000, 4000, 5000, 6000, 7000])
    df = pd.DataFrame({
        "unit": ["a"] * len(t), "vault": ["a"] * len(t), "coin": ["BTC"] * len(t),
        "signe": [1] * len(t), "action": ["ADD"] * len(t), "t0": t, "t_last": t,
        "obs": t, "t_available": t, "aggregation_closed_at_ms": t, "observe_en_direct": [True] * len(t),
        "premier_fill_usd": [10, 20, 30, 5, 40, 50, 100, 100, 100],
        "notional": [1000.0] * len(t), "entree": t, "net_suivre_1h": [0.0] * len(t),
    })
    _predicats_causaux(df, cfg)
    assert df["taille_premier_fill_relative"].tolist() == [
        "inconnue", "inconnue", "oui", "non", "oui", "oui", "inconnue", "oui", "inconnue",
    ]


def test_taille_relative_ne_remplace_pas_un_montant_historique_inconnu():
    cfg = DecouverteConfig(horizons_h=(1,), gap_ms=0, retard_observation_ms=0,
                          taille_fenetre_add=2, taille_min_add=2)
    t = [1000, 2000, 3000, 4000]
    df = pd.DataFrame({
        "unit": ["a"] * 4, "vault": ["a"] * 4, "coin": ["BTC"] * 4,
        "signe": [1] * 4, "action": ["ADD"] * 4, "t0": t, "t_last": t,
        "obs": t, "t_available": t, "aggregation_closed_at_ms": t, "observe_en_direct": [True] * 4,
        "premier_fill_usd": [None, 10, 20, 30], "notional": [1000.0] * 4,
        "entree": t, "net_suivre_1h": [0.0] * 4,
    })
    _predicats_causaux(df, cfg)
    assert df["taille_premier_fill_relative"].tolist() == ["inconnue", "inconnue", "inconnue", "oui"]


def test_premier_fill_observe_reception_et_receptions_simultanees():
    import math

    from hl_observer.backtesting import copy_vault_decouverte_sources as sources

    t = 1_000_000
    fills = pd.DataFrame({
        "vault": ["a", "a", "b", "b"], "coin": ["BTC"] * 4, "dir": ["Open Long"] * 4,
        "start_pos": [10.0] * 4, "sz": [20.0, 40.0, 30.0, 50.0], "px": [100.0] * 4,
        "time": [t, t + 1000, t, t + 1000],
        "obs": [t + 1500, t + 1100, t + 2000, t + 2000],
        "signe": [1] * 4, "tid": [1, 2, 3, 4], "snap": [False] * 4, "crossed": [0.0] * 4,
    })
    decisions, _ = sources.decisions_depuis_parties(
        [sources.compacter_cadre(fills)], ["a", "b"], entree_suivi_ms={},
    )
    par_vault = decisions.set_index("unit")
    assert par_vault.loc["a", "vault"] == "a"
    assert par_vault.loc["a", "premier_fill_usd"] == 4000.0
    assert math.isnan(par_vault.loc["b", "premier_fill_usd"])

def test_taille_relative_ne_tranche_pas_a_la_precision_du_stockage():
    cfg = DecouverteConfig(horizons_h=(1,), gap_ms=0, retard_observation_ms=0,
                          taille_fenetre_add=2, taille_min_add=2)
    t = [1000, 2000, 3000]
    df = pd.DataFrame({
        "unit": ["a"] * 3, "vault": ["a"] * 3, "coin": ["BTC"] * 3,
        "signe": [1] * 3, "action": ["ADD"] * 3, "t0": t, "t_last": t,
        "obs": t, "t_available": t, "aggregation_closed_at_ms": t, "observe_en_direct": [True] * 3,
        "premier_fill_usd": [100, 100, 100.000001], "notional": [1000.0] * 3,
        "entree": t, "net_suivre_1h": [0.0] * 3,
    })
    _predicats_causaux(df, cfg)
    assert df["taille_premier_fill_relative"].tolist() == ["inconnue"] * 3
