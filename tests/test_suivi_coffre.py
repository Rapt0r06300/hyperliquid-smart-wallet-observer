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
