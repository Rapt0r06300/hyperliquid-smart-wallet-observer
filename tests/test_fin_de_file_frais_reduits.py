"""L'epreuve « fin de file » : la borne haute du dollar passif survit-elle a un ordre servi en dernier ? (2/12/2026)

CE QUI VIENT D'ETRE MESURE. Sur les marches a frais reduits, le dollar passif MOYEN qui s'oppose a un mouvement d'au
moins 20 pb gagne +2,3 puis +5,5 pb en 30 minutes, sortie au marche comprise (``tools/liquidite_frais_reduits.py``).
C'est une borne haute : un petit ordre arrive en fin de file n'est servi que si tout le niveau de prix est consomme,
donc quand le prix continue contre lui.

L'EPREUVE. A la fin d'une minute qui montre un mouvement d'au moins 10 pb en cinq minutes, on pose UN ordre passif du
cote qui s'y oppose, au meilleur prix cote a cet instant, pour la minute suivante seulement. Il n'est compte servi que
si les agresseurs de cette minute ont traite, EN MOYENNE, au-dela de son prix : des transactions ont alors eu lieu
strictement au-dela, donc tout le niveau a ete consomme, y compris le dernier de la file. Il est servi A SON PRIX (pas
au prix moyen de la minute). Les ordres non servis ne coutent rien et ne rapportent rien.

CE QUI EST VERIFIE ICI : le prix de l'ordre est connu AVANT la minute ; la regle de service ; le prix de service ; la
variante stricte (le prix finit la minute au-dela de l'ordre) ; les comptes (poses, servis) ; le protocole fige.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import fin_de_file_frais_reduits as outil  # noqa: E402
import liquidite_frais_reduits as liquidite  # noqa: E402
import marches_frais_reduits as frais  # noqa: E402

MINUTE = 60_000
TABLE = {"xyz:NVDA": {"multiplicateur": 0.2, "mesures": 4, "reduit": True}}


def _cotations(prix: list[float | None], *, debut_minute: int = 100, ecart_pb: float = 1.0):
    lignes = []
    for i, milieu in enumerate(prix):
        if milieu is None:
            continue
        demi = milieu * ecart_pb / 2e4
        lignes.append(("xyz:NVDA", (debut_minute + i) * MINUTE + 50_000, milieu - demi, milieu + demi))
    return frais.cotations(lignes)["xyz:NVDA"]


def _flux(minute: int, *, achat_usd: float = 0.0, achat_prix: float = 100.0, vente_usd: float = 0.0, vente_prix: float = 100.0) -> tuple:
    return (minute, achat_usd, achat_usd / achat_prix if achat_usd else 0.0, vente_usd, vente_usd / vente_prix if vente_usd else 0.0)


#: +20 pb entre la minute 104 et la minute 109 (prix 100 -> 100,20), puis le prix revient a 100,12 a partir de 112.
#: Cinq fins de minute montrent donc un mouvement d'au moins 10 pb sur cinq minutes : 109, 110, 111 (+20 pb), puis 112
#: et 113 (+12 pb, le prix n'est pas encore revenu a son niveau d'il y a cinq minutes). Cinq ordres sont poses.
HAUSSE = [100.0] * 9 + [100.20] * 3 + [100.12] * 80


def test_l_ordre_est_pose_au_prix_vendeur_connu_avant_la_minute_et_servi_a_ce_prix() -> None:
    """Fin de la minute 109 : +20 pb en cinq minutes, prix vendeur 100,20501. Ordre de vente pose a ce prix pour la
    minute 110. Les acheteurs agressifs y paient 100,23 en moyenne : au-dela de l'ordre, il est servi, A 100,20501.
    Trente minutes apres la fin de la minute le prix vendeur vaut 100,12501 : +8 pb, moins 1,2 pb de frais."""
    lignes, comptes = outil.ordres_en_fin_de_file(
        "xyz:NVDA", [_flux(110, achat_usd=5_000.0, achat_prix=100.23)], _cotations(HAUSSE), multiplicateur=0.2)
    trente = [x for x in lignes if x["duree_min"] == 30]
    assert len(trente) == 1 and comptes["ORDRES_POSES"] == 5, "cinq fins de minute montrent le mouvement, une seule minute est traitee"
    assert comptes["ORDRES_SERVIS"] == 1
    ligne = trente[0]
    assert ligne["cote"] == "VENDEUR_PASSIF" and ligne["fin_ms"] == 111 * MINUTE
    assert ligne["prix_de_l_ordre"] == pytest.approx(100.20 * (1 + 0.5e-4))
    assert ligne["mouvement_avant_pb"] == pytest.approx(20.0, abs=1e-6)
    gain = (100.20 * (1 + 0.5e-4) - 100.12 * (1 + 0.5e-4)) / (100.12 * (1 + 0.5e-4)) * 1e4
    assert ligne["net_sortie_au_marche_pb"] == pytest.approx(gain - 1.2, abs=1e-6)
    assert ligne["strict"] is False, "a la fin de la minute 110 le prix acheteur (100,195) est sous l'ordre"


def test_un_ordre_que_le_prix_n_a_pas_depasse_n_est_pas_servi() -> None:
    """Les acheteurs agressifs ont paye 100,205 en moyenne : exactement le niveau de l'ordre, pas au-dela. Le premier
    de la file a pu etre servi ; le dernier, on n'en sait rien : il n'est pas compte."""
    lignes, comptes = outil.ordres_en_fin_de_file(
        "xyz:NVDA", [_flux(110, achat_usd=5_000.0, achat_prix=100.20 * (1 + 0.5e-4))], _cotations(HAUSSE), multiplicateur=0.2)
    assert lignes == [] and comptes["ORDRES_POSES"] == 5 and comptes["ORDRES_SERVIS"] == 0


def test_trop_peu_de_volume_au_dela_de_l_ordre_ne_sert_pas() -> None:
    lignes, comptes = outil.ordres_en_fin_de_file(
        "xyz:NVDA", [_flux(110, achat_usd=900.0, achat_prix=100.30)], _cotations(HAUSSE), multiplicateur=0.2)
    assert lignes == [] and comptes["ORDRES_SERVIS"] == 0


def test_apres_une_baisse_l_ordre_est_un_achat_au_prix_acheteur() -> None:
    baisse = [100.0] * 9 + [99.80] * 3 + [99.88] * 80
    lignes, _comptes = outil.ordres_en_fin_de_file(
        "xyz:NVDA", [_flux(110, vente_usd=5_000.0, vente_prix=99.77)], _cotations(baisse), multiplicateur=0.2)
    ligne = [x for x in lignes if x["duree_min"] == 30][0]
    assert ligne["cote"] == "ACHETEUR_PASSIF" and ligne["prix_de_l_ordre"] == pytest.approx(99.80 * (1 - 0.5e-4))
    assert ligne["net_sortie_au_marche_pb"] == pytest.approx(
        (99.88 * (1 - 0.5e-4) - 99.80 * (1 - 0.5e-4)) / (99.80 * (1 - 0.5e-4)) * 1e4 - 1.2, abs=1e-6)


def test_la_variante_stricte_exige_que_le_prix_finisse_la_minute_au_dela_de_l_ordre() -> None:
    """Le prix continue : a la fin de la minute 110 l'acheteur cote 100,245, au-dela de l'ordre de vente (100,205).
    C'est le pire cas pour le vendeur, et c'est celui ou il est sur d'avoir ete servi."""
    continue_ = [100.0] * 9 + [100.20] + [100.25] * 2 + [100.12] * 80
    lignes, comptes = outil.ordres_en_fin_de_file(
        "xyz:NVDA", [_flux(110, achat_usd=5_000.0, achat_prix=100.24)], _cotations(continue_), multiplicateur=0.2)
    ligne = [x for x in lignes if x["duree_min"] == 30][0]
    assert ligne["strict"] is True and comptes["ORDRES_SERVIS_STRICTS"] == 1
    assert outil.classes(ligne) == ["APRES_UN_MOUVEMENT_DE_10_PB", "APRES_UN_MOUVEMENT_DE_20_PB",
                                    "APRES_UN_MOUVEMENT_DE_10_PB_STRICT", "APRES_UN_MOUVEMENT_DE_20_PB_STRICT"]


def test_pas_d_ordre_sans_mouvement_ni_quand_l_ecart_est_trop_large() -> None:
    lignes, comptes = outil.ordres_en_fin_de_file(
        "xyz:NVDA", [_flux(110, achat_usd=5_000.0, achat_prix=100.30)], _cotations([100.0] * 90), multiplicateur=0.2)
    assert lignes == [] and comptes["ORDRES_POSES"] == 0
    lignes, comptes = outil.ordres_en_fin_de_file(
        "xyz:NVDA", [_flux(110, achat_usd=5_000.0, achat_prix=100.30)], _cotations(HAUSSE, ecart_pb=3.5), multiplicateur=0.2)
    assert lignes == [] and comptes["ORDRES_POSES"] == 0


def test_les_classes_suivent_l_ampleur_du_mouvement() -> None:
    assert outil.classes({"mouvement_avant_pb": 12.0, "strict": False}) == ["APRES_UN_MOUVEMENT_DE_10_PB"]
    assert outil.classes({"mouvement_avant_pb": -20.0, "strict": False}) == [
        "APRES_UN_MOUVEMENT_DE_10_PB", "APRES_UN_MOUVEMENT_DE_20_PB"]


def test_le_protocole_est_fige_et_reprend_celui_de_la_borne_haute() -> None:
    p = outil.PROTOCOLE
    for cle in ("horizons_min", "recul_min", "seuils_pb", "dollars_min_par_minute", "ecart_max_avant_pb",
                "retard_max_des_cotations_ms", "frais_passif_de_base_pb", "frais_preneur_de_base_pb", "decision",
                "decouverte_jours_utc", "confirmation_jours_utc", "regle"):
        assert p[cle] == liquidite.PROTOCOLE[cle], cle
    assert p["classes"] == ["APRES_UN_MOUVEMENT_DE_10_PB", "APRES_UN_MOUVEMENT_DE_20_PB",
                            "APRES_UN_MOUVEMENT_DE_10_PB_STRICT", "APRES_UN_MOUVEMENT_DE_20_PB_STRICT"]
    assert p["duree_de_l_ordre_min"] == 1
    assert p["depassement_min_relatif"] == 1e-7, "un prix moyen egal au niveau, a l'arrondi pres, n'est pas un depassement"


def test_de_bout_en_bout(tmp_path: Path, capsys) -> None:
    import numpy as np

    jour = frais.debut_du_jour_ms("2026-11-13")
    m0 = jour // MINUTE
    prix = [100.0] * 9 + [100.20] * 3 + [100.12] * 150
    index = {"shards": [
        {"famille": "bbo", "sha256": "aa" * 32, "shard": "x/bbo.jsonl.gz", "ts_min_ms": jour, "ts_max_ms": jour + len(prix) * MINUTE},
        {"famille": "trades_marche", "sha256": "bb" * 32, "shard": "x/trades.jsonl.gz", "ts_min_ms": jour, "ts_max_ms": jour + len(prix) * MINUTE}]}
    (tmp_path / "runtime" / "coffre_certifie").mkdir(parents=True)
    (tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text(json.dumps(index), encoding="utf-8")
    (tmp_path / frais.MAGASIN_BBO).mkdir(parents=True)
    milieux, rangs = np.array(prix, dtype=float), np.arange(len(prix), dtype=np.int64)
    np.savez_compressed(
        tmp_path / frais.MAGASIN_BBO / f"{'aa' * 32}.npz", rejets=np.array([0]), q_places=np.array(["HL"]),
        q_coins=np.array(["xyz:NVDA"]), q_place=np.zeros(len(prix), dtype=np.int16), q_coin=np.zeros(len(prix), dtype=np.int32),
        q_minute=m0 + rangs, q_ts_fin=(jour + rangs * MINUTE + 50_000).astype(float),
        q_bid_fin=milieux * (1 - 0.5e-4), q_ask_fin=milieux * (1 + 0.5e-4))
    (tmp_path / liquidite.MAGASIN_FLUX).mkdir(parents=True)
    np.savez_compressed(
        tmp_path / liquidite.MAGASIN_FLUX / f"{'bb' * 32}.npz", coins=np.array(["xyz:NVDA"]), coin=np.zeros(1, dtype=np.int32),
        minute=np.array([m0 + 10], dtype=np.int64), achat_usd=np.array([5_000.0]), achat_qte=np.array([5_000.0 / 100.23]),
        vente_usd=np.array([0.0]), vente_qte=np.array([0.0]), n=np.ones(1), dernier_prix=np.array([100.23]),
        plus_gros_usd=np.array([1.0]), rejets=np.array([0]))
    espace = tmp_path / "espace"
    espace.mkdir()
    (espace / frais.TABLE_DES_FRAIS).write_text(json.dumps({"table": TABLE, "empreinte_sha256": "f" * 64}), encoding="utf-8")
    assert outil.main(["--mesurer", "--root", str(tmp_path), "--espace", str(espace)]) == 2
    assert outil.main(["--pre-enregistrer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    assert outil.main(["--pre-enregistrer", "--root", str(tmp_path), "--espace", str(espace)]) == 2
    assert outil.main(["--mesurer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    resultat = json.loads((espace / outil.RESULTAT).read_text(encoding="utf-8"))
    assert resultat["comptes"]["ORDRES_POSES"] == 5 and resultat["comptes"]["ORDRES_SERVIS"] == 1
    assert resultat["tests"] == 12
    vingt = resultat["horizons"]["30"]["APRES_UN_MOUVEMENT_DE_20_PB"]["decouverte"]
    assert vingt["observations"] == 1 and vingt["net_sortie_au_marche"]["moyenne"] == pytest.approx(8.0 / 1.0012 - 1.2, abs=0.02)
    capsys.readouterr()
    assert outil.main(["--mesurer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    assert "[DEJA FAIT]" in capsys.readouterr().out
