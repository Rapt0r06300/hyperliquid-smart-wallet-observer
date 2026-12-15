"""Le plan des jours téléchargés : seuls les jours VALIDÉS et présents, consécutifs ; même forme que le plan du coffre."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("plan_jours_telecharges", RACINE / "tools" / "plan_jours_telecharges.py")
P = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P)

J0 = 1_795_478_400_000  # 2026-11-24 00:00 UTC


def _manifeste(root: Path, jours: dict[str, str], presents: set[str]) -> None:
    import telecharger_donnees as TD

    dossier = root / TD.DOSSIER / P.SOURCE_SQD
    (dossier / "comptes_du_labo").mkdir(parents=True, exist_ok=True)
    fichiers = {}
    for jour, statut in jours.items():
        rel = f"comptes_du_labo/{jour}.parquet"
        fichiers[rel] = {"statut": statut, "jour": jour}
        if jour in presents:
            (dossier / rel).write_bytes(b"x")
    (dossier / "MANIFESTE.json").write_text(json.dumps({"fichiers": fichiers}), encoding="utf-8")


def test_seuls_les_jours_valides_et_presents_entrent(tmp_path):
    import telecharger_donnees as TD

    _manifeste(tmp_path, {"2026-11-24": TD.VALIDE, "2026-11-25": TD.VALIDE, "2026-11-26": "REJETE",
                          "2026-11-27": TD.VALIDE}, presents={"2026-11-24", "2026-11-26", "2026-11-27"})
    assert P.jours_valides(tmp_path) == ["2026-11-24", "2026-11-27"]


def test_le_plan_decoupe_les_jours_consecutifs_et_s_arrete_au_premier_trou():
    contenu = P.plan(["2026-11-24", "2026-11-25", "2026-11-27"], heures=6)
    assert contenu["jours"] == ["2026-11-24", "2026-11-25"]
    assert contenu["tranches"][0] == [J0, J0 + 6 * 3_600_000 - 1] and len(contenu["tranches"]) == 8
    assert contenu["couverture"]["continue"] is True
    assert contenu["couverture"]["dernier_ms"] == J0 + 2 * 86_400_000 - 1
    assert contenu["paper_read_only"] is True and contenu["real_execution"] is False


def test_depuis_utc_borne_le_debut():
    contenu = P.plan(["2026-11-24", "2026-11-25"], depuis_utc="2026-11-25", heures=24)
    assert contenu["jours"] == ["2026-11-25"] and contenu["tranches"] == [[J0 + 86_400_000, J0 + 2 * 86_400_000 - 1]]


def test_un_decoupage_qui_ne_divise_pas_la_journee_est_refuse():
    with pytest.raises(ValueError):
        P.plan(["2026-11-24"], heures=5)


def test_le_plan_ecrit_est_lu_par_la_phase_1(tmp_path):
    import telecharger_donnees as TD

    _manifeste(tmp_path, {"2026-11-24": TD.VALIDE}, presents={"2026-11-24"})
    sortie = tmp_path / "plan.json"
    assert P.main([str(tmp_path), "--sortie", str(sortie)]) == 0
    spec = importlib.util.spec_from_file_location("ldp_plan", RACINE / "tools" / "labo_deux_phases.py")
    outil = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(outil)
    tranches = outil._tranches_du_plan(sortie, verifier_coffre=tmp_path, exiger_provenance=False)
    assert len(tranches) == 12 and tranches[0] == (J0, J0 + 2 * 3_600_000 - 1)


def test_sans_jour_le_plan_est_indisponible(tmp_path, capsys):
    assert P.main([str(tmp_path), "--sortie", str(tmp_path / "plan.json")]) == 2
    assert "PLAN INDISPONIBLE" in capsys.readouterr().out


def test_le_telechargement_des_fills_part_au_plus_une_fois_toutes_les_6_heures(tmp_path):
    lances = []

    def popen(commande, **options):
        lances.append((commande, options))

    assert P.telecharger_si_du(tmp_path, popen=popen, maintenant=1_000_000.0) is True
    ((commande, options),) = lances
    assert commande[1:3] == ["-X", "utf8"] and commande[3].endswith("telecharger_donnees.py") and commande[commande.index("--jobs") + 1] == "sqd"
    assert commande[commande.index("--racine") + 1] == str(tmp_path) and options["cwd"] == str(tmp_path)
    assert P.telecharger_si_du(tmp_path, popen=popen, maintenant=1_000_000.0 + 5 * 3600) is False
    assert P.telecharger_si_du(tmp_path, popen=popen, maintenant=1_000_000.0 + 6 * 3600) is True
    assert len(lances) == 2


def test_le_telechargement_du_labo_prend_aussi_les_prix_de_marque_des_juges_du_portage(tmp_path):
    lances: list = []
    P.telecharger_si_du(tmp_path, popen=lambda commande, **options: lances.append(commande), maintenant=1_800_000_000.0)
    commande = lances[0]
    jobs = commande[commande.index("--jobs") + 1:commande.index("--types-chd")]
    assert jobs == ["sqd", "bougies", "cryptohftdata"], "les carnets en masse ne sont pas demandés : le pont les lit à la demande"
    assert commande[commande.index("--types-chd") + 1:][:1] == ["mark_price"]


def test_les_bougies_de_5_minutes_viennent_du_meme_outil_que_celles_du_coffre(tmp_path):
    import telecharger_donnees as TD
    commande = TD.commande_des_bougies(tmp_path)
    assert commande[1:3] == ["-X", "utf8"] and commande[3].endswith("backfill_candles_vaults.py")
    assert commande[commande.index("--root") + 1] == str(tmp_path)
    assert commande[commande.index("--intervalles") + 1] == "5m" and "--sans-funding" in commande
    # 14/12 18:37, mesuré : ~4,3 coins par minute (débit de l'API ménagé par l'outil), 326 coins -> ~77 min. Un passage
    # doit les faire TOUS : sinon un coin n'est rafraîchi qu'une fois par jour et les derniers créneaux des juges
    # manqueraient de prix de sortie.
    assert 326 / 4.3 * 60 <= float(commande[commande.index("--budget-s") + 1]) <= 2 * 3600
    assert "bougies" in TD.JOBS_CONNUS


def test_le_temoin_du_lancement_n_est_ecrit_qu_apres_un_lancement_reussi(tmp_path):
    """15/12/2026, contre-audit de Grok Bot : témoin écrit AVANT -> un lancement raté bloquait tout pendant 6 h."""
    import pytest

    def en_panne(_commande, **_options):
        raise OSError("lancement impossible")

    with pytest.raises(OSError):
        P.telecharger_si_du(tmp_path, popen=en_panne, maintenant=1_000_000.0)
    assert not (tmp_path / P.LANCEMENT).exists()
    assert P.telecharger_si_du(tmp_path, popen=lambda *_a, **_k: None, maintenant=1_000_060.0) is True
    assert (tmp_path / P.LANCEMENT).exists()


def test_sans_place_sur_le_disque_le_telechargement_ne_part_pas_et_le_dit(tmp_path):
    """15/12/2026, contre-audit de Grok Bot : disque plein (un jour SQD pèse ~470 Mo) -> vérifier la place d'abord."""
    lances = []
    assert P.telecharger_si_du(tmp_path, popen=lambda *a, **_k: lances.append(a), maintenant=1_000_000.0,
                               espace_libre=lambda _r: (P.ESPACE_LIBRE_MIN_GO - 1) * 1e9) is False
    assert lances == [] and not (tmp_path / P.LANCEMENT).exists()
    refus = json.loads((tmp_path / P.REFUS).read_text(encoding="utf-8"))
    assert refus["raison"] == "PLACE_INSUFFISANTE" and refus["libre_go"] == P.ESPACE_LIBRE_MIN_GO - 1
    assert P.telecharger_si_du(tmp_path, popen=lambda *a, **_k: lances.append(a), maintenant=1_000_000.0,
                               espace_libre=lambda _r: (P.ESPACE_LIBRE_MIN_GO + 1) * 1e9) is True
    assert len(lances) == 1
