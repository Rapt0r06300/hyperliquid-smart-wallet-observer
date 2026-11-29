"""Facteurs de marche (PAPER, hors famille CopyVault) : causalite, couts exacts, verrou OOS, banc a verite connue."""
from __future__ import annotations

import numpy as np

from hl_observer.backtesting import facteurs_marche as F

J0 = 20_000


def _panel(n_jours=420, n_coins=40, seed=0, derive=None, bruit=0.03):
    rng = np.random.default_rng(seed)
    r = rng.normal(0.0, bruit, (n_jours, n_coins))
    if derive is not None:
        r = r + derive
    close = 100.0 * np.cumprod(1.0 + r, axis=0)
    volume = 5e6 * (1.0 + 0.1 * rng.random((n_jours, n_coins)))
    funding = np.zeros((n_jours, n_coins))
    return F.Panel(np.arange(J0, J0 + n_jours, dtype=np.int64), tuple(f"C{i:02d}" for i in range(n_coins)),
                   close, volume, funding, {})


def _tout(panel, protocole=None):
    protocole = protocole or F.Protocole()
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    r = F.rendements(panel)
    cellules = F.generer_cellules(protocole)
    nets = {c["id"]: F.simuler(panel, r, eligible, scores[c["signal"]], sens=c["sens"],
                               rebalancement=c["rebalancement"], protocole=protocole)["net"] for c in cellules}
    mesurables = panel.jours[eligible.sum(axis=1) >= 4 * protocole.par_jambe]
    coupes = F.decouper(mesurables, protocole)
    return eligible, scores, r, cellules, nets, coupes


def test_la_grille_est_petite_et_stable():
    cellules = F.generer_cellules()
    assert len(cellules) == len(F.SIGNAUX) * 2 * 2 == 56
    assert len({c["id"] for c in cellules}) == 56
    assert [c["id"] for c in cellules] == [c["id"] for c in F.generer_cellules()]
    assert F.Protocole().cout_cote == (4.5 + 8.0 + 1.0) / 1e4          # 27 bps l'aller-retour, prudent


def test_bougie_en_cours_refusee_et_derniere_reception_gardee():
    t = (J0 + 5) * F.JOUR_MS
    lignes = [
        {"coin": "AAA", "t_ms": t, "c": 10.0, "v": 100.0, "recv_ms": t + F.JOUR_MS + 5},
        {"coin": "AAA", "t_ms": t, "c": 11.0, "v": 100.0, "recv_ms": t + F.JOUR_MS + 9},      # reception plus recente
        {"coin": "AAA", "t_ms": t + F.JOUR_MS, "c": 99.0, "v": 1.0, "recv_ms": t + F.JOUR_MS + 60_000},  # en cours
        {"coin": "xyz:SOXL", "t_ms": t, "c": 5.0, "v": 1.0, "recv_ms": t + 2 * F.JOUR_MS},     # perp d'action
        {"coin": "AAA", "t_ms": t + 3_600_000, "c": 5.0, "v": 1.0, "recv_ms": t + 2 * F.JOUR_MS},  # pas une bougie 1 j
        {"coin": "AAA", "t_ms": t - F.JOUR_MS, "c": 9.0, "v": 50.0},                           # reception inconnue
    ]
    p = F.construire_panel(lignes)
    assert p.coins == ("AAA",) and p.jours.tolist() == [J0 + 5]
    assert p.close[0, 0] == 11.0 and p.volume_usd[0, 0] == 1100.0
    assert p.rejets["bougie_en_cours"] == 1 and p.rejets["espace_de_noms"] == 1 and p.rejets["hors_grille"] == 1
    assert p.rejets["sans_reception"] == 1 and p.rejets["doublon_remplace"] == 1
    assert np.isnan(p.funding).all()                                    # funding absent = non mesurable, jamais 0


def test_rien_ne_lit_le_futur():
    protocole = F.Protocole()
    a = _panel(seed=1)
    coupe = 300
    b = _panel(seed=1)
    rng = np.random.default_rng(99)
    b.close[coupe + 1:] *= rng.uniform(0.5, 1.5, b.close[coupe + 1:].shape)      # le futur change, pas le passe
    b.volume_usd[coupe + 1:] *= 3.0
    ea, eb = F.univers(a, protocole), F.univers(b, protocole)
    assert (ea[:coupe + 1] == eb[:coupe + 1]).all()
    sa, sb = F.signaux(a, ea), F.signaux(b, eb)
    for nom in F.SIGNAUX:
        np.testing.assert_array_equal(sa[nom][:coupe + 1], sb[nom][:coupe + 1])
    ra, rb = F.rendements(a), F.rendements(b)
    for c in F.generer_cellules(protocole)[:8]:
        na = F.simuler(a, ra, ea, sa[c["signal"]], sens=c["sens"], rebalancement=c["rebalancement"])["net"]
        nb = F.simuler(b, rb, eb, sb[c["signal"]], sens=c["sens"], rebalancement=c["rebalancement"])["net"]
        np.testing.assert_array_equal(na[:coupe + 1], nb[:coupe + 1])


def test_execution_jamais_dans_la_bougie_du_signal_et_cout_exact():
    protocole = F.Protocole()
    panel = _panel(seed=2)
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    r = F.rendements(panel)
    s = F.simuler(panel, r, eligible, scores["ret_7"], sens=1, rebalancement=1, protocole=protocole)
    premiere_decision = int(np.flatnonzero((eligible & np.isfinite(scores["ret_7"])).sum(axis=1) >= 20)[0])
    premier_net = int(np.flatnonzero(np.isfinite(s["net"]))[0])
    assert premier_net == premiere_decision + 2          # decision cloture d, execution cloture d+1, 1er gain jour d+2
    fini = np.isfinite(s["net"])
    assert abs(np.nansum(s["cout"]) - protocole.cout_cote * np.nansum(s["rotation"][:-1])) < 1e-12 or \
        abs(np.nansum(s["cout"]) - protocole.cout_cote * np.nansum(s["rotation"])) < 1e-12
    np.testing.assert_allclose(s["net"][fini], s["brut"][fini] - s["funding"][fini] - s["cout"][fini])
    assert s["rotation"][premier_net - 1 + 0] >= 0 and np.nanmax(s["rotation"]) <= 2.0 + 1e-12
    assert abs(s["rotation"][premiere_decision + 2] - 1.0) < 1e-12        # entree : 100 % du capital engage une fois


def test_le_funding_est_paye_par_le_long_et_son_absence_rend_le_jour_non_mesurable():
    protocole = F.Protocole()
    panel = _panel(seed=3)
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    r = F.rendements(panel)
    base = F.simuler(panel, r, eligible, scores["ret_30"], sens=1, rebalancement=7, protocole=protocole)
    cher = _panel(seed=3)
    cher.funding[:] = 0.001                                # tout le monde paie 10 bps/jour : neutre en dollars -> 0
    s = F.simuler(cher, r, F.univers(cher, protocole), scores["ret_30"], sens=1, rebalancement=7, protocole=protocole)
    fini = np.isfinite(base["net"]) & np.isfinite(s["net"])
    np.testing.assert_allclose(s["net"][fini], base["net"][fini], atol=1e-12)
    troue = _panel(seed=3)
    jour = int(np.flatnonzero(np.isfinite(base["net"]))[40])
    troue.funding[jour, :] = np.nan
    t = F.simuler(troue, r, eligible, scores["ret_30"], sens=1, rebalancement=7, protocole=protocole)
    assert np.isnan(t["net"][jour]) and np.isfinite(base["net"][jour])
    assert not F.univers(troue, protocole)[jour].any()     # et aucun coin n'est eligible ce jour-la


def test_le_verrou_borne_le_panel():
    panel = _panel(seed=4)
    borne = F.borner(panel, J0 + 199)
    assert borne.jours.max() == J0 + 199 and borne.close.shape[0] == 200 and borne.funding.shape[0] == 200
    assert np.array_equal(borne.close, panel.close[:200])


def test_une_tendance_plantee_designe_le_bon_sens_et_tient_hors_echantillon():
    derive = np.linspace(-0.008, 0.008, 40)               # chaque coin garde sa tendance : le passe predit l'avenir
    panel = _panel(n_jours=600, seed=5, derive=derive)
    _e, _s, _r, cellules, nets, coupes = _tout(panel)
    borne = {i: np.where(panel.jours <= coupes["fin_valid"], x, np.nan) for i, x in nets.items()}
    verdict = F.juger(borne, cellules, panel.jours, coupes)        # le juge ne voit RIEN apres la validation
    par_id = {r["id"]: r for r in verdict["resultats"]}
    elu = par_id[verdict["elu_oos"]]
    assert elu["sens"] == 1 and elu["signal"].startswith(("ret_", "resid_", "proche"))
    inverse = next(r for r in verdict["resultats"] if r["signal"] == "ret_60" and r["sens"] == -1
                   and r["rebalancement"] == 7)
    assert inverse["selection"]["moyenne_bps"] < 0 and not inverse["candidat"]
    oos = F.evaluer_oos(nets[elu["id"]], panel.jours, coupes)
    assert oos["prouve"] and oos["moyenne_bps"] > 0 and oos["n_jours"] >= 100


def test_un_avantage_plante_sur_un_seul_signal_devient_candidat():
    protocole = F.Protocole()
    base = _panel(n_jours=600, seed=8)
    rng = np.random.default_rng(8)
    choc = np.zeros_like(base.close)
    for t in range(1, choc.shape[0]):
        choc[t] = 0.8 * choc[t - 1] + rng.normal(0.0, 0.5, choc.shape[1])
    base.volume_usd[:] = 5e6 * np.exp(choc)
    surprise = F.signaux(base, F.univers(base, protocole))["volume_surprise"]
    z = (surprise - np.nanmean(surprise, axis=1, keepdims=True)) / np.nanstd(surprise, axis=1, keepdims=True)
    r = F.rendements(base)
    r[0] = 0.0
    r[2:] += 0.004 * np.nan_to_num(z[:-2])                # la surprise du jour t paie au jour t + 2 (apres l'execution)
    base.close[:] = 100.0 * np.cumprod(1.0 + r, axis=0)
    eligible, scores, rr, cellules, nets, coupes = _tout(base)
    sans = F.juger(nets, cellules, base.jours, coupes)
    assert sans["candidats"] == []                        # sans placebo, jamais de candidat
    nul = F.placebo_max(base, rr, eligible, scores, cellules, coupes, tirages=20)
    verdict = F.juger(nets, cellules, base.jours, coupes, placebo=nul)
    par_id = {x["id"]: x for x in verdict["resultats"]}
    plantee = next(x for x in verdict["resultats"] if x["signal"] == "volume_surprise" and x["sens"] == 1
                   and x["rebalancement"] == 1)
    assert plantee["candidat"] and plantee["dsr"] >= 0.95 and plantee["p_max_placebo"] <= 0.05
    assert plantee["selection"]["sharpe_jour"] > 3 * nul.max()      # tres au-dessus du meilleur hasard
    for i in verdict["candidats"]:                         # aucun miroir, aucun perdant parmi les candidats
        assert par_id[i]["train"]["moyenne_bps"] > 0 and par_id[i]["valid"]["moyenne_bps"] > 0
        assert not (par_id[i]["signal"] == "volume_surprise" and par_id[i]["sens"] == -1)
    assert par_id[verdict["elu_oos"]]["signal"] == "volume_surprise"


def test_un_score_identique_pour_tous_ne_forme_aucun_portefeuille():
    panel = _panel(seed=9)
    protocole = F.Protocole()
    eligible = F.univers(panel, protocole)
    plat = np.ones_like(panel.close)
    s = F.simuler(panel, F.rendements(panel), eligible, plat, sens=1, rebalancement=1, protocole=protocole)
    assert np.isnan(s["net"]).all()


def test_un_marche_sans_avantage_ne_donne_aucun_candidat():
    for seed in (11, 12, 13):
        panel = _panel(n_jours=600, seed=seed)
        eligible, scores, rr, cellules, nets, coupes = _tout(panel)
        nul = F.placebo_max(panel, rr, eligible, scores, cellules, coupes, tirages=20)
        verdict = F.juger(nets, cellules, panel.jours, coupes, placebo=nul)
        assert verdict["candidats"] == []
        assert verdict["n_essais"] == 56 and set(verdict["pbo"]) == {"1", "7"}


def test_un_signal_melange_entre_coins_ne_gagne_rien():
    derive = np.linspace(-0.008, 0.008, 40)
    panel = _panel(n_jours=600, seed=6, derive=derive)
    protocole = F.Protocole()
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    r = F.rendements(panel)
    rng = np.random.default_rng(7)
    melange = np.array([rng.permutation(ligne) for ligne in scores["ret_60"]])   # le lien coin <-> score est casse
    vrai = F.simuler(panel, r, eligible, scores["ret_60"], sens=1, rebalancement=7)["net"]
    faux = F.simuler(panel, r, eligible, melange, sens=1, rebalancement=7)["net"]
    assert np.nanmean(vrai) > 0.003                      # le vrai signal gagne plus de 30 bps par jour
    assert np.nanmean(faux) < 0.001                      # melange : rien a gagner, les couts restent


def test_le_funding_compact_egale_la_fonction_de_reference():
    from hl_observer.backtesting.portage_couvert import funding_journalier

    rng = np.random.default_rng(21)
    lignes = []
    for coin in ("BTC", "ETH", "SOL"):
        for h in rng.choice(24 * 40, 600, replace=False):
            lignes.append((coin, int((J0 * 24 + h) * 3_600_000 + rng.integers(0, 1000)), float(rng.normal(0, 1e-5))))
    lignes += lignes[:50]                                   # heures relues : comptees une seule fois
    lignes.append(("BTC", 0, 1.0))
    lignes.append(("ETH", J0 * F.JOUR_MS, float("nan")))
    ref = funding_journalier(lignes)
    par_coin = {}
    for coin, ts, taux in lignes:
        par_coin.setdefault(coin, ([], []))
        par_coin[coin][0].append(ts)
        par_coin[coin][1].append(taux)
    compact = F.funding_par_jour({c: (np.array(a), np.array(b)) for c, (a, b) in par_coin.items()})
    assert compact["jour0"] == ref["jour0"] and compact["coins"] == ref["coins"]
    np.testing.assert_allclose(compact["somme"], ref["somme"], atol=1e-15)
    np.testing.assert_array_equal(compact["heures"], ref["heures"])


# --------------------------------------------------------------------------- vague 2 : modeles

from hl_observer.backtesting import facteurs_marche_modeles as M  # noqa: E402


def test_les_modeles_ne_lisent_jamais_le_futur():
    protocole = F.Protocole()
    a, b = _panel(seed=31), _panel(seed=31)
    coupe = 330
    rng = np.random.default_rng(5)
    b.close[coupe + 1:] *= rng.uniform(0.5, 1.5, b.close[coupe + 1:].shape)
    ea, eb = F.univers(a, protocole), F.univers(b, protocole)
    ma, mb = M.scores_modeles(a, ea, F.signaux(a, ea)), M.scores_modeles(b, eb, F.signaux(b, eb))
    for nom in M.MODELES:
        np.testing.assert_array_equal(ma[nom][:coupe + 1], mb[nom][:coupe + 1])
        assert np.isfinite(ma[nom][coupe]).sum() >= 20          # et le modele produit bien des scores


def test_la_ridge_retrouve_un_avantage_plante_sur_un_signal():
    protocole = F.Protocole()
    base = _panel(n_jours=700, seed=32)
    rng = np.random.default_rng(32)
    choc = np.zeros_like(base.close)
    for t in range(1, choc.shape[0]):
        choc[t] = 0.8 * choc[t - 1] + rng.normal(0.0, 0.5, choc.shape[1])
    base.volume_usd[:] = 5e6 * np.exp(choc)
    surprise = F.signaux(base, F.univers(base, protocole))["volume_surprise"]
    z = np.nan_to_num((surprise - np.nanmean(surprise, axis=1, keepdims=True))
                      / np.nanstd(surprise, axis=1, keepdims=True))
    r = F.rendements(base)
    r[0] = 0.0
    r[2:] += 0.004 * z[:-2]
    base.close[:] = 100.0 * np.cumprod(1.0 + r, axis=0)
    eligible = F.univers(base, protocole)
    scores = F.signaux(base, eligible)
    prediction = M.score_ridge(base, eligible, scores, horizon=1)
    net = F.simuler(base, F.rendements(base), eligible, prediction, sens=1, rebalancement=1, protocole=protocole)["net"]
    assert np.nanmean(net) > 0.003 and np.isfinite(net).sum() > 250


def test_l_arbitrage_statistique_retrouve_un_retour_a_la_moyenne_plante():
    rng = np.random.default_rng(33)
    n_j, n_c = 500, 40
    marche = rng.normal(0.0, 0.02, n_j)
    ecart = np.zeros((n_j, n_c))
    for t in range(1, n_j):
        ecart[t] = 0.8 * ecart[t - 1] + rng.normal(0.0, 0.02, n_c)          # chaque coin s'ecarte puis revient
    prix = 100.0 * np.exp(np.cumsum(marche)[:, None] + ecart)
    panel = F.Panel(np.arange(J0, J0 + n_j, dtype=np.int64), tuple(f"C{i:02d}" for i in range(n_c)), prix,
                    np.full((n_j, n_c), 5e6), np.zeros((n_j, n_c)), {})
    eligible = F.univers(panel)
    score = M.score_acp_ou(panel, eligible)
    net = F.simuler(panel, F.rendements(panel), eligible, score, sens=1, rebalancement=1)["net"]
    inverse = F.simuler(panel, F.rendements(panel), eligible, score, sens=-1, rebalancement=1)["net"]
    assert np.nanmean(net) > 0.001 and np.nanmean(inverse) < 0


# --------------------------------------------------------------------------- vague 3 : predictibilite (rang IC)

def test_l_ic_ne_lit_que_le_futur_declare():
    protocole = F.Protocole()
    a, b = _panel(seed=41), _panel(seed=41)
    coupe = 300
    b.close[coupe + 1:] *= np.random.default_rng(1).uniform(0.5, 1.5, b.close[coupe + 1:].shape)
    ea, eb = F.univers(a, protocole), F.univers(b, protocole)
    for h in F.HORIZONS_IC:
        ia = F.ic_journalier(a, ea, F.signaux(a, ea)["ret_7"], horizon=h)
        ib = F.ic_journalier(b, eb, F.signaux(b, eb)["ret_7"], horizon=h)
        np.testing.assert_array_equal(ia[:coupe - h], ib[:coupe - h])     # l'IC du jour t lit jusqu'a t + 1 + h
        assert np.isnan(ia[-(h + 1):]).all()                              # et n'existe pas tant que ce futur manque


def test_une_relation_plantee_est_declaree_predictive_avec_le_bon_signe():
    protocole = F.Protocole()
    base = _panel(n_jours=600, seed=42)
    rng = np.random.default_rng(42)
    choc = np.zeros_like(base.close)
    for t in range(1, choc.shape[0]):
        choc[t] = 0.8 * choc[t - 1] + rng.normal(0.0, 0.5, choc.shape[1])
    base.volume_usd[:] = 5e6 * np.exp(choc)
    surprise = F.signaux(base, F.univers(base, protocole))["volume_surprise"]
    z = np.nan_to_num((surprise - np.nanmean(surprise, axis=1, keepdims=True))
                      / np.nanstd(surprise, axis=1, keepdims=True))
    r = F.rendements(base)
    r[0] = 0.0
    r[2:] -= 0.002 * z[:-2]                                   # une forte surprise ANNONCE une baisse (signe negatif)
    base.close[:] = 100.0 * np.cumprod(1.0 + r, axis=0)
    eligible = F.univers(base, protocole)
    scores = F.signaux(base, eligible)
    cellules = [c for c in F.generer_cellules_ic(protocole) if c["signal"] in ("volume_surprise", "vol_30", "carry_7")]
    coupes = F.decouper(base.jours[eligible.sum(axis=1) >= 20], protocole)
    ics = {c["id"]: F.ic_journalier(base, eligible, scores[c["signal"]], horizon=c["horizon"]) for c in cellules}
    nul = F.placebo_ic_max(base, eligible, scores, cellules, coupes, protocole, tirages=20)
    v = F.juger_ic(ics, cellules, base.jours, coupes, protocole, placebo=nul)
    par = {(x["signal"], x["horizon"]): x for x in v["resultats"]}
    plantee = par[("volume_surprise", 1)]
    assert plantee["predictif"] and plantee["ic_moyen"] < 0 and plantee["t"] < -4
    assert not par[("vol_30", 1)]["predictif"] and not par[("vol_30", 7)]["predictif"]
    assert F.juger_ic(ics, cellules, base.jours, coupes, protocole)["predictifs"] == []      # sans placebo : rien


def test_aucune_predictibilite_dans_un_marche_sans_avantage():
    protocole = F.Protocole()
    for seed in (51, 52):
        panel = _panel(n_jours=600, seed=seed)
        eligible = F.univers(panel, protocole)
        scores = F.signaux(panel, eligible)
        cellules = [c for c in F.generer_cellules_ic(protocole) if c["signal"] in ("ret_7", "ret_30", "vol_30", "max_30")]
        coupes = F.decouper(panel.jours[eligible.sum(axis=1) >= 20], protocole)
        ics = {c["id"]: F.ic_journalier(panel, eligible, scores[c["signal"]], horizon=c["horizon"]) for c in cellules}
        nul = F.placebo_ic_max(panel, eligible, scores, cellules, coupes, protocole, tirages=20)
        assert F.juger_ic(ics, cellules, panel.jours, coupes, protocole, placebo=nul)["predictifs"] == []


# --------------------------------------------------------------------------- vague 4 : portefeuille a tampon

def test_le_tampon_reduit_la_rotation_sans_changer_le_cas_par_defaut():
    protocole = F.Protocole()
    panel = _panel(n_jours=500, seed=61, derive=np.linspace(-0.004, 0.004, 40))
    eligible = F.univers(panel, protocole)
    score = F.signaux(panel, eligible)["ret_7"]
    r = F.rendements(panel)
    sans = F.simuler(panel, r, eligible, score, sens=1, rebalancement=1, protocole=protocole)
    avec = F.simuler(panel, r, eligible, score, sens=1, rebalancement=1, protocole=protocole, tampon=15)
    egal = F.simuler(panel, r, eligible, score, sens=1, rebalancement=1, protocole=protocole, tampon=5)
    np.testing.assert_array_equal(sans["net"], egal["net"])              # tampon = 5 : la regle d'origine, a l'identique
    assert np.nanmean(avec["rotation"]) < 0.6 * np.nanmean(sans["rotation"])
    assert np.isfinite(avec["net"]).sum() == np.isfinite(sans["net"]).sum()
    fini = np.isfinite(avec["net"])
    np.testing.assert_allclose(avec["net"][fini], avec["brut"][fini] - avec["funding"][fini] - avec["cout"][fini])
    # toujours 5 longs et 5 courts distincts, jamais le meme coin des deux cotes (verifie par la rotation maximale)
    assert np.nanmax(avec["rotation"]) <= 2.0 + 1e-12


def test_l_equilibrage_en_beta_reduit_l_exposition_au_marche_sans_lire_le_futur():
    protocole = F.Protocole()
    rng = np.random.default_rng(71)
    n_j, n_c = 500, 40
    sensibilite = np.linspace(0.4, 2.0, n_c)                      # chaque coin suit le marche plus ou moins fort
    marche = rng.normal(0.0005, 0.02, n_j)
    r = marche[:, None] * sensibilite + rng.normal(0.0, 0.01, (n_j, n_c))
    panel = F.Panel(np.arange(J0, J0 + n_j, dtype=np.int64), tuple(f"C{i:02d}" for i in range(n_c)),
                    100.0 * np.cumprod(1.0 + r, axis=0), np.full((n_j, n_c), 5e6), np.zeros((n_j, n_c)), {})
    eligible = F.univers(panel, protocole)
    beta = F.beta_marche(panel, eligible)
    assert abs(np.nanmedian(beta[-1]) - 1.0) < 0.15 and np.nanmax(beta[-1]) > 1.5 > 0.7 > np.nanmin(beta[-1])
    score = F.signaux(panel, eligible)["vol_30"]                  # la volatilite classe ici les coins par beta
    rr = F.rendements(panel)
    brut = F.simuler(panel, rr, eligible, score, sens=-1, rebalancement=7, protocole=protocole)["brut"]
    neutre = F.simuler(panel, rr, eligible, score, sens=-1, rebalancement=7, protocole=protocole, beta=beta)["brut"]
    ok = np.isfinite(brut) & np.isfinite(neutre)
    pente = np.polyfit(marche[ok], brut[ok], 1)[0]                # sensibilite du portefeuille au marche
    pente_neutre = np.polyfit(marche[ok], neutre[ok], 1)[0]
    assert pente < -0.5                                           # long faible / court fort = pari contre le marche
    assert abs(pente_neutre) < 0.5 * abs(pente)                   # 7 longs / 3 courts : exposition divisee par deux au moins
    futur = F.Panel(panel.jours, panel.coins, panel.close.copy(), panel.volume_usd, panel.funding, {})
    futur.close[401:] *= rng.uniform(0.5, 1.5, futur.close[401:].shape)
    np.testing.assert_array_equal(F.beta_marche(futur, F.univers(futur, protocole))[:401], beta[:401])


def test_le_composite_calme_et_fort_est_causal_et_ne_note_que_les_coins_connus():
    protocole = F.Protocole()
    a, b = _panel(seed=81), _panel(seed=81)
    b.close[331:] *= np.random.default_rng(2).uniform(0.5, 1.5, b.close[331:].shape)
    ea, eb = F.univers(a, protocole), F.univers(b, protocole)
    sa, sb = F.signaux(a, ea), F.signaux(b, eb)
    ca, cb = M.score_calme_et_fort(ea, sa), M.score_calme_et_fort(eb, sb)
    np.testing.assert_array_equal(ca[:331], cb[:331])
    assert np.isnan(ca[~ea]).all() and np.isfinite(ca[330]).sum() >= 20
    jour = ca[330]
    calme_et_haut = np.nanargmax(jour)
    assert sa["vol_30"][330, calme_et_haut] <= np.nanmedian(sa["vol_30"][330])       # le mieux note est plutot calme


def test_le_cout_par_coin_remplace_le_cout_uniforme_exactement():
    protocole = F.Protocole()
    panel = _panel(seed=91)
    eligible = F.univers(panel, protocole)
    score = F.signaux(panel, eligible)["ret_7"]
    r = F.rendements(panel)
    uniforme = F.simuler(panel, r, eligible, score, sens=1, rebalancement=1, protocole=protocole)
    meme = F.simuler(panel, r, eligible, score, sens=1, rebalancement=1, protocole=protocole,
                     cout_par_coin=np.full(len(panel.coins), protocole.cout_cote))
    np.testing.assert_allclose(meme["net"], uniforme["net"], atol=1e-15, equal_nan=True)   # meme cout partout = identique
    moitie = F.simuler(panel, r, eligible, score, sens=1, rebalancement=1, protocole=protocole,
                       cout_par_coin=np.full(len(panel.coins), protocole.cout_cote / 2))
    fini = np.isfinite(uniforme["net"])
    np.testing.assert_allclose(moitie["cout"][fini], uniforme["cout"][fini] / 2, atol=1e-15)
    np.testing.assert_allclose(moitie["brut"][fini], uniforme["brut"][fini])                # le brut ne change pas
    gratuit = np.zeros(len(panel.coins))
    gratuit[:20] = protocole.cout_cote                                                      # la moitie des coins coute
    mixte = F.simuler(panel, r, eligible, score, sens=1, rebalancement=1, protocole=protocole, cout_par_coin=gratuit)
    assert 0 < np.nansum(mixte["cout"]) < np.nansum(uniforme["cout"])


def test_le_portefeuille_large_porte_la_meme_information_avec_moins_de_bruit():
    protocole = F.Protocole()
    derive = np.linspace(-0.003, 0.003, 40)
    panel = _panel(n_jours=600, seed=101, derive=derive)
    eligible = F.univers(panel, protocole)
    score = F.signaux(panel, eligible)["ret_60"]
    r = F.rendements(panel)
    dix = F.simuler(panel, r, eligible, score, sens=1, rebalancement=7, protocole=protocole)
    large = F.simuler(panel, r, eligible, score, sens=1, rebalancement=7, protocole=protocole, large=True)
    inverse = F.simuler(panel, r, eligible, score, sens=-1, rebalancement=7, protocole=protocole, large=True)

    def sharpe(x):
        x = x[np.isfinite(x)]
        return x.mean() / x.std(ddof=1)

    assert sharpe(large["net"]) > 1.1 * sharpe(dix["net"]) > 0            # meme signal, meilleur rapport gain / bruit
    assert np.nanstd(large["net"]) < 0.7 * np.nanstd(dix["net"])            # et un bruit nettement plus faible
    assert sharpe(inverse["net"]) < 0
    premier = int(np.flatnonzero(np.nan_to_num(large["rotation"]) > 0)[0])      # premiere vraie transaction
    assert abs(large["rotation"][premier] - 1.0) < 1e-12                   # exposition brute 1 des l'entree
    assert np.nanmax(large["rotation"]) <= 2.0 + 1e-12
    fini = np.isfinite(large["net"])
    np.testing.assert_allclose(large["net"][fini], large["brut"][fini] - large["funding"][fini] - large["cout"][fini])
    # neutre en dollars : un rendement identique pour tous les coins ne rapporte rien
    plat = F.Panel(panel.jours, panel.coins, 100.0 * np.cumprod(np.full_like(panel.close, 1.01), axis=0),
                   panel.volume_usd, panel.funding, {})
    neutre = F.simuler(plat, F.rendements(plat), eligible, score, sens=1, rebalancement=7, protocole=protocole, large=True)
    assert np.nanmax(np.abs(neutre["brut"])) < 1e-12


def test_le_portefeuille_large_neutre_ne_depend_plus_du_marche():
    protocole = F.Protocole()
    rng = np.random.default_rng(111)
    n_j, n_c = 500, 40
    sensibilite = np.linspace(0.4, 2.0, n_c)
    marche = rng.normal(0.0005, 0.02, n_j)
    r = marche[:, None] * sensibilite + rng.normal(0.0, 0.01, (n_j, n_c))
    panel = F.Panel(np.arange(J0, J0 + n_j, dtype=np.int64), tuple(f"C{i:02d}" for i in range(n_c)),
                    100.0 * np.cumprod(1.0 + r, axis=0), np.full((n_j, n_c), 5e6), np.zeros((n_j, n_c)), {})
    eligible = F.univers(panel, protocole)
    beta = F.beta_marche(panel, eligible)
    score = F.signaux(panel, eligible)["vol_30"]
    rr = F.rendements(panel)
    large = F.simuler(panel, rr, eligible, score, sens=-1, rebalancement=7, protocole=protocole, large=True)["brut"]
    neutre = F.simuler(panel, rr, eligible, score, sens=-1, rebalancement=7, protocole=protocole, large=True,
                       beta=beta)
    ok = np.isfinite(large) & np.isfinite(neutre["brut"])
    pente = np.polyfit(marche[ok], large[ok], 1)[0]
    pente_neutre = np.polyfit(marche[ok], neutre["brut"][ok], 1)[0]
    assert pente < -0.2 and abs(pente_neutre) < 0.25 * abs(pente)      # l'exposition au marche est retiree
    premier = int(np.flatnonzero(np.nan_to_num(neutre["rotation"]) > 0)[0])
    assert abs(neutre["rotation"][premier] - 1.0) < 1e-9               # exposition brute 1


def test_le_panier_ne_retient_que_les_cellules_positives_sur_les_deux_periodes():
    jours = np.arange(J0, J0 + 400, dtype=np.int64)
    coupes = {"debut": J0, "fin_train": J0 + 199, "fin_valid": J0 + 299, "fin": J0 + 399}
    rng = np.random.default_rng(121)
    bruit = lambda m: m + rng.normal(0.0, 0.001, 400)                     # noqa: E731
    nets = {"a": bruit(0.002), "b": bruit(0.001), "c": bruit(-0.002),
            "d": np.where(jours <= J0 + 199, 0.002, -0.002) + rng.normal(0.0, 0.0005, 400)}    # gagne puis perd
    cellules = [{"id": k} for k in nets]
    serie, retenus = F.panier(nets, cellules, jours, coupes)
    assert retenus == ["a", "b"]
    np.testing.assert_allclose(serie, (nets["a"] + nets["b"]) / 2)
    assert F.sharpe_de_selection(serie, jours, coupes) > F.sharpe_de_selection(nets["b"], jours, coupes)
    vide, aucun = F.panier({"c": nets["c"]}, [{"id": "c"}], jours, coupes)
    assert aucun == [] and np.isnan(vide).all() and F.sharpe_de_selection(vide, jours, coupes) == float("-inf")


def test_le_placebo_du_panier_rejoue_toute_la_procedure():
    protocole = F.Protocole()
    panel = _panel(n_jours=500, seed=122)
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    cellules = [c for c in F.generer_cellules(protocole) if c["signal"] in ("ret_7", "vol_30")]
    coupes = F.decouper(panel.jours[eligible.sum(axis=1) >= 20], protocole)
    nul = F.placebo_panier(panel, F.rendements(panel), eligible, scores, cellules, coupes, protocole, tirages=4)
    assert nul.shape == (4,) and np.all((nul == float("-inf")) | np.isfinite(nul))


def test_la_comptabilite_generique_egale_celle_du_simulateur():
    """Les memes poids, donnes de l'exterieur, doivent rendre exactement les memes jours et les memes gains."""
    protocole = F.Protocole()
    panel = _panel(seed=131)
    eligible = F.univers(panel, protocole)
    score = F.signaux(panel, eligible)["ret_7"]
    r = F.rendements(panel)
    reference = F.simuler(panel, r, eligible, score, sens=1, rebalancement=7, protocole=protocole, large=True)
    cibles = np.full(panel.close.shape, np.nan)
    for d in range(panel.close.shape[0]):
        if int(panel.jours[d]) % 7:
            continue
        ligne = np.zeros(panel.close.shape[1])
        idx = np.flatnonzero(eligible[d] & np.isfinite(score[d]))
        if idx.size >= 20 and np.ptp(score[d, idx]) > 0:
            ordre = idx[np.argsort(-score[d, idx], kind="stable")]
            centre = (idx.size - 1) / 2.0 - np.arange(idx.size)
            ligne[ordre] = centre / np.abs(centre).sum()
        cibles[d] = ligne
    generique = F.simuler_poids(panel, r, cibles, protocole=protocole)
    fini = np.isfinite(reference["net"])
    np.testing.assert_allclose(generique["net"][fini], reference["net"][fini], atol=1e-14)
    assert np.isfinite(generique["net"]).sum() == fini.sum()


def test_le_suivi_de_tendance_suit_le_sens_passe_sans_lire_le_futur():
    protocole = F.Protocole()
    a, b = _panel(n_jours=400, seed=132), _panel(n_jours=400, seed=132)
    b.close[301:] *= np.random.default_rng(3).uniform(0.5, 1.5, b.close[301:].shape)
    ea, eb = F.univers(a, protocole), F.univers(b, protocole)
    ca = F.cibles_tendance(a, ea, lookback=30, long_seulement=False)
    cb = F.cibles_tendance(b, eb, lookback=30, long_seulement=False)
    np.testing.assert_array_equal(ca[:301], cb[:301])
    decision = int(np.flatnonzero(np.isfinite(ca).all(axis=1) & (np.abs(ca).sum(axis=1) > 0))[-1])
    tenus = np.flatnonzero(ca[decision] != 0)
    assert tenus.size <= 10 and abs(np.abs(ca[decision]).sum() - tenus.size / 10) < 1e-12
    passe = a.close[decision, tenus] / a.close[decision - 30, tenus] - 1.0
    assert (np.sign(ca[decision, tenus]) == np.sign(passe)).all()
    longs = F.cibles_tendance(a, ea, lookback=30, long_seulement=True)
    assert np.nanmin(longs) >= 0.0


def test_le_panel_accepte_une_grille_de_quatre_heures():
    pas, jour = 4 * 3_600_000, 86_400_000
    t0 = 20_000 * jour
    bougies = [{"coin": "AAA", "t_ms": t0 + k * pas, "c": 100.0 + k, "v": 10.0, "recv_ms": t0 + (k + 1) * pas} for k in range(12)]
    bougies.append({"coin": "AAA", "t_ms": t0 + 12 * pas, "c": 999.0, "v": 1.0, "recv_ms": t0 + 12 * pas + 5})   # encore en cours
    bougies.append({"coin": "AAA", "t_ms": t0 + 3_600_000, "c": 5.0, "v": 1.0, "recv_ms": t0 + jour})            # hors grille 4 h
    funding = {"jour0": 20_000, "coins": ["AAA"], "somme": np.array([[0.0006, 0.0012]]), "heures": np.array([[24.0, 10.0]])}
    panel = F.construire_panel(bougies, funding, pas_ms=pas)
    assert panel.jours.tolist() == [20_000 * 6 + k for k in range(12)]
    assert panel.rejets["bougie_en_cours"] == 1 and panel.rejets["hors_grille"] == 1
    np.testing.assert_allclose(panel.close[:, 0], [100.0 + k for k in range(12)])
    np.testing.assert_allclose(panel.funding[:6, 0], 0.0001)             # somme du jour partagee entre ses 6 barres
    assert np.isnan(panel.funding[6:, 0]).all()                          # 10 heures de funding : jour non mesurable


def test_les_essais_effectifs_ne_comptent_pas_deux_fois_les_cellules_liees():
    rng = np.random.default_rng(7)
    base = rng.normal(0, 0.01, (600, 3))
    nets = {"a": base[:, 0], "a_miroir": -base[:, 0], "a_copie": base[:, 0] * 2.0,          # un seul essai en realite
            "b": base[:, 1], "c": base[:, 2], "vide": np.full(600, np.nan)}
    e = F.essais_effectifs(nets, np.ones(600, dtype=bool))
    assert e["essais"] == 5 and e["jours"] == 600
    assert 2.9 < e["essais_effectifs"] < 3.4
    assert F.sharpe_max_attendu(72, 820) > F.sharpe_max_attendu(10, 820) > F.sharpe_max_attendu(2, 820) > 0
    assert F.sharpe_max_attendu(72, 205) > F.sharpe_max_attendu(72, 820)                    # moins de jours : barre plus haute
