"""Que devient le prix 1 a 8 heures apres un gros ordre ou un accord entre leaders ? Mesure sur les bougies du coffre.

INDICE DU 2/12/2026 (04:37) : apres un ordre de 10 000 USD ou plus, le prix va dans le sens du leader de +2,3 / +4,3 /
+9,8 / +14,6 points de base a 5 / 15 / 30 / 60 minutes ; le mouvement grandit avec la duree et atteint le cout d'un
aller-retour. Le corpus prepare ne garde les carnets qu'une heure apres chaque signal : au-dela, on lit les bougies de
5 minutes que le coffre contient deja (aucune requete).

Ce qui est verifie ici : l'entree se fait a l'OUVERTURE de la premiere bougie qui commence apres le delai de copie
(jamais avant), la sortie a l'ouverture de la bougie situee exactement la duree plus tard, un trou n'est pas comble ;
une bougie deposee deux fois ne compte qu'une fois ; le protocole est ecrit d'avance.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import derive_longue_apres_signal as outil  # noqa: E402

CINQ_MIN = 300_000
T0 = 1_795_046_400_000          # 19/11/2026 00:00 UTC, multiple de 5 minutes


def _bougies(ouvertures: dict[int, float]) -> outil.Bougies:
    b = outil.Bougies()
    for rang, prix in ouvertures.items():
        b.ajouter(T0 + rang * CINQ_MIN, prix, recu_ms=1)
    b.trier()
    return b


def test_l_entree_est_a_l_ouverture_de_la_premiere_bougie_apres_le_delai() -> None:
    bougies = _bougies({0: 100.0, 1: 101.0, 2: 102.0, 14: 104.04})
    signal = T0 + 4 * 60_000 + 30_000                     # 00:04:30 ; + 60 s de delai = 00:05:30 -> bougie de 00:10
    m = outil.mesurer_sur_bougies(bougies, signal, +1, horizons_ms=[3_600_000])
    assert m["entree_ms"] == T0 + 2 * CINQ_MIN, "la bougie de 00:05 a commence AVANT la fin du delai : pas elle"
    assert m["horizons"][3_600_000] == pytest.approx((104.04 - 102.0) / 102.0 * 1e4)


def test_une_vente_gagne_quand_le_prix_baisse_et_un_trou_n_est_pas_comble() -> None:
    bougies = _bougies({1: 100.0, 13: 99.0, 30: 50.0})           # rien a +2 h (rang 25) ; une bougie existe PLUS TARD
    m = outil.mesurer_sur_bougies(bougies, T0, -1, horizons_ms=[3_600_000, 7_200_000])
    assert m["horizons"][3_600_000] == pytest.approx(100.0)
    assert m["horizons"][7_200_000] is None, "pas de bougie a +2 h : non mesurable, on ne prend pas la suivante"


def test_sans_bougie_dans_les_dix_minutes_le_signal_n_est_pas_mesure() -> None:
    bougies = _bougies({5: 100.0, 17: 101.0})                     # premiere bougie 25 minutes apres le signal
    assert outil.mesurer_sur_bougies(bougies, T0, +1, horizons_ms=[3_600_000]) == {"refus": "PAS_DE_BOUGIE_A_L_ENTREE"}
    assert outil.mesurer_sur_bougies(outil.Bougies(), T0, +1, horizons_ms=[3_600_000]) == {"refus": "PAS_DE_BOUGIE_A_L_ENTREE"}


def test_une_bougie_deposee_deux_fois_ne_compte_qu_une_fois_et_la_derniere_recue_fait_foi() -> None:
    b = outil.Bougies()
    b.ajouter(T0, 100.0, recu_ms=10)
    b.ajouter(T0, 100.5, recu_ms=20)                              # meme bougie, relue plus tard par un autre lot
    b.ajouter(T0, 99.0, recu_ms=5)                                # version plus ancienne, lue apres : ignoree
    b.ajouter(T0 + CINQ_MIN, 0.0, recu_ms=1)                      # prix nul : illisible, ecartee
    b.trier()
    assert list(b.instants) == [T0] and list(b.ouvertures) == [100.5]


def test_le_protocole_est_ecrit_d_avance() -> None:
    p = outil.PROTOCOLE
    assert p["horizons_s"] == [3600, 7200, 14400, 28800] and p["dimensions"] == ["consensus", "taille"]
    assert p["delai_de_copie_ms"] == 60_000 and p["retard_max_entree_ms"] == 600_000
    assert p["frais_aller_retour_pb"] == 9.0 and p["ecart_suppose_aller_retour_pb"] == 2.0
    assert p["seuils"] == outil.fines.PROTOCOLE["seuils"]
    assert p["regle"] == outil.base.PROTOCOLE["regle"]
    assert p["decouverte_jours_utc"] == outil.base.PROTOCOLE["decouverte_jours_utc"]


# ------------------------------------------------------------------------------------ le test en avant gele

def test_le_test_en_avant_ne_garde_que_la_case_gelee_et_des_jours_posterieurs_au_gel() -> None:
    """PISTE DU 2/12/2026 (exploratoire) : suivre les ordres de 10 000 USD ou plus et tenir 8 heures. Net +18,7 puis
    +27,6 pb sur les deux periodes, intervalle [-37 ; +76] ; relatif au BTC +35 puis +28 pb. Vue apres 300 tests sur
    les memes dix jours, avec une liste de leaders peut-etre choisie sur leurs gains recents : seule une mesure sur
    des jours POSTERIEURS au gel, avec les leaders geles, peut la confirmer."""
    avant = outil.PROTOCOLE_EN_AVANT
    assert avant["duree_s"] == 28800 and avant["taille_min_usd"] == 10_000.0 and avant["sens"] == "suivi"
    assert avant["jours_de_test"] == {"a_partir_du": "2026-12-03", "au_plus": 45}
    assert avant["jours_de_test_min"] == 28 and avant["grappes_min"] == 1000
    assert avant["cout_aller_retour_pb"] == 11.0 and avant["niveau"] == 0.99
    geles = {"0xa", "0xb"}

    def ligne(jour: str, taille: float, leader: str) -> dict:
        return {"jour": jour, "notionnel_usd": taille, "vault": leader}

    assert outil.retenue_en_avant(ligne("2026-12-03", 10_000.0, "0xa"), geles) is True
    assert outil.retenue_en_avant(ligne("2026-12-02", 50_000.0, "0xa"), geles) is False, "jour d'avant le gel"
    assert outil.retenue_en_avant(ligne("2026-12-10", 9_999.0, "0xa"), geles) is False, "ordre trop petit"
    assert outil.retenue_en_avant(ligne("2026-12-10", 50_000.0, "0xnouveau"), geles) is False, "leader ajoute apres le gel"
    assert outil.retenue_en_avant(ligne("2026-12-10", float("nan"), "0xb"), geles) is False


def test_le_test_en_avant_refuse_de_regarder_avant_vingt_huit_jours() -> None:
    """Puissance : l'ecart-type d'une grappe de 8 heures vaut environ 260 pb ; pour qu'un net de +20 pb ait une borne
    basse a 99 % positive il faut ~1 100 grappes, soit un mois a 37 grappes par jour. Un regard a dix jours rendrait
    « rien » a coup sur et brulerait le resultat, qui ne s'ecrit qu'une fois."""
    jours = [f"2026-12-{j:02d}" for j in range(3, 31)]                       # 28 jours : du 3 au 30/12
    assert outil.trop_tot([{"jour": j} for j in jours[:-1]]) is True
    assert outil.trop_tot([{"jour": j} for j in jours]) is False
    assert outil.trop_tot([{"jour": "2026-11-28"}, {"jour": "2026-12-03"}]) is True, "les jours d'avant le gel ne comptent pas"


def test_le_jugement_en_avant_demande_assez_de_grappes_et_une_borne_basse_positive() -> None:
    assez = outil.PROTOCOLE_EN_AVANT["grappes_min"]
    assert outil.juger_en_avant({"n": assez, "moyenne": 12.0, "bas": 0.5, "haut": 24.0}) == "CANDIDAT_A_REJOUER_SUR_DE_VRAIS_CARNETS"
    assert outil.juger_en_avant({"n": assez, "moyenne": 12.0, "bas": -0.5, "haut": 24.0}) == "RIEN"
    assert outil.juger_en_avant({"n": assez - 1, "moyenne": 40.0, "bas": 5.0, "haut": 80.0}) == "TROP_PEU_DE_GRAPPES"
    assert outil.juger_en_avant({"n": 0, "moyenne": None, "bas": None, "haut": None}) == "TROP_PEU_DE_GRAPPES"


# --------------------------------------------------------------- le controle hors echantillon sur 13-18/11

def test_le_controle_hors_echantillon_applique_la_regle_gelee_sans_rien_choisir() -> None:
    """Les jours du 13 au 18/11 n'ont jamais ete regardes pour cette piste. Meme regle que le test en avant (taille,
    duree, sens, cout) ; aucun reglage libre. Peu de grappes attendues : le jugement dit d'abord le SIGNE."""
    hors, avant = outil.PROTOCOLE_HORS_ECHANTILLON, outil.PROTOCOLE_EN_AVANT
    for cle in ("duree_s", "taille_min_usd", "sens", "cout_aller_retour_pb", "niveau", "tirages", "graine",
                "delai_de_copie_ms", "retard_max_entree_ms", "prix"):
        assert hors[cle] == avant[cle], cle
    assert hors["corpus"] == "runtime/labo_phase1" and hors["grappes_min"] == 30
    assert outil.juger_hors_echantillon({"n": 120, "moyenne": 15.0, "bas": 0.2, "haut": 30.0}) == "MEME_SIGNE_ET_SIGNIFICATIF"
    assert outil.juger_hors_echantillon({"n": 120, "moyenne": 15.0, "bas": -9.0, "haut": 40.0}) == "MEME_SIGNE"
    assert outil.juger_hors_echantillon({"n": 120, "moyenne": -3.0, "bas": -30.0, "haut": 25.0}) == "CONTREDIT"
    assert outil.juger_hors_echantillon({"n": 29, "moyenne": 50.0, "bas": 5.0, "haut": 90.0}) == "TROP_PEU_DE_GRAPPES"
    assert outil.juger_hors_echantillon({"n": 0, "moyenne": None, "bas": None, "haut": None}) == "TROP_PEU_DE_GRAPPES"


# --------------------------------------------------------------- le mouvement des 8 heures qui PRECEDENT l'entree

def test_le_mouvement_passe_s_arrete_une_bougie_avant_l_entree() -> None:
    """Si le passe et la suite partageaient le prix d'entree, le bruit de ce prix fabriquerait un faux retournement
    (trop haut d'un cote = trop bas de l'autre). Le passe s'arrete donc a l'ouverture de la bougie precedente."""
    bougies = _bougies({0: 100.0, 12: 102.0, 13: 150.0})          # entree au rang 13 : le passe d'une heure va du rang 0 au rang 12
    assert outil.mouvement_passe(bougies, T0 + 13 * CINQ_MIN, 3_600_000) == pytest.approx(200.0)
    assert outil.mouvement_passe(bougies, T0 + 14 * CINQ_MIN, 3_600_000) is None, "pas de bougie une heure plus tot : non mesurable"
    assert outil.mouvement_passe(outil.Bougies(), T0, 3_600_000) is None


def test_la_lecture_des_bougies_du_coffre_peut_ne_garder_que_certains_instants(tmp_path: Path) -> None:
    """Toutes les bougies de tous les coins sur un mois font plusieurs millions de lignes. Une mesure qui ne lit que
    la grille de 8 heures n'en garde que deux par fenetre : le reste n'entre pas en memoire."""
    import gzip
    import json

    coffre = tmp_path / "runtime" / "coffre_certifie"
    (coffre / "candle").mkdir(parents=True)
    lignes = [{"coin": coin, "interval": "5m", "t_ms": T0 + rang * CINQ_MIN, "o": 100.0 + rang, "recv_ms": 1}
              for coin in ("ETH", "SOL") for rang in range(4)]
    lignes.append({"coin": "ETH", "interval": "1h", "t_ms": T0 + CINQ_MIN, "o": 1.0, "recv_ms": 9})     # autre pas : ignoree
    with gzip.open(coffre / "candle" / "candles_5m_a.jsonl.gz", "wt", encoding="utf-8") as flux:
        flux.writelines(json.dumps(ligne) + "\n" for ligne in lignes)
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [
        {"famille": "candle", "shard": "runtime/coffre_certifie/candle/candles_5m_a.jsonl.gz",
         "ts_min_ms": T0, "ts_max_ms": T0 + 3 * CINQ_MIN}]}), encoding="utf-8")
    muet = lambda _message: None  # noqa: E731

    un_coin = outil._lire_les_bougies(tmp_path, {"ETH"}, T0, T0 + 3 * CINQ_MIN, muet)
    assert list(un_coin) == ["ETH"] and list(un_coin["ETH"].ouvertures) == [100.0, 101.0, 102.0, 103.0]
    grille = outil._lire_les_bougies(tmp_path, outil.TOUS_LES_COINS, T0, T0 + 3 * CINQ_MIN, muet,
                                     garder_instant=lambda instant: (instant - T0) % (2 * CINQ_MIN) == 0)
    assert sorted(grille) == ["ETH", "SOL"] and list(grille["SOL"].instants) == [T0, T0 + 2 * CINQ_MIN]


def test_apres_la_fin_du_coffre_les_bougies_viennent_du_ruban_du_meme_outil(tmp_path: Path) -> None:
    """14/12/2026 : le coffre est figé (place disque). Ses bougies de 5 minutes venaient d'un ruban écrit par
    ``backfill_candles_vaults`` (source REST_BACKFILL_5M) ; ce même ruban continue. Il n'est lu qu'APRÈS la dernière
    bougie du coffre : sur les jours du coffre, rien ne change, même si le ruban porte une autre version."""
    import gzip
    import json

    coffre = tmp_path / "runtime" / "coffre_certifie"
    (coffre / "candle").mkdir(parents=True)
    with gzip.open(coffre / "candle" / "candles_5m_a.jsonl.gz", "wt", encoding="utf-8") as flux:
        flux.writelines(json.dumps({"coin": "ETH", "interval": "5m", "t_ms": T0 + r * CINQ_MIN, "o": 100.0 + r,
                                    "recv_ms": 1}) + "\n" for r in range(2))
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [
        {"famille": "candle", "shard": "runtime/coffre_certifie/candle/candles_5m_a.jsonl.gz",
         "ts_min_ms": T0, "ts_max_ms": T0 + CINQ_MIN}]}), encoding="utf-8")
    ruban = tmp_path / outil.RUBAN_DES_BOUGIES_5M
    ruban.parent.mkdir(parents=True)
    ruban.write_text("".join(json.dumps(ligne) + "\n" for ligne in [
        {"coin": "ETH", "interval": "5m", "t_ms": T0 + CINQ_MIN, "o": 999.0, "recv_ms": 50},       # jour du coffre
        {"coin": "ETH", "interval": "5m", "t_ms": T0 + 2 * CINQ_MIN, "o": 102.0, "recv_ms": 50},
        {"coin": "ETH", "interval": "1h", "t_ms": T0 + 3 * CINQ_MIN, "o": 7.0, "recv_ms": 50},       # autre pas
        {"coin": "SOL", "interval": "5m", "t_ms": T0 + 3 * CINQ_MIN, "o": 30.0, "recv_ms": 50}]), encoding="utf-8")
    messages: list[str] = []
    lues = outil._lire_les_bougies(tmp_path, {"ETH", "SOL"}, T0, T0 + 3 * CINQ_MIN, messages.append)
    assert list(lues["ETH"].ouvertures) == [100.0, 101.0, 102.0], "le coffre fait foi sur ses jours"
    assert list(lues["SOL"].instants) == [T0 + 3 * CINQ_MIN]
    assert any("ruban" in m for m in messages)
