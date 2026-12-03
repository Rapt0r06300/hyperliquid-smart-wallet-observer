"""Apres un mouvement rapide, le prix revient-il ? Sur les marches a frais reduits, ou 5 pb suffisent. (2/12/2026)

D'OU VIENT L'IDEE. Le 29/11/2026 (``tools/poussee_des_leaders.py``, 24 cryptos liquides, cotations a la seconde) : apres
un mouvement d'au moins 10 pb autour de l'ordre d'un leader, le prix revient de 4 a 6 pb dans l'heure, que le leader
ait pousse le prix ou que le prix soit alle contre lui. Reel, mais plus petit que les 11 pb d'un aller-retour sur les
cryptos : piste close. Le 2/12/2026 on mesure que sur les contrats d'actions, d'indices et de matieres premieres en
mode « growth », un aller-retour coute 2,7 pb (ecart 0,9 + frais 1,8). La meme regularite, si elle existe la-bas,
paierait. C'est ce qui est rejoue ici, ecrit d'avance, sur deux populations : le prix seul (tout mouvement de 5
minutes) et les instants des signaux de leaders.

CE QUI EST VERIFIE ICI :
  * le mouvement recent se lit entre deux cotations separees d'exactement cinq minutes ; sans cotation cinq minutes
    plus tot, il n'y a pas de mouvement a lire (jamais une cotation plus ancienne prise a sa place) ;
  * on entre a la cotation SUIVANTE (on ne traite pas au prix qui a servi a decider), contre le mouvement ;
  * le net retire l'ecart acheteur-vendeur et les frais du marche ; le miroir (suivre le mouvement) paie les memes couts ;
  * pas de trade si la cotation suivante tarde, si l'ecart est trop large, si la sortie manque ;
  * aux instants des leaders, le mouvement se lit depuis la derniere cotation d'AVANT la salve du leader ;
  * le protocole est fige, s'ecrit une fois, et la mesure aussi.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import marches_frais_reduits as frais  # noqa: E402
import retour_apres_mouvement as outil  # noqa: E402

MINUTE = 60_000
TABLE = {"xyz:NVDA": {"multiplicateur": 0.2, "mesures": 4, "reduit": True},
         "xyz:GOLD": {"multiplicateur": 2.0, "mesures": 4, "reduit": False}}


def _cotations(prix: list[float | None], *, coin: str = "xyz:NVDA", debut_minute: int = 100, ecart_pb: float = 1.0):
    """Une cotation par minute (``None`` = minute sans cotation), notee a la 50e seconde."""
    lignes = []
    for i, milieu in enumerate(prix):
        if milieu is None:
            continue
        demi = milieu * ecart_pb / 2e4
        lignes.append((coin, (debut_minute + i) * MINUTE + 50_000, milieu - demi, milieu + demi))
    return frais.cotations(lignes)[coin]


def test_le_mouvement_recent_se_lit_sur_exactement_cinq_minutes() -> None:
    """Plat a 100, puis +15 pb a la 10e minute : les cinq cotations suivantes voient +15 pb sur cinq minutes, la
    sixieme ne voit plus rien. Les cinq premieres minutes n'ont pas de passe : rien a lire."""
    carnets = _cotations([100.0] * 10 + [100.15] * 10)
    mouvements = outil.mouvements_recents(carnets)
    assert len(mouvements) == 20
    assert all(m != m for m in mouvements[:5]), "pas de cotation cinq minutes plus tot : mouvement inconnu (NaN)"
    assert [round(float(m), 6) for m in mouvements[5:10]] == [0.0] * 5
    assert [round(float(m), 4) for m in mouvements[10:15]] == [15.0] * 5
    assert [round(float(m), 6) for m in mouvements[15:]] == [0.0] * 5


def test_une_minute_manquante_ne_se_remplace_pas_par_une_cotation_plus_ancienne() -> None:
    """La cotation de la minute 4 manque : a la minute 9, « cinq minutes plus tot » n'existe pas. Lire la minute 3 a la
    place mesurerait un mouvement de six minutes et le ferait passer pour un mouvement de cinq."""
    carnets = _cotations([100.0, 100.0, 100.0, 100.0, None, 100.0, 100.0, 100.0, 100.0, 100.2])
    mouvements = outil.mouvements_recents(carnets)
    assert mouvements[-1] != mouvements[-1], "minute 9 : pas de cotation a la minute 4"


def test_on_entre_a_la_cotation_suivante_contre_le_mouvement_et_le_net_retire_les_couts() -> None:
    """+15 pb en une minute (100 -> 100,15), puis retour de 6 pb un quart d'heure plus tard (100,09). Le mouvement est
    vu a la cotation de la minute 10 ; on VEND a la cotation de la minute 11 (prix acheteur) et on rachete 15 minutes
    apres. Brut +6 pb, ecart 1 pb, frais 1,8 pb : net +3,2 pb. Suivre le mouvement : -6 - 2,8 = -8,8 pb."""
    carnets = _cotations([100.0] * 10 + [100.15] * 12 + [100.09] * 70)
    lignes = outil.trades_apres_mouvement("xyz:NVDA", carnets, declencheurs=[(10, 15.0)], frais_pb=1.8)
    quinze = [ligne for ligne in lignes if ligne["duree_s"] == 900]
    assert len(quinze) == 1
    ligne = quinze[0]
    assert ligne["entree_ms"] == (100 + 11) * MINUTE + 50_000, "la cotation d'apres celle qui a servi a decider"
    assert ligne["mouvement_recent_pb"] == 15.0
    assert ligne["mouvement_pb"] == pytest.approx(6.0 / 1.0015, abs=0.01), "le prix est revenu : gain de celui qui a vendu"
    assert ligne["ecart_pb"] == pytest.approx(1.0, abs=1e-3) and ligne["frais_pb"] == 1.8
    assert ligne["net_suivi_pb"] == pytest.approx(ligne["mouvement_pb"] - 2.8, abs=1e-6)
    assert ligne["net_inverse_pb"] == pytest.approx(-ligne["mouvement_pb"] - 2.8, abs=1e-6)
    assert {ligne["duree_s"] for ligne in lignes} == {900, 1800, 3600}


def test_apres_une_baisse_on_achete() -> None:
    carnets = _cotations([100.0] * 10 + [99.85] * 12 + [99.91] * 70)
    ligne = [x for x in outil.trades_apres_mouvement("xyz:NVDA", carnets, declencheurs=[(10, -15.0)], frais_pb=1.8)
             if x["duree_s"] == 900][0]
    assert ligne["mouvement_pb"] > 5.9, "achete a 99,85, revendu a 99,91 : le retour est un gain"


def test_pas_de_trade_si_la_cotation_suivante_tarde_si_l_ecart_est_large_ou_si_la_sortie_manque() -> None:
    tard = _cotations([100.0] * 10 + [100.15] + [None] * 3 + [100.15] * 70)             # 4 minutes sans cotation
    assert outil.trades_apres_mouvement("xyz:NVDA", tard, declencheurs=[(10, 15.0)], frais_pb=1.8) == []
    large = _cotations([100.0] * 10 + [100.15] * 80, ecart_pb=3.5)
    assert outil.trades_apres_mouvement("xyz:NVDA", large, declencheurs=[(10, 15.0)], frais_pb=1.8) == []
    court = _cotations([100.0] * 10 + [100.15] * 5)                                     # la serie s'arrete trop tot
    assert outil.trades_apres_mouvement("xyz:NVDA", court, declencheurs=[(10, 15.0)], frais_pb=1.8) == []
    dernier = _cotations([100.0] * 10 + [100.15])                                       # aucune cotation apres le declencheur
    assert outil.trades_apres_mouvement("xyz:NVDA", dernier, declencheurs=[(10, 15.0)], frais_pb=1.8) == []


def test_une_sortie_trop_tardive_ne_compte_pas_pour_cette_duree() -> None:
    """Entree a la minute 11 ; a 15 minutes (minute 26) les cotations manquent pendant cinq minutes : la premiere
    cotation disponible arrive 4 minutes trop tard. On ne la prend pas pour un prix a 15 minutes ; les durees de 30 et
    60 minutes, elles, ont leur cotation a l'heure."""
    carnets = _cotations([100.0] * 10 + [100.15] * 16 + [None] * 4 + [100.09] * 70)
    lignes = outil.trades_apres_mouvement("xyz:NVDA", carnets, declencheurs=[(10, 15.0)], frais_pb=1.8)
    assert sorted(ligne["duree_s"] for ligne in lignes) == [1800, 3600]


def test_les_declencheurs_du_prix_seul_sont_les_mouvements_d_au_moins_dix_pb() -> None:
    carnets = _cotations([100.0] * 10 + [100.15] * 10 + [100.20] * 10)                  # +15 pb, puis +5 pb
    declencheurs = outil.declencheurs_du_prix_seul(carnets)
    assert [rang for rang, _mouvement in declencheurs] == [10, 11, 12, 13, 14]
    assert all(mouvement == pytest.approx(15.0, abs=1e-6) for _rang, mouvement in declencheurs)


def test_aux_instants_des_leaders_le_mouvement_se_lit_depuis_avant_la_salve() -> None:
    """Le leader commence sa salve a la minute 108 (prix 100) ; nous l'apprenons a la minute 110 ; premiere cotation au
    moins 60 s plus tard : minute 111 (prix 100,12). Mouvement depuis avant la salve : +12 pb -> declencheur. Un
    signal dont le prix n'a pas bouge n'en est pas un ; un signal sans cotation avant la salve non plus."""
    carnets = _cotations([100.0] * 10 + [100.12] * 80)
    signal = {"coin": "xyz:NVDA", "signal_ms": 110 * MINUTE + 5_000, "dernier_debut_ms": 108 * MINUTE + 55_000, "sens": 1}
    assert outil.declencheur_d_un_signal(carnets, signal) == (11, pytest.approx(12.0, abs=1e-6))
    calme = {**signal, "signal_ms": 130 * MINUTE + 5_000, "dernier_debut_ms": 128 * MINUTE + 55_000}
    assert outil.declencheur_d_un_signal(carnets, calme) is None
    sans_passe = {**signal, "dernier_debut_ms": 90 * MINUTE}
    assert outil.declencheur_d_un_signal(carnets, sans_passe) is None


def test_les_classes_sont_emboitees_comme_dans_la_mesure_d_origine() -> None:
    assert outil.classes({"mouvement_recent_pb": 9.99}) == []
    assert outil.classes({"mouvement_recent_pb": -10.0}) == ["AU_MOINS_10_PB"]
    assert outil.classes({"mouvement_recent_pb": 25.0}) == ["AU_MOINS_10_PB", "AU_MOINS_20_PB"]


def test_le_protocole_est_fige() -> None:
    p = outil.PROTOCOLE
    assert p["recul_min"] == 5 and p["seuils_pb"] == [10.0, 20.0] and p["horizons_s"] == [900, 1800, 3600]
    assert p["populations"] == ["PRIX_SEUL", "INSTANTS_DES_LEADERS"]
    assert p["ecart_max_a_l_entree_pb"] == 3.0 and p["retard_max_des_cotations_ms"] == 120_000
    assert p["delai_de_copie_ms"] == 60_000
    assert p["decouverte_jours_utc"] == frais.PROTOCOLE["decouverte_jours_utc"]
    assert p["confirmation_jours_utc"] == frais.PROTOCOLE["confirmation_jours_utc"]
    assert p["regle"] == frais.PROTOCOLE["regle"]
    assert p["sens"] == {"suivi": "RETOUR (contre le mouvement recent)", "inverse": "ELAN (dans le sens du mouvement recent)"}


def test_le_protocole_s_ecrit_une_fois_et_la_mesure_le_reclame(tmp_path: Path, capsys) -> None:
    assert outil.main(["--mesurer", "--espace", str(tmp_path)]) == 2
    assert "[REFUS]" in capsys.readouterr().out
    assert outil.main(["--pre-enregistrer", "--espace", str(tmp_path)]) == 2, "pas de protocole sans la table ni les signaux"
    capsys.readouterr()
    (tmp_path / frais.TABLE_DES_FRAIS).write_text(json.dumps({"table": TABLE, "empreinte_sha256": "f" * 64}), encoding="utf-8")
    (tmp_path / frais.SIGNAUX).write_bytes(b"")
    assert outil.main(["--pre-enregistrer", "--espace", str(tmp_path)]) == 0
    pre = json.loads((tmp_path / outil.PRE).read_text(encoding="utf-8"))
    assert pre["protocole"] == outil.PROTOCOLE and pre["table_des_frais_sha256"] == "f" * 64
    assert outil.main(["--pre-enregistrer", "--espace", str(tmp_path)]) == 2, "un protocole ne se reecrit jamais"


# ------------------------------------------------------------------------------------------ de bout en bout
def _faux_coffre(racine: Path, prix: list[float]) -> int:
    """Coffre et magasin de barres minuscules : une cotation par minute sur xyz:NVDA a partir du 13/11/2026 00:00 UTC,
    ecart 1 pb. Rend l'instant de la premiere minute."""
    import numpy as np

    jour = frais.debut_du_jour_ms("2026-11-13")
    sha = "cd" * 32
    index = {"shards": [{"famille": "bbo", "sha256": sha, "shard": "runtime/coffre_certifie/local/shards/bbo/x.jsonl.gz",
                         "ts_min_ms": jour, "ts_max_ms": jour + len(prix) * MINUTE}]}
    (racine / "runtime" / "coffre_certifie").mkdir(parents=True)
    (racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text(json.dumps(index), encoding="utf-8")
    magasin = racine / frais.MAGASIN_BBO
    magasin.mkdir(parents=True)
    milieux = np.array(prix, dtype=float)
    rangs = np.arange(len(prix), dtype=np.int64)
    np.savez_compressed(
        magasin / f"{sha}.npz", rejets=np.array([0]), q_places=np.array(["HL"]), q_coins=np.array(["xyz:NVDA"]),
        q_place=np.zeros(len(prix), dtype=np.int16), q_coin=np.zeros(len(prix), dtype=np.int32),
        q_minute=jour // MINUTE + rangs, q_ts_fin=(jour + rangs * MINUTE + 50_000).astype(float),
        q_bid_fin=milieux * (1 - 0.5e-4), q_ask_fin=milieux * (1 + 0.5e-4))
    return jour


def test_de_bout_en_bout_les_deux_populations_sont_mesurees_et_la_mesure_ne_se_refait_pas(tmp_path: Path, capsys) -> None:
    """Un saut de +15 pb a la minute 10, qui se defait de 6 pb avant la minute 26. Le prix seul le voit cinq fois
    (minutes 10 a 14) ; un signal de leader recu a la minute 10 (salve commencee a la minute 8) le voit une fois."""
    import gzip

    jour = _faux_coffre(tmp_path, [100.0] * 10 + [100.15] * 12 + [100.09] * 120)
    espace = tmp_path / "espace"
    espace.mkdir()
    (espace / frais.TABLE_DES_FRAIS).write_text(json.dumps({"table": TABLE, "empreinte_sha256": "f" * 64}), encoding="utf-8")
    signal = {"coin": "xyz:NVDA", "signal_ms": jour + 10 * MINUTE + 5_000, "dernier_debut_ms": jour + 8 * MINUTE + 55_000,
              "premier_fill_ms": jour + 8 * MINUTE + 55_000, "sens": 1, "usd": 500.0, "vault": "v1", "preneur": True, "fills": 1}
    with gzip.open(espace / frais.SIGNAUX, "wt", encoding="utf-8") as flux:
        flux.write(json.dumps(signal) + "\n")
        flux.write(json.dumps({**signal, "coin": "xyz:GOLD"}) + "\n")                     # hors population
    assert outil.main(["--pre-enregistrer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    assert outil.main(["--mesurer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    resultat = json.loads((espace / outil.RESULTAT).read_text(encoding="utf-8"))
    assert resultat["tests"] == 24 and resultat["conclusion"] == "AUCUNE_CASE"
    assert resultat["comptes"]["PRIX_SEUL/DECLENCHEURS"] == 5
    assert resultat["comptes"]["INSTANTS_DES_LEADERS/SIGNAUX"] == 1 and resultat["comptes"]["INSTANTS_DES_LEADERS/DECLENCHEURS"] == 1
    prix_seul = resultat["populations"]["PRIX_SEUL"]["900/AU_MOINS_10_PB"]["decouverte"]
    assert prix_seul["signaux"] == 5 and prix_seul["suivi"]["n"] == 2, "cinq trades, deux fenetres de 15 minutes"
    leaders = resultat["populations"]["INSTANTS_DES_LEADERS"]["900/AU_MOINS_10_PB"]["decouverte"]
    assert leaders["signaux"] == 1 and leaders["suivi"]["moyenne"] == pytest.approx(6.0 / 1.0015 - 2.8, abs=0.02)
    assert resultat["populations"]["PRIX_SEUL"]["900/AU_MOINS_20_PB"]["decouverte"]["signaux"] == 0
    avant = (espace / outil.RESULTAT).read_bytes()
    capsys.readouterr()
    assert outil.main(["--mesurer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    assert "[DEJA FAIT]" in capsys.readouterr().out and (espace / outil.RESULTAT).read_bytes() == avant


def test_une_mesure_sans_aucun_trade_n_ecrit_pas_de_resultat(tmp_path: Path, capsys) -> None:
    _faux_coffre(tmp_path, [100.0] * 30)                                                # prix immobile : aucun declencheur
    espace = tmp_path / "espace"
    espace.mkdir()
    (espace / frais.TABLE_DES_FRAIS).write_text(json.dumps({"table": TABLE, "empreinte_sha256": "f" * 64}), encoding="utf-8")
    (espace / frais.SIGNAUX).write_bytes(b"")
    assert outil.main(["--pre-enregistrer", "--root", str(tmp_path), "--espace", str(espace)]) == 0
    assert outil.main(["--mesurer", "--root", str(tmp_path), "--espace", str(espace)]) == 3
    assert "[RIEN A MESURER]" in capsys.readouterr().out and not (espace / outil.RESULTAT).exists()


# ------------------------------------------------------------------------------------------ la relecture par seance
def test_la_seance_d_un_trade_est_celle_de_son_entree() -> None:
    """Mercredi 18/11/2026 : 15:00 UTC en seance, 22:00 hors seance ; le samedi, toujours hors seance."""
    mercredi = frais.debut_du_jour_ms("2026-11-18")
    assert outil.seance({"entree_ms": mercredi + 15 * 3_600_000}) == "SEANCE_US"
    assert outil.seance({"entree_ms": mercredi + 22 * 3_600_000}) == "HORS_SEANCE"
    assert outil.seance({"entree_ms": mercredi + 14 * 3_600_000 + 29 * MINUTE}) == "HORS_SEANCE"
    assert outil.seance({"entree_ms": mercredi + 3 * 86_400_000 + 15 * 3_600_000}) == "HORS_SEANCE"


def test_le_protocole_des_seances_est_fige_et_ne_juge_que_le_retour() -> None:
    p = outil.PROTOCOLE_SEANCES
    assert p["seances"] == ["HORS_SEANCE", "SEANCE_US"] and p["sens"] == "RETOUR (contre le mouvement recent) seulement"
    for cle in ("populations", "seuils_pb", "horizons_s", "decouverte_jours_utc", "confirmation_jours_utc", "regle"):
        assert p[cle] == outil.PROTOCOLE[cle], cle
    assert "exploratoire" in p["nature"]


def _ligne_de_retour(population: str, entree_ms: int, jour: str, net: float, *, coin: str = "xyz:NVDA", duree_s: int = 900,
                     mouvement: float = 25.0) -> dict:
    return {"population": population, "coin": coin, "duree_s": duree_s, "entree_ms": entree_ms, "jour": jour,
            "mouvement_recent_pb": mouvement, "mouvement_pb": net + 2.8, "ecart_pb": 1.0, "frais_pb": 1.8,
            "net_suivi_pb": net, "net_inverse_pb": -net - 5.6}


def test_la_relecture_par_seance_separe_les_lignes_deja_mesurees_et_ne_se_refait_pas(tmp_path: Path, capsys) -> None:
    import gzip

    mercredi = frais.debut_du_jour_ms("2026-11-18")
    lignes = [_ligne_de_retour("PRIX_SEUL", mercredi + 15 * 3_600_000, "2026-11-18", -4.0),               # en seance
              _ligne_de_retour("PRIX_SEUL", mercredi + 22 * 3_600_000, "2026-11-18", +3.0),               # hors seance
              _ligne_de_retour("PRIX_SEUL", mercredi + 23 * 3_600_000, "2026-11-18", +5.0, mouvement=12.0),
              _ligne_de_retour("INSTANTS_DES_LEADERS", mercredi + 22 * 3_600_000, "2026-11-18", +1.0)]
    with gzip.open(tmp_path / outil.LIGNES, "wt", encoding="utf-8") as flux:
        for ligne in lignes:
            flux.write(json.dumps(ligne) + "\n")
    assert outil.main(["--mesurer-seances", "--espace", str(tmp_path)]) == 2, "pas de relecture sans protocole"
    assert "[REFUS]" in capsys.readouterr().out
    assert outil.main(["--pre-enregistrer-seances", "--espace", str(tmp_path)]) == 0
    assert outil.main(["--pre-enregistrer-seances", "--espace", str(tmp_path)]) == 2
    assert outil.main(["--mesurer-seances", "--espace", str(tmp_path)]) == 0
    resultat = json.loads((tmp_path / outil.RESULTAT_SEANCES).read_text(encoding="utf-8"))
    assert resultat["tests"] == 24 and resultat["lignes_lues"] == 4
    bloc = resultat["populations"]["PRIX_SEUL"]
    assert bloc["HORS_SEANCE/900/AU_MOINS_10_PB"]["decouverte"]["signaux"] == 2
    assert bloc["HORS_SEANCE/900/AU_MOINS_10_PB"]["decouverte"]["suivi"]["moyenne"] == pytest.approx(4.0)
    assert bloc["HORS_SEANCE/900/AU_MOINS_20_PB"]["decouverte"]["signaux"] == 1
    assert bloc["SEANCE_US/900/AU_MOINS_10_PB"]["decouverte"]["suivi"]["moyenne"] == pytest.approx(-4.0)
    assert resultat["populations"]["INSTANTS_DES_LEADERS"]["HORS_SEANCE/900/AU_MOINS_20_PB"]["decouverte"]["signaux"] == 1
    capsys.readouterr()
    assert outil.main(["--mesurer-seances", "--espace", str(tmp_path)]) == 0
    assert "[DEJA FAIT]" in capsys.readouterr().out
