"""Portage couvert elargi : comptes exacts, couts, aucun regard vers le futur, eligibilite (donnees fabriquees)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import etude_portage_elargi as E  # noqa: E402

H0 = 24 * 20_000


def _paire(jours: int, funding_par_heure, prix_c=None, prix_p=None) -> pd.DataFrame:
    heures = np.arange(H0, H0 + 24 * jours)
    f = pd.Series([funding_par_heure(k) if callable(funding_par_heure) else funding_par_heure for k in range(len(heures))],
                  index=heures)
    c = pd.Series([100.0 if prix_c is None else prix_c(k) for k in range(len(heures))], index=heures)
    p = pd.Series([100.0 if prix_p is None else prix_p(k) for k in range(len(heures))], index=heures)
    return E.journal_paire(c, p, f)


def test_le_funding_est_encaisse_les_couts_payes_une_fois_et_le_capital_compte():
    j = {"A|a": _paire(30, 1e-4)}                                # 1 bp par heure = 24 bps par jour
    s = E.simuler(j, {"A|a": 0.0046}, longueur=3, seuil_pct_an=8.0, places=4)
    assert (s["tenues"].iloc[:3] == 0).all() and (s["tenues"].iloc[3:] == 1).all()   # 3 jours d'historique d'abord
    capital = 4 * 2
    assert abs(s["rendement"].iloc[3] - (24e-4 - 0.0046) / capital) < 1e-12           # entree : cout des deux jambes
    assert np.allclose(s["rendement"].iloc[4:], 24e-4 / capital)
    double = E.simuler(j, {"A|a": 0.0046}, 3, 8.0, places=4, facteur_cout=2.0)
    assert abs(double["rendement"].iloc[3] - (24e-4 - 0.0092) / capital) < 1e-12


def test_la_decision_n_utilise_que_les_jours_precedents_et_la_sortie_coute():
    paie_puis_plus = lambda k: 1e-4 if k < 24 * 10 else 0.0       # noqa: E731 -- paie 10 jours, puis plus rien
    s = E.simuler({"A|a": _paire(30, paie_puis_plus)}, {"A|a": 0.004}, longueur=3, seuil_pct_an=8.0, places=1)
    assert s["tenues"].iloc[3] == 1 and s["tenues"].iloc[9] == 1
    # le funding cesse le jour 10 : on ne le sait que le lendemain ; la sortie vient quand la moyenne passe sous seuil/2
    assert s["tenues"].iloc[10] == 1
    sortie = int(np.argmax(s["tenues"].to_numpy()[4:] == 0)) + 4
    assert 11 <= sortie <= 13 and abs(s["rendement"].iloc[sortie] - (-0.004) / 2) < 1e-12
    tard = lambda k: 1e-4 if k >= 24 * 25 else 0.0                # noqa: E731 -- ne paie qu'a la fin
    s2 = E.simuler({"A|a": _paire(30, tard)}, {"A|a": 0.004}, 3, 8.0, places=1)
    assert (s2["tenues"].iloc[:26] == 0).all()                    # aucune position avant d'avoir VU le funding


def test_une_paire_au_rapport_instable_n_est_pas_eligible_et_les_places_sont_limitees():
    stable = {f"S{i}|s{i}": _paire(20, (i + 1) * 1e-4) for i in range(5)}
    instable = _paire(20, 9e-4, prix_c=lambda k: 100.0 * (1 + 0.02 * np.sin(k)))
    j = {**stable, "X|x": instable}
    couts = {n: 0.004 for n in j}
    s = E.simuler(j, couts, 3, 8.0, places=2)
    assert s["tenues"].max() == 2                                  # jamais plus que les places
    # les deux mieux payees parmi les STABLES (S4, S3), jamais X malgre son funding le plus eleve
    attendu = (5e-4 + 4e-4) * 24 / (2 * 2)
    assert abs(s["rendement"].iloc[-1] - attendu) < 1e-12


def test_la_couverture_compte_l_ecart_entre_les_deux_jambes_et_la_reference_est_fixe():
    derive = _paire(10, 0.0, prix_c=lambda k: 100.0, prix_p=lambda k: 100.0 * (1 + 1e-5 * k))
    assert (derive["couverture"].iloc[1:] < 0).all()               # le contrat vendu monte : la couverture perd
    j = {"HYPE_USDC|HYPE": _paire(10, 1e-4), "AUTRE|autre": _paire(10, 5e-4)}
    ref = E.simuler(j, {n: 0.004 for n in j}, 1, 0.0, places=4, fixes=("HYPE_USDC|HYPE",))
    assert (ref["tenues"] == 1).all() and abs(ref["rendement"].iloc[1] - 24e-4 / 8) < 1e-12
    r = E.resumer(ref)
    assert r["jours"] == 10 and r["paires_tenues_moyenne"] == 1.0


# --------------------------------------------------------------------------- test principal : la regle gelee du labo

def test_la_regle_gelee_prend_les_trois_meilleurs_fundings_un_seul_par_sous_jacent():
    j = {"A|xyz:NVDA": _paire(60, 9e-5), "B|io:NVDA": _paire(60, 8e-5), "C|BTC": _paire(60, 5e-5),
         "D|ETH": _paire(60, 4e-5), "E|SOL": _paire(60, 1e-5), "F|ZEC": _paire(60, -2e-5)}
    couts = {n: 0.002 for n in j}
    s = E.regle_gelee(j, couts)
    assert (s["tenues"].iloc[:28] == 0).all()                       # 25 jours lisibles sur 30, decision tous les 7 jours
    assert s["paires"].iloc[28] == "A|xyz:NVDA+C|BTC+D|ETH"         # B (meme sous-jacent que A) et F (negatif) ecartes
    capital = 3 * 2
    assert abs(s["rendement"].iloc[28] - ((9e-5 + 5e-5 + 4e-5) * 24 - 3 * 0.002) / capital) < 1e-12
    assert np.allclose(s["rendement"].iloc[29:], (9e-5 + 5e-5 + 4e-5) * 24 / capital)
    assert s["changements"].sum() == 3


def test_la_regle_gelee_ne_voit_pas_le_futur_et_paie_chaque_changement():
    monte_tard = lambda k: 9e-5 if k >= 24 * 40 else 1e-6           # noqa: E731
    j = {"A|BTC": _paire(90, 5e-5), "B|ETH": _paire(90, 4e-5), "C|SOL": _paire(90, 3e-5), "D|HYPE": _paire(90, monte_tard)}
    s = E.regle_gelee(j, {n: 0.001 for n in j})
    assert "D|HYPE" not in s["paires"].iloc[28] and "D|HYPE" not in s["paires"].iloc[41]   # pas avant de l'avoir vu
    entree = next(i for i, p in enumerate(s["paires"]) if "D|HYPE" in p)
    assert entree >= 49 and entree % 7 == 0                          # il faut une moyenne sur 30 jours qui depasse
    assert s["changements"].iloc[entree] == 2                        # une sortie + une entree, payees ce jour-la
    assert E.funding_30j(j["A|BTC"], 10) is None                     # moins de 25 jours lisibles : pas de signal


def test_les_couts_viennent_des_carnets_mesures_et_un_jeton_trop_cher_est_ecarte():
    ecarts = {"comptant": {"HYPE_USDC": {"paire": "@107", "ecart_bps": 2.0, "profondeur_50bps_usd": 80000},
                           "RARE_USDC": {"paire": "@900", "ecart_bps": 80.0, "profondeur_50bps_usd": 5000},
                           "FIN_USDC": {"paire": "@901", "ecart_bps": 10.0, "profondeur_50bps_usd": 40}},
              "contrats": {"HYPE": {"ecart_bps": 1.0}, "xyz:NVDA": {"ecart_bps": 1.2}}}
    cout, ok = E.cout_mesure("HYPE_USDC", "HYPE", ecarts)
    assert ok and abs(cout - (0.0007 + 0.0001 + 0.00045 + 0.00005)) < 1e-12
    assert E.cout_mesure("RARE_USDC", "HYPE", ecarts)[1] is False    # ecart > 50 bps
    assert E.cout_mesure("FIN_USDC", "HYPE", ecarts)[1] is False     # moins de 100 $ a 50 bps
    cout, ok = E.cout_mesure("DISPARU_USDC", "xyz:NVDA", ecarts)     # pas de carnet le 1/12 : garde, cout prudent
    assert ok and abs(cout - (0.0007 + 0.0030 + 0.0009 + 0.00006)) < 1e-12


def test_un_meme_marche_sous_deux_noms_est_raccorde():
    heures = np.arange(H0, H0 + 24 * 40)
    pc = pd.DataFrame({"@107": [100.0] * (24 * 20) + [np.nan] * (24 * 20),
                       "HYPE_USDC": [np.nan] * (24 * 20) + [100.0] * (24 * 20)}, index=heures)
    pp = pd.DataFrame({"HYPE": [100.0] * (24 * 40)}, index=heures)
    fp = pd.DataFrame({"HYPE": [1e-5] * (24 * 40)}, index=heures)
    ecarts = {"comptant": {"@107": {"paire": "@107", "ecart_bps": 2.0, "profondeur_50bps_usd": 1e5},
                           "HYPE_USDC": {"paire": "@107", "ecart_bps": 2.0, "profondeur_50bps_usd": 1e5}}, "contrats": {}}
    paires = [{"comptant": "@107", "contrat": "HYPE"}, {"comptant": "HYPE_USDC", "contrat": "HYPE"}]
    journaux, couts, negociable = E.journaux_canoniques(pc, pp, fp, paires, ecarts)
    assert list(journaux) == ["@107|HYPE"] and len(journaux["@107|HYPE"]) == 40 and negociable["@107|HYPE"]


def test_la_comparaison_est_appariee_semaine_par_semaine():
    jours = np.arange(1000, 1000 + 70)
    a = pd.DataFrame({"rendement": 1e-4, "tenues": 3, "changements": 0, "paires": "x"}, index=jours)
    b = a.copy()
    b["rendement"] = 1e-4 + np.where((jours // 7) % 2 == 0, 3e-5, 1e-5)
    c = E.comparer(a, b)
    assert c["semaines"] == 10 and c["ecart_annualise_pct_du_capital"] > 0 and c["semaines_ou_B_fait_mieux_pct"] == 100.0
    r = E.resumer_gele(a)
    assert r["semaines"] == 10 and abs(r["annualise_pct_du_capital"] - 3.65) < 1e-9


def test_le_mode_cache_seulement_n_extrait_rien_et_dit_ce_qui_manque(tmp_path, monkeypatch):
    cache = tmp_path / E.SORTIE / "horaire_contrats"
    cache.mkdir(parents=True)
    pd.DataFrame({"symbol": ["BTC"], "heure": [H0], "prix": [100.0], "funding": [1e-5], "n": [120]}).to_parquet(
        cache / "2026-11-01.parquet", index=False)
    monkeypatch.setattr(E.M, "jours_disponibles", lambda root, marche, type_: ["2026-11-01", "2026-11-02", "2026-11-03"])

    def interdit(*_a, **_k):
        raise AssertionError("aucune extraction en mode cache seulement")

    monkeypatch.setattr(E, "extraire_jour", interdit)
    h = E.extraire(tmp_path, "hyperliquid_futures", ["BTC"], "contrats", cache_seulement=True)
    assert len(h) == 1 and E.JOURS_MANQUANTS["contrats"] == ["2026-11-02", "2026-11-03"]
    assert not (cache / "SYMBOLES.json").exists()                  # lecture seule sur le cache


# --------------------------------------------------------------------------- 1/12 : prix fictifs et admission

def test_un_prix_aberrant_d_une_heure_ne_cree_ni_gain_ni_perte():
    propre = _paire(10, 1e-5)
    aberrant = _paire(10, 1e-5, prix_c=lambda k: 30.0 if k == 24 * 4 + 7 else 100.0)     # une heure fausse en pleine journee
    assert np.allclose(aberrant["couverture"], propre["couverture"]) and abs(aberrant["couverture"].sum()) < 1e-12


def test_un_jeton_pas_encore_ouvert_n_est_jamais_admis_et_ne_fabrique_aucun_gain():
    # 40 jours a un prix fictif de 1,00 (comme SPYX avant son ouverture), puis il cote vraiment
    pas_ouvert = _paire(80, 9e-5, prix_c=lambda k: 1.0 if k < 24 * 40 else 100.0)
    j = {"NEUF|xyz:SPY": pas_ouvert, "A|BTC": _paire(80, 2e-5), "B|ETH": _paire(80, 1e-5)}
    j0 = int(pas_ouvert.index[0])                                                        # l'index est en jours absolus
    assert E.admissible(j["A|BTC"], j0 + 35)                                             # une paire saine est admise
    assert not E.admissible(pas_ouvert, j0 + 35) and not E.admissible(pas_ouvert, j0 + 60)   # prix fictif dans les 30 jours
    assert E.admissible(pas_ouvert, j0 + 71)                                             # 30 jours propres plus tard
    s = E.regle_gelee(j, {n: 0.001 for n in j})
    avant = s[s.index < pas_ouvert.index[0] + 70]
    assert not avant["paires"].str.contains("NEUF").any()
    assert s["rendement"].abs().max() < 0.01                                             # aucun « gain » de 10 000 %


def test_la_reference_est_exactement_les_cinq_paires_du_labo():
    j = {n: _paire(60, 2e-5) for n in ("@107|HYPE", "@207|HYPE", "@142|BTC", "@999|NVDA")}
    r = E.etudier_regle_gelee(j, {n: 0.001 for n in j}, {n: True for n in j})
    assert r["univers"]["A_labo"] == ["@107|HYPE", "@142|BTC"]                           # ni @207 (autre cote) ni @999


# --------------------------------------------------------------------------- 1/12 (soir) : la reference etait fausse

def _bruit(niveau):
    """Funding horaire autour de ``niveau`` qui varie d'un jour a l'autre (sinon l'ecart-type est nul)."""
    return lambda k: niveau * (1 + 0.2 * np.sin(k / 7.0))


def test_la_reference_est_rapportee_au_capital_de_ses_propres_paires():
    f = 1e-5
    j = {"@107|HYPE": _paire(80, f), "@272|ZEC": _paire(80, f), "X|x": _paire(80, f)}
    r = E.etudier(j, {n: 0.001 for n in j}, ("@107|HYPE", "@272|ZEC"))
    attendu = 100 * 365 * 24 * f / 2              # 2 paires, 2 unites de capital chacune : la moitie du funding
    assert abs(r["reference_compte_paper"]["TEST"]["annualise_pct"] - attendu) < 0.01
    assert r["reference_compte_paper"]["TEST"]["paires_tenues_moyenne"] == 2.0


def test_la_reference_du_compte_paper_est_exactement_hype_et_zec():
    dispo = {"@107|HYPE", "@207|HYPE", "@255|HYPE", "@336|HYPE", "@272|ZEC", "@142|BTC"}
    assert E.paires_de_reference(dispo) == ("@107|HYPE", "@272|ZEC")      # ni HYPE cote en USDT0/USDE, ni KHYPE
    assert E.paires_de_reference({"@207|HYPE", "@142|BTC"}) == ()


def test_positif_hors_echantillon_mais_pas_mieux_que_la_reference_est_dit_tel_quel():
    j = {"@107|HYPE": _paire(120, _bruit(2.2e-5)), "@272|ZEC": _paire(120, _bruit(2.2e-5)),
         **{f"P{i}|p{i}": _paire(120, _bruit(2.0e-5)) for i in range(4)}}
    r = E.etudier(j, {n: 0.0005 for n in j}, ("@107|HYPE", "@272|ZEC"))
    assert r["regle_couts_x1.0"]["TEST"]["annualise_pct"] > 0
    assert r["regle_moins_reference"]["TEST"]["ecart_annualise_pct"] < 0
    assert r["verdict"] == "POSITIF_HORS_ECHANTILLON_PAS_MIEUX_QUE_LA_REFERENCE"


def test_significativement_mieux_que_la_reference_reste_a_confirmer():
    j = {"@107|HYPE": _paire(120, _bruit(1.0e-5)), "@272|ZEC": _paire(120, _bruit(1.0e-5)),
         **{f"P{i}|p{i}": _paire(120, _bruit(3.0e-5)) for i in range(4)}}
    r = E.etudier(j, {n: 0.0005 for n in j}, ("@107|HYPE", "@272|ZEC"))
    ecart = r["regle_moins_reference"]["TEST"]
    assert ecart["ecart_annualise_pct"] > 0 and ecart["t_newey_west"] >= 2
    assert r["verdict"] == "PROMETTEUR_A_CONFIRMER"


def test_un_temoin_est_resume_sur_les_memes_fenetres_que_la_regle():
    j = {"@107|HYPE": _paire(80, 1e-5), "@272|ZEC": _paire(80, 1e-5)}
    jours = sorted(set(j["@107|HYPE"].index))
    temoin = pd.DataFrame({"rendement": 1e-4, "tenues": 3}, index=jours)
    r = E.etudier(j, {n: 0.001 for n in j}, ("@107|HYPE", "@272|ZEC"), temoins={"regle_gelee_du_labo": temoin})
    t = r["temoins"]["regle_gelee_du_labo"]["TEST"]
    assert t["jours"] == r["regle_couts_x1.0"]["TEST"]["jours"] and abs(t["annualise_pct"] - 3.65) < 1e-9


# --------------------------------------------------------------------------- gel et fenetre jamais regardee

def test_la_simulation_dit_quelles_paires_sont_tenues():
    s = E.simuler({"A|a": _paire(20, 2e-5), "B|b": _paire(20, 3e-5)}, {"A|a": 0.001, "B|b": 0.001}, 3, 8.0, places=1)
    assert s["paires"].iloc[0] == "" and s["paires"].iloc[-1] == "B|b"


def test_l_univers_gele_vient_des_carnets_meme_sans_historique():
    ecarts = {"comptant": {"HYPE_USDC": {"paire": "@107", "ecart_bps": 2.0, "profondeur_50bps_usd": 8e4},
                           "@107": {"paire": "@107", "ecart_bps": 2.0, "profondeur_50bps_usd": 8e4},
                           "EQNVDA_USDC": {"paire": "@1155", "ecart_bps": 11.3, "profondeur_50bps_usd": 16430},
                           "RARE_USDC": {"paire": "@900", "ecart_bps": 80.0, "profondeur_50bps_usd": 5000}},
              "contrats": {"HYPE": {"ecart_bps": 1.0}, "xyz:NVDA": {"ecart_bps": 1.26}}}
    paires = [{"comptant": "@107", "contrat": "HYPE"}, {"comptant": "HYPE_USDC", "contrat": "HYPE"},
              {"comptant": "EQNVDA_USDC", "contrat": "xyz:NVDA"}, {"comptant": "RARE_USDC", "contrat": "HYPE"}]
    u = E.univers_negociable(paires, ecarts)
    assert sorted(u) == ["@107|HYPE", "@1155|xyz:NVDA"]            # deux noms d'un meme marche = une paire ; RARE ecartee
    assert abs(u["@1155|xyz:NVDA"] - (0.0007 + 11.3 / 2e4 + 0.0009 + 1.26 / 2e4)) < 1e-12


def test_le_gel_s_ecrit_une_seule_fois(tmp_path):
    premier = E.geler(tmp_path, regle={"L": 14, "seuil_pct_an": 12.0, "places": 4}, univers={"A|a": 0.001},
                      reference=("A|a",), premier_jour=20020)
    fichier = tmp_path / E.GEL
    avant = fichier.read_bytes()
    second = E.geler(tmp_path, regle={"L": 3, "seuil_pct_an": 8.0, "places": 1}, univers={"B|b": 0.002},
                     reference=("B|b",), premier_jour=20040)
    assert fichier.read_bytes() == avant and second == premier          # la deuxieme demande ne change RIEN
    assert premier["regle"] == {"L": 14, "seuil_pct_an": 12.0, "places": 4}
    assert premier["fenetre_intouchee"]["premier_jour"] == 20020 and premier["fenetre_intouchee"]["du"] == "2024-10-24"
    assert premier["empreinte"] and "ecrit une seule fois" in premier["note"]


def test_la_fenetre_jamais_regardee_attend_ses_donnees(tmp_path):
    gel = E.geler(tmp_path, regle={"L": 3, "seuil_pct_an": 8.0, "places": 1}, univers={"A|a": 0.001},
                  reference=("A|a",), premier_jour=20030)
    r = E.evaluer_gel(gel, {"A|a": _paire(30, 2e-5)})            # donnees jusqu'au jour 20029 : rien dans la fenetre
    assert r["etat"] == "EN_ATTENTE" and r["jours"] == 0
    court = E.evaluer_gel(gel, {"A|a": _paire(40, 2e-5)})        # 10 jours seulement : trop court pour juger
    assert court["etat"] == "EN_ATTENTE" and court["jours"] == 10


def test_la_fenetre_part_a_plat_et_paie_l_aller_retour_complet(tmp_path):
    f, cout, debut, duree = 2e-5, 0.002, 20030, 40
    gel = E.geler(tmp_path, regle={"L": 3, "seuil_pct_an": 8.0, "places": 1}, univers={"A|a": cout},
                  reference=("A|a",), premier_jour=debut)
    r = E.evaluer_gel(gel, {"A|a": _paire(30 + duree, f)})
    assert r["etat"] == "JUGE" and r["jours"] == duree
    # funding de 40 jours, entree ET sortie payees, capital de 2 unites
    assert abs(r["regle"]["couts_mesures"]["net_total_pct"] - 100 * (duree * 24 * f - 2 * cout) / 2) < 1e-3
    assert abs(r["regle"]["couts_doubles"]["net_total_pct"] - 100 * (duree * 24 * f - 4 * cout) / 2) < 1e-3
    assert r["verdict"] == "CONFIRME_SUR_FENETRE_JAMAIS_REGARDEE"


def test_la_fenetre_juge_la_regle_gelee_sans_la_rechoisir(tmp_path):
    # funding de 9 %/an : une regle a seuil 8 tiendrait la paire, la regle GELEE (seuil 20) ne tient rien
    f = 0.09 / 365 / 24
    gel = E.geler(tmp_path, regle={"L": 3, "seuil_pct_an": 20.0, "places": 1}, univers={"A|a": 0.001},
                  reference=("A|a",), premier_jour=20030)
    r = E.evaluer_gel(gel, {"A|a": _paire(70, f)})
    assert r["regle"]["couts_mesures"]["net_total_pct"] == 0 and r["regle"]["couts_mesures"]["paires_tenues_moyenne"] == 0
    assert r["reference"]["net_total_pct"] > 0                    # la reference, elle, tient la paire
    assert r["verdict"] == "NON_CONFIRME"


def test_la_fenetre_ignore_les_paires_hors_de_l_univers_gele(tmp_path):
    gel = E.geler(tmp_path, regle={"L": 3, "seuil_pct_an": 8.0, "places": 2}, univers={"A|a": 0.001},
                  reference=("A|a",), premier_jour=20030)
    r = E.evaluer_gel(gel, {"A|a": _paire(70, 2e-5), "INTRUS|x": _paire(70, 9e-5)})
    assert r["regle"]["couts_mesures"]["paires_tenues_moyenne"] == 1.0     # l'intrus, pourtant mieux paye, n'entre pas


def test_le_gel_garde_l_empreinte_du_code_qui_jugera(tmp_path):
    import hashlib
    gel = E.geler(tmp_path, regle={"L": 3, "seuil_pct_an": 8.0, "places": 1}, univers={"A|a": 0.001},
                  reference=("A|a",), premier_jour=20030)
    assert gel["code_sha256"] == hashlib.sha256(Path(E.__file__).read_bytes()).hexdigest()
    assert E.evaluer_gel(gel, {"A|a": _paire(70, 2e-5)})["code_identique_au_gel"] is True
    assert E.evaluer_gel({**gel, "code_sha256": "autre"}, {"A|a": _paire(70, 2e-5)})["code_identique_au_gel"] is False


def test_le_premier_jugement_de_la_fenetre_est_consigne_une_seule_fois(tmp_path):
    premier = E.consigner_premier_verdict(tmp_path, {"etat": "JUGE", "verdict": "NON_CONFIRME", "jours": 42})
    fichier = tmp_path / E.VERDICT_FENETRE
    avant = fichier.read_bytes()
    second = E.consigner_premier_verdict(tmp_path, {"etat": "JUGE", "verdict": "CONFIRME_SUR_FENETRE_JAMAIS_REGARDEE", "jours": 60})
    assert fichier.read_bytes() == avant and premier["verdict"] == "NON_CONFIRME" and second["verdict"] == "NON_CONFIRME"
    assert E.consigner_premier_verdict(tmp_path / "ailleurs", {"etat": "EN_ATTENTE", "jours": 0}) is None   # rien a consigner
    assert not (tmp_path / "ailleurs" / E.VERDICT_FENETRE).exists()


def test_un_jeton_recent_garde_son_journal_pour_la_fenetre_jamais_regardee():
    heures = np.arange(H0, H0 + 24 * 10)                         # 10 jours seulement : un jeton tout juste ouvert
    pc = pd.DataFrame({"EQNVDA_USDC": [100.0] * len(heures)}, index=heures)
    pp = pd.DataFrame({"xyz:NVDA": [100.0] * len(heures)}, index=heures)
    fp = pd.DataFrame({"xyz:NVDA": [1e-5] * len(heures)}, index=heures)
    ecarts = {"comptant": {"EQNVDA_USDC": {"paire": "@1155", "ecart_bps": 11.3, "profondeur_50bps_usd": 16430}}, "contrats": {}}
    paires = [{"comptant": "EQNVDA_USDC", "contrat": "xyz:NVDA"}]
    assert E.journaux_canoniques(pc, pp, fp, paires, ecarts)[0] == {}                     # etude historique : trop court
    recents, couts, _ = E.journaux_canoniques(pc, pp, fp, paires, ecarts, jours_min=1)
    assert list(recents) == ["@1155|xyz:NVDA"] and len(recents["@1155|xyz:NVDA"]) == 10
    assert list(recents) == list(E.univers_negociable(paires, ecarts))                    # memes noms que l'univers gele
