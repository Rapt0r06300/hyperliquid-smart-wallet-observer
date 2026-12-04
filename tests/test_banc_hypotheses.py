"""Banc des hypothèses (4/12/2026) : le cœur pur. Demande de Florent : « quand je lance le labo il ne doit jamais
s'arrêter, toujours s'auto améliorer avec l'aide de l'IA, re tester des stratégies, apprendre, comprendre » et « tout
doit être noté ». Ces tests gardent ce qui rend une mesure HONNÊTE : rien du futur, vrais prix acheteur/vendeur, vrais
frais, une position à la fois, correction pour TOUS les essais du banc, et une preuve qui ne vient que des jours d'après.
"""
from __future__ import annotations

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
    assert len(toutes) == 2520 and len({h.ident for h in toutes}) == 2520, "1 440 d'origine + 1 080 lentes (4/12/2026)"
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


def test_la_grammaire_s_etend_aux_tenues_d_un_a_trois_jours_et_au_funding_pour_les_cryptos_seulement() -> None:
    toutes = B.toutes_les_hypotheses()
    assert len(toutes) == 2520 and len({h.ident for h in toutes}) == 2520
    assert B.Hypothese.depuis(_h(duree_min=1440).en_dict()) is not None
    assert B.Hypothese.depuis(_h(univers="frais_reduits", duree_min=1440).en_dict()) is None, "pas de funding mesuré : refusée"
    assert B.Hypothese.depuis(_h(univers="frais_reduits", declencheur="funding", seuil=50.0).en_dict()) is None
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
