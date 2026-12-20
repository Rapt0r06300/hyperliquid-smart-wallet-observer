"""ROBUSTESSE DE SÉLECTION (PBO / CSCV) — ce qui rend la recherche EXTRÊME sûre. On VERROUILLE :
un vrai gagnant (bon sur tous les blocs) → PBO≈0 ROBUSTE ; du bruit (chaque config brille sur UN
bloc) → PBO élevé SUR_AJUSTE ; données maigres → INSUFFISANT (jamais un faux 0). Aucun réseau."""
from __future__ import annotations

from hl_observer.backtesting import robustesse_selection as R


def test_un_vrai_gagnant_bon_sur_TOUS_les_blocs_a_un_PBO_bas():
    M = [[1.0] * 8, [0.0] * 8, [0.0] * 8, [0.0] * 8]   # config 0 domine partout
    r = R.pbo_cscv(M)
    assert r["pbo"] is not None and r["pbo"] < 0.10
    assert r["verdict"] == "ROBUSTE" and r["n_blocs"] == 8


def test_du_BRUIT_chaque_config_brille_sur_UN_bloc_a_un_PBO_eleve():
    # M[i][b] = 1 si i==b : la meilleure EN IS a justement son pic DANS l'IS -> nulle en OOS.
    M = [[1.0 if i == b else 0.0 for b in range(8)] for i in range(8)]
    r = R.pbo_cscv(M)
    assert r["pbo"] is not None and r["pbo"] > 0.5
    assert r["verdict"] == "SUR_AJUSTE"


def test_donnees_maigres_INSUFFISANT_jamais_un_faux_zero():
    assert R.pbo_cscv([[1.0, 2.0, 3.0, 4.0]])["pbo"] is None        # 1 seule config
    assert R.pbo_cscv([[1.0, 2.0], [3.0, 4.0]])["pbo"] is None      # 2 blocs (< 4)
    assert "INSUFFISANT" in R.pbo_cscv([])["verdict"]


def test_cscv_refuse_les_booleens_et_les_chaines_convertibles_en_performance():
    assert R.pbo_cscv([[True, 0, 0, 0], [0, 1, 0, 0]])["pbo"] is None
    assert R.pbo_cscv([["1", 0, 0, 0], [0, 1, 0, 0]])["pbo"] is None


def test_cscv_refuse_les_matrices_incompletes_au_lieu_de_supprimer_ou_tronquer():
    matrices = (
        [[1.0] * 8, [0.0] * 8, [float("nan")] + [0.0] * 7],
        [[1.0] * 8, [0.0] * 8, [0.5] * 7],
        [[1.0] * 5, [0.0] * 5, [0.5] * 5],
    )
    for matrix in matrices:
        result = R.pbo_cscv(matrix)
        assert result["pbo"] is None
        assert "INSUFFISANT" in result["verdict"]


def test_le_seuil_de_bruit_grandit_avec_le_nombre_d_essais():
    peu = R.seuil_bruit_multiple_testing(10, 1.0)
    beaucoup = R.seuil_bruit_multiple_testing(2000, 1.0)
    assert 0.0 < peu < beaucoup                       # plus d'essais -> barre plus haute
    assert R.seuil_bruit_multiple_testing(1, 1.0) == R.seuil_bruit_multiple_testing(2, 1.0)


def test_verdict_combine_un_gagnant_qui_ne_bat_pas_le_bruit_n_est_PAS_robuste():
    genuine = [[1.0] * 8, [0.0] * 8, [0.0] * 8]
    # PBO bas MAIS le net du gagnant (1,0) est sous le seuil de bruit de 500 essais (~3,5σ)
    r = R.verdict_robustesse(genuine, 500, net_gagnant=1.0, sigma_null=1.0)
    assert r["bat_le_bruit"] is False and r["robuste"] is False and r["verdict"] == "SUR_AJUSTE"
    # le MÊME gagnant avec un net franc (10) passe les deux tests
    r2 = R.verdict_robustesse(genuine, 500, net_gagnant=10.0, sigma_null=1.0)
    assert r2["robuste"] is True and r2["verdict"] == "ROBUSTE"


def test_verdict_deny_by_default_sur_matrice_insuffisante():
    r = R.verdict_robustesse([[1.0] * 8], 100, net_gagnant=10.0, sigma_null=1.0)
    assert r["robuste"] is False and r["verdict"] == "INSUFFISANT"


def test_le_bruit_reste_sur_ajuste_meme_avec_un_gros_net():
    M = [[1.0 if i == b else 0.0 for b in range(8)] for i in range(8)]
    r = R.verdict_robustesse(M, 50, net_gagnant=999.0, sigma_null=1.0)
    assert r["robuste"] is False            # un gros net ne sauve pas une procedure qui sur-ajuste


def test_configurations_identiques_sont_insuffisantes_pas_robustes():
    result = R.pbo_cscv([[1.0] * 8, [1.0] * 8, [1.0] * 8])
    assert result["pbo"] is None
    assert result["verdict"] == "INSUFFISANT_CONFIGURATIONS_IDENTIQUES"


def test_cscv_refuse_les_parametres_de_partition_et_de_graine_ambigus():
    matrix = [[1.0] * 8, [0.0] * 8, [0.5] * 8]
    for max_partitions in (True, 0, 1.5, float("nan"), "2", None):
        result = R.pbo_cscv(matrix, max_partitions=max_partitions)
        assert result["pbo"] is None
        assert result["verdict"] == "INSUFFISANT_PARAMETRE_PARTITIONS"
    for seed in (True, 1.5, "7", None):
        result = R.pbo_cscv(matrix, graine=seed)
        assert result["pbo"] is None
        assert result["verdict"] == "INSUFFISANT_GRAINE_INVALIDE"


def test_compte_essais_invalide_ne_peut_pas_produire_un_verdict_robuste():
    matrix = [[1.0] * 8, [0.0] * 8, [0.5] * 8]
    for n_trials in (True, 0, 1.5, float("nan"), "500", None):
        result = R.verdict_robustesse(
            matrix, n_trials, net_gagnant=100.0, sigma_null=0.1
        )
        assert result["robuste"] is False
        assert result["verdict"] == "INSUFFISANT_NOMBRE_ESSAIS"
        assert result["seuil_bruit"] is None


def test_entrees_du_seuil_de_bruit_non_finies_ou_ambigues_echouent_ferme():
    for n_trials, sigma in (
        (True, 1.0), (2.5, 1.0), (10, True), (10, "1"),
        (10, float("inf")), (10, 10**1_000),
    ):
        try:
            R.seuil_bruit_multiple_testing(n_trials, sigma)
        except ValueError:
            continue
        raise AssertionError("des paramètres invalides du seuil doivent être refusés")
    result = R.verdict_robustesse(
        [[1.0] * 8, [0.0] * 8, [0.5] * 8],
        20,
        net_gagnant=100.0,
        sigma_null=float("nan"),
    )
    assert result["robuste"] is False
    assert result["verdict"] == "INSUFFISANT_PARAMETRE_SEUIL"
    assert result["seuil_bruit"] is None


def test_statistiques_refusent_les_nombres_finis_en_theorie_mais_non_convertibles():
    matrix = [[1.0] * 8, [0.0] * 8, [0.5] * 8]
    result = R.verdict_robustesse(
        matrix,
        20,
        net_gagnant=10**1_000,
        sigma_null=1.0,
    )
    assert result["robuste"] is False
    assert result["verdict"] == "INSUFFISANT_PARAMETRE_SEUIL"
    assert result["seuil_bruit"] is None


def test_registre_global_compte_les_essais_tues_et_renommes(tmp_path):
    registry = R.GlobalTrialRegistry(tmp_path / "trials.jsonl")
    registry.append(R.TrialRecord(
        trial_id="t-1", hypothesis_id="h-1", parameters_hash="a",
        horizon="1m", coin="BTC", regime="trend", state="KILLED", sharpe=-0.2,
    ))
    registry.append(R.TrialRecord(
        trial_id="t-2", hypothesis_id="h-1", parameters_hash="b",
        horizon="1m", coin="BTC", regime="trend", state="RENAMED",
        renamed_from="t-1", sharpe=0.1,
    ))
    assert registry.n_trials == 2
    assert registry.hypothesis_attempts("h-1") == 2
    assert registry.trial_sharpes == (-0.2, 0.1)
    assert len((tmp_path / "trials.jsonl").read_text(encoding="utf-8").splitlines()) == 2


def test_placebos_durs_couvrent_temps_direction_coin_couts_l2_latence():
    assert {
        "RANDOM_WALLET", "RANDOM_TIME", "RANDOM_DIRECTION",
        "COIN_MATCHED", "SAME_COSTS", "SAME_L2", "SAME_LATENCY",
    }.issubset(set(R.HARD_PLACEBO_DIMENSIONS))


def test_partitions_bornees_conservent_le_tirage_historique():
    import itertools
    import random

    for blocs in (4, 8, 12):
        toutes = list(itertools.combinations(range(blocs), blocs // 2))
        for limite in (1, 5, len(toutes), len(toutes) + 1):
            for graine in (0, 7, 42):
                attendu = (random.Random(graine).sample(toutes, limite)
                           if len(toutes) > limite else toutes)
                assert R._partitions_cscv(blocs, limite, graine) == attendu


def test_pbo_sur_70_blocs_ne_materialise_pas_les_combinaisons():
    partitions = R._partitions_cscv(70, 12, 7)
    assert len(partitions) == len(set(partitions)) == 12
    assert all(len(p) == 35 and tuple(sorted(p)) == p for p in partitions)
    assert partitions == R._partitions_cscv(70, 12, 7)
    resultat = R.pbo_cscv([[1.0] * 70, [0.0] * 70], max_partitions=12)
    assert resultat["n_partitions"] == 12
    assert resultat["partitions_exhaustives"] is False
    assert resultat["n_partitions_total"] == 112186277816662845432
    assert resultat["pbo"] == 0.0
