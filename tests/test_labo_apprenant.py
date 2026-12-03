"""Le labo apprend de ses essais : chaque lot se choisit d'apres ce que les lots precedents ont mesure (2/12/2026).

DEMANDE DE FLORENT : « il faut que les backtests & replays s'ameliorent a chaque passage », « en apprenant des essais
passes, ce qui fonctionne et ce qui ne fonctionne pas ». AVANT : le moteur tirait ses vingt reglages par une suite de
Halton ; le lot n° 3 ignorait tout des lots n° 1 et 2 (256 essais sur le corpus du 19 au 29/11 : mediane -2,27 USD par
jour, lot apres lot).

CE QUE FAIT L'APPRENANT. Il ne change ni le moteur ni l'identite d'un essai : un essai reste le point n° i de la suite
de Halton. Il choisit QUELS points essayer : il lit les essais passes, separe les bons (le meilleur quart de CHAQUE
campagne, pour comparer des corpus differents) des autres, mesure pour chaque valeur de chaque reglage si elle est
plus frequente chez les bons, note les points a venir et garde les mieux notes -- plus une part tiree au hasard, sans
laquelle il ne decouvrirait jamais qu'il se trompe.

CE QUI EST VERIFIE ICI : il prefere ce qui a marche et evite ce qui a perdu ; un reglage sans effet ne pese rien ;
des valeurs voisines s'eclairent l'une l'autre ; il n'apprend rien d'essais sans note ; il garde sa part de hasard ;
il ne repropose pas un reglage deja essaye ; meme graine, meme choix ; il sait dire ce qu'il a appris en clair ; les
sources de propositions (statistique, IA, hasard) sont notees sur leurs resultats et leur part suit.
"""
from __future__ import annotations

import math
import random

import pytest

from hl_observer.backtesting import copy_vault_labo_apprenant as apprenant

DOMAINES = {
    "duree": (30, 60, 120, 300, 900, 1800, 3600),        # ordonne : les valeurs voisines se ressemblent
    "stop": (30.0, 60.0, 90.0, 120.0),
    "bruit": ("a", "b", "c"),                           # un reglage sans effet
}


def _essai(duree: int, stop: float, bruit: str, note: float | None) -> dict:
    return {"parameters": {"duree": duree, "stop": stop, "bruit": bruit}, "note": note}


def _campagne(graine: int = 1, n: int = 200) -> list[dict]:
    """Un monde simple : plus la duree est longue, moins on perd ; le stop et le bruit ne changent rien."""
    hasard = random.Random(graine)
    essais = []
    for _ in range(n):
        duree, stop, bruit = hasard.choice(DOMAINES["duree"]), hasard.choice(DOMAINES["stop"]), hasard.choice(DOMAINES["bruit"])
        essais.append(_essai(duree, stop, bruit, -3.0 + 0.8 * DOMAINES["duree"].index(duree) + hasard.gauss(0.0, 0.3)))
    return essais


def test_il_prefere_les_valeurs_qui_ont_marche_et_ignore_un_reglage_sans_effet() -> None:
    profil = apprenant.profil_des_reglages([(_campagne(), 1.0)], DOMAINES)
    durees = profil["duree"]
    assert durees[-1] > 1.0 and durees[0] < -1.0, "les durees longues sont chez les bons, les courtes chez les autres"
    assert min(durees[-2:]) > max(durees[:3]) + 2.0, "les deux durees les plus longues penchent bien plus que les trois plus courtes"
    assert max(abs(x) for x in profil["bruit"]) < 0.5, "un reglage sans effet ne pese presque rien"
    longue = apprenant.noter({"duree": 3600, "stop": 60.0, "bruit": "a"}, profil, DOMAINES)
    courte = apprenant.noter({"duree": 30, "stop": 60.0, "bruit": "a"}, profil, DOMAINES)
    assert longue > courte + 2.0


def test_des_valeurs_voisines_s_eclairent() -> None:
    """La duree 1800 n'a JAMAIS ete essayee ; ses voisines (900 et 3600) sont chez les bons : elle herite d'un
    penchant positif au lieu de rester a zero comme une inconnue."""
    essais = [e for e in _campagne() if e["parameters"]["duree"] != 1800]
    profil = apprenant.profil_des_reglages([(essais, 1.0)], DOMAINES)
    assert profil["duree"][DOMAINES["duree"].index(1800)] > 0.5


def test_un_essai_aux_reglages_incomplets_ou_hors_domaine_est_ignore() -> None:
    propre = _campagne()
    sale = propre + [{"parameters": {"duree": 30}, "note": 9.0}] * 500 + [_essai(77, 30.0, "a", 9.0)] * 500
    assert apprenant.profil_des_reglages([(sale, 1.0)], DOMAINES) == apprenant.profil_des_reglages([(propre, 1.0)], DOMAINES)
    vide = apprenant.profil_des_reglages([([], 1.0)], DOMAINES)
    assert all(valeur == 0.0 for liste in vide.values() for valeur in liste), "sans essai, aucun penchant"


def test_un_essai_sans_resultat_exploitable_compte_parmi_les_autres() -> None:
    """MESURE DU 2/12/2026 : 15 essais sur 133 n'avaient aucun resultat (trop peu de trades). Les ignorer laisserait
    l'apprenant reproposer sans fin des reglages qui ne produisent rien. Ici le bruit « c » ne rend JAMAIS de
    resultat : l'apprenant doit s'en ecarter, alors que les essais notes ne distinguent pas les bruits."""
    essais = [e if e["parameters"]["bruit"] != "c" else {**e, "note": None} for e in _campagne(n=400)]
    profil = apprenant.profil_des_reglages([(essais, 1.0)], DOMAINES)
    assert profil["bruit"][DOMAINES["bruit"].index("c")] < -1.5, "la valeur qui ne produit rien est evitee"
    assert profil["bruit"][0] > 0.0 and profil["bruit"][1] > 0.0
    assert profil["duree"][-1] > 1.0, "et l'apprentissage sur les essais notes reste le meme"


def test_le_resultat_par_trade_ne_recompense_pas_le_fait_de_moins_trader() -> None:
    """MESURE DU 2/12/2026 (370 essais) : l'estimation en dollars par jour monte quand on traite MOINS de dollars
    (lien de rang -0,53) ; apprendre dessus, c'est apprendre a ne rien faire. La note de l'apprenant est donc ce que
    rapporte CHAQUE trade apres frais, en points de base de la mise : la seule grandeur qui doit passer au-dessus
    de zero, et qu'on n'ameliore pas en jouant moins."""
    def essai(usd_par_jour, trades, mise=60.0, jours=6):
        return {"daily_mean_usd_per_active_day": usd_par_jour, "closed_trade_count": trades, "active_day_count": jours,
                "parameters": {"core_notional_usd": mise}}
    beaucoup = apprenant.pb_par_trade(essai(-1.0, 300), trades_min=30)
    peu = apprenant.pb_par_trade(essai(-0.1, 30), trades_min=30)
    assert beaucoup == pytest.approx(-3.3333, abs=1e-3) and peu == pytest.approx(beaucoup), "dix fois moins de trades : meme note"
    assert apprenant.pb_par_trade(essai(-1.0, 300, mise=30.0), trades_min=30) == pytest.approx(2 * beaucoup), "meme perte, mise moitie : deux fois pire"
    assert apprenant.pb_par_trade(essai(+0.5, 29), trades_min=30) is None, "trop peu de trades : pas de note, meme en gain"
    assert apprenant.pb_par_trade(essai(None, 300), trades_min=30) is None
    assert apprenant.pb_par_trade(essai(-1.0, 300, mise=0.0), trades_min=30) is None
    assert apprenant.pb_par_trade({"parameters": None}, trades_min=30) is None


def test_chaque_campagne_est_jugee_contre_elle_meme() -> None:
    """Deux corpus dont les notes n'ont pas la meme echelle (l'un perd 3 USD par jour, l'autre 300) : « bon » veut
    dire « dans le meilleur quart de SA campagne ». Sans cela le corpus aux grands nombres deciderait de tout."""
    petite = _campagne(graine=1)
    grande = [{**e, "note": 100.0 * e["note"]} for e in _campagne(graine=2)]
    ensemble = apprenant.profil_des_reglages([(petite, 1.0), (grande, 1.0)], DOMAINES)
    seule = apprenant.profil_des_reglages([(petite, 1.0)], DOMAINES)
    assert ensemble["duree"][-1] > 1.0 and ensemble["duree"][0] < -1.0
    assert abs(ensemble["duree"][-1] - seule["duree"][-1]) < 0.6, "le second corpus confirme, il n'ecrase pas"


def test_a_egalite_sur_le_seuil_les_ex_aequo_sont_bons_et_un_lot_uniforme_n_a_aucun_bon() -> None:
    """DEFAUT ATTRAPE EN ECRIVANT LE MODULE : avec « strictement au-dessus du seuil », neuf essais ex aequo en tete
    n'etaient PAS comptes comme bons (0 bon sur 30). Et si tous les essais ont la meme note, personne n'est bon."""
    ex_aequo = [{"source": "s", "note": 1.0}] * 9 + [{"source": "s", "note": -1.0}] * 21
    assert apprenant.bilan_des_sources(ex_aequo)["s"]["dans_le_meilleur_quart"] == 9
    uniforme = [{"source": "s", "note": -2.0}] * 12
    assert apprenant.bilan_des_sources(uniforme)["s"]["dans_le_meilleur_quart"] == 0
    plat = [_essai(d, 30.0, "a", -1.0) for d in DOMAINES["duree"]] * 5
    assert all(v == 0.0 for liste in apprenant.profil_des_reglages([(plat, 1.0)], DOMAINES).values() for v in liste)
    en_tete = [_essai(3600, 30.0, "a", 1.0)] * 9 + [_essai(30, 30.0, "a", -1.0)] * 21
    profil = apprenant.profil_des_reglages([(en_tete, 1.0)], DOMAINES)
    assert profil["duree"][-1] > 1.0 > 0.0 > profil["duree"][0], "neuf ex aequo en tete sont bons : leur duree est preferee"


def _candidats(n: int = 400, graine: int = 7) -> list[tuple[int, dict]]:
    hasard = random.Random(graine)
    return [(indice, {"duree": hasard.choice(DOMAINES["duree"]), "stop": hasard.choice(DOMAINES["stop"]),
                      "bruit": hasard.choice(DOMAINES["bruit"])}) for indice in range(1001, 1001 + n)]


def test_le_lot_choisi_est_meilleur_que_le_hasard_mais_garde_une_part_de_hasard() -> None:
    profil = apprenant.profil_des_reglages([(_campagne(), 1.0)], DOMAINES)
    choix = apprenant.choisir_les_indices(_candidats(), profil, DOMAINES, combien=40, part_du_hasard=0.25, graine=3)
    assert len(choix) == 40 and [c["indice"] for c in choix] == sorted(c["indice"] for c in choix), "dans l'ordre de la suite"
    sources = [c["source"] for c in choix]
    assert sources.count("hasard") == 10 and sources.count("statistique") == 30
    par_indice = dict(_candidats())
    appris = [DOMAINES["duree"].index(par_indice[c["indice"]]["duree"]) for c in choix if c["source"] == "statistique"]
    tous = [DOMAINES["duree"].index(p["duree"]) for _i, p in _candidats()]
    assert sum(appris) / len(appris) > sum(tous) / len(tous) + 1.5, "les choix appris penchent vers les durees longues"
    assert len({c["indice"] for c in choix}) == 40, "aucun point choisi deux fois"


def test_meme_graine_meme_choix_et_rien_de_deja_essaye() -> None:
    profil = apprenant.profil_des_reglages([(_campagne(), 1.0)], DOMAINES)
    candidats = _candidats()
    deja = {apprenant.cle_des_reglages(candidats[0][1]), apprenant.cle_des_reglages(candidats[5][1])}
    a = apprenant.choisir_les_indices(candidats, profil, DOMAINES, combien=20, part_du_hasard=0.25, graine=3, deja_essayes=deja)
    b = apprenant.choisir_les_indices(candidats, profil, DOMAINES, combien=20, part_du_hasard=0.25, graine=3, deja_essayes=deja)
    assert a == b
    par_indice = dict(candidats)
    assert all(apprenant.cle_des_reglages(par_indice[c["indice"]]) not in deja for c in a)
    assert len({apprenant.cle_des_reglages(par_indice[c["indice"]]) for c in a}) == 20, "deux points aux memes reglages : un seul"


def test_les_memes_reglages_se_reconnaissent_qu_ils_soient_ecrits_60_ou_60_0() -> None:
    """Un essai relu depuis le journal du moteur et un point tire par la suite doivent donner la MEME cle, sinon
    l'apprenant reproposerait un reglage deja essaye."""
    assert apprenant.cle_des_reglages({"mise": 60, "stop": 90.0}) == apprenant.cle_des_reglages({"stop": 90, "mise": 60.0})
    assert apprenant.cle_des_reglages({"mise": 60}) != apprenant.cle_des_reglages({"mise": 61})
    assert apprenant.cle_des_reglages({"mode": "a"}) != apprenant.cle_des_reglages({"mode": "b"})


def test_il_dit_ce_qui_marche_par_groupes_de_valeurs_et_seulement_au_dessus_du_bruit() -> None:
    """DEFAUT VU LE 2/12/2026 SUR LES VRAIS ESSAIS : avec 192 essais et des reglages a 32 ou 52 valeurs, chaque valeur
    n'a que 3 a 6 essais. « Le meilleur stop est 220 pb » n'etait que du bruit, et les reglages aux domaines les plus
    fins paraissaient les plus importants. Les valeurs voisines sont donc REGROUPEES (bas, moyen, haut), et un ecart
    n'est dit « net » que s'il depasse tout ce que 200 melanges au hasard des memes notes produisent."""
    lecons = apprenant.ce_qui_marche(_campagne(), DOMAINES)
    duree = lecons["duree"]
    assert [g["valeurs"] for g in duree["groupes"]] == [[30, 60, 120], [300, 900], [1800, 3600]], "7 valeurs : 3 groupes voisins"
    assert duree["meilleur"] == 2 and duree["pire"] == 0 and duree["net"] is True
    assert duree["groupes"][2]["mediane"] > duree["groupes"][0]["mediane"] + 3.0
    assert duree["ecart"] == pytest.approx(duree["groupes"][2]["mediane"] - duree["groupes"][0]["mediane"])
    assert duree["ecart"] > duree["bruit"] > 0.0 and duree["essais"] == 200
    assert sum(g["essais"] for g in duree["groupes"]) == 200
    assert [g["valeurs"] for g in lecons["stop"]["groupes"]] == [[30.0], [60.0], [90.0], [120.0]], "peu de valeurs : une par groupe"
    assert lecons["stop"]["net"] is False and lecons["bruit"]["net"] is False, "un reglage sans effet n'est pas une lecon"
    assert apprenant.reglages_qui_comptent(lecons) == ["duree"]
    assert apprenant.reglages_par_force(lecons)[0] == "duree" and set(apprenant.reglages_par_force(lecons)) == set(DOMAINES)
    assert apprenant.ce_qui_marche(_campagne(), DOMAINES) == lecons, "memes essais, memes lecons (le melange est a graine fixe)"


def test_un_domaine_fin_ne_parait_plus_important_qu_un_domaine_grossier() -> None:
    """Deux reglages SANS aucun effet : l'un a 40 valeurs, l'autre 2. Avant, l'ecart « meilleure valeur moins pire »
    du premier etait bien plus grand, par simple tirage. Aucun des deux ne doit etre une lecon."""
    domaines = {"fin": tuple(range(40)), "gros": (0, 1)}
    hasard = random.Random(5)
    essais = [{"parameters": {"fin": hasard.randrange(40), "gros": hasard.randrange(2)}, "note": hasard.gauss(-15.0, 2.0)}
              for _ in range(200)]
    lecons = apprenant.ce_qui_marche(essais, domaines)
    assert len(lecons["fin"]["groupes"]) == 4 and lecons["fin"]["net"] is False and lecons["gros"]["net"] is False
    assert apprenant.reglages_qui_comptent(lecons) == []


def test_les_lecons_disent_quels_groupes_ne_produisent_rien() -> None:
    essais = [e if e["parameters"]["bruit"] != "c" else {**e, "note": None} for e in _campagne(n=300)]
    lecons = apprenant.ce_qui_marche(essais, DOMAINES)
    muet = lecons["bruit"]["groupes"][DOMAINES["bruit"].index("c")]
    assert muet["sans_resultat"] == 1.0 and muet["mediane"] is None and muet["essais"] == 0 and muet["essayes"] > 50
    assert all(g["sans_resultat"] < 0.6 for g in lecons["duree"]["groupes"])


def test_une_proposition_se_rapproche_du_point_de_la_suite_le_plus_voisin() -> None:
    """L'IA propose des reglages ; le moteur n'essaie que des points de sa suite. On prend le point le plus proche,
    en comptant l'ecart de rang dans chaque domaine (30 -> 60 est un pas ; 30 -> 3600 en fait six)."""
    candidats = [(11, {"duree": 30, "stop": 30.0, "bruit": "a"}), (12, {"duree": 1800, "stop": 90.0, "bruit": "b"}),
                 (13, {"duree": 3600, "stop": 120.0, "bruit": "c"})]
    assert apprenant.indice_le_plus_proche({"duree": 3600, "stop": 90.0, "bruit": "b"}, candidats, DOMAINES) == 12
    assert apprenant.indice_le_plus_proche({"duree": 3600, "stop": 90.0, "bruit": "b"}, candidats, DOMAINES, exclus={12}) == 13
    assert apprenant.indice_le_plus_proche({"duree": 9999, "stop": 90.0, "bruit": "b"}, candidats, DOMAINES) is None, \
        "une valeur hors du domaine : la proposition est refusee, jamais arrondie"
    assert apprenant.indice_le_plus_proche({"duree": 3600}, candidats, DOMAINES) is None, "reglages incomplets : refusee"


def test_les_sources_sont_notees_sur_leurs_resultats_et_leur_part_suit() -> None:
    """Dans un lot, la statistique place 6 essais sur 10 dans le meilleur quart du lot, l'IA 1 sur 10, le hasard 2 sur
    10 : au lot suivant la statistique recoit le plus d'essais, et personne ne tombe sous le plancher."""
    essais = []
    for source, bons in (("statistique", 6), ("ia", 1), ("hasard", 2)):
        essais += [{"source": source, "note": 1.0} for _ in range(bons)] + [{"source": source, "note": -1.0} for _ in range(10 - bons)]
    bilan = apprenant.bilan_des_sources(essais)
    assert bilan["statistique"]["dans_le_meilleur_quart"] == 6 and bilan["ia"]["essais"] == 10
    parts = apprenant.repartir(64, {"statistique": {"succes": 6, "essais": 10}, "ia": {"succes": 1, "essais": 10},
                                    "hasard": {"succes": 2, "essais": 10}}, plancher=0.15)
    assert sum(parts.values()) == 64
    assert parts["statistique"] > parts["hasard"] >= parts["ia"] >= math.floor(0.15 * 64)
    neuf = apprenant.repartir(64, {}, plancher=0.15, sources=("statistique", "ia", "hasard"))
    assert max(neuf.values()) - min(neuf.values()) <= 1, "sans aucun resultat, parts egales"
    sans_ia = apprenant.repartir(64, {"statistique": {"succes": 6, "essais": 10}}, plancher=0.15, sources=("statistique", "hasard"))
    assert set(sans_ia) == {"statistique", "hasard"} and sum(sans_ia.values()) == 64


# ------------------------------------------------------------------ un reglage qui ne change que la TAILLE des mises
def _campagne_a_deux_echelles(n: int = 400) -> list[dict]:
    """Chaque trade perd d'autant moins que la duree est longue ; un reglage « echelle » multiplie seulement la mise
    reelle (1 ou 1,5), donc la perte par dollar REGLE, sans rien changer a ce que vaut le trade."""
    hasard = random.Random(11)
    essais = []
    for _ in range(n):
        duree, echelle = hasard.choice(DOMAINES["duree"]), hasard.choice((1.0, 1.5))
        par_dollar_reel = -15.0 + 1.5 * DOMAINES["duree"].index(duree) + hasard.gauss(0.0, 0.5)
        essais.append({"parameters": {"duree": duree, "stop": hasard.choice(DOMAINES["stop"]), "bruit": hasard.choice(DOMAINES["bruit"]),
                                      "echelle": echelle}, "note": echelle * par_dollar_reel})
    return essais


def test_un_reglage_qui_ne_change_que_la_taille_des_mises_n_est_pas_une_lecon() -> None:
    """MESURE DU 2/12/2026 sur les 192 vrais essais : « mise ajustee a la volatilite » paraissait le deuxieme reglage
    le plus net (-12,5 pb sans, -17,5 pb avec). Il grossit la mise reelle jusqu'a 1,5 fois : la perte grossit d'autant,
    le trade ne vaut ni plus ni moins. Apprendre dessus, c'est encore apprendre a moins miser. Les essais sont donc
    compares A ECHELLE EGALE (par strate), et ce reglage ne recoit plus aucun penchant."""
    domaines = {**DOMAINES, "echelle": (1.0, 1.5)}
    essais = _campagne_a_deux_echelles()
    naif = apprenant.profil_des_reglages([(essais, 1.0)], domaines)
    assert naif["echelle"][0] > 0.4 and naif["echelle"][1] < -0.4, "sans precaution, l'apprenant prefere la petite mise"
    juste = apprenant.profil_des_reglages([(essais, 1.0)], domaines, strates=("echelle",))
    assert abs(juste["echelle"][0]) < 0.15 and abs(juste["echelle"][1]) < 0.15, "a echelle egale : aucun penchant"
    assert juste["duree"][-1] > 1.0 > 0.0 > juste["duree"][0], "et la vraie lecon (la duree) est toujours apprise"
    assert apprenant.ce_qui_marche(essais, domaines)["echelle"]["net"] is True
    lecons = apprenant.ce_qui_marche(essais, domaines, strates=("echelle",))
    assert lecons["echelle"]["net"] is False and lecons["duree"]["net"] is True
    assert apprenant.reglages_qui_comptent(lecons) == ["duree"]


def test_sans_strate_ou_avec_une_strate_absente_rien_ne_change() -> None:
    essais = _campagne()
    assert apprenant.profil_des_reglages([(essais, 1.0)], DOMAINES, strates=("absente",)) == apprenant.profil_des_reglages([(essais, 1.0)], DOMAINES)
    assert apprenant.ce_qui_marche(essais, DOMAINES, strates=("absente",)) == apprenant.ce_qui_marche(essais, DOMAINES)
