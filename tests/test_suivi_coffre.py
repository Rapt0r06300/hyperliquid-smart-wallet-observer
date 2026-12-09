"""Écran de suivi coffre : rendu pur de l'avancement/ETA (lecture seule)."""
from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path

_MOD = Path(__file__).resolve().parents[1] / "tools" / "suivi_coffre.py"
_spec = importlib.util.spec_from_file_location("suivi_coffre", _MOD)
sc = importlib.util.module_from_spec(_spec)
assert _spec and _spec.loader
_spec.loader.exec_module(sc)


def test_barre():
    assert sc.barre(0, 10) == "[----------]"
    assert sc.barre(50, 10) == "[#####-----]"
    assert sc.barre(100, 10) == "[##########]"
    # bornage : valeurs hors [0,100]
    assert sc.barre(-5, 10) == "[----------]"
    assert sc.barre(999, 10) == "[##########]"


def test_fmt_duree():
    assert sc._fmt_duree(0) == "0s"
    assert sc._fmt_duree(90) == "1m30s"
    assert sc._fmt_duree(3660) == "1h01m"


def test_rendu_en_cours():
    now = time.time() * 1000
    st = {
        "stage": "CERTIFICATION", "pct": 42.0, "i": 12, "n": 50,
        "fichier": "vault_fills.jsonl", "octets_faits": 5_000_000,
        "octets_total": 12_000_000, "debit_mo_s": 3.2, "eta_s": 140,
        "termine": False, "updated_ms": now,
    }
    out = "\n".join(sc.rendre(st, maintenant_ms=now))
    assert "EN COURS" in out
    assert "42.0%" in out
    assert "12/50" in out
    assert "ETA estimée : ~2m20s" in out
    assert "vault_fills.jsonl" in out


def test_rendu_perime_sans_verification_ne_conclut_pas_a_inactif():
    now = time.time() * 1000
    st = {"stage": "CERTIFICATION", "pct": 10.0, "termine": False,
          "updated_ms": now - (sc.PERIME_S + 30) * 1000}
    out = "\n".join(sc.rendre(st, maintenant_ms=now))
    assert "SUIVI PÉRIMÉ" in out
    assert "INACTIF" not in out


def test_rendu_termine_avec_bilan():
    now = time.time() * 1000
    st = {"stage": "TERMINE", "pct": 100.0, "termine": True, "code": 0,
          "resume": {"deposes": 1234, "quarantaine": 5, "doublons": 2},
          "updated_ms": now}
    out = "\n".join(sc.rendre(st, maintenant_ms=now))
    assert "TERMINE" in out
    assert "1234" in out


def test_rendu_sans_statut():
    out = "\n".join(sc.rendre(None, maintenant_ms=time.time() * 1000))
    assert "En attente" in out


def test_rendu_rattrapage_affiche_les_compteurs_locaux_en_direct():
    now = 1_790_000_000_000
    progression = {
        "schema": "hypersmart.rattrapage_progression.v1", "active": True,
        "stage": "PARCOURS_PROJET", "updated_ms": now, "started_ms": now - 5_000,
        "entrees_vues": 1_234, "fichiers_de_donnees": 67, "dossiers_vus": 12,
        "fichiers_de_controle": 8, "liens_symboliques_non_suivis": 1,
        "chemin": "runtime/data",
    }

    out = "\n".join(sc.rendre(None, maintenant_ms=now,
                              rattrapage_progression=progression))

    assert "RATTRAPAGE EN COURS" in out
    assert "1 234 entrées" in out
    assert "67 fichiers de données" in out
    assert "Fichiers de contrôle séparés : 8 ; liens non suivis : 1" in out
    assert "runtime/data" in out
    assert "ETA non calculée" in out


def test_rattrapage_frais_remplace_le_statut_certificateur_perime():
    now = 1_790_000_000_000
    statut_ancien = {"stage": "CERTIFICATION", "termine": False,
                     "updated_ms": now - 60_000, "pct": 15}
    progression = {
        "schema": "hypersmart.rattrapage_progression.v1", "active": True,
        "stage": "PARCOURS_PROJET", "updated_ms": now,
        "started_ms": now - 5_000, "entrees_vues": 1, "fichiers_de_donnees": 0,
        "dossiers_vus": 1, "chemin": ".",
    }

    out = "\n".join(sc.rendre(statut_ancien, maintenant_ms=now,
                              rattrapage_progression=progression))

    assert "RATTRAPAGE EN COURS" in out
    assert "INACTIF" not in out
    assert "15.0%" not in out


def test_rendu_rattrapage_perime_ne_confirme_pas_une_activite():
    now = 1_790_000_000_000
    progression = {
        "schema": "hypersmart.rattrapage_progression.v1", "active": True,
        "stage": "PARCOURS_PROJET", "updated_ms": now - int((sc.PERIME_S + 5) * 1000),
        "started_ms": now - 90_000, "entrees_vues": 1_234,
        "fichiers_de_donnees": 67, "dossiers_vus": 12, "chemin": "runtime/data",
    }

    out = "\n".join(sc.rendre(None, maintenant_ms=now,
                              rattrapage_progression=progression))

    assert "RATTRAPAGE SANS BATTEMENT RÉCENT" in out
    assert "activité non confirmée" in out
    assert "RATTRAPAGE EN COURS" not in out


def test_lire_rattrapage_progression_valide_le_schema_et_les_champs(tmp_path):
    chemin = tmp_path / sc.PROGRESSION_RATTRAPAGE
    chemin.parent.mkdir(parents=True)
    chemin.write_text(json.dumps({
        "schema": "hypersmart.rattrapage_progression.v1", "active": True,
        "stage": "PARCOURS_PROJET", "updated_ms": 1_790_000_000_000,
    }), encoding="utf-8")

    assert sc.lire_rattrapage_progression(tmp_path)["stage"] == "PARCOURS_PROJET"

    chemin.write_text('{"schema":"invalide"}', encoding="utf-8")
    assert sc.lire_rattrapage_progression(tmp_path) is None


def test_lire_etat_taches_rattrapage_resume_les_resultats_sans_les_certifier(tmp_path):
    chemin = tmp_path / "runtime" / "data" / "rattrapage_trous_etat.json"
    chemin.parent.mkdir(parents=True)
    chemin.write_text(json.dumps({"taches": {
        "candle|BTC|1|2": {"statut": "COMBLE", "lignes": 4, "ms": 1_790_000_000_001},
        "asset_ctx|ETH|1|2": {"statut": "HORS_PORTEE", "lignes": 0, "ms": 1_790_000_000_002},
        "trades|SOL|1|2": {"statut": "ECHEC", "lignes": 0, "ms": 1_790_000_000_000},
    }}), encoding="utf-8")

    etat = sc.lire_etat_taches_rattrapage(tmp_path)

    assert etat["taches_total"] == 3
    assert etat["statuts"] == {"COMBLE": 1, "HORS_PORTEE": 1, "ECHEC": 1}
    assert etat["derniere_tache"] == "asset_ctx|ETH|1|2"
    assert etat["processus_confirme"] is False
    lignes = "\n".join(sc.lignes_etat_taches_rattrapage(etat, 1_790_000_000_003))
    assert "registre local" in lignes
    assert "pas une preuve de certification" in lignes
    assert "COMBLE 1" in lignes and "HORS_PORTEE 1" in lignes


def test_suivi_verifie_le_pid_par_chemin_du_script_et_rejette_un_pid_etranger(tmp_path, monkeypatch):
    import sys
    import types

    class Processus:
        def __init__(self, _pid):
            pass

        def cmdline(self):
            return ["python.exe", str(tmp_path / "tools" / "rattrapage_complet.py")]

    monkeypatch.setitem(sys.modules, "psutil", types.SimpleNamespace(Process=Processus))

    assert sc._processus_rattrapage_vivant(tmp_path, 41248) is True
    assert sc._processus_rattrapage_vivant(tmp_path / "autre_depot", 41248) is False


def test_suivi_ne_montre_pas_audit_termine_si_le_processus_rattrapage_est_vivant():
    now = 1_790_000_000_000
    progression = {
        "schema": "hypersmart.rattrapage_progression.v1", "active": False,
        "stage": "AUDIT_TERMINE", "updated_ms": now - 5_000_000,
    }
    etat_taches = {"processus_confirme": True, "pid": 41248,
                   "derniere_tache_ms": now - 2_000}

    lignes = sc.lignes_progression_rattrapage(progression, now, etat_taches)

    assert "RATTRAPAGE EN COURS — processus vérifié vivant (PID 41248)" in lignes[0]
    assert "DERNIER AUDIT DU COFFRE TERMINÉ" not in lignes[0]
    assert any("Dernier battement de l’audit terminé" in ligne for ligne in lignes)
    assert not any("Dernier battement : il y a" in ligne for ligne in lignes)


def test_rendu_ne_presente_pas_un_ancien_echec_certificateur_comme_le_passage_actuel():
    now = 1_790_000_000_000
    ancien_statut = {
        "stage": "ERREUR INATTENDUE — sortie console indisponible",
        "termine": True,
        "code": 1,
        "updated_ms": now - 6 * 60 * 60 * 1000,
        "pct": 12.1,
        "octets_total": 77_070_000_000,
        "eta_s": 468,
    }
    progression = {
        "schema": "hypersmart.rattrapage_progression.v1",
        "active": False,
        "stage": "AUDIT_TERMINE",
        "updated_ms": now - 5 * 60 * 60 * 1000,
        "started_ms": now - 5 * 60 * 60 * 1000,
        "suite": "SCELLEMENT_DANS_CE_LANCEMENT",
    }
    taches = {
        "processus_confirme": True,
        "pid": 41248,
        "taches_total": 10,
        "statuts": {"COMBLE": 3},
        "derniere_tache_ms": now - 2_000,
        "derniere_tache": "asset_ctx|BTC|1|2",
        "dernier_statut": "COMBLE",
    }

    out = "\n".join(sc.rendre(
        ancien_statut,
        maintenant_ms=now,
        certificateur_actif=False,
        rattrapage_progression=progression,
        rattrapage_taches=taches,
    ))

    assert "RATTRAPAGE EN COURS — le dernier état Certificateur précède cette passe" in out
    assert "Dernier état Certificateur (avant cette passe) : ERREUR INATTENDUE" in out
    assert "TERMINE (code 1)" not in out
    assert "processus vérifié vivant (PID 41248)" in out
    assert "pas une preuve de certification SAFE" in out
    assert "aucune mesure disponible pour l’instant" in out
    assert "12.1%" not in out and "77.07 Go" not in out and "ETA estimée" not in out


def test_lire_etat_taches_rattrapage_invalide_le_cache_apres_nouvelle_ecriture(tmp_path):
    chemin = tmp_path / "runtime" / "data" / "rattrapage_trous_etat.json"
    chemin.parent.mkdir(parents=True)
    chemin.write_text(json.dumps({"taches": {
        "candle|BTC|1|2": {"statut": "COMBLE", "ms": 1},
    }}), encoding="utf-8")
    premiere = sc.lire_etat_taches_rattrapage(tmp_path)
    chemin.write_text(json.dumps({"taches": {
        "candle|BTC|1|2": {"statut": "COMBLE", "ms": 1},
        "candle|ETH|1|2": {"statut": "COMBLE", "ms": 2},
    }}), encoding="utf-8")

    seconde = sc.lire_etat_taches_rattrapage(tmp_path)

    assert premiere["taches_total"] == 1
    assert seconde["taches_total"] == 2


def test_rendu_tache_rattrapage_affiche_le_processus_et_le_silence_sans_fausse_eta():
    now = 1_790_000_000_000
    progression = {
        "schema": "hypersmart.rattrapage_progression.v1", "active": True,
        "stage": "TACHE_RATTRAPAGE", "updated_ms": now, "started_ms": now - 42_000,
        "tache": "bougies-1d", "rang": 2, "total": 4, "pid_tache": 321,
        "lignes_sortie": 7, "derniere_sortie_ms": now - 25_000,
    }

    out = "\n".join(sc.rendre(None, maintenant_ms=now,
                              rattrapage_progression=progression))

    assert "PROCESSUS DE RATTRAPAGE VIVANT" in out
    assert "bougies-1d" in out and "2/4" in out
    assert "PID 321" in out
    assert "aucune nouvelle sortie" not in out
    assert "SANS SORTIE RÉCENTE" in out
    assert "activité métier non confirmée" in out
    assert "Dernière ligne reçue : il y a 25s" in out


def test_rendu_phase_rattrapage_affiche_la_sous_etape_et_la_tache_courante():
    now = 1_790_000_000_000
    progression = {
        "schema": "hypersmart.rattrapage_progression.v1", "active": True,
        "stage": "RATTRAPAGE_TROUS", "sous_etape": "TACHE_RATTRAPAGE",
        "updated_ms": now, "started_ms": now - 60_000,
        "tache": "asset_ctx|BTC", "rang": 7, "total": 20_910,
        "pid_tache": 41248, "lignes_sortie": 13,
        "derniere_sortie_ms": now - 2_000,
        "suite": "SCELLEMENT_DANS_CE_LANCEMENT",
    }

    out = "\n".join(sc.lignes_progression_rattrapage(progression, now))

    assert "PROCESSUS DE RATTRAPAGE VIVANT — sortie récente" in out
    assert "asset_ctx|BTC" in out and "7/20 910" in out
    assert "PID 41248" in out
    assert "13 ligne(s) reçue(s)" in out
    assert "Dernière ligne reçue : il y a 2s" in out
    assert "Suite prévue : le scellement continue" in out
    assert "ETA non calculée" in out


def test_rendu_audit_recensement_certificateur_affiche_compteurs_et_chemin():
    now = 1_790_000_000_000
    statut = {
        "stage": "AUDIT_RECENSEMENT_LOCAL", "termine": False, "updated_ms": now,
        "scan_entrees_vues": 1_234, "scan_donnees_trouvees": 67,
        "scan_dossiers_vus": 12, "scan_fichiers_controle": 8,
        "scan_liens_non_suivis": 1, "scan_chemin": "runtime/data",
    }

    out = "\n".join(sc.rendre(statut, maintenant_ms=now))

    assert "inventaire du dépôt local" in out
    assert "1 234 entrées" in out
    assert "67 fichiers de données" in out
    assert "Fichiers de contrôle séparés : 8 ; liens non suivis : 1" in out
    assert "runtime/data" in out
    assert "ETA non calculée" in out


def test_couverture_est_visible_des_l_ouverture_sans_certificateur_actif(tmp_path):
    rapport = {"schema": "hypersmart.recensement_donnees.v2", "genere_ms": 1_000_000,
               "complet": True, "cent_pour_cent": False, "fichiers_de_donnees": 52_983,
               "couverture_pct": 98.09, "preuves_non_relues": 2_225,
               "totaux": {"A_PROUVER": {"fichiers": 1_011}},
               "magasins_non_verifies": {"datasets": {}}}
    chemin = tmp_path / sc.COUVERTURE
    chemin.parent.mkdir(parents=True)
    chemin.write_text(json.dumps(rapport), encoding="utf-8")

    out = "\n".join(sc.rendre(None, maintenant_ms=1_060_000,
                              couverture=sc.lire_couverture(tmp_path)))

    assert "98.090 % de 52 983 fichiers (il y a 1m00s)" in out
    assert "À prouver : 1 011 fichiers ; reçus non relus : 2 225" in out
    assert "Magasins séparés : 1 ; global : NON PROUVÉ" in out


def test_couverture_affiche_portee_et_verdict_alinasync_par_shard():
    now = 1_790_000_000_000
    report = {
        "schema": "hypersmart.recensement_donnees.v2", "genere_ms": now,
        "complet": True, "cent_pour_cent": False, "fichiers_de_donnees": 1,
        "couverture_pct": 100.0, "preuves_non_relues": 0,
        "totaux": {"A_PROUVER": {"fichiers": 0}}, "magasins_non_verifies": {},
        "fraicheur_recensement": {"statut": "AUCUN_CHANGEMENT_DETECTE", "sources_modifiees": []},
        "alinasync": {
            "statut": "ALINASYNC_IDENTITES_PAR_SHARD_RECONCILIEES",
            "reconciliation_identites_par_shard": {
                "selection_scope": "ALL_SAFE_REPLAYABLE",
                "shards_identites_reconciliees": 1_234,
                "shards_attendus": 1_234,
            },
        },
    }

    lines = sc.lignes_couverture(report, now)

    assert "AlinaSync : 1 234/1 234 shards SAFE" in lines[-1]
    assert "tous les SAFE rejouables | preuve vérifiée au dernier scan" in lines[-1]

    report["alinasync"]["statut"] = "ALINASYNC_IDENTITES_PAR_SHARD_NON_VERIFIEES"
    report["alinasync"]["reconciliation_identites_par_shard"].update(
        selection_scope="COPY_VAULT_ONLY", shards_identites_reconciliees=1_000,
    )
    lines = sc.lignes_couverture(report, now)
    assert "1 000/1 234 shards SAFE" in lines[-1]
    assert "Copy-Vault seulement | preuve à revérifier" in lines[-1]


def test_couverture_est_marquee_perimee_apres_mise_a_jour_catalogue_et_recus(tmp_path):
    now_ms = int(time.time() * 1000)
    generated_ms = now_ms - 120_000
    for relative in (
        "catalog/DATA_INDEX.json",
        "runtime/recovery/full/RESTORE_REPORT.json",
        "runtime/recovery/full/UNPACK_REPORT.json",
        "runtime/recovery/full/SYNC_REPORT.json",
    ):
        source = tmp_path / relative
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("{}", encoding="utf-8")
    report = {
        "schema": "hypersmart.recensement_donnees.v2", "genere_ms": generated_ms,
        "complet": True, "cent_pour_cent": True, "fichiers_de_donnees": 1,
        "couverture_pct": 100.0, "preuves_non_relues": 0,
        "totaux": {"A_PROUVER": {"fichiers": 0}}, "magasins_non_verifies": {},
        "catalogue_safe": {"sha256_data_index": "a" * 64},
        "alinasync": {
            "statut": "ALINASYNC_IDENTITES_PAR_SHARD_RECONCILIEES",
            "sha256_restore_report": "b" * 64,
            "sha256_unpack_report": "c" * 64,
            "sha256_sync_report": "d" * 64,
            "reconciliation_identites_par_shard": {
                "selection_scope": "ALL_SAFE_REPLAYABLE",
                "shards_identites_reconciliees": 1, "shards_attendus": 1,
            },
        },
    }
    report_path = tmp_path / sc.COUVERTURE
    report_path.parent.mkdir(parents=True)
    report_path.write_text(json.dumps(report), encoding="utf-8")

    loaded = sc.lire_couverture(tmp_path)

    assert loaded is not None
    assert loaded["fraicheur_recensement"]["statut"] == "PERIME"
    assert set(loaded["fraicheur_recensement"]["sources_modifiees"]) == {
        "DATA_INDEX", "RESTORE_REPORT", "UNPACK_REPORT", "SYNC_REPORT",
    }
    lines = sc.lignes_couverture(loaded, now_ms)
    assert "RAPPORT PÉRIMÉ" in lines[0]
    assert "relancez le Certificateur manuellement" in lines[3]
    assert "global : PROUVÉ" not in "\n".join(lines)
    assert "données modifiées après le scan" in lines[-1]
    del loaded["alinasync"]
    assert "AlinaSync : reçus modifiés depuis le scan" in \
        sc.lignes_couverture(loaded, now_ms)[-1]


def test_ancien_rapport_ne_devient_pas_preuve_globale_dans_le_suivi():
    out = "\n".join(sc.rendre({"stage": "TERMINE", "termine": True, "code": 0},
                              maintenant_ms=1_000_000, couverture={"cent_pour_cent": True}))
    assert "ancien rapport, périmètre global inconnu" in out
    assert "global : PROUVÉ" not in out


def test_statut_perime_reste_actif_si_le_verrou_confirme_le_processus():
    now = time.time() * 1000
    st = {"stage": "CERTIFICATION", "pct": 10.0, "termine": False,
          "eta_s": 120, "updated_ms": now - 90_000}
    out = "\n".join(sc.rendre(st, maintenant_ms=now, certificateur_actif=True))
    assert "EN COURS" in out
    assert "INACTIF" not in out
    assert "1m30s" in out


def test_eta_est_recomptee_depuis_la_derniere_mesure():
    now = time.time() * 1000
    st = {"stage": "CERTIFICATION", "pct": 10.0, "termine": False,
          "eta_s": 140, "updated_ms": now - 30_000}
    out = "\n".join(sc.rendre(st, maintenant_ms=now, certificateur_actif=True))
    assert "ETA estimée : ~1m50s" in out


def test_eta_reste_ancree_a_la_mesure_pendant_les_heartbeat():
    mesure_ms = time.time() * 1000 - 20_000
    now = mesure_ms + 20_000
    st = {"stage": "COMPRESSION", "pct": 10.0, "termine": False,
          "eta_s": 100, "eta_updated_ms": mesure_ms, "updated_ms": now}
    out = "\n".join(sc.rendre(st, maintenant_ms=now, certificateur_actif=True))
    assert "ETA estimée : ~1m20s" in out


def test_rendu_compression_affiche_compte_volume_et_fichiers_actifs():
    now = time.time() * 1000
    st = {"stage": "COMPRESSION", "termine": False,
          "compression_faits": 1, "compression_candidats": 3,
          "compression_octets_traites": 1000, "compression_octets_total": 6000,
          "compression_octets_compressees": 500,
          "compression_en_traitement": 2, "eta_s": 80,
          "eta_updated_ms": now, "updated_ms": now}
    out = "\n".join(sc.rendre(st, maintenant_ms=now, certificateur_actif=True))
    assert "Compression : 1/3 fichiers terminés" in out
    assert "Volume compressé confirmé" in out
    assert "Fichiers actuellement traités : 2" in out
    assert "ETA estimée : ~1m20s" in out


def test_rendu_debit_io_processus_est_distinct_du_volume_certifie():
    now = time.time() * 1000
    st = {"stage": "CERTIFICATION", "pct": 50.0, "termine": False,
          "octets_faits": 5_000_000, "octets_total": 10_000_000, "updated_ms": now}
    io = {"pid": 1234, "read_bytes": 20_000_000, "read_mo_s": 3.5}
    out = "\n".join(sc.rendre(st, maintenant_ms=now, certificateur_actif=True,
                             lecture_processus=io))
    assert "3.5 Mo/s" in out
    assert "Volume source confirmé" in out


def test_rendu_signale_un_calcul_actif_meme_si_les_lectures_disque_sont_nulles():
    now = time.time() * 1000
    st = {"stage": "CERTIFICATION", "pct": 50.0, "termine": False, "updated_ms": now}
    io = {"pid": 1234, "read_bytes": 100, "read_mo_s": 0.0, "cpu_percent": 96.0,
          "cpu_window_s": 5.0, "process_count": 1}
    out = "\n".join(sc.rendre(st, maintenant_ms=now, certificateur_actif=True,
                             lecture_processus=io))
    assert "0.0 Mo/s" in out
    assert "Activité CPU observée : 96% d'un cœur" in out


def test_rendu_distingue_debit_confirme_et_debit_disque():
    now = time.time() * 1000
    st = {"stage": "CERTIFICATION", "pct": 50.0, "termine": False, "updated_ms": now}
    progression = {"stage": "CERTIFICATION", "mo_s": 1.2,
                   "nouveaux_octets": int(1.2 * 1048576), "window_s": 5.0}
    out = "\n".join(sc.rendre(st, maintenant_ms=now, certificateur_actif=True,
                             progression_lot=progression))
    assert "Débit confirmé des fichiers terminés : 1.2 Mo/s" in out


def test_rendu_explique_quand_aucun_fichier_n_est_termine_dans_la_fenetre():
    now = time.time() * 1000
    st = {"stage": "CERTIFICATION", "pct": 50.0, "termine": False, "updated_ms": now}
    progression = {"stage": "CERTIFICATION", "mo_s": 0.0,
                   "nouveaux_octets": 0, "window_s": 3.0}
    out = "\n".join(sc.rendre(st, maintenant_ms=now, certificateur_actif=True,
                             progression_lot=progression))
    assert "Aucun fichier terminé dans cette fenêtre" in out


def test_sonde_debit_lecture_mesure_une_fenetre_reelle():
    sonde = sc._SondeDebitLecture(fenetre_s=5)
    premier = sonde.actualiser({"pid": 1234, "read_bytes": 0}, maintenant=10)
    assert "read_mo_s" not in premier
    mesure = sonde.actualiser({"pid": 1234, "read_bytes": 10 * 1048576}, maintenant=15)
    assert mesure["read_mo_s"] == 2.0
    assert mesure["window_s"] == 5


def test_sonde_mesure_le_calcul_cpu_quand_les_octets_disque_sont_stables():
    sonde = sc._SondeDebitLecture(fenetre_s=5)
    sonde.actualiser({"pid": 1234, "read_bytes": 100, "cpu_seconds": 10.0}, maintenant=10)
    mesure = sonde.actualiser({"pid": 1234, "read_bytes": 100, "cpu_seconds": 12.0}, maintenant=12)
    assert mesure["read_mo_s"] == 0.0
    assert mesure["cpu_percent"] == 100.0


def test_sonde_debit_confirme_est_calcule_sur_une_fenetre_de_statuts():
    sonde = sc._SondeAvancementStatut(fenetre_s=10)
    st = {"batch_id": "b1", "stage": "CERTIFICATION", "octets_faits": 10 * 1048576}
    assert sonde.actualiser(st, maintenant=10) is None
    st = {**st, "octets_faits": 14 * 1048576}
    mesure = sonde.actualiser(st, maintenant=14)
    assert mesure["nouveaux_octets"] == 4 * 1048576
    assert mesure["mo_s"] == 1.0
    mesure = sonde.actualiser(st, maintenant=25)
    assert mesure["mo_s"] == 0.0


def test_etape_terminee_ne_clot_pas_le_suivi_si_processus_encore_actif():
    now = time.time() * 1000
    st = {"stage": "TERMINE", "pct": 100.0, "termine": True, "code": 0,
          "updated_ms": now}
    out = "\n".join(sc.rendre(st, maintenant_ms=now, certificateur_actif=True))
    assert "toujours actif" in out.lower()
    assert "TERMINE (code 0)" not in out


def test_rendu_progression_interne_du_fichier_courant():
    now = time.time() * 1000
    st = {"stage": "CERTIFICATION", "pct": 50.0, "termine": False,
          "fichier": "bbo_tape.jsonl.gz", "fichier_phase": "LECTURE JSONL",
          "fichier_octets_lus": 25 * 1048576, "fichier_octets_total": 100 * 1048576,
          "fichier_lignes_lues": 500_000, "fichier_debit_mo_s": 8.0,
          "updated_ms": now}
    out = "\n".join(sc.rendre(st, maintenant_ms=now, certificateur_actif=True))
    assert "25.0 Mo / 100.0 Mo (25.0%)" in out
    assert "500 000" in out
    assert "8.0 Mo/s" in out


def test_barre_du_lot_ne_recycle_pas_le_pourcentage_estime_du_fichier():
    now = time.time() * 1000
    st = {"stage": "CERTIFICATION", "pct": 92.0, "pct_confirme": 87.0,
          "pct_estime": 92.0, "fichier_pct": 50.0, "fichier_phase": "HASH SOURCE",
          "termine": False, "updated_ms": now}
    out = "\n".join(sc.rendre(st, maintenant_ms=now, certificateur_actif=True))
    assert "Progression confirmée du lot" in out and "87.0%" in out
    assert "Fichier courant" in out and "50.0% (HASH SOURCE)" in out


def test_rendu_dit_la_memoire_des_listes_anti_doublons_du_certificateur():
    """3/12/2026 : le certificateur a pris 25 Go sans que rien ne le montre. Il publie désormais ce que ses deux listes
    anti-doublons occupent ; le suivi l'affiche pendant la certification, et se tait quand l'information manque."""
    now = time.time() * 1000
    st = {
        "stage": "CERTIFICATION", "pct": 42.0, "i": 12, "n": 50, "fichier": "bbo_tape.jsonl.gz",
        "octets_faits": 5_000_000, "octets_total": 12_000_000, "termine": False, "updated_ms": now,
        "memoire_identites_mo": 512.4, "memoire_contenus_mo": 96.1,
    }
    out = "\n".join(sc.rendre(st, maintenant_ms=now))
    assert "Mémoire de ses listes anti-doublons : 608 Mo (identités 512 Mo, contenus du coffre 96 Mo)" in out
    sans = {k: v for k, v in st.items() if not k.startswith("memoire_")}
    assert "anti-doublons" not in "\n".join(sc.rendre(sans, maintenant_ms=now))
    illisible = {**st, "memoire_identites_mo": None}
    assert "anti-doublons" not in "\n".join(sc.rendre(illisible, maintenant_ms=now))


def test_rendu_verification_des_ticks_montre_l_avancement_sans_eta_inventee():
    """7/12/2026 — Florent (photo de l'écran) : « L'écran est bug je crois ». L'étape 3/3 (ticks natifs) ne publiait
    rien : l'écran restait figé sur le dernier fichier scellé (« dernière progression il y a 6h50 ») pendant des
    heures de travail réel. Elle montre maintenant dossiers parcourus et morceaux vérifiés ; pas de pourcentage ni
    d'ETA inventés (le total n'est connu qu'à la fin du parcours)."""
    now = time.time() * 1000
    st = {"stage": "VERIFICATION_TICKS", "termine": False, "updated_ms": now,
          "ticks_dossiers_faits": 613, "ticks_dossiers_connus": 2064, "ticks_controles": 41_250,
          "ticks_anomalies": 2, "ticks_dossier": "binance_usdm_public_readonly/trades/SOL",
          # restes du scellement (le statut live est fusionné) : jamais affichés pendant les ticks
          "eta_s": 300, "eta_updated_ms": now - 7 * 3600_000, "debit_mo_s": 10.9,
          "progression_ms": now - 7 * 3600_000, "memoire_identites_mo": 125.0, "memoire_contenus_mo": 25.0,
          "fichier_lignes_lues": 1234, "i": 4658, "n": 4658, "fichier": "micro_trades_1.jsonl.gz",
          "octets_faits": 272 * 2**30, "octets_total": 273 * 2**30, "octets_estimes_faits": 272 * 2**30,
          "fichier_octets_lus": 5_500_000, "fichier_phase": "DOUBLON VÉRIFIÉ"}
    out = "\n".join(sc.rendre(st, maintenant_ms=now))
    for perime in ("Débit moyen estimé du lot", "Dernière progression mesurée", "anti-doublons", "Lignes lues",
                   "Fichiers : 4658/4658", "  En cours : micro_trades", "Volume source confirmé",
                   "Volume estimé avec fichier courant", "Fichier courant lu"):
        assert perime not in out, perime
    assert "EN COURS" in out and "Etape  : VERIFICATION_TICKS" in out
    assert "613 dossier(s) parcouru(s) sur ~2 064 connus" in out
    assert "41 250 morceau(x) vérifié(s) à ce passage" in out and "2 anomalie(s)" in out
    assert "binance_usdm_public_readonly/trades/SOL" in out
    assert "ETA estimée" not in out


def test_une_etape_muette_du_certificateur_est_affichee_et_les_vieux_chiffres_masques():
    """7/12/2026 — Florent : « Aucun écran ne doit bug ». Quarantaine (1 h 19), preuves (27 min), AlinaSync (1 h 47)
    ne publient aucun compteur : l'écran montrait les chiffres d'une étape passée comme s'ils étaient actuels. Il dit
    maintenant QUELLE étape tourne (processus réel) et masque ce qui est antérieur à son début."""
    now = time.time() * 1000
    ancien = {"stage": "CERTIFICATION", "pct": 99.7, "pct_confirme": 99.7, "i": 4658, "n": 4658,
              "fichier": "micro_trades_1.jsonl.gz", "octets_faits": 272 * 2**30, "octets_total": 273 * 2**30,
              "eta_s": 300, "eta_updated_ms": now - 3600_000, "termine": False, "updated_ms": now - 3600_000}
    etape = {"script": "reparer_quarantaine.py", "pid": 42000, "depuis_ms": now - 600_000,
             "libelle": sc.LIBELLES_ETAPES["reparer_quarantaine.py"]}
    out = "\n".join(sc.rendre(ancien, maintenant_ms=now, certificateur_actif=True, etape_en_cours=etape))
    assert "Réparation de la quarantaine" in out and "processus actif depuis" in out
    for perime in ("99.7%", "Fichiers : 4658/4658", "micro_trades_1", "ETA estimée", "Volume source confirmé"):
        assert perime not in out, perime
    assert "masqués" in out


def test_une_etape_qui_publie_garde_son_affichage_et_dit_son_nom():
    now = time.time() * 1000
    st = {"stage": "CERTIFICATION", "pct": 42.0, "i": 12, "n": 50, "fichier": "vault_fills.jsonl",
          "octets_faits": 5_000_000, "octets_total": 12_000_000, "debit_mo_s": 3.2, "eta_s": 140,
          "termine": False, "updated_ms": now}
    etape = {"script": "sceller_coffre_local.py", "pid": 29788, "depuis_ms": now - 600_000,
             "libelle": sc.LIBELLES_ETAPES["sceller_coffre_local.py"]}
    out = "\n".join(sc.rendre(st, maintenant_ms=now, certificateur_actif=True, etape_en_cours=etape))
    assert "42.0%" in out and "12/50" in out and "Scellement" in out


def test_l_etape_du_passage_est_le_dernier_programme_lance_par_le_certificateur():
    enfants = [(10, ["python.exe", "-u", "C:/p/tools/rattrapage_complet.py", "--root", "."], 1000.0),
               (11, ["python.exe", "C:/p/tools/reparer_quarantaine.py", "--racine", "."], 2000.0)]
    e = sc.etape_du_passage(4242, enfants=enfants)
    assert e == {"script": "reparer_quarantaine.py", "pid": 11, "depuis_ms": 2_000_000,
                 "libelle": "Réparation de la quarantaine"}
    assert sc.etape_du_passage(4242, enfants=[]) is None and sc.etape_du_passage(None) is None
    inconnu = sc.etape_du_passage(1, enfants=[(5, ["python.exe", "x/tools/outil_neuf.py"], 3.0)])
    assert inconnu["libelle"] == "outil_neuf.py", "un programme inconnu est montré par son nom, jamais caché"


def test_une_etape_active_qui_ne_publie_plus_ne_montre_pas_ses_vieux_chiffres():
    """7/12/2026 (« Aucun écran ne doit bug ») : filet général. Le scelleur publie d'habitude, mais une partie peut
    être muette (vérification des ticks avant le 7/12) : processus actif, rien publié depuis plus que PERIME_S →
    les anciens chiffres sont masqués et l'écran dit depuis quand rien n'a été publié."""
    now = time.time() * 1000
    vieux = now - 7 * 3600_000
    st = {"stage": "CERTIFICATION", "pct": 99.7, "pct_confirme": 99.7, "i": 4658, "n": 4658,
          "fichier": "micro_trades_1.jsonl.gz", "octets_faits": 272 * 2**30, "octets_total": 273 * 2**30,
          "eta_s": 300, "eta_updated_ms": vieux, "termine": False, "updated_ms": vieux, "progression_ms": vieux}
    etape = {"script": "sceller_coffre_local.py", "pid": 29788, "depuis_ms": now - 14 * 3600_000,
             "libelle": sc.LIBELLES_ETAPES["sceller_coffre_local.py"]}
    activite = {"read_mo_s": 2.9, "io_scope": "certificateur + workers", "window_s": 4, "pid": 29788,
                "read_bytes": 1_620_000_000_000, "cpu_percent": 62.0, "cpu_window_s": 4, "process_count": 1}
    out = "\n".join(sc.rendre(st, maintenant_ms=now, certificateur_actif=True, etape_en_cours=etape,
                              lecture_processus=activite))
    assert "Scellement" in out and "rien publié depuis 7h00m" in out
    assert "Activité CPU observée : 62% d'un cœur" in out and "Lecture disque (certificateur + workers) : 2.9" in out
    for perime in ("99.7%", "Fichiers : 4658/4658", "micro_trades_1", "ETA estimée", "Volume source confirmé"):
        assert perime not in out, perime


def test_pendant_un_passage_l_ecran_ne_demande_pas_de_relancer_le_certificateur():
    """7/12/2026 (« Aucun écran ne doit bug ») : pendant que le Certificateur tourne, « relancez le Certificateur
    manuellement » était un conseil faux ; le passage en cours refait ce recensement à sa fin."""
    now = time.time() * 1000
    rapport = {"schema": "hypersmart.recensement_donnees.v2", "fichiers_de_donnees": 103_766, "couverture_pct": 95.591,
               "totaux": {"A_PROUVER": {"fichiers": 52}}, "preuves_non_relues": 5511, "magasins_non_verifies": {},
               "genere_ms": int(now - 66 * 3600_000),
               "fraicheur_recensement": {"statut": "PERIME", "sources_modifiees": ["SYNC_REPORT"]}}
    hors_passage = "\n".join(sc.lignes_couverture(rapport, now))
    assert "relancez le Certificateur manuellement" in hors_passage
    pendant = "\n".join(sc.lignes_couverture(rapport, now, passage_en_cours=True))
    assert "relancez" not in pendant and "le passage en cours le refait à sa fin" in pendant
    etape = {"script": "reparer_quarantaine.py", "pid": 1, "depuis_ms": now - 60_000, "libelle": "Réparation"}
    ecran = "\n".join(sc.rendre({"stage": "CERTIFICATION", "updated_ms": now - 3600_000, "termine": False},
                                maintenant_ms=now, certificateur_actif=True, couverture=rapport, etape_en_cours=etape))
    assert "relancez" not in ecran
