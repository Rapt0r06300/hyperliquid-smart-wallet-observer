"""Rejouer UNE fois, hors echantillon, les candidats que le labo avait trouves positifs (1/12/2026).

Le 19/11 la recherche du labo a rendu trois essais a borne basse corrigee positive sur TRAIN (13 au 15/11). Ils n'ont
jamais ete rejoues sur des jours qu'ils n'avaient pas vus. Ce test est plus direct qu'une nouvelle recherche : les
vingt parametres sont figes TELS QUELS, le critere est ecrit avant le resultat, et les donnees neuves ne servent qu'a
mesurer. Ces tests verrouillent la regle de selection, la fenetre et le jugement.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("gel_hors_echantillon", RACINE / "tools" / "gel_hors_echantillon.py")
gel = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gel)

JOUR = 86_400_000
ORIGINE = {"train_start_ms": 10 * JOUR, "train_end_ms": 13 * JOUR - 1, "validation_start_ms": 13 * JOUR + 3_690_000,
           "validation_end_ms": 14 * JOUR - 1, "oos_start_ms": 14 * JOUR + 3_690_000, "oos_end_ms": 16 * JOUR - 5,
           "purge_ms": 3_690_000, "split_unit": "UTC_DAY"}


def _essai(numero: int, borne: float | None, **parametres) -> dict:
    return {"trial_number": numero, "daily_lcb_usd_per_active_day": borne, "daily_mean_usd_per_active_day": 0.5,
            "closed_trade_count": 20, "active_day_count": 3, "parameter_signature": f"s{numero}",
            "trial_receipt_sha256": f"{numero:064d}", "temporal_windows": dict(ORIGINE),
            "parameters": {"horizon_ms": 900_000, "core_notional_usd": 40.0, **parametres}}


def test_seuls_les_essais_a_borne_basse_strictement_positive_sont_retenus_avec_tous_leurs_parametres() -> None:
    essais = [_essai(3, 0.2, stop_loss_bps=160.0), _essai(1, 0.0), _essai(2, -0.4), _essai(4, None), _essai(5, 0.01)]
    retenus = gel.candidats_positifs(essais)
    assert [c["trial_number"] for c in retenus] == [3, 5], "tries par numero d'essai, jamais par resultat"
    assert retenus[0]["parameters"] == {"horizon_ms": 900_000, "core_notional_usd": 40.0, "stop_loss_bps": 160.0}, (
        "un candidat se rejoue avec l'integralite de ses parametres, ou pas du tout")
    assert retenus[0]["temporal_windows"] == ORIGINE


def test_la_fenetre_du_test_garde_train_et_validation_d_origine_et_remplace_la_periode_intacte() -> None:
    bornes = gel.bornes_du_test(ORIGINE, debut_ms=17 * JOUR, fin_ms=27 * JOUR + 14 * 3_600_000)
    assert bornes["train_start_ms"] == ORIGINE["train_start_ms"] and bornes["validation_end_ms"] == ORIGINE["validation_end_ms"]
    assert bornes["oos_start_ms"] == 17 * JOUR
    assert bornes["oos_end_ms"] == 27 * JOUR - 1, "la derniere journee incomplete est laissee dehors, jamais arrondie vers le haut"


def test_un_debut_au_milieu_d_une_journee_est_repousse_a_la_journee_suivante() -> None:
    bornes = gel.bornes_du_test(ORIGINE, debut_ms=17 * JOUR + 5, fin_ms=20 * JOUR - 1)
    assert (bornes["oos_start_ms"], bornes["oos_end_ms"]) == (18 * JOUR, 20 * JOUR - 1)


def test_une_fenetre_qui_recouvre_les_jours_deja_vus_est_refusee() -> None:
    with pytest.raises(ValueError, match="DEJA_VUS"):
        gel.bornes_du_test(ORIGINE, debut_ms=15 * JOUR, fin_ms=27 * JOUR)


def test_le_pre_enregistrement_ne_s_ecrit_qu_une_fois(tmp_path: Path) -> None:
    candidats = gel.candidats_positifs([_essai(3, 0.2)])
    bornes = gel.bornes_du_test(ORIGINE, debut_ms=17 * JOUR, fin_ms=27 * JOUR)
    premier = gel.pre_enregistrer(tmp_path, campagne="c", candidats=candidats, bornes=bornes, maintenant=1_000.0)
    fichier = tmp_path / gel.PRE
    contenu = fichier.read_bytes()
    assert premier["empreinte_sha256"] and json.loads(contenu)["candidats"][0]["trial_number"] == 3
    with pytest.raises(FileExistsError):
        gel.pre_enregistrer(tmp_path, campagne="c", candidats=[], bornes=bornes, maintenant=2_000.0)
    assert fichier.read_bytes() == contenu, "un pre-enregistrement ne se reecrit jamais"


def test_l_empreinte_du_pre_enregistrement_est_verifiee_a_la_relecture(tmp_path: Path) -> None:
    candidats = gel.candidats_positifs([_essai(3, 0.2)])
    gel.pre_enregistrer(tmp_path, campagne="c", candidats=candidats,
                        bornes=gel.bornes_du_test(ORIGINE, debut_ms=17 * JOUR, fin_ms=27 * JOUR), maintenant=1_000.0)
    assert gel.lire_pre_enregistrement(tmp_path)["candidats"][0]["trial_number"] == 3
    fichier = tmp_path / gel.PRE
    fichier.write_text(fichier.read_text(encoding="utf-8").replace("900000", "1800000"), encoding="utf-8")
    with pytest.raises(ValueError, match="EMPREINTE"):
        gel.lire_pre_enregistrement(tmp_path)


def test_le_jugement_ecrit_d_avance() -> None:
    assert gel.REGLE == {"trades_min": 10, "jours_actifs_min": 3}
    assert gel.juger({"trades": 25, "jours": 4, "net": 0.8, "refus": ["CALENDAR_PNL_UNMEASURABLE"]}) == "TIENT_HORS_ECHANTILLON"
    assert gel.juger({"trades": 25, "jours": 4, "net": 0.8, "refus": ["PLACEBO_NOT_BEATEN"]}) == "NE_TIENT_PAS", "le hasard fait aussi bien"
    assert gel.juger({"trades": 25, "jours": 4, "net": -0.1, "refus": []}) == "NE_TIENT_PAS"
    assert gel.juger({"trades": 25, "jours": 4, "net": 0.0, "refus": []}) == "NE_TIENT_PAS", "un net nul n'est pas un gain"
    assert gel.juger({"trades": 9, "jours": 4, "net": 3.0, "refus": []}) == "TROP_PEU_DE_TRADES"
    assert gel.juger({"trades": 25, "jours": 2, "net": 3.0, "refus": []}) == "TROP_PEU_DE_TRADES"
    assert gel.juger({"trades": 0, "jours": 0, "net": None, "refus": []}) == "TROP_PEU_DE_TRADES"


def test_le_levier_est_ramene_a_celui_du_contrat_et_rien_d_autre_ne_change() -> None:
    """Le contrat PAPER impose le levier 1 et le moteur refuse tout autre gel (COPY_V21_PAPER_LEVERAGE_OUTSIDE_CONTRACT).
    Deux des trois candidats du 19/11 avaient ete trouves avec un levier 2 et 5, a notionnel <= capital."""
    origine = {"paper_leverage": 5.0, "horizon_ms": 1_800_000, "core_notional_usd": 60.0, "probe_notional_usd": 40.0}
    ramenes, levier = gel.au_contrat(origine)
    assert levier == 5.0 and ramenes == {**origine, "paper_leverage": 1.0}
    assert origine["paper_leverage"] == 5.0, "le candidat pre-enregistre n'est pas modifie"
    assert gel.au_contrat({"paper_leverage": 1.0, "horizon_ms": 1}) == ({"paper_leverage": 1.0, "horizon_ms": 1}, 1.0)


def test_un_notionnel_au_dessus_du_capital_n_est_pas_rejouable_au_contrat() -> None:
    import pytest as _pytest

    with _pytest.raises(ValueError, match="NOTIONNEL_AU_DESSUS_DU_CAPITAL"):
        gel.au_contrat({"paper_leverage": 2.0, "core_notional_usd": 90.0, "probe_notional_usd": 40.0})


def test_un_resultat_amende_exige_son_amendement_ecrit(tmp_path: Path) -> None:
    """Un rejeu apres correction de l'instrument n'est permis que si l'amendement qui le justifie est DEJA ecrit."""
    assert gel.fichier_du_resultat(tmp_path, None) == tmp_path / gel.RESULTAT
    with pytest.raises(FileNotFoundError, match="AMENDEMENT_2"):
        gel.fichier_du_resultat(tmp_path, 2)
    (tmp_path / "GEL_HORS_ECHANTILLON_AMENDEMENT_2.json").write_text("{}", encoding="utf-8")
    assert gel.fichier_du_resultat(tmp_path, 2) == tmp_path / "GEL_HORS_ECHANTILLON_RESULTAT_APRES_AMENDEMENT_2.json"


def test_chaque_candidat_rejoue_est_sauvegarde_aussitot_et_jamais_rejoue(tmp_path: Path) -> None:
    """2/12/2026 : le rejeu complet dure des dizaines de minutes a 4 Go ; une coupure memoire ne doit rien faire
    perdre, et un candidat deja rejoue ne doit pas l'etre une seconde fois (ce serait un second regard)."""
    assert gel.etapes_faites(tmp_path, 2) == {}
    gel.sauvegarder_etape(tmp_path, 2, {"trial_number": 148777, "trades": 12, "net": -0.4})
    with pytest.raises(FileExistsError):
        gel.sauvegarder_etape(tmp_path, 2, {"trial_number": 148777, "trades": 99, "net": 9.9})
    gel.sauvegarder_etape(tmp_path, 2, {"trial_number": 149161, "trades": 5, "net": 0.1})
    faites = gel.etapes_faites(tmp_path, 2)
    assert sorted(faites) == [148777, 149161] and faites[148777]["trades"] == 12, "la premiere mesure fait foi"
    assert gel.etapes_faites(tmp_path, 3) == {}, "les etapes d'un amendement ne servent pas a un autre"


def test_le_resultat_n_est_assemble_que_lorsque_tous_les_candidats_sont_rejoues(tmp_path: Path) -> None:
    candidats = [{"trial_number": 1}, {"trial_number": 2}]
    gel.sauvegarder_etape(tmp_path, 2, {"trial_number": 2, "trades": 5})
    assert gel.restants(candidats, gel.etapes_faites(tmp_path, 2)) == [{"trial_number": 1}]
    gel.sauvegarder_etape(tmp_path, 2, {"trial_number": 1, "trades": 7})
    faites = gel.etapes_faites(tmp_path, 2)
    assert gel.restants(candidats, faites) == []
    assert [m["trades"] for m in gel.dans_l_ordre(candidats, faites)] == [7, 5], "dans l'ordre du pre-enregistrement"
