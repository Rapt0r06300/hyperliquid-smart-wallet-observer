"""Les marches a frais reduits d'Hyperliquid : un signal de leader y paie-t-il, aux VRAIS frais ? (2/12/2026)

LE CONSTAT. Le rejeu du labo compte 4,5 points de base de frais par jambe sur tous les marches. Le bareme officiel
d'Hyperliquid (relu le 2/12/2026) et nos propres fills disent autre chose pour les contrats deployes par des tiers
(actions, indices, matieres premieres) en mode « growth » : un cinquieme du taux normal, soit 0,9 pb par jambe pour un
compte neuf. Les ecarts acheteur-vendeur y sont serres (0,2 a 1 pb sur les plus liquides). Un aller-retour y coute donc
2 a 3 pb au lieu de 12. Toutes les lois mesurees disent « l'information existe mais ne paie pas 9 a 12 pb » : la
question se repose donc sur ces marches-la, que le moteur n'a jamais vus (positions non collectees).

CE QUI EST VERIFIE ICI, avant toute mesure reelle :
  * le multiplicateur de frais d'un marche se mesure sur les fills des leaders, rapporte a LEUR propre taux sur les
    cryptos (un gros compte paie moins partout : c'est le rapport qui dit le marche) ;
  * un signal est le DEBUT d'une salve d'augmentations (60 s sans fill du meme leader, du meme marche, dans le meme
    sens), date de l'instant ou NOUS l'avons recu, jamais de l'instant du fill ; un fill ancien recu en retard ne
    cree pas de signal ; la taille au signal ne compte que ce qui etait connu a cet instant ;
  * les prix sont de vraies cotations : la derniere de chaque minute, lue apres le delai de copie ;
  * le net retire l'ecart acheteur-vendeur et les frais DU MARCHE, et un marche dont l'ecart a l'entree est trop large
    ou dont les frais ne sont pas mesures n'est pas trade ;
  * la regle de decision et le protocole sont figes par ce fichier ; le protocole s'ecrit une fois, la mesure aussi.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import marches_frais_reduits as outil  # noqa: E402

MINUTE = 60_000


# ------------------------------------------------------------------------------------------ quel marche ?
def test_l_espace_d_un_marche_se_lit_dans_son_nom() -> None:
    assert outil.espace("BTC") == "coeur"
    assert outil.espace("kPEPE") == "coeur"
    assert outil.espace("xyz:NVDA") == "xyz"
    assert outil.espace("io:ANTH") == "io"
    assert outil.espace("@107") == "comptant"
    assert outil.espace("PURR/USDC") == "comptant"


# ------------------------------------------------------------------------------------------ les frais
def test_le_taux_de_frais_d_un_fill_preneur_se_lit_en_points_de_base() -> None:
    fill = {"fee": "0.0144", "px": 100.0, "sz": 1.0, "crossed": True, "feeToken": "USDC"}
    assert outil.taux_de_frais_pb(fill) == pytest.approx(1.44)
    assert outil.taux_de_frais_pb({**fill, "crossed": False}) is None, "un ordre passif ne dit pas le taux du preneur"
    assert outil.taux_de_frais_pb({**fill, "feeToken": "HYPE"}) is None, "des frais payes en jeton ne se comparent pas"
    assert outil.taux_de_frais_pb({**fill, "fee": None}) is None
    assert outil.taux_de_frais_pb({**fill, "px": 0.0}) is None


def _observations(vault: str, jour: str, coin: str, taux: float, n: int = 6) -> list[tuple[str, str, str, float]]:
    return [(vault, jour, coin, taux)] * n


def test_le_multiplicateur_d_un_marche_est_le_rapport_au_taux_du_meme_leader_sur_les_cryptos() -> None:
    """Deux leaders de niveaux de frais differents (1,44 et 2,40 pb sur les cryptos) paient tous deux un cinquieme de
    LEUR taux sur xyz:NVDA : c'est le marche qui est a 0,2, pas le leader. L'or (non eligible) coute le double."""
    obs = (_observations("a", "2026-11-18", "BTC", 1.44) + _observations("a", "2026-11-18", "xyz:NVDA", 0.288)
           + _observations("b", "2026-11-18", "ETH", 2.40) + _observations("b", "2026-11-18", "xyz:NVDA", 0.48)
           + _observations("a", "2026-11-18", "xyz:GOLD", 2.88) + _observations("b", "2026-11-18", "xyz:GOLD", 4.80))
    table = outil.multiplicateurs(obs)
    assert table["xyz:NVDA"]["multiplicateur"] == pytest.approx(0.2)
    assert table["xyz:NVDA"]["mesures"] == 2 and table["xyz:NVDA"]["reduit"] is True
    assert table["xyz:GOLD"]["multiplicateur"] == pytest.approx(2.0) and table["xyz:GOLD"]["reduit"] is False
    assert "BTC" not in table, "les cryptos sont la reference, pas des marches a classer"


def test_le_taux_de_reference_est_celui_du_leader_pas_celui_de_la_foule() -> None:
    """Un petit compte (4,5 pb sur les cryptos) paie 0,9 pb sur xyz:TSLA : un cinquieme, marche reduit. Rapporte au
    taux median de TOUS les leaders (1,44 pb), ce meme 0,9 ferait croire a un marche a 0,6 : faux, et hors population."""
    obs = []
    for vault in ("gros1", "gros2", "gros3"):
        obs += _observations(vault, "2026-11-18", "BTC", 1.44) + _observations(vault, "2026-11-18", "xyz:NVDA", 0.288)
    for vault in ("petit1", "petit2"):
        obs += _observations(vault, "2026-11-18", "ETH", 4.5) + _observations(vault, "2026-11-18", "xyz:TSLA", 0.9)
    table = outil.multiplicateurs(obs)
    assert table["xyz:TSLA"]["multiplicateur"] == pytest.approx(0.2) and table["xyz:TSLA"]["reduit"] is True
    assert table["xyz:NVDA"]["multiplicateur"] == pytest.approx(0.2)


def test_un_marche_trop_peu_mesure_n_est_pas_declare_reduit() -> None:
    """Un seul couple (leader, jour) ne suffit pas : un leader a tarif special ferait passer son marche pour reduit."""
    obs = (_observations("a", "2026-11-18", "BTC", 1.44) + _observations("a", "2026-11-18", "xyz:RARE", 0.288)
           + _observations("b", "2026-11-18", "xyz:SANS_BASE", 0.3))          # b n'a aucun fill sur les cryptos
    table = outil.multiplicateurs(obs)
    assert table["xyz:RARE"]["mesures"] == 1 and table["xyz:RARE"]["reduit"] is False
    assert "xyz:SANS_BASE" not in table, "sans le taux du leader sur les cryptos, aucun rapport ne se calcule"


def test_les_frais_d_un_aller_retour_sont_ceux_d_un_compte_neuf_sur_ce_marche() -> None:
    table = {"xyz:NVDA": {"multiplicateur": 0.2, "mesures": 4, "reduit": True},
             "xyz:GOLD": {"multiplicateur": 2.0, "mesures": 4, "reduit": False}}
    assert outil.frais_aller_retour_pb("xyz:NVDA", table) == pytest.approx(1.8)      # 2 jambes x 4,5 pb x 0,2
    assert outil.frais_aller_retour_pb("xyz:GOLD", table) is None, "hors de la population : pas de frais reduits"
    assert outil.frais_aller_retour_pb("xyz:INCONNU", table) is None


# ------------------------------------------------------------------------------------------ les signaux
def _fill(recu: int, ts: int, vault: str = "v1", coin: str = "xyz:NVDA", sens: int = 1, usd: float = 500.0,
          preneur: bool = True, ident: str = "") -> tuple:
    return (recu, ts, vault, coin, sens, usd, preneur, ident or f"{vault}|{coin}|{ts}|{usd}")


def test_un_signal_est_le_debut_d_une_salve_date_de_notre_reception() -> None:
    """Trois fills a 10 s d'intervalle, recus ensemble 90 s plus tard : UN signal, a l'instant de reception, pour la
    somme connue a cet instant. 70 s de silence puis un fill : un second signal."""
    etat: dict = {}
    fills = [_fill(190_000, 100_000), _fill(190_000, 110_000), _fill(190_000, 120_000, usd=700.0),
             _fill(260_000, 195_000, usd=50.0)]
    signaux = outil.debuts_de_salves(fills, etat)
    assert [(s["signal_ms"], s["premier_fill_ms"], s["usd"], s["fills"]) for s in signaux] == [
        (190_000, 100_000, 1_700.0, 3), (260_000, 195_000, 50.0, 1)]
    assert signaux[0]["coin"] == "xyz:NVDA" and signaux[0]["sens"] == 1 and signaux[0]["vault"] == "v1"
    assert signaux[0]["preneur"] is True


def test_la_taille_au_signal_ne_compte_que_ce_qui_etait_recu_a_cet_instant() -> None:
    """La suite de la salve, recue a l'interrogation suivante, ne grossit pas le signal apres coup."""
    etat: dict = {}
    fills = [_fill(100_000, 90_000, usd=400.0), _fill(100_500, 95_000, usd=100.0),      # meme arrivee, a 0,5 s pres
             _fill(160_000, 130_000, usd=9_000.0)]                                    # meme salve, connue 60 s plus tard
    signaux = outil.debuts_de_salves(fills, etat)
    assert len(signaux) == 1 and signaux[0]["usd"] == 500.0 and signaux[0]["fills"] == 2


def test_un_meme_fill_recu_deux_fois_n_est_compte_qu_une_fois() -> None:
    etat: dict = {}
    fills = [_fill(100_000, 90_000, usd=400.0, ident="x"), _fill(100_200, 90_000, usd=400.0, ident="x")]
    assert outil.debuts_de_salves(fills, etat)[0]["usd"] == 400.0


def test_un_fill_ancien_recu_en_retard_ne_cree_pas_de_signal() -> None:
    """Le leader, le marche et le sens ont deja un fill plus recent : ce fill-ci etait dans une salve deja connue."""
    etat: dict = {}
    fills = [_fill(100_000, 90_000), _fill(400_000, 20_000)]
    assert len(outil.debuts_de_salves(fills, etat)) == 1


def test_les_salves_se_suivent_d_un_lot_a_l_autre() -> None:
    """Le decoupage de la lecture en lots ne doit rien changer : 30 s apres le dernier fill du lot precedent, on est
    toujours dans la meme salve."""
    etat: dict = {}
    premier = outil.debuts_de_salves([_fill(100_000, 90_000)], etat)
    second = outil.debuts_de_salves([_fill(130_000, 120_000), _fill(300_000, 290_000)], etat)
    assert len(premier) == 1 and [s["premier_fill_ms"] for s in second] == [290_000]


def test_deux_salves_apprises_au_meme_instant_font_un_seul_signal() -> None:
    """Une interrogation rapporte d'un coup deux salves du meme leader sur le meme marche (a 5 minutes d'ecart) : le
    suiveur n'apprend qu'UNE chose, a UN instant. Un signal, pour la somme ; sa fraicheur est celle de la salve la
    plus recente."""
    etat: dict = {}
    fills = [_fill(700_000, 100_000, usd=300.0), _fill(700_000, 400_000, usd=200.0), _fill(700_000, 410_000, usd=50.0)]
    signaux = outil.debuts_de_salves(fills, etat)
    assert len(signaux) == 1
    assert signaux[0]["usd"] == 550.0 and signaux[0]["fills"] == 3
    assert signaux[0]["premier_fill_ms"] == 100_000 and signaux[0]["dernier_debut_ms"] == 400_000


def test_la_fraicheur_d_un_signal_est_celle_de_sa_salve_la_plus_recente() -> None:
    """Appris 11 minutes apres un premier fill mais 1 minute apres le debut de la derniere salve : encore frais."""
    compacts = outil.cotations(_barres("xyz:NVDA", 5, [100.0] * 80))
    frais = {**_signal(retard_ms=660_000), "dernier_debut_ms": 10 * MINUTE - 60_000}
    perime = {**_signal(retard_ms=660_000), "dernier_debut_ms": 10 * MINUTE - 601_000}
    lignes, comptes = outil.mesurer([frais, perime], compacts, TABLE)
    assert len(lignes[300_000]) == 1 and comptes["RECU_TROP_TARD"] == 1
    assert lignes[300_000][0]["retard_s"] == 60.0


def test_les_jours_du_protocole_sont_des_journees_utc() -> None:
    """Le fuseau du PC ne doit pas decaler la fenetre : le 13/11/2026 commence a 00:00 UTC."""
    assert outil.debut_du_jour_ms("2026-11-13") == 1_794_528_000_000
    assert outil.debut_du_jour_ms("1970-01-02") == 86_400_000


def test_chaque_leader_chaque_marche_et_chaque_sens_a_ses_propres_salves() -> None:
    etat: dict = {}
    fills = [_fill(100_000, 90_000), _fill(100_000, 91_000, vault="v2"), _fill(100_000, 92_000, coin="xyz:TSLA"),
             _fill(100_000, 93_000, sens=-1)]
    assert len(outil.debuts_de_salves(fills, etat)) == 4


# ------------------------------------------------------------------------------------------ l'ordre de reception
def test_les_rubans_qui_se_chevauchent_sont_lus_dans_l_ordre_de_reception() -> None:
    """MESURE DU 2/12/2026 : un ruban d'interrogation scelle le 26/11 couvre trois jours de reception (23 -> 26/11) et
    chevauche soixante rubans ordinaires de 35 minutes. Lire les lots l'un apres l'autre ferait arriver 2,3 millions
    de fills « en retard » : des salves entieres seraient prises pour de vieux fills. Chaque ruban est range dans
    l'ordre de reception ; il suffit donc de les fusionner, en n'ouvrant un ruban que quand la lecture l'atteint."""
    ouverts: list[str] = []

    def ruban(nom: str, instants: list[int]):
        def ouvrir():
            ouverts.append(nom)
            return iter([(instant, f"{nom}{instant}") for instant in instants])
        return (instants[0], ouvrir)

    long = ruban("L", [10, 40, 70, 100, 130])
    courts = [ruban("a", [20, 30]), ruban("b", [50, 60]), ruban("c", [110, 120])]
    lus = []
    for instant, _ligne in outil.fusionner_par_reception([courts[2], long, courts[0], courts[1]]):
        lus.append(instant)
        if instant == 40:
            assert ouverts == ["L", "a"], "b et c ne sont pas encore ouverts : la lecture ne les a pas atteints"
    assert lus == [10, 20, 30, 40, 50, 60, 70, 100, 110, 120, 130]
    assert ouverts == ["L", "a", "b", "c"]


def test_la_fusion_ne_perd_rien_quand_deux_rubans_portent_le_meme_instant() -> None:
    a = (5, lambda: iter([(5, "a5"), (7, "a7")]))
    b = (5, lambda: iter([(5, "b5"), (6, "b6")]))
    assert [ligne for _instant, ligne in outil.fusionner_par_reception([a, b])] == ["a5", "b5", "b6", "a7"]


# ------------------------------------------------------------------------------------------ les cotations
def _barres(coin: str, debut_minute: int, prix: list[float], ecart_pb: float = 1.0) -> list[tuple[str, int, float, float]]:
    """Une cotation par minute, notee a la 50e seconde : (coin, instant, acheteur, vendeur)."""
    lignes = []
    for i, milieu in enumerate(prix):
        demi = milieu * ecart_pb / 2e4
        lignes.append((coin, (debut_minute + i) * MINUTE + 50_000, milieu - demi, milieu + demi))
    return lignes


def test_les_cotations_gardent_la_derniere_de_chaque_minute_dans_l_ordre() -> None:
    lignes = [("xyz:NVDA", 2 * MINUTE + 50_000, 99.0, 101.0), ("xyz:NVDA", 1 * MINUTE + 10_000, 9.0, 11.0),
              ("xyz:NVDA", 1 * MINUTE + 40_000, 19.0, 21.0), ("xyz:TSLA", 1 * MINUTE + 5_000, 5.0, 6.0)]
    compacts = outil.cotations(lignes)
    nvda = compacts["xyz:NVDA"]
    assert list(nvda.ts) == [1 * MINUTE + 40_000, 2 * MINUTE + 50_000], "une minute vue deux fois garde la plus recente"
    assert list(nvda.bid) == [19.0, 99.0] and list(nvda.ask) == [21.0, 101.0]
    assert len(compacts["xyz:TSLA"]) == 1


# ------------------------------------------------------------------------------------------ la mesure
TABLE = {"xyz:NVDA": {"multiplicateur": 0.2, "mesures": 4, "reduit": True},
         "xyz:CHER": {"multiplicateur": 2.0, "mesures": 4, "reduit": False}}


def _signal(coin: str = "xyz:NVDA", signal_ms: int = 10 * MINUTE, sens: int = 1, usd: float = 500.0,
            vault: str = "v1", retard_ms: int = 90_000) -> dict:
    return {"coin": coin, "signal_ms": signal_ms, "sens": sens, "usd": usd, "vault": vault,
            "premier_fill_ms": signal_ms - retard_ms, "preneur": True, "fills": 1}


def test_le_net_retire_l_ecart_et_les_frais_du_marche() -> None:
    """Prix a 100 jusqu'a l'entree puis 100,10 : +10 pb dans le sens de l'achat. Ecart 1 pb (un demi a l'entree, un
    demi a la sortie), frais 1,8 pb : net +7,2 pb pour le suiveur, -12,8 pb pour celui qui inverse."""
    compacts = outil.cotations(_barres("xyz:NVDA", 5, [100.0] * 7 + [100.10] * 70))
    lignes, comptes = outil.mesurer([_signal()], compacts, TABLE)
    cinq = lignes[300_000]
    assert len(cinq) == 1 and comptes["MESURE"] == 1
    ligne = cinq[0]
    assert ligne["entree_ms"] == 11 * MINUTE + 50_000, "premiere cotation au moins 60 s apres le signal"
    assert ligne["mouvement_pb"] == pytest.approx(10.0, abs=1e-6)
    assert ligne["ecart_pb"] == pytest.approx(1.0, abs=1e-6) and ligne["frais_pb"] == pytest.approx(1.8)
    assert ligne["net_suivi_pb"] == pytest.approx(7.2, abs=1e-6)
    assert ligne["net_inverse_pb"] == pytest.approx(-12.8, abs=1e-6)
    assert ligne["jour"] == "1970-01-01" and ligne["usd"] == 500.0 and ligne["vault"] == "v1"
    assert set(lignes) == {300_000, 900_000, 1_800_000, 3_600_000}


def test_un_marche_hors_de_la_population_ou_recu_trop_tard_n_est_pas_mesure() -> None:
    compacts = outil.cotations(_barres("xyz:NVDA", 5, [100.0] * 80) + _barres("xyz:CHER", 5, [100.0] * 80))
    lignes, comptes = outil.mesurer(
        [_signal(coin="xyz:CHER"), _signal(coin="xyz:JAMAIS_VU"), _signal(retard_ms=601_000)], compacts, TABLE)
    assert not any(lignes.values())
    assert comptes["MARCHE_HORS_FRAIS_REDUITS"] == 2 and comptes["RECU_TROP_TARD"] == 1


def test_un_ecart_trop_large_a_l_entree_interdit_le_trade() -> None:
    """Regle connue a l'entree (donc causale) : au-dela de 3 pb d'ecart, on ne traite pas."""
    compacts = outil.cotations(_barres("xyz:NVDA", 5, [100.0] * 80, ecart_pb=3.5))
    lignes, comptes = outil.mesurer([_signal()], compacts, TABLE)
    assert not any(lignes.values()) and comptes["ECART_TROP_LARGE_A_L_ENTREE"] == 1


def test_sans_cotation_a_temps_le_signal_est_compte_comme_non_mesurable() -> None:
    compacts = outil.cotations(_barres("xyz:NVDA", 5, [100.0] * 5))            # les cotations s'arretent avant l'entree
    lignes, comptes = outil.mesurer([_signal()], compacts, TABLE)
    assert not any(lignes.values()) and comptes["ENTREE_ABSENTE_OU_PERIMEE"] == 1


# ------------------------------------------------------------------------------------------ les classes et la regle
def test_les_classes_d_un_signal_sont_celles_du_protocole() -> None:
    assert outil.classes({"usd": 500.0, "consensus": 1}) == ["TOUS"]
    assert outil.classes({"usd": 10_000.0, "consensus": 2}) == ["TOUS", "GROS_ORDRE"]
    assert outil.classes({"usd": 100.0, "consensus": 3}) == ["TOUS", "TROIS_LEADERS"]
    assert outil.classes({"usd": 25_000.0, "consensus": 5}) == ["TOUS", "GROS_ORDRE", "TROIS_LEADERS"]


def _intervalle(n: int, moyenne: float | None, bas: float | None) -> dict:
    return {"n": n, "moyenne": moyenne, "bas": bas, "haut": None if moyenne is None else moyenne + 5.0}


def test_une_case_n_est_retenue_que_si_les_deux_periodes_la_soutiennent() -> None:
    """Decouverte : assez de grappes et borne basse a 99 % au-dessus de zero. Confirmation : assez de grappes et borne
    basse a 95 % au-dessus de zero. Une moyenne positive ne suffit dans aucune des deux."""
    bonne = _intervalle(150, 4.0, 0.5)
    assert outil.juger(bonne, _intervalle(80, 3.0, 0.2)) == "A_GELER_POUR_UN_TEST_EN_AVANT"
    assert outil.juger(_intervalle(99, 4.0, 0.5), _intervalle(80, 3.0, 0.2)) == "TROP_PEU_DE_GRAPPES"
    assert outil.juger(_intervalle(150, 4.0, -0.1), _intervalle(80, 3.0, 0.2)) == "RIEN"
    assert outil.juger(bonne, _intervalle(80, 3.0, -0.2)) == "NON_CONFIRMEE"
    assert outil.juger(bonne, _intervalle(49, 3.0, 0.2)) == "NON_CONFIRMEE"
    assert outil.juger(bonne, _intervalle(0, None, None)) == "NON_CONFIRMEE"


def test_le_protocole_est_fige() -> None:
    """Tout ce qui pourrait se choisir apres coup. Changer une valeur ici, c'est une AUTRE experience."""
    p = outil.PROTOCOLE
    assert p["ecart_des_salves_ms"] == 60_000 and p["delai_de_copie_ms"] == 60_000
    assert p["retard_max_de_reception_ms"] == 600_000 and p["retard_max_des_cotations_ms"] == 120_000
    assert p["horizons_s"] == [300, 900, 1800, 3600]
    assert p["frais_preneur_de_base_pb"] == 4.5 and p["multiplicateur_max"] == 0.25
    assert p["mesures_min_par_marche"] == 2 and p["ecart_max_a_l_entree_pb"] == 3.0
    assert p["gros_ordre_usd"] == 10_000.0 and p["consensus"] == {"leaders": 3, "fenetre_ms": 60_000}
    assert p["decouverte_jours_utc"][0] == "2026-11-13" and p["decouverte_jours_utc"][-1] == "2026-11-21"
    assert p["confirmation_jours_utc"][0] == "2026-11-22" and p["confirmation_jours_utc"][-1] == "2026-11-29"
    assert not set(p["decouverte_jours_utc"]) & set(p["confirmation_jours_utc"])
    assert p["regle"] == {"niveau_decouverte": 0.99, "niveau_confirmation": 0.95, "tirages": 2000, "graine": 20261202,
                          "grappes_min_decouverte": 100, "grappes_min_confirmation": 50}
    assert p["classes"] == ["TOUS", "GROS_ORDRE", "TROIS_LEADERS"]
    assert p["coupes_descriptives"]["noms"] == ["PRENEUR", "PASSIF", "SEANCE_US", "HORS_SEANCE"]


def test_les_coupes_descriptives_ne_decident_de_rien_et_suivent_la_seance_americaine() -> None:
    """Mercredi 18/11/2026 a 15:00 UTC : seance ouverte. Le meme jour a 22:00, ou le samedi a 15:00 : fermee."""
    mercredi = 1_794_528_000_000 + 5 * 86_400_000
    assert outil.coupes({"entree_ms": mercredi + 15 * 3_600_000, "preneur": True}) == ["PRENEUR", "SEANCE_US"]
    assert outil.coupes({"entree_ms": mercredi + 22 * 3_600_000, "preneur": False}) == ["PASSIF", "HORS_SEANCE"]
    assert outil.coupes({"entree_ms": mercredi + 3 * 86_400_000 + 15 * 3_600_000, "preneur": True}) == ["PRENEUR", "HORS_SEANCE"]
    assert outil.coupes({"entree_ms": mercredi + 14 * 3_600_000 + 29 * 60_000, "preneur": True})[1] == "HORS_SEANCE"
    assert not set(outil.PROTOCOLE["coupes_descriptives"]["noms"]) & set(outil.PROTOCOLE["classes"])


# ------------------------------------------------------------------------------------------ le resume et les ecritures
def test_le_resume_separe_decouverte_et_confirmation_et_juge_les_deux_sens() -> None:
    jour_d = 1_794_528_000_000          # 13/11/2026 00:00 UTC
    jour_c = jour_d + 9 * 86_400_000    # 22/11/2026
    lignes = []
    for k in range(120):
        lignes.append({"coin": f"xyz:C{k}", "entree_ms": jour_d + k * 600_000, "jour": "2026-11-13",
                       "mouvement_pb": 9.0, "ecart_pb": 1.0, "net_suivi_pb": 6.2, "net_inverse_pb": -11.8})
    for k in range(60):
        lignes.append({"coin": f"xyz:C{k}", "entree_ms": jour_c + k * 600_000, "jour": "2026-11-22",
                       "mouvement_pb": 9.0, "ecart_pb": 1.0, "net_suivi_pb": 6.2, "net_inverse_pb": -11.8})
    resume = outil.resumer(lignes, 300_000)
    assert resume["decouverte"]["signaux"] == 120 and resume["confirmation"]["signaux"] == 60
    assert resume["decouverte"]["suivi"]["n"] == 120 and resume["decouverte"]["suivi"]["moyenne"] == pytest.approx(6.2)
    assert resume["verdict_suivi"] == "A_GELER_POUR_UN_TEST_EN_AVANT" and resume["verdict_inverse"] == "RIEN"


def test_le_cumul_au_fil_de_l_eau_rend_le_meme_resume_que_la_liste_entiere() -> None:
    """La mesure reelle porte sur des centaines de milliers de signaux : elle ne garde pas les lignes, seulement ce
    qu'il faut pour juger chaque case. Le resultat doit etre STRICTEMENT celui de la liste entiere, y compris pour deux
    signaux de la meme grappe (meme marche, meme fenetre : une seule valeur, leur moyenne) et pour un jour hors
    periode (ignore)."""
    jour = 1_794_528_000_000
    lignes = [
        {"coin": "xyz:A", "entree_ms": jour + 10_000, "jour": "2026-11-13", "mouvement_pb": 4.0, "ecart_pb": 1.0,
         "frais_pb": 1.8, "net_suivi_pb": 1.2, "net_inverse_pb": -6.8},
        {"coin": "xyz:A", "entree_ms": jour + 20_000, "jour": "2026-11-13", "mouvement_pb": 8.0, "ecart_pb": 1.0,
         "frais_pb": 1.8, "net_suivi_pb": 5.2, "net_inverse_pb": -10.8},          # meme grappe que la precedente
        {"coin": "xyz:B", "entree_ms": jour + 20_000, "jour": "2026-11-13", "mouvement_pb": -2.0, "ecart_pb": 0.5,
         "frais_pb": 1.8, "net_suivi_pb": -4.3, "net_inverse_pb": -0.3},
        {"coin": "xyz:A", "entree_ms": jour + 9 * 86_400_000, "jour": "2026-11-22", "mouvement_pb": 3.0, "ecart_pb": 1.0,
         "frais_pb": 1.8, "net_suivi_pb": 0.2, "net_inverse_pb": -5.8},
        {"coin": "xyz:A", "entree_ms": jour - 86_400_000, "jour": "2026-11-12", "mouvement_pb": 99.0, "ecart_pb": 1.0,
         "frais_pb": 1.8, "net_suivi_pb": 96.2, "net_inverse_pb": -101.8},        # hors periode : ne compte nulle part
    ]
    cumul = outil.Cumul(300_000)
    for ligne in lignes:
        cumul.ajouter(ligne)
    resume = cumul.resume()
    assert resume == outil.resumer(lignes, 300_000)
    d = resume["decouverte"]
    assert d["signaux"] == 3 and d["suivi"]["n"] == 2, "deux grappes : (A, fenetre) et (B, fenetre)"
    assert d["suivi"]["moyenne"] == pytest.approx((3.2 - 4.3) / 2) and d["mouvement_moyen_pb"] == pytest.approx(10.0 / 3)
    assert d["frais_moyens_pb"] == pytest.approx(1.8) and d["marches"] == 2 and d["jours"] == 1
    assert resume["confirmation"]["signaux"] == 1


def test_le_protocole_s_ecrit_une_seule_fois_et_la_mesure_le_reclame(tmp_path: Path, capsys) -> None:
    (tmp_path / outil.TABLE_DES_FRAIS).write_text(json.dumps({"table": TABLE, "empreinte_sha256": "f" * 64}), encoding="utf-8")
    (tmp_path / outil.SIGNAUX).write_bytes(b"")
    assert outil.main(["--mesurer", "--espace", str(tmp_path)]) == 2, "pas de mesure sans protocole ecrit d'avance"
    assert "[REFUS]" in capsys.readouterr().out
    assert outil.main(["--pre-enregistrer", "--espace", str(tmp_path)]) == 0
    pre = json.loads((tmp_path / outil.PRE).read_text(encoding="utf-8"))
    assert pre["protocole"] == outil.PROTOCOLE and len(pre["empreinte_sha256"]) == 64
    assert pre["table_des_frais_sha256"] == "f" * 64 and len(pre["signaux_sha256"]) == 64
    assert outil.main(["--pre-enregistrer", "--espace", str(tmp_path)]) == 2, "un protocole ne se reecrit jamais"
    assert "[REFUS]" in capsys.readouterr().out


def test_le_protocole_ne_s_ecrit_pas_sans_la_table_des_frais_ni_les_signaux(tmp_path: Path, capsys) -> None:
    """La population (signaux) et les couts (table) sont figes AVANT le protocole, lui-meme avant tout prix."""
    assert outil.main(["--pre-enregistrer", "--espace", str(tmp_path)]) == 2
    assert "[REFUS]" in capsys.readouterr().out and not (tmp_path / outil.PRE).exists()


# ------------------------------------------------------------------------------------------ de bout en bout
def _faux_coffre(racine: Path, *, minutes: int) -> None:
    """Un coffre et un magasin de barres minuscules : une cotation par minute sur xyz:NVDA le 13/11/2026, prix 100,
    ecart 1 pb. Meme format que ``tools/magasin_barres.py`` (un fichier par shard, nomme par son SHA-256)."""
    import numpy as np

    jour = outil.debut_du_jour_ms("2026-11-13")
    sha = "ab" * 32
    index = {"shards": [{"famille": "bbo", "sha256": sha, "shard": "runtime/coffre_certifie/local/shards/bbo/x.jsonl.gz",
                         "ts_min_ms": jour, "ts_max_ms": jour + minutes * MINUTE}]}
    (racine / "runtime" / "coffre_certifie").mkdir(parents=True)
    (racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text(json.dumps(index), encoding="utf-8")
    magasin = racine / outil.MAGASIN_BBO
    magasin.mkdir(parents=True)
    rangs = np.arange(minutes, dtype=np.int64)
    np.savez_compressed(
        magasin / f"{sha}.npz", rejets=np.array([0]), q_places=np.array(["BIN", "HL"]), q_coins=np.array(["BTC", "xyz:NVDA"]),
        q_place=np.ones(minutes, dtype=np.int16), q_coin=np.ones(minutes, dtype=np.int32),
        q_minute=jour // MINUTE + rangs, q_ts_fin=(jour + rangs * MINUTE + 50_000).astype(float),
        q_bid_fin=np.full(minutes, 100.0 - 0.005), q_ask_fin=np.full(minutes, 100.0 + 0.005))


def _preparer_l_espace(espace: Path, signaux: list[dict]) -> None:
    import gzip

    espace.mkdir(parents=True, exist_ok=True)
    (espace / outil.TABLE_DES_FRAIS).write_text(json.dumps({"table": TABLE, "empreinte_sha256": "f" * 64}), encoding="utf-8")
    with gzip.open(espace / outil.SIGNAUX, "wt", encoding="utf-8") as flux:
        for signal in signaux:
            flux.write(json.dumps(signal) + "\n")


def test_de_bout_en_bout_la_mesure_lit_le_magasin_juge_les_24_cases_et_ne_se_refait_pas(tmp_path: Path, capsys) -> None:
    jour = outil.debut_du_jour_ms("2026-11-13")
    _faux_coffre(tmp_path, minutes=200)
    espace = tmp_path / "espace"
    signaux = [_signal(signal_ms=jour + k * 10 * MINUTE, usd=12_000.0 if k == 2 else 500.0) for k in (1, 2, 3)]
    signaux.append(_signal(coin="xyz:CHER", signal_ms=jour + 5 * MINUTE))                  # hors population
    _preparer_l_espace(espace, signaux)
    assert outil.main(["--pre-enregistrer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    assert outil.main(["--mesurer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    resultat = json.loads((espace / outil.RESULTAT).read_text(encoding="utf-8"))
    assert resultat["signaux"] == 4 and resultat["signaux_sur_les_marches_a_frais_reduits"] == 3
    assert resultat["comptes"]["MESURE"] == 3 and resultat["comptes"]["MARCHE_HORS_FRAIS_REDUITS"] == 1
    assert resultat["tests"] == 24 and resultat["conclusion"] == "AUCUNE_CASE"
    tous = resultat["horizons"]["300"]["TOUS"]["decouverte"]
    assert tous["signaux"] == 3 and tous["suivi"]["moyenne"] == pytest.approx(-2.8, abs=1e-6), "prix immobile : on perd l'ecart et les frais"
    assert resultat["horizons"]["300"]["GROS_ORDRE"]["decouverte"]["signaux"] == 1
    assert set(resultat["descriptif_non_decisionnel"]["300"]) == {"PRENEUR", "PASSIF", "SEANCE_US", "HORS_SEANCE"}
    import gzip
    with gzip.open(espace / outil.LIGNES, "rt", encoding="utf-8") as flux:
        assert sum(1 for _ in flux) == 12, "trois signaux, quatre durees"
    avant = (espace / outil.RESULTAT).read_bytes()
    capsys.readouterr()
    assert outil.main(["--mesurer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    assert "[DEJA FAIT]" in capsys.readouterr().out and (espace / outil.RESULTAT).read_bytes() == avant


def test_une_mesure_qui_ne_mesure_rien_n_ecrit_pas_de_resultat(tmp_path: Path, capsys) -> None:
    """Un resultat ne s'ecrit qu'une fois : un magasin absent ou un defaut de lecture ne doit pas consommer ce regard
    en ecrivant un resultat vide. Rien n'a ete vu, donc rien n'est ecrit, et la mesure pourra etre refaite."""
    jour = outil.debut_du_jour_ms("2026-11-13")
    _faux_coffre(tmp_path, minutes=3)                                      # les cotations s'arretent avant toute entree
    espace = tmp_path / "espace"
    _preparer_l_espace(espace, [_signal(signal_ms=jour + 30 * MINUTE)])
    assert outil.main(["--pre-enregistrer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    assert outil.main(["--mesurer", "--root", str(tmp_path), "--espace", str(espace)]) == 3
    assert "[RIEN A MESURER]" in capsys.readouterr().out
    assert not (espace / outil.RESULTAT).exists() and not (espace / outil.LIGNES).exists()
