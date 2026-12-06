"""Tests de reprise et de certification manuelle. L'ancien en-tête périodique est historique.

LE COFFRE EST LE MAGASIN PRINCIPAL : ce qui n'y entre pas n'existe pas pour le labo.

D'OU VIENNENT CES TESTS (16/11/2026). Le rattrapage ecrivait des milliers de jours-coins dans
``runtime/history``. Historiquement, la campagne les scellait toutes les 30 minutes via le
collecteur « coffre-certificateur » ; ce déclenchement périodique a été retiré. Donc : rattrapage lance collecteurs fermes, ou fenetre fermee
en cours de route (15/11, 21 h 32), et la donnee restait DEHORS. Le labo ne lit que le coffre : une
donnee non scellee est invisible, quelle que soit sa taille.

Corollaire immediat : si le rattrapage scelle lui-meme, DEUX scelleurs peuvent tourner ensemble
(le sien et le periodique). Ils ecrivent le meme ``SOURCES_TRAITEES.json`` et le dernier efface les
decalages d'octets de l'autre. D'ou un verrou partage, et les tests qui vont avec.

Pur : aucun reseau, aucun scellage reel.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


RACINE = Path(__file__).resolve().parents[1]
for chemin in (str(RACINE), str(RACINE / "src"), str(RACINE / "tools")):
    if chemin not in sys.path:
        sys.path.insert(0, chemin)

import rattrapage_complet as RC                      # noqa: E402
import sceller_coffre_local as SC                    # noqa: E402
from hl_observer.ops import verrou_pid as VP         # noqa: E402


# ─────────────── le verrou partage : un seul ecrivain sur un registre ───────────────
def test_une_chaine_alinasync_perimee_ne_peut_pas_terminer_en_succes():
    rapport = {
        "catalogue_safe": {"statut": "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES",
                           "lignes_déclarées": 17},
        "alinasync": {"statut": "ALINASYNC_RESTAURATION_PERIMEE_OU_INCOMPLETE"},
    }

    assert SC._statut_alinasync_a_actualiser(rapport) == (
        "ALINASYNC_RESTAURATION_PERIMEE_OU_INCOMPLETE"
    )
    assert SC._code_final_certification([], rapport) == 5


def test_un_recu_alinasync_perime_ne_masque_jamais_un_defaut_d_integrite_local():
    """4/12/2026 : le code 5 (seul le reçu AlinaSync est à actualiser) était rendu AVANT le contrôle d'intégrité du
    coffre LOCAL : un reçu périmé cachait un défaut plus grave (code 4). Le plus grave passe désormais en premier, donc
    un code 5 veut dire « LOCAL vérifié et sain, seul le reçu AlinaSync est ancien »."""
    perime = {
        "catalogue_safe": {"statut": "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES", "lignes_déclarées": 17},
        "alinasync": {"statut": "ALINASYNC_RESTAURATION_PERIMEE_OU_INCOMPLETE"},
    }
    index_douteux = {**perime, "magasins_non_verifies": {"runtime/coffre_certifie/local": {"inventaire_physique": {
        "fichiers": 1, "réconciliation_local_index": {"statut": "SHARDS_NON_INDEXES"}}}}}
    assert SC._code_final_certification([], index_douteux) == 4
    assert SC._code_final_certification([{"anomalie": True}], perime) == 4
    assert SC._code_final_certification([], perime) == 5


def test_aucun_nouveau_shard_ne_masque_pas_un_recu_alinasync_perime(tmp_path, monkeypatch):
    rapport = {
        "catalogue_safe": {"statut": "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES",
                           "lignes_déclarées": 17},
        "alinasync": {"statut": "ALINASYNC_RESTAURATION_PERIMEE_OU_INCOMPLETE"},
    }
    statut = {}
    monkeypatch.setattr(SC, "_ecrire_statut", lambda _root, **kwargs: statut.update(kwargs))
    journal = tmp_path / "certification.log"

    with journal.open("w", encoding="utf-8") as log:
        code = SC._finaliser_certification(
            tmp_path, [], rapport, {}, log, stage_succes="RIEN DE NOUVEAU",
        )

    assert code == 5
    assert statut["code"] == 5
    assert statut["stage"] == "ALINASYNC À ACTUALISER"
    assert "[INCOMPLET]" in journal.read_text(encoding="utf-8")


def test_un_shard_local_physique_non_indexe_interdit_le_succes(tmp_path, monkeypatch):
    rapport = {
        "catalogue_safe": {"statut": "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES",
                           "lignes_déclarées": 17},
        "alinasync": {"statut": "ALINASYNC_IDENTITES_PAR_SHARD_RECONCILIEES"},
        "magasins_non_verifies": {
            "runtime/coffre_certifie/local": {
                "inventaire_physique": {
                    "fichiers": 1,
                    "réconciliation_local_index": {
                        "statut": "ÉCARTS_PHYSIQUES_DÉTECTÉS",
                        "shards_physiques_non_indexés": 1,
                        "exemples_non_indexés": ["runtime/coffre_certifie/local/shards/bbo/orphan.gz"],
                    },
                },
            },
        },
    }
    statut = {}
    monkeypatch.setattr(SC, "_ecrire_statut", lambda _root, **kwargs: statut.update(kwargs))
    journal = tmp_path / "certification.log"

    with journal.open("w", encoding="utf-8") as log:
        code = SC._finaliser_certification(tmp_path, [], rapport, {}, log, stage_succes="RIEN DE NOUVEAU")

    assert SC._statut_index_local_a_reconcilier(rapport) == "ÉCARTS_PHYSIQUES_DÉTECTÉS"
    assert code == 4
    assert statut["code"] == 4
    assert statut["stage"] == "INTEGRITE A CORRIGER"
    assert "1 shard(s) physique(s) non indexé(s)" in journal.read_text(encoding="utf-8")
    assert "runtime/coffre_certifie/local/shards/bbo/orphan.gz" in journal.read_text(encoding="utf-8")


def test_parite_de_l_index_local_sans_rehash_ne_bloque_pas_le_succes():
    rapport = {
        "magasins_non_verifies": {
            "runtime/coffre_certifie/local": {
                "inventaire_physique": {
                    "fichiers": 1,
                    "réconciliation_local_index": {
                        "statut": "PARITÉ_ET_TAILLES_OK_SHA_NON_RELUS",
                        "shards_physiques_non_indexés": 0,
                    },
                },
            },
        },
    }

    assert SC._statut_index_local_a_reconcilier(rapport) is None
    assert SC._code_final_certification([], rapport) == 0


def test_un_statut_index_local_mal_forme_reste_bloquant():
    rapport = {
        "magasins_non_verifies": {
            "runtime/coffre_certifie/local": {
                "inventaire_physique": {
                    "fichiers": 1,
                    "réconciliation_local_index": {"statut": ["PARITÉ_ET_TAILLES_OK_SHA_NON_RELUS"]},
                },
            },
        },
    }

    assert SC._statut_index_local_a_reconcilier(rapport) == "INDEX_LOCAL_NON_VERIFIE"
    assert SC._code_final_certification([], rapport) == 4


def test_une_reprise_sans_nouveau_fichier_rafraichit_index_labo(tmp_path, monkeypatch):
    appels = []

    class IdentitesSansTravail:
        def __init__(self, *_args, **_kwargs):
            pass

        def bilan(self):
            return {"identites": 0, "tranches": 0, "octets_en_memoire": 0,
                    "budget_octets": 0, "deversements": 0, "rechargements": 0}

        def fermer(self):
            pass

    class CoffreSansTravail:
        def __init__(self, *_args, **_kwargs):
            pass

    monkeypatch.setattr(SC, "retirer_les_restes", lambda _path: {"fichiers": 0, "octets": 0})
    monkeypatch.setattr(SC, "IdentitesBornees", IdentitesSansTravail)
    monkeypatch.setattr(SC, "EnsembleDEntiers", CoffreSansTravail)
    monkeypatch.setattr(SC, "collecter_fichiers", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(SC, "_reprendre_les_points_inacheves", lambda *_args: 1)
    monkeypatch.setattr(SC, "_maj_coffre_index", lambda root, coffre: appels.append((root, coffre)))
    monkeypatch.setattr(SC, "recenser_non_certifies", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(SC, "_ecrire_statut", lambda *_args, **_kwargs: None)

    code = SC.main(["--root", str(tmp_path), "--nom", "aucun-fichier-de-test.jsonl"])

    assert code == 0
    assert appels == [(tmp_path.resolve(), tmp_path.resolve() / SC.COFFRE_RELDIR)]


def test_une_source_plus_recente_ne_fait_pas_perdre_un_shard_manifeste_non_indexe(tmp_path):
    import gzip
    import hashlib

    batch = "20261119T120706Z_1256bfb6"
    source = r"runtime\research_lab\data\micro_bbo_1795088413122677200.jsonl.gz"
    shard = "runtime/coffre_certifie/local/shards/micro_bbo/reprise.jsonl.gz"
    contenu = gzip.compress(b'{"coin":"BTC","ts_ex":1,"checksum":"event-1"}\n')
    chemin_shard = tmp_path / shard
    chemin_shard.parent.mkdir(parents=True, exist_ok=True)
    chemin_shard.write_bytes(contenu)
    entree = {
        "source": source, "famille": "micro_bbo", "source_tag": "HL_WS_PUBLIC",
        "shard": shard, "shard_sha256": hashlib.sha256(contenu).hexdigest(),
        "shard_octets": len(contenu), "deposes": 1, "coins": {"BTC": 1},
        "jours": {"1970-01-01": 1}, "ts_min_ms": 1, "ts_max_ms": 1,
    }
    dossier_manifeste = tmp_path / "runtime/coffre_certifie/local/manifests"
    dossier_manifeste.mkdir(parents=True)
    (dossier_manifeste / f"{batch}.json").write_text(json.dumps({
        "batch_id": batch, "en_cours": True, "genere_ms": 1, "mode": "tout",
        "total": {"deposes": 1}, "fichiers": [entree],
    }), encoding="utf-8")
    coffre = tmp_path / "runtime/coffre_certifie"
    coffre.mkdir(parents=True, exist_ok=True)
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({
        "schema": "hypersmart.coffre_certifie.local_index.v1", "tier": "LOCAL",
        "lots": [], "shards": [], "shards_remplaces": [],
    }), encoding="utf-8")
    etat_plus_recent = {"batch": "20261203T005536Z_aee5a009", "sha256": "sha-newer"}
    etat = {source: etat_plus_recent.copy()}
    journal = tmp_path / "reprise.log"

    with journal.open("w", encoding="utf-8") as log:
        repris = SC._reprendre_les_points_inacheves(tmp_path, coffre, etat, log)

    index = json.loads((coffre / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    assert repris == 1
    assert any(x.get("shard") == shard for x in index["shards"])
    assert etat[source] == etat_plus_recent


def _preparer_reprise_avec_shard_actif(tmp_path, lignes_source, lignes_actives, *, sha_actif=None):
    import gzip
    import hashlib

    batch = "20261119T120706Z_1256bfb6"
    source = r"runtime\research_lab\data\micro_bbo_1795088413122677200.jsonl.gz"
    shard = "runtime/coffre_certifie/local/shards/micro_bbo/reprise.jsonl.gz"
    actif = "runtime/coffre_certifie/local/shards/micro_bbo/actif.jsonl.gz"
    chemin_shard = tmp_path / shard
    chemin_actif = tmp_path / actif
    chemin_shard.parent.mkdir(parents=True, exist_ok=True)
    chemin_actif.parent.mkdir(parents=True, exist_ok=True)
    octets_source = gzip.compress(b"".join(lignes_source))
    octets_actifs = gzip.compress(b"".join(lignes_actives))
    chemin_shard.write_bytes(octets_source)
    chemin_actif.write_bytes(octets_actifs)
    entree = {
        "source": source, "famille": "micro_bbo", "source_tag": "HL_WS_PUBLIC",
        "shard": shard, "shard_sha256": hashlib.sha256(octets_source).hexdigest(),
        "shard_octets": len(octets_source), "deposes": len(lignes_source),
        "coins": {"BTC": len(lignes_source)}, "jours": {"1970-01-01": len(lignes_source)},
        "ts_min_ms": 1, "ts_max_ms": 1,
    }
    dossier_manifeste = tmp_path / "runtime/coffre_certifie/local/manifests"
    dossier_manifeste.mkdir(parents=True)
    (dossier_manifeste / f"{batch}.json").write_text(json.dumps({
        "batch_id": batch, "en_cours": True, "genere_ms": 1, "mode": "tout",
        "total": {"deposes": len(lignes_source)}, "fichiers": [entree],
    }), encoding="utf-8")
    coffre = tmp_path / "runtime/coffre_certifie"
    coffre.mkdir(parents=True, exist_ok=True)
    sha_reel = hashlib.sha256(octets_actifs).hexdigest()
    index = {
        "schema": "hypersmart.coffre_certifie.local_index.v1", "tier": "LOCAL",
        "lots": [], "shards": [{
            "batch_id": "20261202T220024Z_8953d126", "famille": "micro_bbo", "shard": actif,
            "sha256": sha_actif or sha_reel, "octets": len(octets_actifs), "deposes": len(lignes_actives),
            "coins": ["BTC"], "jours": ["1970-01-01"], "ts_min_ms": 1, "ts_max_ms": 1,
            "quality_status": "LOCAL_CERTIFIED", "tier": "LOCAL",
        }], "shards_remplaces": [],
    }
    index_path = coffre / "LOCAL_INDEX.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    etat_source = {source: {"batch": "20261203T005536Z_aee5a009", "sha256": "sha-newer"}}
    journal = tmp_path / "reprise.log"
    with journal.open("w", encoding="utf-8") as log:
        repris = SC._reprendre_les_points_inacheves(tmp_path, coffre, etat_source, log)
    return repris, json.loads(index_path.read_text(encoding="utf-8")), chemin_shard, chemin_actif, etat_source, source


def test_reprise_ne_retire_un_shard_que_si_identite_et_octets_sont_deja_couverts(tmp_path):
    ligne = b'{"event_id":"e1","coin":"BTC","ts_ex":1,"bid":100}\n'

    repris, index, shard, actif, etat, source = _preparer_reprise_avec_shard_actif(
        tmp_path, [ligne], [ligne]
    )

    assert repris == 1
    assert [s["shard"] for s in index["shards"]] == ["runtime/coffre_certifie/local/shards/micro_bbo/actif.jsonl.gz"]
    remplace = next(s for s in index["shards_remplaces"] if s["shard"].endswith("reprise.jsonl.gz"))
    assert remplace["remplace_par"] == "runtime/coffre_certifie/local/shards/micro_bbo/actif.jsonl.gz"
    assert remplace["preuve_reprise"]["identites_et_contenus_uniques"] == 1
    assert shard.exists() and actif.exists()
    assert etat[source]["batch"] == "20261203T005536Z_aee5a009"


def test_reprise_preserve_une_version_distincte_de_meme_identite(tmp_path):
    ancienne = b'{"event_id":"e1","coin":"BTC","ts_ex":1,"bid":100}\n'
    enrichie = b'{"event_id":"e1","coin":"BTC","ts_ex":1,"bid":100,"ask":101}\n'
    assert SC.identite(json.loads(ancienne), "micro_bbo") == SC.identite(json.loads(enrichie), "micro_bbo")

    repris, index, shard, _actif, _etat, _source = _preparer_reprise_avec_shard_actif(
        tmp_path, [enrichie], [ancienne]
    )

    assert repris == 1
    assert any(s["shard"].endswith("reprise.jsonl.gz") for s in index["shards"])
    assert not any(s["shard"].endswith("reprise.jsonl.gz") for s in index["shards_remplaces"])
    assert shard.exists()


def test_reprise_partiellement_couverte_indexe_tout_le_shard_et_trace_le_chevauchement(tmp_path):
    deja_vue = b'{"event_id":"e1","coin":"BTC","ts_ex":1,"bid":100}\n'
    nouvelle = b'{"event_id":"e2","coin":"BTC","ts_ex":1,"bid":101}\n'

    repris, index, shard, _actif, _etat, _source = _preparer_reprise_avec_shard_actif(
        tmp_path, [deja_vue, nouvelle], [deja_vue]
    )

    assert repris == 1
    reprise = next(s for s in index["shards"] if s["shard"].endswith("reprise.jsonl.gz"))
    assert reprise["reprise_manifeste"]["contenus_uniques"] == 2
    assert reprise["reprise_manifeste"]["deja_presents_a_l_index"] == 1
    assert not any(s["shard"].endswith("reprise.jsonl.gz") for s in index["shards_remplaces"])
    assert shard.exists()


def test_reprise_ne_fait_pas_confiance_a_un_shard_actif_au_sha_invalide(tmp_path):
    ligne = b'{"event_id":"e1","coin":"BTC","ts_ex":1,"bid":100}\n'

    repris, index, shard, _actif, _etat, _source = _preparer_reprise_avec_shard_actif(
        tmp_path, [ligne], [ligne], sha_actif="0" * 64
    )

    assert repris == 0
    assert not any(s["shard"].endswith("reprise.jsonl.gz") for s in index["shards"])
    assert shard.exists()


def test_une_chaine_alinasync_reconciliee_permet_le_succes():
    rapport = {
        "catalogue_safe": {"statut": "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES",
                           "lignes_déclarées": 17},
        "alinasync": {"statut": "ALINASYNC_IDENTITES_PAR_SHARD_RECONCILIEES"},
    }

    assert SC._statut_alinasync_a_actualiser(rapport) is None
    assert SC._code_final_certification([], rapport) == 0
    assert SC._code_final_certification([{"anomalie": True}], rapport) == 4


def test_coffre_sans_donnees_safe_ne_bloque_pas_le_scellage_local():
    rapport = {
        "catalogue_safe": {"statut": "CATALOGUE_ABSENT_OU_NON_SÛR", "lignes_déclarées": 0},
        "alinasync": {"statut": "ALINASYNC_NON_VERIFIE", "sorties_physiques": {"safe_gzip_fichiers": 0}},
    }

    assert SC._statut_alinasync_a_actualiser(rapport) is None
    assert SC._code_final_certification([], rapport) == 0


def test_un_verrou_vivant_refuse_le_second_ecrivain(tmp_path):
    chemin = tmp_path / "x.lock"
    assert VP.prendre(chemin)[0] is True
    encore, mot = VP.prendre(chemin, quoi="un scellage")
    assert encore is False and "un scellage tourne deja" in mot, (
        "deux scelleurs ecrivent le meme SOURCES_TRAITEES.json : le dernier efface les "
        "decalages d'octets de l'autre, et le labo ne sait plus ce qui est scelle")
    VP.rendre(chemin)
    assert VP.prendre(chemin)[0] is True, "un verrou rendu doit se reprendre"


def test_un_verrou_perime_est_recupere_et_la_recuperation_est_DITE(tmp_path):
    chemin = tmp_path / "x.lock"
    chemin.write_text(json.dumps({"pid": os.getpid(), "ts": time.time() - 7 * 3600}),
                      encoding="utf-8")
    obtenu, mot = VP.prendre(chemin, perime_s=6 * 3600.0)
    assert obtenu is True and "PERIME" in mot, (
        "le PC coupe les runs longs : un verrou oublie ne doit pas bloquer tous les scellages "
        "suivants, mais la recuperation doit etre annoncee")


def test_un_horodatage_inconnu_ne_fait_pas_voler_un_verrou_vivant(tmp_path):
    chemin = tmp_path / "x.lock"
    chemin.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")   # pas de ts
    assert VP.prendre(chemin)[0] is False, "`ts` absent n'est pas « tres vieux », c'est INCONNU"


def test_le_verrou_du_rattrapage_et_celui_du_coffre_sont_DEUX_fichiers():
    assert RC.VERROU != SC.VERROU_RELPATH, (
        "le rattrapage et le scellage s'enchainent dans le meme passage : un verrou commun "
        "ferait refuser le scellage par le rattrapage qui vient de l'appeler")


# ─────────────── le scelleur refuse de doubler, sans rougir ───────────────
def test_lecture_jsonl_publie_octets_et_lignes_pendant_un_gros_fichier(tmp_path):
    source = tmp_path / "gros.jsonl"
    ligne = b'{"v":"' + (b"x" * (2 * 1024 * 1024)) + b'"}\n'
    source.write_bytes(ligne)
    progression = []

    lecteur = SC._lire_lignes(
        source,
        progression=lambda octets, lignes: progression.append((octets, lignes)),
    )
    assert next(lecteur).startswith('{"v":')
    assert progression
    assert progression[-1] == (len(ligne), 1)


def test_hash_source_publie_la_progression_des_blocs(tmp_path):
    source = tmp_path / "hash.jsonl"
    contenu = b"z" * (5 * 1024 * 1024)
    source.write_bytes(contenu)
    progression = []

    digest = SC._sha256_contenu_source(
        source, progression=lambda octets: progression.append(octets)
    )
    assert len(digest) == 64
    assert progression[-1] == len(contenu)


# ─────────────── le scelleur refuse de doubler, sans rougir ───────────────
def test_un_scellage_deja_en_cours_fait_RIEN_A_FAIRE_et_non_une_erreur(tmp_path, capsys, monkeypatch):
    (tmp_path / "runtime" / "data").mkdir(parents=True)
    (tmp_path / SC.VERROU_RELPATH).write_text(json.dumps({"pid": os.getpid(), "ts": time.time()}),
                                              encoding="utf-8")
    appels = []
    monkeypatch.setattr(SC, "main", lambda argv: appels.append(argv) or 0)
    code = SC._point_d_entree(["--root", str(tmp_path)])
    sortie = capsys.readouterr().out
    assert appels == [], "refuser le verrou doit empecher la passe, pas seulement l'annoncer"
    assert code == 0, (
        "la campagne relance ce scelleur toutes les 30 min : rougir sur un passage superpose "
        "ferait croire a une panne du coffre alors que rien n'a echoue")
    assert "RIEN A SCELLER MAINTENANT" in sortie and "tourne deja" in sortie


def test_le_scelleur_pose_son_verrou_a_la_racine_DEMANDEE():
    assert SC._racine_des_args(["--root", "/un/ailleurs"]) == Path("/un/ailleurs")
    assert SC._racine_des_args(["--root=/un/ailleurs"]) == Path("/un/ailleurs")
    assert SC._racine_des_args(["--tout"]) == SC.ROOT, "sans --root, la racine du projet"


def test_le_verrou_du_scelleur_est_rendu_meme_si_la_passe_echoue(tmp_path, monkeypatch):
    def plante(_argv):
        raise RuntimeError("disque plein")
    monkeypatch.setattr(SC, "main", plante)
    # 4/12/2026 : l'erreur n'est plus perdue avec la fenêtre — elle est écrite dans CERTIF_ERREUR_<date>.txt et le
    # code 1 est rendu au lanceur (qui signale toujours l'échec).
    assert SC._point_d_entree(["--root", str(tmp_path)]) == 1
    assert list((tmp_path / "runtime" / "coffre_certifie").glob("CERTIF_ERREUR_*.txt"))
    assert not (tmp_path / SC.VERROU_RELPATH).exists(), (
        "un verrou laisse apres une passe en echec bloquerait la certification pendant 6 h, "
        "et le labo ne verrait plus rien arriver")


# ─────────────── le rattrapage scelle ce qu'il vient d'ecrire ───────────────
def test_la_commande_de_scellement_est_bien_le_scelleur_du_coffre(tmp_path, monkeypatch):
    vues = {}
    monkeypatch.setattr(RC, "executer",
                        lambda commande, **kw: vues.update(commande=commande, kw=kw) or
                        {"code": 0, "duree_s": 1.0, "lignes": 0, "arret_memoire": None})
    RC.sceller_le_coffre(tmp_path, journal=None, surveiller_memoire=False)
    assert vues["commande"][-2:] == ["--root", str(tmp_path)]
    assert vues["commande"][3].endswith("sceller_coffre_local.py"), (
        f"commande {vues['commande']} : le rattrapage doit appeler LE scelleur du coffre, "
        "pas une copie de sa logique")
    assert vues["kw"]["surveiller_memoire"] is False


def test_le_rattrapage_ne_certifie_jamais_automatiquement():
    on, pourquoi = RC.decider_scellement([{"nom": "funding-profond", "servie": True}],
                                         sans_scellement=False)
    assert on is False and "certifier" in pourquoi.lower()


def test_l_option_historique_ne_retire_pas_le_controle_manuel():
    on, pourquoi = RC.decider_scellement([{"servie": True}], sans_scellement=True)
    assert on is False and "manuelle" in pourquoi


def test_un_passage_qui_n_a_rien_servi_ne_declenche_pas_un_scellage_pour_rien():
    on, pourquoi = RC.decider_scellement([{"servie": False, "note": "budget epuise"}],
                                         sans_scellement=False)
    assert on is False and "rien de neuf" in pourquoi


def test_le_certificateur_passe_bien_sans_scellement_au_rattrapage():
    """Le drapeau doit etre DANS le lanceur : un commentaire ne desactive rien."""
    texte = (RACINE / "Certificateur Coffre Fort.cmd").read_text(encoding="utf-8")
    # 5/12/2026 : l'étape 1 passe --jusqu-au-bout au lieu d'un --budget-s (passe complète, sans coupure)
    ligne = [l for l in texte.splitlines() if "rattrapage_complet.py" in l and "--jusqu-au-bout" in l]
    assert len(ligne) == 1 and "--sans-scellement" in ligne[0], (
        f"ligne de l'etape 1 : {ligne}")


def test_le_verrou_est_pris_PAR_DEFAUT_et_n_est_saute_que_si_on_le_DEMANDE(tmp_path, monkeypatch):
    """`verrouiller=False` est reserve aux tests d'aiguillage, jamais au chemin de production.

    16/11 — sans racine explicite, le verrou se pose dans l'arbre REEL du projet. Un test
    d'aiguillage interrompu y laissait un verrou qui aurait bloque la certification de la campagne
    pendant 6 h. D'ou l'option — et d'ou ce test, pour qu'elle reste une exception.
    """
    pris: list[Path] = []
    monkeypatch.setattr(SC.verrou_pid, "prendre",
                        lambda chemin, **kw: (pris.append(Path(chemin)), (True, ""))[1])
    monkeypatch.setattr(SC.verrou_pid, "rendre", lambda chemin: None)
    monkeypatch.setattr(SC, "main", lambda argv: 0)
    SC._point_d_entree(["--root", str(tmp_path)])
    assert pris == [tmp_path / SC.VERROU_RELPATH], "par defaut, le verrou DOIT etre pris"
    pris.clear()
    SC._point_d_entree(["--root", str(tmp_path)], verrouiller=False)
    assert pris == [], "verrouiller=False ne doit rien poser dans l'arbre"


def test_aucun_test_d_aiguillage_ne_verrouille_l_arbre_reel():
    """Garde-fou : un appel a `--root .` sans `verrouiller=False` ecrirait dans le vrai projet."""
    texte = (RACINE / "tests" / "test_certification_en_continu.py").read_text(encoding="utf-8")
    appels = [l for l in texte.splitlines() if "_point_d_entree(" in l and "--root" in l]
    assert appels, "le fichier d'aiguillage a change de forme : revoir ce garde-fou"
    manquants = [l.strip() for l in appels if "verrouiller=False" not in l]
    assert not manquants, f"ces appels verrouilleraient le vrai projet : {manquants}"


# ─────────────── Ctrl+C : « sans perdre aucune donnee » (exigence du 16/11) ───────────────
def test_ctrl_c_pendant_une_tache_laisse_un_etat_VRAI_et_rend_le_verrou(tmp_path, monkeypatch):
    """Sans gestion du Ctrl+C, l'avancement restait sur « EN_COURS » : un etat qui MENT.

    Les donnees, elles, etaient deja sauves — chaque page est ecrite en lignes entieres et l'etat
    du backfill est remplace atomiquement apres chacune. Ce qui manquait, c'etait de le dire et de
    laisser derriere soi un etat relisible, sans verrou coince pour 6 h.
    """
    monkeypatch.setattr(RC, "coins_du_livre", lambda root: ["BTC", "ETH"])
    monkeypatch.setattr(RC, "charger_etat_collecteurs", lambda root: {})

    def interrompu(commande, **kw):
        raise KeyboardInterrupt
    monkeypatch.setattr(RC, "executer", interrompu)

    code = RC.main(["--root", str(tmp_path), "--budget-s", "120"])
    assert code == 130, "un Ctrl+C n'est pas un succes : le lanceur doit pouvoir le distinguer"
    etat = json.loads((tmp_path / RC.ETAT_SORTIE).read_text(encoding="utf-8"))
    assert etat["etat"] == "CTRL_C", f"etat ecrit : {etat['etat']} — « EN_COURS » serait un mensonge"
    assert not (tmp_path / RC.VERROU).exists(), (
        "un verrou laisse apres un Ctrl+C bloquerait tout rattrapage pendant 6 h")
    assert etat["scellement"]["fait"] is False and "Ctrl+C" in etat["scellement"]["note"]


def test_on_ne_fait_pas_attendre_un_scellage_a_qui_vient_d_interrompre():
    on, pourquoi = RC.decider_scellement([{"servie": True}], sans_scellement=False, interrompu=True)
    assert on is False and "Certificateur Coffre Fort" in pourquoi


def test_un_ruban_interrompu_se_termine_sur_une_LIGNE_ENTIERE(tmp_path):
    """La garantie « aucune donnee perdue » repose sur ca : jamais de ligne coupee en deux."""
    import backfill_candles_vaults as BC

    ruban = tmp_path / "funding.jsonl"
    lignes = [{"coin": "BTC", "ts_ms": 1 + i, "funding": 0.0001, "premium": 0.5} for i in range(50)]
    BC._ecrire_funding(ruban, lignes, now_ms=42)
    brut = ruban.read_text(encoding="utf-8")
    assert brut.endswith("\n"), "un ruban qui ne finit pas par un saut de ligne coupe le dernier point"
    assert len(brut.splitlines()) == 50
    for l in brut.splitlines():
        json.loads(l)        # chaque ligne relisible seule : c'est ce que le scelleur exige


def test_le_lanceur_explique_le_ctrl_c_a_l_ecran():
    texte = (RACINE / "RATTRAPAGE.cmd").read_text(encoding="utf-8")
    assert '"%RC%"=="130"' in texte and "AUCUNE DONNEE PERDUE" in texte, (
        "le code 130 doit etre reconnu par le lanceur, sinon un Ctrl+C s'affiche comme une panne")


def test_un_ctrl_c_pendant_un_scellage_ne_dumpe_plus_de_pile(tmp_path, monkeypatch, capsys):
    """Vu dans `coffre_session.log` du 12/11 : un Ctrl+C laissait une pile d'erreur, que le
    rapport remontait ensuite en « ERREUR GRAVE — A CORRIGER EN PRIORITE ». Ce n'etait pas une
    panne : c'etait quelqu'un qui avait interrompu. Le scellage est incremental, rien n'est perdu.
    """
    def interrompu(_argv):
        raise KeyboardInterrupt
    monkeypatch.setattr(SC, "main", interrompu)
    code = SC._point_d_entree(["--root", str(tmp_path)])
    sortie = capsys.readouterr().out
    assert code == 130, "un Ctrl+C n'est ni un succes ni une panne : 130"
    assert "Ctrl+C" in sortie and "lots déjà scellés restent valides" in sortie
    assert not (tmp_path / SC.VERROU_RELPATH).exists(), "le verrou doit etre rendu meme la"
