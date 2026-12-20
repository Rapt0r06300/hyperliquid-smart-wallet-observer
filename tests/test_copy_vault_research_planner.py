"""Planificateur de recherche : classe les hypothèses du registre, sans jamais promouvoir quoi que ce soit."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from hl_observer.backtesting import copy_vault_research_planner as P

RACINE = Path(__file__).resolve().parents[1]


def _replication(statut, net, intervalle, jours, run="r1"):
    return {"run_id": run, "evidence_tier": "T", "config": {"capital_usd": 100.0},   # capital de l'essai
            "summary": {"net_usd_per_day": net, "interval_95": intervalle, "distinct_days": jours},
            "verdicts": [{"hypothesis": "copy_vault_slow_replication_350usd", "status": statut, "reason": "x"}]}


def _ouvertures(statut, net_bps, intervalle, jours, usd):
    return {"run_id": "o1", "evidence_tier": "T", "config": {"min_days": 30},
            "primary": {"net": {"moyenne_bps": net_bps, "intervalle_bps": intervalle, "jours": jours},
                        "niveau_intervalle": 0.95},
            # Cette valeur n'est qu'une projection exploratoire et ne doit pas créer de priorité.
            "compte_paper": {"capital_usd": 100.0, "projection_exploratoire_usd_par_jour": usd},
            "verdicts": [{"hypothesis": "copy_vault_aggressive_open_drift", "status": statut, "reason": "x"}]}


def _ligne(plan, hypothese):
    return next(h for h in plan["hypotheses"] if h["hypothesis"] == hypothese)


def _recu_replication_contexte(*, capital, statut, run, hypothesis, net, intervalle,
                               protocole=None, fingerprint=None):
    record = {
        "run_id": run,
        "config": {"capital_usd": capital},
        "summary": {"net_usd_per_day": net, "interval_95": intervalle, "distinct_days": 40},
        "verdicts": [{"hypothesis": hypothesis, "status": statut, "reason": run}],
    }
    if protocole is not None:
        record["protocol_id"] = protocole
    if fingerprint is not None:
        record["dataset_fingerprint"] = fingerprint
    return record


@pytest.mark.parametrize("ordre_inverse", [False, True])
def test_alias_historique_350_ne_supersede_pas_le_recu_net_actuel_100(ordre_inverse):
    courant = _recu_replication_contexte(
        capital=100.0, statut="PROMISING", run="current-100", hypothesis="copy_vault_slow_replication_paper",
        net=0.10, intervalle=[0.05, 0.15],
    )
    historique = _recu_replication_contexte(
        capital=350.0, statut="REJECTED", run="imported-350", hypothesis="copy_vault_slow_replication_350usd",
        net=-2.0, intervalle=[-3.0, -1.0],
    )

    plan = P.build_plan([historique, courant] if ordre_inverse else [courant, historique])
    ligne_courante = _ligne(plan, "copy_vault_slow_replication_paper")
    ligne_historique = next(h for h in plan["hypotheses"] if h["role_contexte"] == "HISTORICAL")

    assert ligne_courante["run_id"] == "current-100"
    assert ligne_courante["status"] == "PROMISING" and ligne_courante["usd_par_jour"] == pytest.approx(0.10)
    assert ligne_historique["run_id"] == "imported-350" and ligne_historique["status"] == "REJECTED"
    assert ligne_historique["contexte_recu"]["capital_usd"] == 350.0
    assert "ne supersède pas le contexte courant" in ligne_historique["action"]
    assert plan["prochaine_action"] == "copy_vault_slow_replication_paper"


def test_rejet_historique_sans_recu_100_ne_devient_pas_un_rejet_du_contexte_courant():
    historique = _recu_replication_contexte(
        capital=350.0, statut="REJECTED", run="only-350", hypothesis="copy_vault_slow_replication_350usd",
        net=-2.0, intervalle=[-3.0, -1.0],
    )

    plan = P.build_plan([historique])
    courant = _ligne(plan, "copy_vault_slow_replication_paper")
    ligne_historique = next(h for h in plan["hypotheses"] if h["role_contexte"] == "HISTORICAL")

    assert courant["status"] == "UNMEASURABLE" and courant["run_id"] is None
    assert courant["reason"] == "NO_RECEIPT_AT_PLAN_CAPITAL"
    assert "aucun reçu de réplication au capital du plan (100 USD)" in courant["action"]
    assert ligne_historique["status"] == "REJECTED" and ligne_historique["run_id"] == "only-350"
    assert plan["prochaine_action"] is None


def test_rejet_dans_le_meme_contexte_supersede_bien_le_recu_prometteur():
    courant = _recu_replication_contexte(
        capital=100.0, statut="PROMISING", run="current-promising", hypothesis="copy_vault_slow_replication_paper",
        net=0.10, intervalle=[0.05, 0.15],
    )
    rejet = _recu_replication_contexte(
        capital=100.0, statut="REJECTED", run="current-rejected", hypothesis="copy_vault_slow_replication_350usd",
        net=-0.10, intervalle=[-0.15, -0.05],
    )

    plan = P.build_plan([courant, rejet])
    ligne = _ligne(plan, "copy_vault_slow_replication_paper")

    assert len(plan["hypotheses"]) == 1
    assert ligne["run_id"] == "current-rejected" and ligne["status"] == "REJECTED"
    assert ligne["essais_enregistres"] == 2
    assert plan["prochaine_action"] is None


def test_protocoles_ou_fingerprints_distincts_ne_se_supersedent_pas():
    premier = _recu_replication_contexte(
        capital=100.0, statut="PROMISING", run="protocol-a", hypothesis="copy_vault_slow_replication_paper",
        net=0.10, intervalle=[0.05, 0.15], protocole="replication-v1", fingerprint="a" * 64,
    )
    second = _recu_replication_contexte(
        capital=100.0, statut="REJECTED", run="protocol-b", hypothesis="copy_vault_slow_replication_paper",
        net=-0.10, intervalle=[-0.15, -0.05], protocole="replication-v2", fingerprint="b" * 64,
    )

    plan = P.build_plan([premier, second])
    lignes = {h["run_id"]: h for h in plan["hypotheses"]}

    assert set(lignes) == {"protocol-a", "protocol-b"}
    assert lignes["protocol-a"]["status"] == "PROMISING"
    assert lignes["protocol-b"]["status"] == "REJECTED"
    assert lignes["protocol-a"]["contexte_recu"]["dataset_fingerprint"] == "a" * 64
    assert lignes["protocol-b"]["contexte_recu"]["protocole"] == "replication-v2"
    assert lignes["protocol-a"]["hypothesis"] != lignes["protocol-b"]["hypothesis"]


def test_exces_brut_leader_ne_devient_jamais_un_pnl_paper_ni_une_priorite_economique():
    exces_brut = {
        "run_id": "signal-brut-25bps",
        "evidence_tier": "T",
        "config": {"period_days": [1], "min_dates": 12},
        "primary": {
            "exces_tete_bps_jour": 25.0,
            "exces_tete_intervalle_bps_jour": [20.0, 30.0],
            "niveau_intervalle": 0.95,
            "dates": 30,
            # Même si un producteur amont ajoute un montant, ce n'est pas une mesure de réplication.
            "usd_par_jour": 9.99,
            "capital_usd_de_la_mesure": 100.0,
        },
        "verdicts": [{"hypothesis": "copy_vault_leader_skill_persistence", "status": "MORE_DATA"}],
    }
    net_paper = _ouvertures("MORE_DATA", 10.0, [5.0, 15.0], 30, 0.10)

    plan = P.build_plan([exces_brut, net_paper])
    brut = _ligne(plan, "copy_vault_leader_skill_persistence")
    net = _ligne(plan, "copy_vault_aggressive_open_drift")

    assert brut["effet"] == 25.0 and brut["unite"] == "bps_par_jour"
    assert brut["nature_mesure"] == "EXCES_BRUT_LEADER_NON_EXECUTABLE"
    assert brut["usd_par_jour"] is None and brut["usd_par_jour_mesure"] is None
    assert brut["capital_usd_de_la_mesure"] is None and brut["priorite"] == 0.0
    assert "aucun USD/jour n'est dérivé" in brut["note"]
    assert net["usd_par_jour"] is None and net["priorite"] == 0.0
    assert net["usd_par_jour_exploratoire"] == pytest.approx(0.10)
    assert plan["prochaine_action"] is None
    assert "projection exploratoire" in net["action"]

    rendu = P.render_plan(plan)
    assert "EXCES_BRUT_LEADER_NON_EXECUTABLE" in brut["nature_mesure"]
    assert "non comparable au PnL net d'un portefeuille" in rendu
    assert "projection exploratoire USD/j" in rendu


def test_modele_de_selection_leader_garde_son_exces_brut_hors_des_montants_paper():
    record = {
        "run_id": "modele-signal-brut",
        "config": {"period_days": [1], "min_dates": 12},
        "leader_model": {"summary": {
            "exces_tete_bps_jour": 40.0,
            "exces_tete_intervalle_bps_jour": [30.0, 50.0],
            "niveau_intervalle": 0.95,
            "dates": 24,
            "usd_par_jour": 4.0,
            "capital_usd_de_la_mesure": 100.0,
        }},
        "verdicts": [{"hypothesis": "copy_vault_leader_selection_model", "status": "MORE_DATA"}],
    }

    ligne = P.build_plan([record])["hypotheses"][0]

    assert ligne["effet"] == 40.0
    assert ligne["nature_mesure"] == "EXCES_BRUT_LEADER_NON_EXECUTABLE"
    assert ligne["usd_par_jour"] is None and ligne["usd_par_jour_mesure"] is None
    assert ligne["capital_usd_de_la_mesure"] is None and ligne["priorite"] == 0.0


def test_un_effet_net_et_precis_passe_devant_un_effet_flou_et_un_rejet_ne_recoit_plus_rien():
    registre = [
        _replication("MORE_DATA", 0.80, [-3.0, 4.6], 10),                    # gros effet apparent, très flou
        _ouvertures("MORE_DATA", 12.0, [2.0, 22.0], 20, 0.40),               # effet plus petit, bien mesuré
        {"run_id": "m1", "verdicts": [{"hypothesis": "copy_vault_naive_mirror_taker", "status": "REJECTED",
                                       "reason": "perd après coûts"}]},
    ]
    plan = P.build_plan(registre)
    ordre = [h["hypothesis"] for h in plan["hypotheses"]]
    assert ordre == ["copy_vault_slow_replication_paper", "copy_vault_aggressive_open_drift",
                     "copy_vault_naive_mirror_taker"]
    assert plan["prochaine_action"] == "copy_vault_slow_replication_paper"
    slow, event, rejet = (_ligne(plan, h) for h in ordre)
    assert slow["p_positif"] == pytest.approx(0.66, abs=0.02) and event["p_positif"] > 0.98
    # L'étude eventuelle reste au niveau par décision : son proxy USD/jour n'alimente pas le plan.
    assert event["usd_par_jour"] is None and event["priorite"] == 0.0
    assert event["usd_par_jour_exploratoire"] == pytest.approx(0.40)
    assert slow["p_positif_sceptique"] <= slow["p_positif"] and event["p_positif_sceptique"] <= event["p_positif"]
    assert rejet["priorite"] == 0.0 and rejet["action"].startswith("abandonner")
    assert plan["resume"] == {
        "PROVEN": 0,
        "PROMISING": 0,
        "MORE_DATA": 2,
        "UNMEASURABLE": 0,
        "REJECTED": 1,
        "DISABLED_BY_SCOPE": 0,
    }
    assert plan["economically_proven"] is False


def test_jours_restants_le_plus_exigeant_de_l_etude_et_de_la_statistique():
    # 10 jours mesurés ; intervalle de demi-largeur 3,8 pour un effet de 0,8 : il faudrait (3,8/0,8)^2 fois plus
    plan = P.build_plan([_replication("MORE_DATA", 0.80, [-3.0, 4.6], 10)])
    ligne = _ligne(plan, "copy_vault_slow_replication_paper")
    assert ligne["jours_pour_trancher"] == pytest.approx(10 * (3.8 / 0.8) ** 2, rel=0.02)
    assert ligne["jours_requis"] == 20 and ligne["jours_restants"] == ligne["jours_pour_trancher"] - 10
    assert "attendre environ" in ligne["action"]
    # effet déjà net : seule l'exigence de l'étude (30 jours) reste
    net = _ligne(P.build_plan([_ouvertures("MORE_DATA", 12.0, [9.0, 15.0], 20, 0.4)]), "copy_vault_aggressive_open_drift")
    assert net["jours_pour_trancher"] <= 20 and net["jours_restants"] == 10
    # L'ETA baisse avec les jours, mais un proxy de portefeuille ne fournit pas de priorité économique.
    proche = _ligne(P.build_plan([_ouvertures("MORE_DATA", 12.0, [9.0, 15.0], 29, 0.4)]), "copy_vault_aggressive_open_drift")
    assert proche["jours_restants"] == 1 and proche["priorite"] == net["priorite"] == 0.0


def test_projection_de_jours_affiche_ses_hypotheses_et_ne_se_presente_pas_comme_un_eta_garanti() -> None:
    plan = P.build_plan([_ouvertures("MORE_DATA", 12.0, [9.0, 15.0], 20, 0.4)])
    ligne = _ligne(plan, "copy_vault_aggressive_open_drift")

    assert ligne["jours_restants"] is not None
    assert "jours d'observation dense" in ligne["note"]
    assert "pas une durée calendaire" in ligne["note"]
    assert "projection indicative" in ligne["note"]
    assert "effet constant" in ligne["note"]
    assert "observations indépendantes" in ligne["note"]
    assert "autocorrélation" in ligne["note"]
    assert "n'est pas un ETA garanti" in P.render_plan(plan)


def test_scores_statistiques_sont_etiquetes_exploratoires_et_non_calibrés() -> None:
    plan = P.build_plan([_ouvertures("MORE_DATA", 12.0, [9.0, 15.0], 20, 0.4)])
    texte = P.render_plan(plan).lower()

    assert "classement heuristique" in texte
    assert "score normal non corrigé" in texte
    assert "score rétréci heuristique" in texte
    assert "pas des probabilités calibrées ou des preuves" in texte
    assert "essais multiples" in texte and "autocorrélation" in texte
    assert "probabilités calibrées" in _ligne(plan, "copy_vault_aggressive_open_drift")["note"].lower()


def test_seul_le_dernier_enregistrement_compte_et_un_effet_negatif_n_a_aucune_priorite():
    plan = P.build_plan([_replication("MORE_DATA", 0.8, [0.2, 1.4], 25, run="ancien"),
                         _replication("MORE_DATA", -0.5, [-1.1, 0.1], 40, run="recent")])
    ligne = _ligne(plan, "copy_vault_slow_replication_paper")
    assert ligne["run_id"] == "recent" and ligne["essais_enregistres"] == 2
    assert ligne["priorite"] == 0.0 and ligne["p_positif"] < 0.1 and plan["prochaine_action"] is None


def test_non_mesurable_et_hypothese_inconnue_ne_sont_ni_inventees_ni_oubliees():
    registre = [
        {"run_id": "x", "inputs": {"jours": 0}, "config": {"min_days": 5},
         "verdicts": [{"hypothesis": "copy_vault_leader_order_intent", "status": "UNMEASURABLE", "reason": "aucun carnet"}]},
        {"run_id": "y", "verdicts": [{"hypothesis": "hypothese_sans_extracteur", "status": "PROMISING", "reason": "z"}]},
        _replication("MORE_DATA", None, None, 3),
    ]
    plan = P.build_plan(registre)
    assert {h["hypothesis"] for h in plan["hypotheses"]} == {
        "copy_vault_leader_order_intent", "hypothese_sans_extracteur", "copy_vault_slow_replication_paper"}
    ordres = _ligne(plan, "copy_vault_leader_order_intent")
    assert ordres["effet"] is None and ordres["priorite"] == 0.0 and "activer la collecte" in ordres["action"]
    inconnue = _ligne(plan, "hypothese_sans_extracteur")
    assert inconnue["effet"] is None and inconnue["priorite"] == 0.0 and "geler le candidat" in inconnue["action"]
    sans_mesure = _ligne(plan, "copy_vault_slow_replication_paper")
    assert sans_mesure["p_positif"] is None and sans_mesure["jours_restants"] == 17
    texte = P.render_plan(plan)
    assert all(h["hypothesis"] in texte for h in plan["hypotheses"]) and "ne promeut aucun candidat" in texte
    assert P.build_plan(registre) == plan                                         # déterministe
    assert P.build_plan([])["hypotheses"] == [] and P.build_plan([])["prochaine_action"] is None


def test_ancien_identifiant_350_est_reconcilie_avec_la_replication_paper_canonique():
    ancien = _replication("MORE_DATA", -0.2, [-0.6, 0.2], 7)
    nouveau = dict(ancien)
    nouveau["verdicts"] = [{"hypothesis": "copy_vault_slow_replication_paper",
                            "status": "MORE_DATA", "reason": "nouvelle exécution"}]
    plan = P.build_plan([ancien, nouveau])
    assert [h["hypothesis"] for h in plan["hypotheses"]] == ["copy_vault_slow_replication_paper"]
    ligne = _ligne(plan, "copy_vault_slow_replication_paper")
    assert ligne["essais_enregistres"] == 2
    assert ligne["run_id"] == nouveau["run_id"]


def test_l_outil_ecrit_le_plan_depuis_le_registre_verifie(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "etude_copiabilite_test_research_planner", RACINE / "tools" / "etude_copiabilite.py")
    etude = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = etude
    spec.loader.exec_module(etude)
    dossier = tmp_path / etude.REPORT_DIR
    dossier.mkdir(parents=True)
    for enregistrement in (_replication("MORE_DATA", 0.80, [-3.0, 4.6], 10), _ouvertures("MORE_DATA", 12.0, [2.0, 22.0], 20, 0.4)):
        etude.append_ledger(dossier / "EXPERIENCES.ndjson", enregistrement)
    plan = etude.run_plan(tmp_path)
    assert plan["prochaine_action"] == "copy_vault_slow_replication_paper"
    assert json.loads((dossier / "PLAN_DE_RECHERCHE.json").read_text(encoding="utf-8"))["hypotheses"] == plan["hypotheses"]
    assert "Plan de recherche Copy-Vault" in (dossier / "PLAN_DE_RECHERCHE.md").read_text(encoding="utf-8")
    # registre altéré : aucun plan n'est tiré d'une chaîne qui ne se vérifie pas
    contenu = (dossier / "EXPERIENCES.ndjson").read_text(encoding="utf-8").replace("0.8", "9.9", 1)
    (dossier / "EXPERIENCES.ndjson").write_text(contenu, encoding="utf-8")
    assert etude.run_plan(tmp_path)["status"] == "REGISTRE_NON_VERIFIE"


def test_lecture_en_quatre_cas_ne_convertit_pas_un_bootstrap_asymetrique_en_eta_normal():
    """Cas historique : l'IC bootstrap asymétrique reste visible sans ETA normal non justifié."""
    persistance = {"run_id": "p", "config": {"period_days": [7], "min_dates": 12},
                   "primary": {"exces_tete_bps_jour": -2.06, "exces_tete_intervalle_bps_jour": [-17.21, 11.56],
                               "niveau_intervalle": 0.9982, "dates": 86},
                   "verdicts": [{"hypothesis": "copy_vault_leader_skill_persistence", "status": "MORE_DATA", "reason": "x"}]}
    plan = P.build_plan([
        persistance,
        _ouvertures("MORE_DATA", -26.9, [-30.8, -23.2], 4, -2.98),          # négatif mais 4 jours : insuffisant
        {"run_id": "s", "verdicts": [{"hypothesis": "hypothese_sans_extracteur", "status": "MORE_DATA", "reason": "x"}]},
        _replication("PROMISING", 0.8, [0.3, 1.3], 30),
        {"run_id": "m", "verdicts": [{"hypothesis": "copy_vault_naive_mirror_taker", "status": "REJECTED", "reason": "x"}]},
    ])
    lectures = {h["hypothesis"]: h["lecture"] for h in plan["hypotheses"]}
    assert lectures == {
        "copy_vault_slow_replication_paper": "SIGNAL_PROMETTEUR",
        "copy_vault_aggressive_open_drift": "DONNEES_INSUFFISANTES",
        "hypothese_sans_extracteur": "DONNEES_INSUFFISANTES",                 # rien d'inventé
        "copy_vault_leader_skill_persistence": "DONNEES_INSUFFISANTES",
        "copy_vault_naive_mirror_taker": "ABSENCE_D_AVANTAGE_DEMONTRE",
    }
    sans_fin = _ligne(plan, "copy_vault_leader_skill_persistence")
    assert sans_fin["jours_pour_trancher"] is None
    assert sans_fin["status"] == "UNMEASURABLE"
    assert sans_fin["raison_indisponibilite_statistique"] == "BOOTSTRAP_ASYMETRIQUE_SANS_DISTRIBUTION"
    assert "ne pas convertir cet intervalle en score normal ni en ETA" in sans_fin["action"]
    # l'ETA normal ancien n'est plus calculé pour ces IC bootstrap asymétriques ; égalité de priorité
    # résolue par les jours restants connus, sans fabriquer une durée statistique.
    ordre = [h["hypothesis"] for h in plan["hypotheses"]]
    assert ordre[0] == "copy_vault_slow_replication_paper"
    assert _ligne(plan, "copy_vault_aggressive_open_drift")["priorite"] == 0.0
    assert sans_fin["priorite"] == 0.0
    assert ordre[-1] == "copy_vault_naive_mirror_taker"
    fragile = P.build_plan([_ouvertures("MORE_DATA", 12.0, [9.0, 15.0], 20, 0.4)])["hypotheses"][0]
    assert fragile["lecture"] == "DONNEES_INSUFFISANTES"  # pas de mesure nette de portefeuille au capital paper
    rendu = P.render_plan(P.build_plan([_ouvertures("MORE_DATA", 12.0, [9.0, 15.0], 20, 0.4)]))
    assert "projection exploratoire USD/j (non classante)" in rendu
    assert "donnees insuffisantes" in rendu


def test_recu_bootstrap_avec_intervalle_contradictoire_est_visible_mais_non_classe() -> None:
    plan = P.build_plan([_ouvertures("MORE_DATA", 12.0, [-18.0, -6.0], 30, 0.4)])
    ligne = _ligne(plan, "copy_vault_aggressive_open_drift")

    assert ligne["estimateur_effet"] == "moyenne_des_moyennes_journalieres_par_decision"
    assert ligne["methode_intervalle"] == "bootstrap_percentile_circulaire_par_blocs_jours"
    assert ligne["unite"] == "bps_par_decision" and ligne["fenetre_jours"] == 30
    assert ligne["status"] == "UNMEASURABLE"
    assert ligne["effet"] == 12.0 and ligne["intervalle"] == [-18.0, -6.0]
    assert ligne["raison_indisponibilite_statistique"] == "EFFET_HORS_INTERVALLE_BOOTSTRAP"
    assert ligne["priorite"] == 0.0 and plan["prochaine_action"] is None


def test_la_selection_de_leaders_est_lue_par_le_planificateur():
    record = {"run_id": "o2", "config": {"min_days": 30},
              "selection": {"primaire": {"retenus": {"net": {"moyenne_bps": 15.0, "intervalle_bps": [4.0, 26.0], "jours": 35},
                                                     "niveau_intervalle": 0.95},
                                         "compte_paper": {"capital_usd": 100.0, "esperance_usd_par_jour": 0.9}}},
              "verdicts": [{"hypothesis": "copy_vault_aggressive_open_selected_leaders", "status": "PROMISING", "reason": "x"}]}
    ligne = P.build_plan([record])["hypotheses"][0]
    assert ligne["effet"] == 15.0 and ligne["usd_par_jour"] is None and ligne["lecture"] == "SIGNAL_PROMETTEUR"
    assert ligne["usd_par_jour_exploratoire"] == 0.9
    assert ligne["p_positif"] > 0.99 and ligne["priorite"] == 0


def test_un_montant_mesure_sur_un_autre_capital_n_est_ni_transpose_ni_priorise() -> None:
    """23/11/2026 : les esperances des anciens essais etaient mesurees sur 350 USD ; le plan (100 USD) les
    classait comme si elles valaient pour 100 USD. Un montant ne vaut que pour SON capital."""
    from hl_observer.backtesting import copy_vault_research_planner as P

    def enregistrement(capital: float) -> dict:
        return {"verdicts": [{"hypothesis": "copy_vault_aggressive_open_drift", "status": "MORE_DATA"}],
                "config": {"min_days": 30},
                "primary": {"net": {"moyenne_bps": 6.0, "intervalle_bps": [2.0, 10.0], "jours": 40}},
                "capital_350": {"capital_usd": capital, "esperance_usd_par_jour": 3.0}}

    a_350 = P.build_plan([enregistrement(350.0)], capital_usd=100.0)["hypotheses"][0]
    assert a_350["usd_par_jour"] is None and a_350["usd_par_jour_mesure"] is None
    assert a_350["usd_par_jour_exploratoire"] == 3.0
    assert a_350["capital_usd_projection_exploratoire"] == 350.0 and a_350["priorite"] == 0.0
    assert "non assimilable à un PnL de portefeuille" in a_350["action"]
    a_100 = P.build_plan([enregistrement(100.0)], capital_usd=100.0)["hypotheses"][0]
    assert a_100["usd_par_jour"] is None and a_100["priorite"] == 0
    assert a_100["usd_par_jour_exploratoire"] == 3.0                       # le capital juste ne rend pas le proxy réel
    rendu = P.render_plan(P.build_plan([enregistrement(350.0)], capital_usd=100.0))
    assert "USD/jour (100 USD)" in rendu and "projection exploratoire USD/j" in rendu


@pytest.mark.parametrize("effet", [float("nan"), float("inf"), float("-inf"), "invalide", True, 10**400])
def test_plan_refuse_un_effet_non_fini_ou_mal_type(effet) -> None:
    record = {
        "run_id": "effet-invalide",
        "config": {"min_days": 30},
        "primary": {
            "net": {"moyenne_bps": effet, "intervalle_bps": [2.0, 4.0], "jours": 10},
            "niveau_intervalle": 0.95,
        },
        "compte_paper": {"capital_usd": 100.0, "net_usd_par_jour": 1.0},
        "verdicts": [{"hypothesis": "copy_vault_aggressive_open_drift", "status": "MORE_DATA"}],
    }

    ligne = P.build_plan([record])["hypotheses"][0]

    assert ligne["effet"] is None
    assert ligne["p_positif"] is None
    assert ligne["p_positif_sceptique"] is None
    assert ligne["priorite"] == 0.0


@pytest.mark.parametrize(
    "intervalle",
    [None, [], [1.0], [3.0, 1.0], ["invalide", 2.0], [float("nan"), 2.0], [1.0, float("inf")]],
)
def test_plan_refuse_un_intervalle_invalide_sans_planter(intervalle) -> None:
    record = {
        "run_id": "intervalle-invalide",
        "config": {"min_days": 30},
        "primary": {
            "net": {"moyenne_bps": 2.0, "intervalle_bps": intervalle, "jours": 10},
            "niveau_intervalle": 0.95,
        },
        "compte_paper": {"capital_usd": 100.0, "net_usd_par_jour": 1.0},
        "verdicts": [{"hypothesis": "copy_vault_aggressive_open_drift", "status": "MORE_DATA"}],
    }

    ligne = P.build_plan([record])["hypotheses"][0]

    assert ligne["intervalle"] is None
    assert ligne["p_positif"] is None
    assert ligne["p_positif_sceptique"] is None
    assert ligne["priorite"] == 0.0


@pytest.mark.parametrize("niveau", [0.0, 1.0, float("nan"), "invalide"])
def test_plan_ne_remplace_pas_un_niveau_de_confiance_invalide_par_95_pourcent(niveau) -> None:
    record = _ouvertures("MORE_DATA", 2.0, [1.0, 3.0], 10, 1.0)
    record["primary"]["niveau_intervalle"] = niveau

    ligne = P.build_plan([record])["hypotheses"][0]

    assert ligne["status"] == "UNMEASURABLE"
    assert ligne["historical_status"] == "MORE_DATA"
    assert ligne["p_positif"] is None
    assert ligne["priorite"] == 0.0
    assert "reçu statistique invalide" in ligne["action"]


def test_effet_trop_petit_pour_un_eta_representable_ne_fait_pas_planter_le_planificateur() -> None:
    record = _ouvertures("MORE_DATA", 1e-308, [-1e-150, 1e-150], 1, 1.0)

    ligne = P.build_plan([record])["hypotheses"][0]

    assert ligne["status"] == "UNMEASURABLE"
    assert ligne["jours_pour_trancher"] is None
    assert ligne["jours_restants"] is None
    assert ligne["priorite"] == 0.0
    assert "ETA statistique inconnu" in ligne["action"]


def test_lecture_refuse_un_intervalle_normal_incompatible_avec_l_effet() -> None:
    mesure = P._lecture({
        "effet": 12.0,
        "intervalle": [-18.0, -6.0],
        "niveau": 0.95,
        "unite": "bps_par_decision",
        "jours": 30,
        "fenetre_jours": 30,
        "estimateur_effet": "moyenne_journaliere",
        "methode_intervalle": "normal_wald",
    })

    assert mesure["donnees_invalides"] is True
    assert mesure["p_positif"] is None
    assert mesure["p_positif_sceptique"] is None
    assert mesure["raison_indisponibilite"] == "EFFET_ET_INTERVALLE_INCOHERENTS"


def test_bootstrap_asymetrique_reste_visible_sans_score_normal_invente() -> None:
    mesure = P._lecture({
        "effet": 2.0,
        "intervalle": [0.5, 3.8],
        "niveau": 0.95,
        "unite": "bps_par_decision",
        "jours": 30,
        "fenetre_jours": 30,
        "estimateur_effet": "moyenne_journaliere",
        "methode_intervalle": "bootstrap_percentile",
    })

    assert mesure["donnees_invalides"] is False
    assert mesure["score_normal_disponible"] is False
    assert mesure["p_positif"] is None
    assert mesure["jours_pour_trancher"] is None
    assert mesure["raison_indisponibilite"] == "BOOTSTRAP_ASYMETRIQUE_SANS_DISTRIBUTION"


def test_intervalle_normal_coherent_conserve_le_score_exploratoire() -> None:
    mesure = P._lecture({
        "effet": 2.0,
        "intervalle": [1.0, 3.0],
        "niveau": 0.95,
        "unite": "bps_par_decision",
        "jours": 30,
        "fenetre_jours": 30,
        "estimateur_effet": "moyenne_journaliere",
        "methode_intervalle": "normal_wald",
    })

    assert mesure["donnees_invalides"] is False
    assert mesure["score_normal_disponible"] is True
    assert mesure["p_positif"] == pytest.approx(0.99999, abs=1e-4)


def test_score_bootstrap_symetrique_est_explicitement_identifie_comme_heuristique() -> None:
    plan = P.build_plan([_replication("PROMISING", 0.8, [0.3, 1.3], 30)])
    ligne = _ligne(plan, "copy_vault_slow_replication_paper")
    assert ligne["interpretation_score"] == "APPROXIMATION_NORMALE_HEURISTIQUE_SUR_BOOTSTRAP"
    assert "approximation normale d'un intervalle bootstrap, non calibré" in P.render_plan(plan)
    assert plan["economically_proven"] is False


@pytest.mark.parametrize(
    "modification",
    [
        {"estimateur_effet": None},
        {"methode_intervalle": None},
        {"unite": "unite_inconnue"},
        {"fenetre_jours": 29},
    ],
)
def test_score_refuse_si_estimateur_unite_ou_fenetre_ne_sont_pas_associes(modification) -> None:
    preuve = {
        "effet": 2.0,
        "intervalle": [1.0, 3.0],
        "niveau": 0.95,
        "unite": "bps_par_decision",
        "jours": 30,
        "fenetre_jours": 30,
        "estimateur_effet": "moyenne_journaliere",
        "methode_intervalle": "normal_wald",
    }
    preuve.update(modification)

    mesure = P._lecture(preuve)

    assert mesure["donnees_invalides"] is True
    assert mesure["p_positif"] is None
    assert mesure["raison_indisponibilite"] == "ASSOCIATION_EFFET_INTERVALLE_INCOMPLETE"


def test_prochaine_action_ecarte_une_piste_terminalement_non_informative() -> None:
    terminale = _ouvertures("MORE_DATA", 0.02, [-0.08, 0.12], 30, 10.0)
    relancable = _replication("MORE_DATA", 0.10, [0.05, 0.15], 10)

    plan = P.build_plan([terminale, relancable])
    ligne_terminale = _ligne(plan, "copy_vault_aggressive_open_drift")

    assert ligne_terminale["action"].startswith("ne pas attendre")
    assert ligne_terminale["priorite"] == 0.0  # le proxy event-study n'alimente plus le classement
    assert ligne_terminale["eligible_prochaine_action"] is False
    assert plan["prochaine_action"] == "copy_vault_slow_replication_paper"


def test_prochaine_action_n_est_pas_assignee_a_une_piste_qu_il_faut_abandonner() -> None:
    plan = P.build_plan([_ouvertures("MORE_DATA", 0.02, [-0.08, 0.12], 30, 10.0)])

    assert plan["hypotheses"][0]["priorite"] == 0.0
    assert plan["hypotheses"][0]["eligible_prochaine_action"] is False
    assert plan["prochaine_action"] is None


@pytest.mark.parametrize("statut_historique", ["PROMISING", "PROVEN"])
def test_un_vieux_verdict_carry_reste_explicitement_desactive_du_plan_copyvault(statut_historique: str) -> None:
    historique = {
        "run_id": "carry-historique",
        "primary": {
            "effet_bps_jour_capital": 10.0,
            "intervalle_bps_jour_capital": [8.0, 12.0],
            "jours": 60,
            "jours_requis": 30,
        },
        "verdicts": [{
            "hypothesis": "funding_hedged_carry_majors",
            "status": statut_historique,
            "reason": "verdict historique antérieur à la désactivation",
        }],
    }

    plan = P.build_plan([historique])
    ligne = _ligne(plan, "funding_hedged_carry_majors")

    assert ligne["status"] == "DISABLED_BY_SCOPE"
    assert ligne["historical_status"] == statut_historique
    assert ligne["lecture"] == "HORS_PERIMETRE"
    assert ligne["priorite"] == 0.0
    assert plan["prochaine_action"] is None
    assert plan["resume"]["PROMISING"] == 0
    assert plan["resume"]["PROVEN"] == 0
    assert plan["resume"]["DISABLED_BY_SCOPE"] == 1
    assert "DISABLED_BY_SCOPE" in P.render_plan(plan)
