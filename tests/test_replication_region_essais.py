"""Le juge d'une hypothese PRE-ENREGISTREE sur les essais TRAIN du labo (1/12/2026).

L'hypothese « duree longue et carnet favorable » a ete lue APRES COUP dans 12 610 essais du 13 au 18/11. Elle ne vaut
rien tant qu'elle n'est pas rejouee sur des jours qu'elle n'a jamais vus, avec un critere ecrit AVANT le resultat
(docs/audit/AVANCEMENT_OBJECTIF.md, 1/12/2026 a 22 h 48). Ces tests verrouillent ce critere : le changer apres avoir vu
un resultat exigerait de changer un test, donc se verrait.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("replication_region_essais", RACINE / "tools" / "replication_region_essais.py")
juge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(juge)


def _essai(duree_ms: int, desequilibre: float, stop: float, moyenne: float | None, *, trades: int = 20, jours: int = 7) -> dict:
    return {"parameters": {"horizon_ms": duree_ms, "signed_depth_imbalance_minimum": desequilibre, "stop_loss_bps": stop},
            "daily_mean_usd_per_active_day": moyenne, "closed_trade_count": trades, "active_day_count": jours}


def test_le_critere_pre_enregistre_est_verrouille() -> None:
    h = juge.HYPOTHESE
    assert h["durees_ms"] == (900_000, 1_800_000, 3_600_000)
    assert (h["desequilibre_min"], h["stop_min_bps"], h["durees_courtes_max_ms"]) == (0.2, 90.0, 300_000)
    assert (h["trades_min"], h["essais_min"], h["jours_actifs_min"]) == (10, 30, 6)
    assert h["pre_enregistree_le"].startswith("2026-12-01T22:48")


def test_la_region_et_ses_deux_temoins() -> None:
    assert juge.region({"horizon_ms": 900_000, "signed_depth_imbalance_minimum": 0.2, "stop_loss_bps": 90.0}) == "R"
    assert juge.region({"horizon_ms": 3_600_000, "signed_depth_imbalance_minimum": 0.3, "stop_loss_bps": 340.0}) == "R"
    assert juge.region({"horizon_ms": 1_800_000, "signed_depth_imbalance_minimum": 0.2, "stop_loss_bps": 80.0}) is None, "stop trop serre"
    assert juge.region({"horizon_ms": 1_800_000, "signed_depth_imbalance_minimum": 0.15, "stop_loss_bps": 200.0}) is None
    assert juge.region({"horizon_ms": 1_800_000, "signed_depth_imbalance_minimum": -0.05, "stop_loss_bps": 30.0}) == "T1"
    assert juge.region({"horizon_ms": 300_000, "signed_depth_imbalance_minimum": 0.3, "stop_loss_bps": 200.0}) == "T2"
    assert juge.region({"horizon_ms": 30_000, "signed_depth_imbalance_minimum": -0.3, "stop_loss_bps": 30.0}) == "T2"
    assert juge.region({}) is None and juge.region({"horizon_ms": "x"}) is None


def test_seuls_les_essais_d_au_moins_dix_trades_et_chiffres_comptent() -> None:
    essais = [_essai(900_000, 0.2, 100.0, 0.4), _essai(900_000, 0.2, 100.0, -0.2), _essai(900_000, 0.25, 100.0, 0.6),
              _essai(900_000, 0.2, 100.0, 9.9, trades=9), _essai(900_000, 0.2, 100.0, None),
              _essai(60_000, 0.0, 100.0, -0.5), _essai(1_800_000, -0.1, 100.0, -0.3)]
    m = juge.mesurer(essais)
    assert m["essais_lus"] == 7 and m["essais_retenus"] == 5
    assert m["R"] == {"essais": 3, "mediane": 0.4, "part_positive": 2 / 3, "jours_actifs_medians": 7}
    assert m["T2"]["essais"] == 1 and m["T2"]["mediane"] == -0.5 and m["T1"]["mediane"] == -0.3


def _lot(n_r: int, moyenne_r: float, *, jours: int = 7, temoins: bool = True) -> list[dict]:
    essais = [_essai(1_800_000, 0.25, 120.0, moyenne_r + 0.001 * k, jours=jours) for k in range(n_r)]
    if temoins:
        essais += [_essai(1_800_000, -0.2, 120.0, -0.4) for _ in range(30)] + [_essai(60_000, 0.1, 120.0, -0.6) for _ in range(30)]
    return essais


def test_l_hypothese_est_repliquee_quand_tous_les_criteres_tiennent() -> None:
    v = juge.juger(juge.mesurer(_lot(30, 0.2)))
    assert v["verdict"] == "REPLIQUEE" and all(v["criteres"].values()) and v["criteres_manques"] == []


def test_trop_peu_d_essais_n_est_ni_une_replication_ni_une_refutation() -> None:
    v = juge.juger(juge.mesurer(_lot(29, 0.2)))
    assert v["verdict"] == "TROP_PEU_D_ESSAIS" and v["criteres"]["assez_d_essais"] is False


def test_une_mediane_negative_refute_l_hypothese_et_dit_pourquoi() -> None:
    v = juge.juger(juge.mesurer(_lot(40, -0.1)))
    assert v["verdict"] == "NON_REPLIQUEE"
    assert set(v["criteres_manques"]) == {"mediane_positive", "majorite_positive"}


def test_trop_peu_de_jours_actifs_empeche_la_replication() -> None:
    v = juge.juger(juge.mesurer(_lot(40, 0.2, jours=4)))
    assert v["verdict"] == "NON_REPLIQUEE" and v["criteres_manques"] == ["assez_de_jours_actifs"]


def test_sans_temoins_la_comparaison_n_est_pas_mesurable() -> None:
    v = juge.juger(juge.mesurer(_lot(40, 0.2, temoins=False)))
    assert v["verdict"] == "TEMOINS_ABSENTS" and v["criteres"]["bat_les_temoins"] is None


def test_temoins_trop_petits_ne_peuvent_pas_faire_repliquer_une_hypothese() -> None:
    essais = _lot(30, 1.0)
    vus_r = [e for e in essais if e["parameters"]["signed_depth_imbalance_minimum"] >= 0.2]
    vus_t1 = [e for e in essais if e["parameters"]["signed_depth_imbalance_minimum"] < 0]
    vus_t2 = [e for e in essais if e["parameters"]["horizon_ms"] <= 300_000]
    mesure = juge.mesurer(vus_r + vus_t1[:1] + vus_t2[:1])

    verdict = juge.juger(mesure)

    assert verdict["verdict"] == "TEMOINS_INSUFFISANTS"
    assert verdict["criteres"]["assez_essais_temoins"] is False
    assert verdict["criteres"]["bat_les_temoins"] is None
    assert verdict["portee"] == "TRAIN_EXPLORATOIRE_SEULEMENT"


def test_temoins_sans_jours_actifs_suffisants_ne_sont_pas_comparables() -> None:
    essais = _lot(30, 1.0)
    r = [e for e in essais if e["parameters"]["signed_depth_imbalance_minimum"] >= 0.2]
    t1 = [_essai(1_800_000, -0.2, 120.0, -0.4, jours=1) for _ in range(30)]
    t2 = [_essai(60_000, 0.1, 120.0, -0.6, jours=1) for _ in range(30)]

    verdict = juge.juger(juge.mesurer(r + t1 + t2))

    assert verdict["verdict"] == "TEMOINS_INSUFFISANTS"
    assert verdict["criteres"]["assez_de_jours_temoins"] is False


def test_la_commande_ajoute_son_jugement_au_journal_du_rejeu(tmp_path: Path, capsys) -> None:
    campagne = tmp_path / "campagne"
    campagne.mkdir()
    with (campagne / "TRIALS.jsonl").open("w", encoding="utf-8", newline="\n") as h:
        for e in _lot(30, 0.2):
            h.write(json.dumps(e) + "\n")
    espace = tmp_path / "rejeu"
    espace.mkdir()
    assert juge.main(["--campagne", str(campagne), "--espace", str(espace)]) == 0
    assert juge.main(["--campagne", str(campagne), "--espace", str(espace)]) == 0
    capsys.readouterr()
    lignes = [json.loads(x) for x in (espace / "REPLICATION_REGION.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(lignes) == 2, "un jugement s'ajoute, il ne remplace pas le precedent"
    assert lignes[0]["verdict"]["verdict"] == "REPLIQUEE" and lignes[0]["hypothese"]["essais_min"] == 30
    assert lignes[0]["mesure"]["R"]["essais"] == 30 and lignes[0]["campagne"] == str(campagne)
    assert lignes[0]["paper_read_only"] is True and lignes[0]["real_execution"] is False


def test_le_profil_par_duree_decrit_tous_les_essais_retenus_sans_rien_juger() -> None:
    """Descriptif : il aide a lire les essais du moteur du jour, il ne change ni la region ni le verdict."""
    essais = [_essai(60_000, 0.0, 100.0, -0.5), _essai(60_000, 0.1, 100.0, -0.3), _essai(60_000, 0.1, 100.0, 0.1),
              _essai(1_800_000, 0.25, 120.0, 0.4), _essai(1_800_000, -0.2, 120.0, -0.2, trades=3)]
    profil = juge.profil_par_duree(essais)
    assert [ligne["duree_s"] for ligne in profil] == [60, 1800]
    assert profil[0] == {"duree_s": 60, "essais": 3, "mediane": -0.3, "part_positive": 1 / 3, "trades_medians": 20}
    assert profil[1]["essais"] == 1 and profil[1]["mediane"] == 0.4, "l'essai de 3 trades n'est pas retenu"


# ------------------------------------------------------------------ amendement du 2/12/2026 : les essais CHOISIS
def _essais_tires_puis_choisis() -> list[dict]:
    """30 essais de la region R tires sans regarder (perdants), 40 CHOISIS par le labo (gagnants), et les temoins."""
    essais = [{**_essai(1_800_000, 0.2, 200.0, -1.0), "sequence_index": 1 + i} for i in range(30)]
    essais += [{**_essai(1_800_000, 0.2, 200.0, +1.0), "sequence_index": 1000 + i} for i in range(40)]
    essais += [{**_essai(1_800_000, -0.1, 200.0, -2.0), "sequence_index": 500 + i} for i in range(30)]
    essais += [{**_essai(60_000, 0.0, 200.0, -2.0), "sequence_index": 600 + i} for i in range(30)]
    return essais


def test_les_essais_choisis_d_apres_les_resultats_ne_jugent_pas_l_hypothese() -> None:
    """AMENDEMENT ECRIT AVANT LE PREMIER ESSAI CHOISI (2/12/2026). Le labo choisit desormais une partie de ses essais
    d'apres les resultats passes (apprenant statistique, IA locale). L'hypothese pre-enregistree se juge sur des essais
    tires SANS regarder les resultats : un essai choisi parce qu'il ressemble aux bons ferait monter la mediane de sa
    region et fabriquerait une replication. Ces essais sont exclus du jugement ; les autres comptent comme avant."""
    essais = _essais_tires_puis_choisis()
    assert juge.juger(juge.mesurer(essais))["verdict"] == "REPLIQUEE", "sans l'exclusion, les essais choisis fabriquent une replication"
    mesure = juge.mesurer(essais, exclus=set(range(1000, 1040)))
    assert mesure["R"]["essais"] == 30 and mesure["essais_exclus"] == 40
    assert juge.juger(mesure)["verdict"] == "NON_REPLIQUEE"
    assert juge.mesurer(essais)["essais_exclus"] == 0, "sans registre, rien n'est exclu : le juge d'avant"
    assert [ligne["essais"] for ligne in juge.profil_par_duree(essais, exclus=set(range(1000, 1040)))] == [30, 60]


def test_le_registre_du_cerveau_dit_quels_essais_ont_ete_choisis(tmp_path: Path) -> None:
    """Le hasard et la region prise dans l'ordre de la suite ne regardent pas les resultats : ils restent comptes.
    Toute autre source, meme inconnue, est tenue pour un choix (on exclut dans le doute)."""
    assert juge.indices_choisis(tmp_path) == set(), "pas de registre : aucun essai choisi"
    (tmp_path / juge.REGISTRE_DES_CHOIX).write_text(
        json.dumps({"lot": 4, "choix": [{"indice": 10, "source": "statistique"}, {"indice": 11, "source": "ia"},
                                         {"indice": 12, "source": "hasard"}, {"indice": 13, "source": "hypothese"},
                                         {"indice": 14, "source": "source_inconnue"}]}) + "\n"
        + json.dumps({"lot": 5, "choix": [{"indice": 20, "source": "ia"}]}) + "\n", encoding="utf-8")
    assert juge.indices_choisis(tmp_path) == {10, 11, 14, 20}


def test_un_registre_mal_forme_n_est_jamais_pris_pour_un_registre_vide(tmp_path: Path) -> None:
    """Du JSON lisible mais sans la liste des choix : on ne sait plus quels essais ont ete choisis. Le juge doit le
    dire (``ValueError``), pas conclure « aucun essai choisi »."""
    import pytest

    for contenu in ('{"lot": 4}', "[1, 2]", '{"lot": 4, "choix": [{"source": "ia"}]}', '{"lot": 4, "choix": ["x"]}'):
        (tmp_path / juge.REGISTRE_DES_CHOIX).write_text(contenu + "\n", encoding="utf-8")
        with pytest.raises(ValueError):
            juge.indices_choisis(tmp_path)


def test_un_registre_illisible_empeche_de_juger_au_lieu_de_tout_compter(tmp_path: Path, capsys) -> None:
    campagne, espace = tmp_path / "campagne", tmp_path / "rejeu"
    campagne.mkdir()
    espace.mkdir()
    with (campagne / "TRIALS.jsonl").open("w", encoding="utf-8", newline="\n") as h:
        for e in _essais_tires_puis_choisis():
            h.write(json.dumps(e) + "\n")
    (espace / juge.REGISTRE_DES_CHOIX).write_text('{"lot": 4, "choix": [{"indice": 1000', encoding="utf-8")
    assert juge.main(["--campagne", str(campagne), "--espace", str(espace)]) == 3
    assert "MORE_DATA" in capsys.readouterr().out
    assert not (espace / "REPLICATION_REGION.jsonl").exists(), "aucun jugement n'est ecrit"


def test_la_commande_exclut_les_essais_choisis_et_l_ecrit_au_journal(tmp_path: Path, capsys) -> None:
    campagne, espace = tmp_path / "campagne", tmp_path / "rejeu"
    campagne.mkdir()
    espace.mkdir()
    with (campagne / "TRIALS.jsonl").open("w", encoding="utf-8", newline="\n") as h:
        for e in _essais_tires_puis_choisis():
            h.write(json.dumps(e) + "\n")
    (espace / juge.REGISTRE_DES_CHOIX).write_text(
        json.dumps({"lot": 4, "choix": [{"indice": 1000 + i, "source": "statistique"} for i in range(40)]}) + "\n", encoding="utf-8")
    assert juge.main(["--campagne", str(campagne), "--espace", str(espace)]) == 0
    assert "40 essais choisis" in capsys.readouterr().out
    ligne = json.loads((espace / "REPLICATION_REGION.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert ligne["verdict"]["verdict"] == "NON_REPLIQUEE" and ligne["mesure"]["essais_exclus"] == 40
    assert ligne["amendement"].startswith("2026-12-02"), "le jugement dit sous quelle regle il a ete rendu"


def test_une_corruption_interne_du_journal_suspend_le_jugement(tmp_path: Path, capsys) -> None:
    campagne, espace = tmp_path / "campagne", tmp_path / "rejeu"
    campagne.mkdir()
    espace.mkdir()
    with (campagne / "TRIALS.jsonl").open("w", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(_essai(1_800_000, 0.25, 120.0, 0.4)) + "\n")
        flux.write('{"ligne":"tronquee\n')
        flux.write(json.dumps(_essai(1_800_000, 0.25, 120.0, 0.5)) + "\n")

    assert juge.main(["--campagne", str(campagne), "--espace", str(espace)]) == 3
    sortie = capsys.readouterr().out
    assert "journal" in sortie.lower() and "corruption interne" in sortie.lower()
    assert not (espace / "REPLICATION_REGION.jsonl").exists()


def test_une_fin_de_journal_tronquee_est_distinguee_et_ne_produit_pas_de_jugement(tmp_path: Path, capsys) -> None:
    campagne, espace = tmp_path / "campagne", tmp_path / "rejeu"
    campagne.mkdir()
    espace.mkdir()
    (campagne / "TRIALS.jsonl").write_text(
        json.dumps(_essai(1_800_000, 0.25, 120.0, 0.4)) + "\n" + '{"sequence_index":', encoding="utf-8"
    )

    assert juge.main(["--campagne", str(campagne), "--espace", str(espace)]) == 3
    sortie = capsys.readouterr().out.lower()
    assert "fin de journal incomplete" in sortie
    assert not (espace / "REPLICATION_REGION.jsonl").exists()


@pytest.mark.parametrize(
    ("champ", "valeur"),
    [
        ("daily_mean_usd_per_active_day", float("nan")),
        ("daily_mean_usd_per_active_day", float("inf")),
        ("daily_mean_usd_per_active_day", float("-inf")),
        ("closed_trade_count", -1),
        ("closed_trade_count", 10.5),
        ("active_day_count", -1),
        ("active_day_count", 2.5),
    ],
)
def test_les_mesures_non_finies_ou_compteurs_hors_domaine_interdisent_le_verdict(champ, valeur) -> None:
    essais = _lot(30, 0.2)
    invalide = _essai(1_800_000, 0.25, 120.0, 0.4)
    invalide[champ] = valeur
    mesure = juge.mesurer([*essais, invalide])

    assert mesure["preuves_invalides"] == 1
    assert juge.juger(mesure)["verdict"] == "PREUVES_INVALIDES"


def test_un_index_d_essai_choisi_mal_type_ne_peut_pas_rester_dans_le_jugement() -> None:
    essai = _essai(1_800_000, 0.25, 120.0, 0.4)
    essai["sequence_index"] = "10"

    mesure = juge.mesurer([essai], exclus={10})

    assert mesure["preuves_invalides"] == 1
    assert mesure["essais_exclus"] == 0
    assert mesure["R"]["essais"] == 0
    assert juge.juger(mesure)["verdict"] == "PREUVES_INVALIDES"
