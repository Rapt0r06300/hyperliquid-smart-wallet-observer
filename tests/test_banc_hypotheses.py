"""Banc des hypothèses (4/12/2026) : le cœur pur. Demande de Florent : « quand je lance le labo il ne doit jamais
s'arrêter, toujours s'auto améliorer avec l'aide de l'IA, re tester des stratégies, apprendre, comprendre » et « tout
doit être noté ». Ces tests gardent ce qui rend une mesure HONNÊTE : rien du futur, vrais prix acheteur/vendeur, vrais
frais, une position à la fois, correction pour TOUS les essais du banc, et une preuve qui ne vient que des jours d'après.
"""
from __future__ import annotations

import math
import statistics

import numpy as np

from hl_observer.research import banc_hypotheses as B


def _serie(n: int = 3000, *, prix=None, ecart: float = 0.02, achat=None, vente=None, gros=None, coin: str = "AAA",
           trous: tuple[int, ...] = ()) -> B.Serie:
    minutes = np.arange(n, dtype=np.int64) + 1_000_000
    mid = np.full(n, 100.0) if prix is None else np.asarray(prix, dtype=float)
    bid, ask = mid - ecart / 2, mid + ecart / 2
    garder = np.ones(n, dtype=bool)
    garder[list(trous)] = False
    return B.Serie.depuis(coin, minutes[garder], bid[garder], ask[garder], minutes,
                          np.zeros(n) if achat is None else np.asarray(achat, float),
                          np.zeros(n) if vente is None else np.asarray(vente, float),
                          np.zeros(n) if gros is None else np.asarray(gros, float))


def _h(**kw) -> B.Hypothese:
    base = {"univers": "crypto", "declencheur": "mouvement", "seuil": 25.0, "fenetre_min": 5, "sens": "suivre",
            "duree_min": 15, "filtre": "aucun"}
    return B.Hypothese(**{**base, **kw})


def test_la_grammaire_compte_ses_hypotheses_uniques_qui_se_relisent() -> None:
    toutes = B.toutes_les_hypotheses()
    assert len(toutes) == 3600 and len({h.ident for h in toutes}) == 3600, (
        "1 440 d'origine + 1 080 lentes (4/12/2026) + 1 080 lentes sur les frais réduits (9/12/2026), moins les 600 "
        "jumelles « prime / funding » à 30 min (10/12/2026 : même essai que leur version à 5 min), plus les 600 du "
        "« mouvement propre » (11/12/2026)")
    h = toutes[777]
    assert B.Hypothese.depuis(h.en_dict()) == h
    assert B.Hypothese.depuis({**h.en_dict(), "seuil": 999}) is None, "hors grammaire : refusée"
    assert "suivre" in _h().en_clair() or "dans le sens" in _h().en_clair()


def test_un_mouvement_declenche_une_entree_a_la_minute_suivante_et_une_sortie_aux_vrais_prix() -> None:
    prix = np.full(3000, 100.0)
    prix[2000:] = 100.5                                       # +50 pb d'un coup a la minute 2000
    prix[2016:] = 100.7                                       # +19,9 pb ensuite : sous le seuil, pas de second trade
    s = _serie(prix=prix)
    trades = B.trades_de(_h(), s, frais_pb=4.5)
    assert len(trades) == 1
    t = trades[0]
    assert t.minute == 1_000_000 + 2000 and t.sens == 1
    entree, sortie = 100.5 + 0.01, 100.7 - 0.01               # achat au vendeur de la minute 2001, revente a l'acheteur de 2016
    assert abs(t.net_pb - ((sortie / entree - 1) * 1e4 - 9.0)) < 1e-9


def test_rien_du_futur_ne_change_les_decisions() -> None:
    prix = np.full(3000, 100.0)
    prix[2000:] = 100.5
    a = B.trades_de(_h(duree_min=60), _serie(prix=prix), frais_pb=4.5)
    futur = prix.copy()
    futur[2002:2050] = 90.0                                   # apres la decision : ne doit changer que le resultat
    b = B.trades_de(_h(duree_min=60), _serie(prix=futur), frais_pb=4.5)
    assert [t.minute for t in a] == [t.minute for t in b]


def test_contrer_prend_le_sens_oppose_et_un_prix_plat_perd_ecart_et_frais() -> None:
    prix = np.full(3000, 100.0)
    prix[2000:] = 100.5
    t = B.trades_de(_h(sens="contrer"), _serie(prix=prix), frais_pb=4.5)[0]
    assert t.sens == -1
    attendu = ((100.5 - 0.01) - (100.5 + 0.01)) / (100.5 - 0.01) * 1e4 - 9.0
    assert abs(t.net_pb - attendu) < 1e-9


def test_une_seule_position_a_la_fois_par_marche() -> None:
    prix = 100.0 * np.cumprod(np.full(3000, 1.001))           # +10 pb chaque minute : le declencheur est toujours vrai
    trades = B.trades_de(_h(seuil=10.0), _serie(prix=prix), frais_pb=4.5)
    ecarts = np.diff([t.minute for t in trades])
    assert len(trades) > 10 and ecarts.min() >= 15 + 1


def test_pas_de_cotation_pour_entrer_pas_de_trade() -> None:
    prix = np.full(3000, 100.0)
    prix[2000:] = 100.5
    trades = B.trades_de(_h(), _serie(prix=prix, trous=(2001,)), frais_pb=4.5)
    # la decision de 2000 ne peut pas entrer (aucune cotation en 2001) ; a 2001 il n'y a pas de barre pour decider ;
    # a 2002 le signal tient encore (+50 pb sur 5 min) : celle-la entre en 2003
    assert [t.minute - 1_000_000 for t in trades] == [2002]


def test_desequilibre_et_grosse_transaction_lisent_le_flux_jusqu_a_t_seulement() -> None:
    achat, vente = np.full(3000, 1000.0), np.full(3000, 1000.0)
    achat[1996:2001] = 9000.0                                  # minutes 1996..2000 : les acheteurs dominent
    s = _serie(achat=achat, vente=vente)
    t = B.trades_de(_h(declencheur="desequilibre", seuil=0.5), s, frais_pb=4.5)
    # fenetre (t-5, t] : a 1996 les acheteurs font 13 000 contre 5 000 (0,44), a 1997 21 000 contre 5 000 (0,62)
    assert (t[0].minute - 1_000_000, t[0].sens) == (1997, 1)
    gros = np.full(3000, 100.0)
    gros[2500] = 5000.0
    vendeurs = np.full(3000, 1000.0)
    vendeurs[2500] = 6000.0                                    # la grosse transaction est une vente : on suit en vendant
    t2 = B.trades_de(_h(declencheur="grosse_transaction", seuil=20.0),
                     _serie(gros=gros, achat=np.full(3000, 1000.0), vente=vendeurs), frais_pb=4.5)
    assert [(x.minute - 1_000_000, x.sens) for x in t2] == [(2500, -1)]


def test_la_correction_se_durcit_avec_le_nombre_d_hypotheses_mesurees() -> None:
    rng = np.random.default_rng(3)
    trades = [B.Trade(f"C{i % 20:02d}",1_000_000 + i * 1440, 1, float(v)) for i, v in enumerate(rng.normal(3.0, 8.0, 400))]
    jours = sorted({B.jour_de(t.minute) for t in trades})
    peu = B.bilan(trades, jours_decouverte=jours[:240], jours_confirmation=jours[240:], hypotheses_mesurees=1)
    beaucoup = B.bilan(trades, jours_decouverte=jours[:240], jours_confirmation=jours[240:], hypotheses_mesurees=5000)
    assert peu["decouverte"]["borne_basse_pb"] > beaucoup["decouverte"]["borne_basse_pb"]
    assert beaucoup["verdict"] in ("RIEN", "RETENUE_POUR_L_AVANT", "ECHOUE_EN_CONFIRMATION")


def test_le_jugement_en_avant_ne_compte_que_les_jours_apres_le_gel() -> None:
    avant = [B.Trade("A", 1_000_000 + i * 1440, 1, 50.0) for i in range(40)]
    apres = [B.Trade("A", 1_000_000 + (100 + i) * 1440, 1, -5.0) for i in range(40)]
    gel = B.jour_de(1_000_000 + 60 * 1440)
    j = B.juger_en_avant(avant + apres, gel_jour=gel, jours_min=14, trades_min=30)
    assert j["trades"] == 40 and j["verdict"] == "REFUTEE_EN_AVANT"
    assert B.juger_en_avant(avant, gel_jour=gel, jours_min=14, trades_min=30)["verdict"] == "TROP_TOT"


def test_le_choix_garde_les_propositions_valides_de_l_ia_puis_les_voisins_puis_la_suite_sans_jamais_repeter() -> None:
    toutes = B.toutes_les_hypotheses()
    deja = {toutes[0].ident}
    ia = [{**toutes[0].en_dict(), "pourquoi": "deja faite"}, {**toutes[5].en_dict(), "pourquoi": "piste"},
          {"univers": "lune", "pourquoi": "invalide"}]
    meilleures = [toutes[0]]
    choix = B.choisir(combien=6, deja=deja, propositions_ia=ia, meilleures=meilleures, graine=1)
    idents = [c["hypothese"].ident for c in choix]
    assert len(idents) == 6 and len(set(idents)) == 6 and toutes[0].ident not in idents
    assert choix[0]["source"] == "ia" and choix[0]["hypothese"] == toutes[5] and choix[0]["pourquoi"] == "piste"
    assert any(c["source"] == "voisin" for c in choix) and all(c["source"] in ("ia", "voisin", "suite") for c in choix)
    seulement = B.choisir(combien=20, deja=set(), propositions_ia=ia, meilleures=meilleures, graine=1, univers_permis={"crypto"})
    assert len(seulement) == 20 and all(c["hypothese"].univers == "crypto" for c in seulement)


def test_les_dollars_a_100_tiennent_compte_d_une_seule_position_a_la_fois() -> None:
    assert B.dollars_par_jour(10.0, trades_par_jour=1000.0, duree_min=60) == round(10.0 / 1e4 * 100.0 * (1440 / 61), 4)
    assert B.dollars_par_jour(10.0, trades_par_jour=2.0, duree_min=60) == round(10.0 / 1e4 * 100.0 * 2.0, 4)
    assert B.dollars_par_jour(None, trades_par_jour=2.0, duree_min=60) is None


def test_les_parts_du_lot_se_reglent_par_source() -> None:
    """4/12/2026 : chaque méthode de choix ne garde que la part qu'elle mérite (plancher compris)."""
    toutes = B.toutes_les_hypotheses()
    ia = [{**h.en_dict(), "pourquoi": "x"} for h in toutes[10:30]]
    choix = B.choisir(combien=12, deja=set(), propositions_ia=ia, meilleures=[toutes[0]], graine=2,
                      parts={"ia": 0.25, "voisin": 0.15})
    sources = [c["source"] for c in choix]
    assert sources.count("ia") == 3 and sources.count("voisin") == 2 and len(choix) == 12


# ------------------------------------------------------------- 4/12/2026 : stratégies LENTES, funding compté (cryptos)
def _serie_funding(n: int = 6000, *, prix=None, funding=None, prime=None, coin: str = "AAA") -> B.Serie:
    minutes = np.arange(n, dtype=np.int64) + 1_000_020          # 1 000 020 est un multiple de 60 : les heures tombent pile
    mid = np.full(n, 100.0) if prix is None else np.asarray(prix, dtype=float)
    return B.Serie.depuis(coin, minutes, mid - 0.01, mid + 0.01, minutes, np.full(n, 1000.0), np.full(n, 1000.0), np.full(n, 10.0),
                          a_minutes=minutes, funding=np.full(n, np.nan) if funding is None else funding,
                          prime=np.full(n, np.nan) if prime is None else prime)


def test_la_grammaire_s_etend_aux_tenues_d_un_a_trois_jours_et_au_funding_sur_les_deux_univers() -> None:
    """9/12/2026 : le funding RÉEL heure par heure des contrats xyz: est au coffre depuis le 13/10/2025 (famille
    funding_history) ; la règle du 4/12 « tenues longues et funding : cryptos seulement » est levée. C'est la zone où le
    coût pèse le moins face au mouvement (frais réduits, tenue longue), jamais regardée par le banc."""
    toutes = B.toutes_les_hypotheses()
    avant = [h for h in toutes if h.declencheur in B.DECLENCHEURS_AVANT_LE_11_12]
    assert len(avant) == 3000 and len({h.ident for h in avant}) == 3000        # 3 600 moins 600 jumelles (10/12/2026)
    assert B.Hypothese.depuis(_h(duree_min=1440).en_dict()) is not None
    assert B.Hypothese.depuis(_h(univers="frais_reduits", duree_min=1440).en_dict()) is not None
    assert B.Hypothese.depuis(_h(univers="frais_reduits", declencheur="funding", seuil=50.0, duree_min=4320).en_dict()) is not None
    assert B.Hypothese.depuis(_h(univers="frais_reduits", declencheur="prime", seuil=25.0).en_dict()) is not None
    ancienne = {"univers": "frais_reduits", "declencheur": "pic_volume", "seuil": 3.0, "fenetre_min": 30, "sens": "contrer",
                "duree_min": 240, "filtre": "volume_eleve"}
    assert B.Hypothese.depuis(ancienne) is not None, "les hypothèses déjà mesurées restent valides"
    assert "1 jour" in _h(duree_min=1440).en_clair() and "funding compté" in _h(duree_min=1440).en_clair()


def test_le_funding_est_paye_par_l_acheteur_a_chaque_heure_d_une_tenue_d_un_jour() -> None:
    prix = np.full(6000, 100.0)
    prix[3000:] = 100.5                                        # +50 pb : on suit en achetant, puis tout reste plat
    s = _serie_funding(prix=prix, funding=np.full(6000, 1e-4))  # 1 pb par heure, payé par les acheteurs
    t = B.trades_de(_h(duree_min=1440), s, frais_pb=4.5)[0]
    assert t.sens == 1
    sans_funding = (100.5 - 0.01) / (100.5 + 0.01) * 1e4 - 1e4 - 9.0
    assert abs(t.net_pb - (sans_funding - 24.0)) < 1e-6, "24 heures franchies : 24 pb payés"
    court = B.trades_de(_h(duree_min=240), s, frais_pb=4.5)[0]
    assert abs(court.net_pb - sans_funding) < 1e-6, "tenues de 4 h et moins : funding non compté (comme avant)"


def test_une_tenue_longue_sans_funding_connu_n_est_pas_comptee() -> None:
    prix = np.full(6000, 100.0)
    prix[3000:] = 100.5
    assert B.trades_de(_h(duree_min=1440), _serie_funding(prix=prix), frais_pb=4.5) == []


def test_le_funding_extreme_et_la_prime_declenchent_avec_leur_sens() -> None:
    funding = np.full(6000, 1e-5)
    funding[3000:] = 1.2e-4                                    # ≈ 105 % par an : au-dessus du seuil de 100 %
    t = B.trades_de(_h(declencheur="funding", seuil=100.0, sens="contrer", duree_min=1440), _serie_funding(funding=funding),
                    frais_pb=4.5)
    assert (t[0].minute - 1_000_020, t[0].sens) == (3000, -1), "contrer un funding positif = vendre et le toucher"
    assert t[0].net_pb > -9.0 - 3.0, "le vendeur reçoit le funding"
    prime = np.full(6000, 2.0)
    prime[2500:] = -30.0
    t2 = B.trades_de(_h(declencheur="prime", seuil=25.0, duree_min=60), _serie_funding(prime=prime), frais_pb=4.5)
    assert (t2[0].minute - 1_000_020, t2[0].sens) == (2500, -1)


# ---------------------------------------------------------------------------------------------- bornes justes (9/12/2026)
# Défaut trouvé le 9/12 : une grappe était un couple (marché, jour). Or les cryptos bougent ENSEMBLE un même jour, et une
# tenue de 1 à 3 jours chevauche les jours suivants : les grappes n'étaient pas indépendantes, la borne était trop étroite
# (un faux gagnant pouvait passer). Une grappe est désormais un JOUR, tous marchés confondus, et la variance tient compte
# du chevauchement (Newey-West, retard = nombre de jours couverts par une tenue), jamais plus étroite que sans lui.
def _variance_newey_west(x: list[float], retard: int) -> float:
    m = statistics.fmean(x)
    d = [v - m for v in x]
    s = sum(v * v for v in d)
    for lag in range(1, retard + 1):
        s += 2.0 * (1.0 - lag / (retard + 1)) * sum(d[t] * d[t - lag] for t in range(lag, len(d)))
    return max(s / (len(x) - 1), statistics.variance(x))


def test_une_grappe_est_un_jour_tous_marches_confondus() -> None:
    valeurs = [12.0, -4.0, 9.0, -1.0, 7.0, 3.0, -6.0, 11.0, 2.0, 5.0, -2.0, 8.0]
    trades = [B.Trade(f"C{c}", 1_000_000 + k * 1440 + c, 1, v) for k, v in enumerate(valeurs) for c in range(30)]
    r = B._resume(trades, 1.645, len(valeurs))
    assert r["grappes"] == 12, "30 marchés qui bougent ensemble le même jour font UNE observation, pas 30"
    attendu = statistics.fmean(valeurs) - 1.645 * statistics.stdev(valeurs) / math.sqrt(12)
    assert r["borne_basse_pb"] == round(attendu, 3)


def test_une_tenue_de_plusieurs_jours_elargit_la_borne_par_newey_west() -> None:
    valeurs = [10.0, 10.0, 10.0, -4.0, -4.0, -4.0, 6.0, 6.0, 6.0, -1.0, -1.0, -1.0, 8.0, 8.0, 8.0, 2.0, 2.0, 2.0]
    trades = [B.Trade("A", 1_000_000 + k * 1440, 1, v) for k, v in enumerate(valeurs)]
    court = B._resume(trades, 1.645, len(valeurs), duree_min=240)
    long = B._resume(trades, 1.645, len(valeurs), duree_min=4320)
    assert court["retard_newey_west"] == 0 and long["retard_newey_west"] == 3
    attendu = statistics.fmean(valeurs) - 1.645 * math.sqrt(_variance_newey_west(valeurs, 3) / len(valeurs))
    assert long["borne_basse_pb"] == round(attendu, 3) and long["borne_basse_pb"] < court["borne_basse_pb"]
    alterne = [B.Trade("A", 1_000_000 + k * 1440, 1, 5.0 if k % 2 else -1.0) for k in range(18)]
    assert (B._resume(alterne, 1.645, 18, duree_min=4320)["borne_basse_pb"]
            == B._resume(alterne, 1.645, 18, duree_min=60)["borne_basse_pb"]), "jamais plus étroite que sans chevauchement"


def test_le_bilan_et_le_juge_en_avant_disent_leur_methode_et_tiennent_compte_de_la_duree() -> None:
    trades = [B.Trade("A", 1_000_000 + k * 1440, 1, 3.0 + (k % 3)) for k in range(60)]
    jours = sorted({B.jour_de(t.minute) for t in trades})
    b = B.bilan(trades, jours_decouverte=jours[:36], jours_confirmation=jours[36:], hypotheses_mesurees=10, duree_min=1440)
    assert b["methode_bornes"] == "grappes_par_jour_newey_west_v2"
    assert b["decouverte"]["retard_newey_west"] == 1 and b["confirmation"]["retard_newey_west"] == 1
    j = B.juger_en_avant(trades, gel_jour=jours[20], duree_min=4320)
    assert j["retard_newey_west"] == 3 and j["methode_bornes"] == "grappes_par_jour_newey_west_v2"


# ------------------------------------------------------------------------------ fractionnements d'actions (9/12/2026)
# Défaut trouvé le 9/12 sur l'historique externe : SNDK (8 pour 1, 19-20/11, sur xyz: et io:) et KIOXIA (3 pour 1, 28/9).
# Le contrat est redénominé : celui qui le détient ne perd ni ne gagne rien, mais le banc lisait −87 % ou +700 %. Rejoué
# sans rien écrire : 3 trades de « déséquilibre, 3 jours » à −8 905, +6 818 et −8 928 pb ; 2 de « funding, 1 jour » à
# +8 909 et +8 935 pb. Un seul suffit à déplacer la moyenne de 400 trades de ±22 pb.
def _avec_fractionnement(coin: str, *, a: int = 3500) -> B.Serie:
    prix = np.full(6000, 100.0)
    prix[3000:] = 100.5                                        # +50 pb : on suit en achetant
    prix[a:] = prix[a:] / 8.0                                  # fractionnement 8 pour 1 (comme SNDK)
    return _serie_funding(prix=prix, funding=np.full(6000, 1e-6), coin=coin)


def test_une_tenue_qui_traverse_un_fractionnement_d_action_n_est_pas_comptee() -> None:
    assert B.trades_de(_h(univers="frais_reduits", duree_min=1440), _avec_fractionnement("xyz:SNDK"), frais_pb=1.0) == [], (
        "−87 % lu par le banc, rien pour le détenteur : le trade n'est pas mesurable")
    sur_io = B.trades_de(_h(univers="frais_reduits", duree_min=1440), _avec_fractionnement("io:SNDK"), frais_pb=1.0)
    assert sur_io == [], "toutes les bourses de contrats d'actions (le préfixe « : »)"


def test_une_tenue_finie_avant_le_fractionnement_et_un_krach_de_crypto_restent_comptes() -> None:
    avant = B.trades_de(_h(univers="frais_reduits", duree_min=240), _avec_fractionnement("xyz:SNDK"), frais_pb=1.0)
    assert len(avant) == 1 and avant[0].minute - 1_000_020 == 3000, "sortie à 3 241, avant le saut de 3 500 : comptée"
    krach = B.trades_de(_h(duree_min=1440), _avec_fractionnement("AAA"), frais_pb=4.5)
    assert len(krach) == 1 and krach[0].net_pb < -8000.0, "une crypto ne se fractionne pas : −87 % est une vraie perte"


def test_le_bilan_et_le_juge_disent_qu_ils_excluent_les_fractionnements() -> None:
    trades = [B.Trade("A", 1_000_000 + k * 1440, 1, 3.0 + (k % 3)) for k in range(60)]
    jours = sorted({B.jour_de(t.minute) for t in trades})
    b = B.bilan(trades, jours_decouverte=jours[:36], jours_confirmation=jours[36:], hypotheses_mesurees=10)
    assert b["methode_prix"] == "fractionnements_exclus_v1"
    assert B.juger_en_avant(trades, gel_jour=jours[20])["methode_prix"] == "fractionnements_exclus_v1"


# --------------------------------------------------------------- rendement HORS MARCHÉ pour apprendre (9/12/2026)
# Mesuré le 9/12 : sur les cryptos, « suivre, 3 jours » faisait +166 pb en découverte puis −38 pb en confirmation, et
# « contrer, 3 jours » −268 puis +11 : les tenues longues mesuraient surtout la tendance du marché (corrélation de rang
# découverte/confirmation 0,12). Chaque trade dit maintenant la part du marché pendant SA tenue (moyenne à poids égaux
# des marchés de son univers) ; le VERDICT reste au net brut (c'est lui qui paie), le « hors marché » sert à apprendre.
def test_l_index_de_marche_est_la_moyenne_a_poids_egaux_des_rendements_de_l_univers() -> None:
    prix_a = np.full(3000, 100.0)
    prix_a[2000:] = 110.0                                        # A : +10 % à la minute 2000
    idx = B.IndexDeMarche()
    idx.ajouter(_serie(prix=prix_a, coin="AAA"))
    idx.ajouter(_serie(coin="BBB"))                              # B : plat
    m0 = 1_000_000
    assert abs(idx.rendement_pb(m0 + 1990, m0 + 2010) - math.log(1.1) / 2 * 1e4) < 1e-9
    assert idx.rendement_pb(m0 + 2001, m0 + 2500) == 0.0
    assert idx.rendement_pb(m0 - 5, m0 + 10) is None, "hors de l'index : inconnu, jamais zéro"
    trou = B.IndexDeMarche()
    trou.ajouter(_serie(prix=prix_a, coin="AAA", trous=tuple(range(1995, 2003))))
    assert abs(trou.rendement_pb(m0 + 1990, m0 + 2010) - math.log(1.1) * 1e4) < 1e-9, "le mouvement d'un trou compte"


def test_un_fractionnement_n_entre_pas_dans_l_index_des_contrats_d_actions() -> None:
    prix = np.full(3000, 100.0)
    prix[2000:] = 12.5                                           # 8 pour 1
    actions, crypto = B.IndexDeMarche(), B.IndexDeMarche()
    actions.ajouter(_serie(prix=prix, coin="xyz:SNDK"))
    crypto.ajouter(_serie(prix=prix, coin="AAA"))
    assert actions.rendement_pb(1_000_000 + 1990, 1_000_000 + 2010) == 0.0
    assert crypto.rendement_pb(1_000_000 + 1990, 1_000_000 + 2010) < -20_000.0


def test_un_trade_dit_la_part_du_marche_pendant_sa_tenue_et_le_bilan_son_net_hors_marche() -> None:
    prix = np.full(3000, 100.0)
    prix[2000:] = 100.5                                          # +50 pb : on suit en achetant
    prix[2010:] = 101.0                                          # puis tout le marché monte encore
    s = _serie(prix=prix)
    t = B.trades_de(_h(), s, frais_pb=4.5)[0]
    assert (t.entree_min, t.sortie_min) == (1_000_000 + 2001, 1_000_000 + 2016) and t.marche_pb is None
    idx = B.IndexDeMarche()
    idx.ajouter(s)
    idx.ajouter(_serie(prix=prix, coin="BBB"))                   # un autre marché qui fait pareil
    (avec,) = B.avec_le_marche([t], idx)
    assert abs(avec.marche_pb - math.log(101.0 / 100.5) * 1e4) < 1e-9 and avec.net_pb == t.net_pb
    vente = B.Trade("AAA", t.minute, -1, 3.0, t.entree_min, t.sortie_min)
    assert abs(B.avec_le_marche([vente], idx)[0].marche_pb + math.log(101.0 / 100.5) * 1e4) < 1e-9, "vendeur : signe opposé"
    trades = [B.Trade("A", 1_000_000 + k * 1440, 1, 3.0 + (k % 3), None, None, 2.0) for k in range(60)]
    jours = sorted({B.jour_de(x.minute) for x in trades})
    b = B.bilan(trades, jours_decouverte=jours[:36], jours_confirmation=jours[36:], hypotheses_mesurees=10)
    assert b["decouverte"]["marche_moyen_pb"] == 2.0 and b["decouverte"]["hors_marche_moyen_pb"] == round(
        b["decouverte"]["net_moyen_pb"] - 2.0, 3)
    assert b["decouverte"]["hors_marche_borne_basse_pb"] is not None and b["methode_marche"] == B.METHODE_MARCHE
    assert b["verdict"] == B.bilan([B.Trade(x.coin, x.minute, x.sens, x.net_pb) for x in trades], jours_decouverte=jours[:36],
                                   jours_confirmation=jours[36:], hypotheses_mesurees=10)["verdict"], "verdict au net brut"
    sans = B.bilan([B.Trade(x.coin, x.minute, x.sens, x.net_pb) for x in trades], jours_decouverte=jours[:36],
                   jours_confirmation=jours[36:], hypotheses_mesurees=10)
    assert "hors_marche_moyen_pb" not in sans["decouverte"], "sans la part du marché, rien n'est inventé"


# ───────────── 10/12/2026 : la fenêtre ne change rien aux déclencheurs « prime » et « funding » : un seul essai, pas deux ─────────────
# Mesuré au registre (1 210 mesures) : 16 paires « prime / funding » ne diffèrent QUE par la fenêtre (5 ou 30 min) et ont
# des trades identiques au trade près. Dans la grammaire, 600 des 3 600 hypothèses étaient ces jumelles : le banc
# aurait mesuré deux fois la même chose, et chaque doublon durcissait la correction des autres pour rien.
def _gros_signal_prime(n: int = 6000) -> tuple[np.ndarray, np.ndarray]:
    r = np.random.default_rng(7)
    prix = 100.0 * np.exp(np.cumsum(r.normal(0, 4e-4, n)))
    prime = r.normal(0, 15.0, n)
    return prix, prime


def test_la_fenetre_est_inerte_pour_la_prime_et_le_funding() -> None:
    """Garde : si un jour ces déclencheurs lisent la fenêtre, ``cle_effective`` doit changer avec eux."""
    prix, prime = _gros_signal_prime()
    s = _serie_funding(prix=prix, prime=prime, funding=prime * 1e-6)
    for declencheur, seuil in (("prime", 10.0), ("funding", 20.0)):
        for filtre in B.FILTRES:
            a, b = (B.trades_de(_h(declencheur=declencheur, seuil=seuil, fenetre_min=L, duree_min=60, filtre=filtre), s,
                                frais_pb=4.5) for L in B.FENETRES)
            assert a == b and (filtre != "aucun" or len(a) > 20), (declencheur, filtre)


def test_la_grammaire_ne_contient_plus_deux_fois_le_meme_essai() -> None:
    toutes = B.toutes_les_hypotheses()
    assert len(toutes) == 3600 and len({B.cle_effective(h.ident) for h in toutes}) == 3600   # + mouvement propre (11/12)
    assert all(h.fenetre_min == B.FENETRES[0] for h in toutes if h.declencheur in B.DECLENCHEURS_CRYPTO)
    jumelle = _h(declencheur="prime", seuil=10.0, fenetre_min=30, duree_min=4320)
    assert B.Hypothese.depuis(jumelle.en_dict()) == jumelle, "les mesures déjà faites à 30 min se relisent toujours"
    assert B.cle_effective(jumelle.ident) == B.cle_effective(_h(declencheur="prime", seuil=10.0, duree_min=4320).ident)
    assert B.cle_effective(_h(fenetre_min=30).ident) != B.cle_effective(_h(fenetre_min=5).ident), "ailleurs la fenêtre compte"


def test_le_choix_ne_reprend_jamais_la_jumelle_d_un_essai_deja_mesure() -> None:
    deja_30 = _h(declencheur="prime", seuil=10.0, fenetre_min=30, duree_min=4320)
    jumelle_5 = _h(declencheur="prime", seuil=10.0, fenetre_min=5, duree_min=4320)
    choix = B.choisir(combien=4000, deja={deja_30.ident}, propositions_ia=[{**jumelle_5.en_dict(), "pourquoi": "x"}],
                      meilleures=[deja_30], graine=3)
    cles = [B.cle_effective(c["hypothese"].ident) for c in choix]
    assert B.cle_effective(jumelle_5.ident) not in cles
    assert len(cles) == len(set(cles)) == 3600 - 1, "toute la grammaire, moins l'essai déjà fait, chacun une fois"


def test_l_ordre_fixe_d_avance_n_a_pas_bouge() -> None:
    """La suite systématique est pré-enregistrée (graine) : retirer les jumelles ne doit pas changer l'ordre des autres."""
    import random

    avant = B._produit_de_la_grammaire()
    assert len(avant) == 3600
    random.Random(B.GRAINE_DE_LA_SUITE).shuffle(avant)
    attendu = [h.ident for h in avant if B.cle_effective(h.ident) == h.ident]
    suite = [c["hypothese"].ident for c in B.choisir(combien=5000, deja=set(), propositions_ia=[], meilleures=[], graine=1)]
    assert suite[:len(attendu)] == attendu, "11/12/2026 : les ajouts viennent APRÈS, l'ordre d'avant ne bouge pas"
    ajouts = B._produit_des_ajouts()
    random.Random(B.GRAINE_DES_AJOUTS).shuffle(ajouts)
    assert suite[len(attendu):] == [h.ident for h in ajouts] and len(ajouts) == 600


def test_ce_que_le_banc_a_appris_ne_compte_ni_la_fenetre_inerte_ni_les_jumelles() -> None:
    """La fenêtre n'existe pas pour « prime / funding » : ses chiffres ne doivent pas peser dans « fenêtre 5 / 30 min » ;
    et deux jumelles mesurées ne comptent qu'une fois partout (c'est un seul essai)."""
    def m(h: B.Hypothese, net: float) -> dict:
        return {"ident": h.ident, "hypothese": h.en_dict(), "bilan": {"decouverte": {"net_moyen_pb": net}}}

    mouvements = [m(_h(seuil=s, sens=sens, fenetre_min=L), -5.0) for s in (10.0, 25.0, 50.0) for sens in B.SENS
                  for L in B.FENETRES]
    primes = [m(_h(declencheur="prime", seuil=10.0, fenetre_min=L, duree_min=d), 900.0) for d in B.DUREES
              for L in B.FENETRES]
    appris = {(x["reglage"], x["valeur"]): x for x in B.ce_que_le_banc_a_appris(mouvements + primes)}
    assert appris[("fenetre_min", "5")]["hypotheses"] == 6 and appris[("fenetre_min", "5")]["net_median_pb"] == -5.0
    assert appris[("fenetre_min", "30")]["hypotheses"] == 6 and appris[("fenetre_min", "30")]["net_median_pb"] == -5.0
    assert appris[("declencheur", "prime")]["hypotheses"] == 5, "5 essais réels, pas 10"


def test_la_zone_ouverte_est_celle_que_la_loi_du_banc_laisse_ouverte() -> None:
    """11/12/2026 : la loi ``banc_minute_le_cout_decide`` réfute la grammaire du banc SAUF les tenues d'un à trois jours sur
    les frais réduits (sa condition pour rouvrir). 586 de ces 600 hypothèses n'étaient pas mesurées : la suite fixée,
    tirée dans toute la grammaire, n'y passait qu'un essai sur cinq."""
    from hl_observer.research.lois_mesurees import loi

    assert "frais réduits" in loi("banc_minute_le_cout_decide").condition_de_reouverture
    toutes = B.toutes_les_hypotheses()
    zone = [h for h in toutes if B.dans_la_zone_ouverte(h)]
    assert len(zone) == sum(1 for h in toutes if h.univers == "frais_reduits" and h.duree_min >= 1440) > 0
    assert all(h.duree_min in (1440, 4320) for h in zone)
    assert "frais réduits" in B.NOM_DE_LA_ZONE_OUVERTE and "banc_minute_le_cout_decide" in B.NOM_DE_LA_ZONE_OUVERTE


# ====================================================================================== 11/12/2026 : gel exploratoire
def _bilan_ex(dec=0.03, conf=0.02, *, hm=(1.0, 1.0), methodes=True, td=40, gd=12, tc=25, gc=6, verdict="RIEN") -> dict:
    def etape(net, h, t, g):
        return {"trades": t, "grappes": g, "net_moyen_pb": net,
                **({} if h is None else {"hors_marche_moyen_pb": h})}
    return {"decouverte": etape(dec, None if hm is None else hm[0], td, gd),
            "confirmation": etape(conf, None if hm is None else hm[1], tc, gc), "verdict": verdict,
            "methode_bornes": B.METHODE_BORNES if methodes else None, "methode_prix": B.METHODE_PRIX if methodes else None}


def test_le_gel_exploratoire_retient_tout_net_positif_aux_deux_etapes_meme_de_quelques_centiemes() -> None:
    """Florent, 11/12/2026 : « on retient quand même toute amélioration du PNL, même quelques centièmes »."""
    assert B.retenue_exploratoire(_bilan_ex()) is True
    for refus in (_bilan_ex(dec=0.0), _bilan_ex(conf=-0.01), _bilan_ex(dec=None), _bilan_ex(methodes=False),
                  _bilan_ex(td=29), _bilan_ex(gd=9), _bilan_ex(tc=19), _bilan_ex(gc=4),
                  _bilan_ex(verdict="RETENUE_POUR_L_AVANT")):
        assert B.retenue_exploratoire(refus) is False, refus
    ancien = _bilan_ex()
    ancien["methode_prix"] = None                    # mesurée avant la correction des fractionnements : jamais retenue
    assert B.retenue_exploratoire(ancien) is False


def test_le_gel_exploratoire_dit_quand_le_gain_n_est_que_le_marche() -> None:
    """Le verdict reste au net brut ; le hors-marché EXPLIQUE (étiquette), il ne retient ni ne refuse."""
    assert B.porte_par_le_marche(_bilan_ex(hm=(1.0, 1.0))) is False
    assert B.porte_par_le_marche(_bilan_ex(hm=(1.0, -0.5))) is True
    assert B.porte_par_le_marche(_bilan_ex(hm=(-2.0, 3.0))) is True
    assert B.porte_par_le_marche(_bilan_ex(hm=None)) is None
    assert B.retenue_exploratoire(_bilan_ex(hm=(-2.0, -3.0))) is True


def test_le_juge_en_avant_se_corrige_pour_les_gels_en_competition() -> None:
    """Beaucoup de gels exploratoires jugés en avant : sans correction, 5 % passeraient par hasard."""
    gel = B.jour_de(1_000_000)
    trades = [B.Trade("A", 1_000_000 + (1 + i) * 1440, 1, 10.0 if i % 2 else -4.0) for i in range(40)]
    seul = B.juger_en_avant(trades, gel_jour=gel)
    assert seul == B.juger_en_avant(trades, gel_jour=gel, en_competition=1), "un gel seul : jugement inchangé"
    assert seul["verdict"] == "PROMETTEUSE_EN_AVANT" and seul["en_competition"] == 1
    foule = B.juger_en_avant(trades, gel_jour=gel, en_competition=200)
    assert foule["borne_basse_pb"] < 0 < seul["borne_basse_pb"] and foule["verdict"] == "EN_COURS"
    assert foule["en_competition"] == 200 and foule["net_moyen_pb"] == seul["net_moyen_pb"]


# ====================================================================================== 11/12/2026 : tri des K meilleures
def test_le_bilan_garde_la_moyenne_des_jours_et_son_erreur_type_pour_rejuger_sans_remesurer() -> None:
    trades = [B.Trade("A", 1_000_000 + (1 + i) * 1440, 1, 10.0 if i % 2 else -4.0) for i in range(40)]
    r = B.juger_en_avant(trades, gel_jour=B.jour_de(1_000_000))
    z = statistics.NormalDist().inv_cdf(0.95)
    assert abs(r["moyenne_grappes_pb"] - 3.0) < 1e-9 and r["erreur_type_pb"] > 0
    assert abs(r["borne_basse_pb"] - (r["moyenne_grappes_pb"] - z * r["erreur_type_pb"])) < 1e-3


def _mesure_k(ident: str, *, t_dec: float, conf_moy: float, conf_se: float = 1.0, net_conf: float | None = None,
              methodes: bool = True) -> dict:
    def etape(moy, se, t, g):
        return {"trades": t, "grappes": g, "net_moyen_pb": moy, "moyenne_grappes_pb": moy, "erreur_type_pb": se}
    return {"ident": ident, "bilan": {"decouverte": etape(t_dec * 2.0, 2.0, 60, 20),
                                      "confirmation": {**etape(conf_moy, conf_se, 40, 10),
                                                       "net_moyen_pb": conf_moy if net_conf is None else net_conf},
                                      "methode_bornes": B.METHODE_BORNES if methodes else None,
                                      "methode_prix": B.METHODE_PRIX if methodes else None}}


def test_le_tri_ne_confirme_que_les_k_meilleures_decouvertes_corrigees_pour_k_seulement() -> None:
    mesures = [_mesure_k(f"h{i:02d}", t_dec=0.1 * i, conf_moy=0.5) for i in range(20)]
    mesures += [_mesure_k("forte", t_dec=9.0, conf_moy=3.0),          # 3,0 > 2,326 (5 %/5) : retenue
                _mesure_k("juste", t_dec=8.0, conf_moy=2.0),          # 2,0 passerait seule (1,645), pas parmi 5
                _mesure_k("bruyante", t_dec=0.5, conf_moy=50.0),      # énorme en confirmation mais mal classée
                _mesure_k("ancienne", t_dec=99.0, conf_moy=99.0, methodes=False)]
    r = B.tri_des_k_meilleures(mesures, k=5)
    assert r["eligibles"] == 23 and r["ecartees"] == 1 and abs(r["z_confirmation"] - 2.326348) < 1e-5
    rangs = [c["ident"] for c in r["choisies"]]
    assert rangs[:2] == ["forte", "juste"] and len(rangs) == 5 and "bruyante" not in rangs and "ancienne" not in rangs
    verdicts = {c["ident"]: c["verdict"] for c in r["choisies"]}
    assert verdicts["forte"] == "RETENUE_TRI_K" and verdicts["juste"] == "ECHOUE_TRI_K"
    assert B.tri_des_k_meilleures(mesures, k=1)["choisies"][0]["verdict"] == "RETENUE_TRI_K"
    seule = B.tri_des_k_meilleures([_mesure_k("juste", t_dec=8.0, conf_moy=2.0)], k=1)
    assert seule["choisies"][0]["verdict"] == "RETENUE_TRI_K", "K=1 : 2,0 > 1,645"
    negative = B.tri_des_k_meilleures([_mesure_k("x", t_dec=8.0, conf_moy=3.0, net_conf=-0.1)], k=1)
    assert negative["choisies"][0]["verdict"] == "ECHOUE_TRI_K", "le net par trade doit aussi être positif"


# ====================================================================================== 11/12/2026 : mouvement propre
def test_l_index_rend_les_mouvements_du_marche_par_lot_comme_un_a_un() -> None:
    idx = B.IndexDeMarche()
    rng = np.random.default_rng(5)
    for c in ("A", "B", "C"):
        idx.ajouter(_serie(400, prix=100 * np.exp(np.cumsum(rng.normal(0, 1e-3, 400))), coin=c))
    de = np.array([1_000_001, 1_000_010, 1_000_100, 999_000])
    a = de + np.array([5, 30, 0, 5])
    lot = idx.rendements_pb(de, a)
    for k in range(3):
        assert abs(lot[k] - idx.rendement_pb(int(de[k]), int(a[k]))) < 1e-9
    assert np.isnan(lot[3]), "hors de l'index : inconnu, jamais zéro"


def _univers_qui_saute(seul: bool, *, minute_des_autres: int = 2000) -> tuple[B.Serie, B.IndexDeMarche]:
    n = 3000
    a = np.full(n, 100.0)
    a[2000:] = 100.6                                           # +60 pb à la minute 2000
    autres = np.full(n, 100.0)
    if not seul:
        autres[minute_des_autres:] = 100.6
    idx = B.IndexDeMarche()
    s = _serie(prix=a, coin="AAA")
    idx.ajouter(s)
    for k in range(9):
        idx.ajouter(_serie(prix=autres, coin=f"B{k}"))
    return s, idx


def test_le_mouvement_propre_se_mesure_contre_le_marche_de_l_univers() -> None:
    h = _h(declencheur="relatif", seuil=50.0, fenetre_min=5, sens="contrer", duree_min=60)
    s, idx = _univers_qui_saute(seul=True)                     # propre ≈ 60 × 9/10 = 54 pb ≥ 50
    t = B.trades_de(h, s, frais_pb=4.5, index=idx)
    assert [(x.minute - 1_000_000, x.sens) for x in t][:1] == [(2000, -1)]
    s2, idx2 = _univers_qui_saute(seul=False)                  # tout le marché saute : rien de propre
    assert B.trades_de(h, s2, frais_pb=4.5, index=idx2) == []
    assert B.trades_de(_h(declencheur="mouvement", seuil=50.0, sens="contrer", duree_min=60), s2, frais_pb=4.5)
    assert B.trades_de(h, s, frais_pb=4.5) == [], "sans index du marché : pas mesurable"


def test_le_mouvement_propre_ne_lit_pas_le_marche_d_apres_la_decision() -> None:
    h = _h(declencheur="relatif", seuil=50.0, fenetre_min=5, sens="contrer", duree_min=60)
    s, idx = _univers_qui_saute(seul=False, minute_des_autres=2003)   # le marché saute 3 min APRÈS la décision
    t = B.trades_de(h, s, frais_pb=4.5, index=idx)
    assert t and t[0].minute - 1_000_000 == 2000


def test_le_mouvement_propre_se_dit_en_clair() -> None:
    texte = _h(declencheur="relatif", seuil=25.0, fenetre_min=30).en_clair()
    assert "25 pb" in texte and "marché" in texte and "30 min" in texte
