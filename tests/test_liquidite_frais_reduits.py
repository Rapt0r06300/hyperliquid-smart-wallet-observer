"""Etre celui d'en face : que gagne le dollar PASSIF sur les marches a frais reduits, aux bons frais ? (2/12/2026)

POURQUOI. Deux mesures du meme soir : copier les leaders n'y gagne rien, et le prix revient bien apres un mouvement
rapide (de 1 a 6,6 pb) mais ce retour vaut le cout d'un ordre au marche. Un retour de quelques pb ne se capte pas en
traversant l'ecart : il se capte en etant celui d'en face. La mesure du 29/11 (``tools/marquage_passif.py``) avait
conclu « le dollar passif moyen perd 1,9 pb a 5 minutes » en retirant 1,5 pb de frais sur tous les marches ; sur les
contrats en mode « growth » un ordre passif coute 0,3 pb. La question n'a donc jamais ete posee aux bons frais.

CE QUI EST VERIFIE ICI :
  * le vendeur passif a vendu au prix moyen paye par les acheteurs agressifs de la minute, l'acheteur passif a achete
    au prix moyen recu par les vendeurs agressifs ;
  * sa valeur se lit a la vraie cotation situee la duree apres la FIN de la minute ; s'il sort au marche il traite au
    prix vendeur (ou acheteur) et paie les frais du preneur ; s'il sort en passif il est suppose servi au milieu ;
  * « apres un mouvement » ne compte que le cote qui s'oppose a un mouvement DEJA VU a la fin de la minute d'avant ;
  * une minute sans cotation juste avant, a l'ecart trop large, trop peu traitee ou sans cotation a l'heure ne compte pas ;
  * le protocole est fige, s'ecrit une fois, la mesure aussi ; une case positive n'est qu'une borne haute.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import liquidite_frais_reduits as outil  # noqa: E402
import marches_frais_reduits as frais  # noqa: E402

MINUTE = 60_000
TABLE = {"xyz:NVDA": {"multiplicateur": 0.2, "mesures": 4, "reduit": True},
         "xyz:GOLD": {"multiplicateur": 2.0, "mesures": 4, "reduit": False}}


def _cotations(prix: list[float | None], *, debut_minute: int = 100, ecart_pb: float = 1.0):
    lignes = []
    for i, milieu in enumerate(prix):
        if milieu is None:
            continue
        demi = milieu * ecart_pb / 2e4
        lignes.append(("xyz:NVDA", (debut_minute + i) * MINUTE + 50_000, milieu - demi, milieu + demi))
    return frais.cotations(lignes)["xyz:NVDA"]


def _minute(minute: int, *, achat_usd: float = 0.0, achat_prix: float = 100.0, vente_usd: float = 0.0, vente_prix: float = 100.0) -> tuple:
    """(minute, dollars achetes par les agressifs, quantite, dollars vendus par les agressifs, quantite)."""
    return (minute, achat_usd, achat_usd / achat_prix if achat_usd else 0.0, vente_usd, vente_usd / vente_prix if vente_usd else 0.0)


def _une(lignes: list[dict], cote: str, duree_min: int = 5) -> dict:
    choisies = [x for x in lignes if x["cote"] == cote and x["duree_min"] == duree_min]
    assert len(choisies) == 1, choisies
    return choisies[0]


def test_le_vendeur_passif_vend_au_prix_des_acheteurs_agressifs_et_se_valorise_a_la_cotation_d_apres() -> None:
    """Prix immobile a 100, ecart 1 pb (99,995 / 100,005). A la minute 110 les acheteurs agressifs paient 100,005 : le
    vendeur passif a vendu 0,5 pb au-dessus du milieu. Cinq minutes apres la fin de la minute : valeur +0,5 pb ; sorti
    en passif (suppose servi au milieu) : 0,5 - 0,6 = -0,1 ; sorti au marche (rachat a 100,005) : 0 - 1,2 = -1,2."""
    carnets = _cotations([100.0] * 80)
    lignes = outil.valeurs_du_dollar_passif("xyz:NVDA", [_minute(110, achat_usd=5_000.0, achat_prix=100.005)], carnets,
                                            multiplicateur=0.2)
    vendeur = _une(lignes, "VENDEUR_PASSIF")
    assert vendeur["fin_ms"] == 111 * MINUTE and vendeur["usd"] == 5_000.0
    assert vendeur["valeur_pb"] == pytest.approx(0.5, abs=1e-3)
    assert vendeur["net_sortie_passive_pb"] == pytest.approx(-0.1, abs=1e-3)
    assert vendeur["net_sortie_au_marche_pb"] == pytest.approx(-1.2, abs=1e-3)
    assert {x["duree_min"] for x in lignes} == {5, 30, 60} and all(x["cote"] == "VENDEUR_PASSIF" for x in lignes)


def test_l_acheteur_passif_achete_au_prix_des_vendeurs_agressifs() -> None:
    """Les vendeurs agressifs recoivent 99,995 ; le prix monte ensuite a 100,04 (acheteur 100,035) : l'acheteur passif
    vaut +4,5 pb ; sorti au marche a 100,035 : +4,0 - 1,2 = +2,8."""
    carnets = _cotations([100.0] * 12 + [100.04] * 70)
    acheteur = _une(outil.valeurs_du_dollar_passif(
        "xyz:NVDA", [_minute(110, vente_usd=2_000.0, vente_prix=99.995)], carnets, multiplicateur=0.2), "ACHETEUR_PASSIF")
    assert acheteur["valeur_pb"] == pytest.approx(4.5, abs=0.01)
    assert acheteur["net_sortie_au_marche_pb"] == pytest.approx(4.0 - 1.2, abs=0.01)


def test_apres_un_mouvement_seul_le_cote_qui_s_y_oppose_est_compte_et_le_mouvement_est_deja_vu() -> None:
    """+15 pb entre les minutes 104 et 109 (vu a la FIN de la minute 109). A la minute 110, le vendeur passif s'oppose
    a la hausse : il est dans la classe « apres un mouvement » ; l'acheteur passif de la meme minute n'y est pas."""
    carnets = _cotations([100.0] * 9 + [100.15] * 80)                       # la minute 109 cote deja 100,15
    lignes = outil.valeurs_du_dollar_passif(
        "xyz:NVDA", [_minute(110, achat_usd=5_000.0, achat_prix=100.155, vente_usd=5_000.0, vente_prix=100.145)], carnets,
        multiplicateur=0.2)
    vendeur, acheteur = _une(lignes, "VENDEUR_PASSIF"), _une(lignes, "ACHETEUR_PASSIF")
    assert vendeur["mouvement_avant_pb"] == pytest.approx(15.0, abs=1e-6)
    assert outil.classes(vendeur) == ["TOUS", "APRES_UN_MOUVEMENT_DE_10_PB"]
    assert outil.classes(acheteur) == ["TOUS"]
    assert outil.classes({**acheteur, "mouvement_avant_pb": -25.0}) == [
        "TOUS", "APRES_UN_MOUVEMENT_DE_10_PB", "APRES_UN_MOUVEMENT_DE_20_PB"]
    assert outil.classes({**vendeur, "mouvement_avant_pb": float("nan")}) == ["TOUS"]


def test_un_mouvement_pendant_la_minute_elle_meme_ne_compte_pas() -> None:
    """Le saut a lieu PENDANT la minute 110 (la cotation de 109 est encore a 100) : a l'instant de poser l'ordre rien
    n'etait visible. Classer ce vendeur « apres un mouvement » lirait l'avenir."""
    carnets = _cotations([100.0] * 10 + [100.15] * 80)
    vendeur = _une(outil.valeurs_du_dollar_passif(
        "xyz:NVDA", [_minute(110, achat_usd=5_000.0, achat_prix=100.10)], carnets, multiplicateur=0.2), "VENDEUR_PASSIF")
    assert vendeur["mouvement_avant_pb"] == pytest.approx(0.0, abs=1e-6) and outil.classes(vendeur) == ["TOUS"]


def test_ce_qui_ne_se_mesure_pas_ne_compte_pas() -> None:
    plat = [100.0] * 80
    # trop peu traite (moins de 1 000 USD de ce cote)
    assert outil.valeurs_du_dollar_passif("xyz:NVDA", [_minute(110, achat_usd=999.0)], _cotations(plat), multiplicateur=0.2) == []
    # pas de cotation a la minute d'avant
    sans_avant = plat.copy()
    sans_avant[9] = None
    assert outil.valeurs_du_dollar_passif("xyz:NVDA", [_minute(110, achat_usd=5_000.0)], _cotations(sans_avant), multiplicateur=0.2) == []
    # ecart trop large juste avant
    assert outil.valeurs_du_dollar_passif("xyz:NVDA", [_minute(110, achat_usd=5_000.0)], _cotations(plat, ecart_pb=3.5),
                                          multiplicateur=0.2) == []
    # pas de cotation a l'heure pour la sortie (la serie s'arrete)
    assert outil.valeurs_du_dollar_passif("xyz:NVDA", [_minute(110, achat_usd=5_000.0)], _cotations([100.0] * 12), multiplicateur=0.2) == []


def test_une_cotation_trop_tardive_ne_sert_pas_de_prix_pour_cette_duree() -> None:
    """Cinq minutes apres la fin de la minute 110 (donc a la minute 116) les cotations manquent pendant cinq minutes :
    la premiere disponible arrive 4 minutes trop tard. Elle n'est pas prise pour un prix a 5 minutes ; les durees de
    30 et 60 minutes ont leur cotation a l'heure."""
    carnets = _cotations([100.0] * 16 + [None] * 5 + [100.0] * 70)
    lignes = outil.valeurs_du_dollar_passif("xyz:NVDA", [_minute(110, achat_usd=5_000.0)], carnets, multiplicateur=0.2)
    assert sorted(x["duree_min"] for x in lignes) == [30, 60]


def test_les_frais_suivent_le_multiplicateur_du_marche() -> None:
    """Sur un marche au tarif normal (multiplicateur 1) : passif 1,5 pb, preneur 4,5 pb ; sortie au marche = -6,0."""
    carnets = _cotations([100.0] * 80)
    vendeur = _une(outil.valeurs_du_dollar_passif("xyz:NVDA", [_minute(110, achat_usd=5_000.0, achat_prix=100.005)], carnets,
                                                  multiplicateur=1.0), "VENDEUR_PASSIF")
    assert vendeur["net_sortie_au_marche_pb"] == pytest.approx(0.0 - 6.0, abs=1e-3)
    assert vendeur["net_sortie_passive_pb"] == pytest.approx(0.5 - 3.0, abs=1e-3)


def test_le_protocole_est_fige() -> None:
    p = outil.PROTOCOLE
    assert p["horizons_min"] == [5, 30, 60] and p["recul_min"] == 5 and p["seuils_pb"] == [10.0, 20.0]
    assert p["classes"] == ["TOUS", "APRES_UN_MOUVEMENT_DE_10_PB", "APRES_UN_MOUVEMENT_DE_20_PB"]
    assert p["dollars_min_par_minute"] == 1_000.0 and p["ecart_max_avant_pb"] == 3.0
    assert p["retard_max_des_cotations_ms"] == 120_000
    assert p["frais_passif_de_base_pb"] == 1.5 and p["frais_preneur_de_base_pb"] == 4.5
    assert p["decision"] == "net_sortie_au_marche_pb"
    assert p["decouverte_jours_utc"] == frais.PROTOCOLE["decouverte_jours_utc"]
    assert p["confirmation_jours_utc"] == frais.PROTOCOLE["confirmation_jours_utc"]
    assert p["regle"] == frais.PROTOCOLE["regle"]


def _faux_monde(racine: Path, prix: list[float], minutes_traitees: list[tuple]) -> Path:
    """Coffre, magasin de cotations et magasin de flux minuscules, sur xyz:NVDA, a partir du 13/11/2026 00:00 UTC."""
    import numpy as np

    jour = frais.debut_du_jour_ms("2026-11-13")
    m0 = jour // MINUTE
    index = {"shards": [
        {"famille": "bbo", "sha256": "aa" * 32, "shard": "x/bbo.jsonl.gz", "ts_min_ms": jour, "ts_max_ms": jour + len(prix) * MINUTE},
        {"famille": "trades_marche", "sha256": "bb" * 32, "shard": "x/trades.jsonl.gz", "ts_min_ms": jour, "ts_max_ms": jour + len(prix) * MINUTE}]}
    (racine / "runtime" / "coffre_certifie").mkdir(parents=True)
    (racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text(json.dumps(index), encoding="utf-8")
    (racine / frais.MAGASIN_BBO).mkdir(parents=True)
    milieux, rangs = np.array(prix, dtype=float), np.arange(len(prix), dtype=np.int64)
    np.savez_compressed(
        racine / frais.MAGASIN_BBO / f"{'aa' * 32}.npz", rejets=np.array([0]), q_places=np.array(["HL"]),
        q_coins=np.array(["xyz:NVDA"]), q_place=np.zeros(len(prix), dtype=np.int16), q_coin=np.zeros(len(prix), dtype=np.int32),
        q_minute=m0 + rangs, q_ts_fin=(jour + rangs * MINUTE + 50_000).astype(float),
        q_bid_fin=milieux * (1 - 0.5e-4), q_ask_fin=milieux * (1 + 0.5e-4))
    (racine / outil.MAGASIN_FLUX).mkdir(parents=True)
    t = minutes_traitees
    np.savez_compressed(
        racine / outil.MAGASIN_FLUX / f"{'bb' * 32}.npz", coins=np.array(["BTC", "xyz:NVDA"]),
        coin=np.ones(len(t), dtype=np.int32), minute=np.array([m0 + x[0] for x in t], dtype=np.int64),
        achat_usd=np.array([x[1] for x in t]), achat_qte=np.array([x[2] for x in t]),
        vente_usd=np.array([x[3] for x in t]), vente_qte=np.array([x[4] for x in t]),
        n=np.ones(len(t)), dernier_prix=np.full(len(t), 100.0), plus_gros_usd=np.full(len(t), 1.0), rejets=np.array([0]))
    espace = racine / "espace"
    espace.mkdir()
    (espace / frais.TABLE_DES_FRAIS).write_text(json.dumps({"table": TABLE, "empreinte_sha256": "f" * 64}), encoding="utf-8")
    return espace


def test_de_bout_en_bout_la_mesure_lit_les_deux_magasins_et_ne_se_refait_pas(tmp_path: Path, capsys) -> None:
    espace = _faux_monde(tmp_path, [100.0] * 200, [_minute(k, achat_usd=5_000.0, achat_prix=100.005) for k in (20, 40, 41)])
    assert outil.main(["--mesurer", "--root", str(tmp_path), "--espace", str(espace)]) == 2
    assert "[REFUS]" in capsys.readouterr().out
    assert outil.main(["--pre-enregistrer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    assert outil.main(["--pre-enregistrer", "--root", str(tmp_path), "--espace", str(espace)]) == 2
    assert outil.main(["--mesurer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    resultat = json.loads((espace / outil.RESULTAT).read_text(encoding="utf-8"))
    assert resultat["tests"] == 9 and resultat["conclusion"] == "AUCUNE_BORNE_HAUTE_POSITIVE"
    cinq = resultat["horizons"]["5"]["TOUS"]["decouverte"]
    assert cinq["observations"] == 3 and cinq["grappes"] == 2, "les minutes 40 et 41 tombent dans la meme fenetre de 5 minutes"
    assert cinq["net_sortie_au_marche"]["moyenne"] == pytest.approx(-1.2, abs=1e-3)
    assert cinq["net_sortie_passive"]["moyenne"] == pytest.approx(-0.1, abs=1e-3)
    assert cinq["valeur_moyenne_pb"] == pytest.approx(0.5, abs=1e-3)
    avant = (espace / outil.RESULTAT).read_bytes()
    capsys.readouterr()
    assert outil.main(["--mesurer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    assert "[DEJA FAIT]" in capsys.readouterr().out and (espace / outil.RESULTAT).read_bytes() == avant


def test_une_mesure_sans_observation_n_ecrit_rien(tmp_path: Path, capsys) -> None:
    espace = _faux_monde(tmp_path, [100.0] * 200, [_minute(20, achat_usd=10.0)])                 # trop peu traite
    assert outil.main(["--pre-enregistrer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    assert outil.main(["--mesurer", "--root", str(tmp_path), "--espace", str(espace)]) == 3
    assert "[RIEN A MESURER]" in capsys.readouterr().out and not (espace / outil.RESULTAT).exists()
