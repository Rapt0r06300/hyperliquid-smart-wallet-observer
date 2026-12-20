"""Recensement de toutes les données du projet (23/11/2026) : un verdict par fichier, aucun oubli, et le certificateur
scelle ce qui manquait.

Verrouille :
- chaque zone de l'inventaire réel a sa règle ; un dossier sans règle qui contient des données sort en INCONNU ;
- les verdicts de scellement (SCELLE, EN_COURS, A_SCELLER) se lisent dans l'état du certificateur ;
- une session archivée APRÈS la règle de l'archiveur est scellée par construction ; AVANT et sans trace : A_PROUVER ;
- une archive compressée par blocs est reconnue scellée par son index, sans décompression ;
- les magasins physiques sont inventoriés et rapprochés de leurs index ;
- le recensement n'utilise PAS la découverte du certificateur (sinon 100 % par construction) ;
- ``--recensement`` fait sceller une donnée oubliée et la couverture remonte à 100 %.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from hl_observer.datasets import archive_gzip_blocs as A  # noqa: E402
from hl_observer.datasets import recensement_donnees as R  # noqa: E402

NOW = 1_795_000_000_000


def _ecrire(chemin: Path, n: int = 3) -> bytes:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    brut = "".join(json.dumps({"coin": "ETH", "ts_ms": NOW - 1000 + i, "mark": 2000.0}) + "\n" for i in range(n)).encode()
    chemin.write_bytes(brut)
    return brut


def _etat(root: Path, entrees: dict) -> None:
    p = root / R.ETAT_COFFRE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(entrees), encoding="utf-8")


def test_les_zones_de_l_inventaire_reel_ont_chacune_leur_regle():
    attendu = {
        "runtime/data/market_ticks/hl/x": "MAGASIN", "runtime/recovery/full/a": "MAGASIN", "datasets/safe/x": "MAGASIN",
        "runtime/archive/session_20261120_100000/bbo_tape.jsonl": "COLLECTE", "runtime/data/bbo_tape.jsonl": "COLLECTE",
        "runtime/history/funding_1h.jsonl": "COLLECTE", "runtime/history/ironflow/funding/x.parquet": "EXTERNE",
        "runtime/reports/copy_vault_quant_lab/x.jsonl": "DERIVE", "runtime/labo_tranches_20261121/w/x.jsonl": "DERIVE",
        "runtime/research_lab/data/goal2_cache/fills.parquet": "DERIVE", "runtime/research_lab/data/micro_bbo.jsonl": "COLLECTE",
        "runtime/research_lab/archives/micro_bbo_1795000000000.jsonl.gz": "COLLECTE",
        "runtime/coffre_certifie/quarantine/b/x.jsonl": "QUARANTAINE", "runtime/coffre_certifie/CERTIF_JOURNAL.jsonl": "JOURNAL",
        "tools/python/Lib/x.csv": "ENVIRONNEMENT",
    }
    for rel, genre in attendu.items():
        assert R.zone_de(rel) is not None and R.zone_de(rel).genre == genre, rel
    assert R.zone_de("dossier_imprevu/x.jsonl") is None


def test_chaque_fichier_de_donnees_recoit_un_verdict_exact(tmp_path):
    root = tmp_path
    scelle = _ecrire(root / "runtime/data/asset_ctx_tape.jsonl")
    _ecrire(root / "runtime/data/bbo_tape.jsonl", 5)
    _ecrire(root / "runtime/data/liquidations_confirmees.jsonl")                        # aucune trace
    (root / "runtime/data/vide.jsonl").write_bytes(b"")
    _ecrire(root / "runtime/data/poll_cadence_plan.ndjson")
    _ecrire(root / "runtime/archive/session_20261120_100000/asset_ctx_tape.jsonl", 4)   # après la règle
    _ecrire(root / "runtime/archive/session_20261109_100000/asset_ctx_tape.jsonl", 6)   # avant la règle (contenu propre)
    _ecrire(root / "runtime/reports/x/sortie.jsonl")
    _ecrire(root / "runtime/history/ironflow/funding/data/2026-10.parquet")
    _ecrire(root / "runtime/history/ironflow/funding/data/2026-11.parquet")             # hors manifeste
    (root / "runtime/history/ironflow/MANIFESTE.json").write_text(json.dumps(
        {"fichiers": {"funding/data/2026-10.parquet": {"statut": "EXTERNAL_VALIDATED"}}}), encoding="utf-8")
    _ecrire(root / "runtime/data/market_ticks/hl/btc.jsonl.gz")                         # magasin : non parcouru
    _ecrire(root / "un_dossier_sans_regle/export.jsonl")
    _etat(root, {
        "runtime\\data\\asset_ctx_tape.jsonl": {"taille": len(scelle), "prefixe_octets": len(scelle),
                                                "prefixe_sha256": hashlib.sha256(scelle).hexdigest()},
        "runtime\\data\\bbo_tape.jsonl": {"taille": 10, "prefixe_octets": 10, "prefixe_sha256": "x"},
    })
    r = R.recenser(root)
    verdict = {x["fichier"]: v for v, liste in r["listes"].items() for x in liste}
    assert verdict["runtime/data/liquidations_confirmees.jsonl"] == "A_SCELLER"
    assert verdict["runtime/archive/session_20261109_100000/asset_ctx_tape.jsonl"] == "A_PROUVER"
    assert verdict["runtime/history/ironflow/funding/data/2026-11.parquet"] == "EXTERNE_NON_MANIFESTE"
    # 6/12/2026 : lu par son CONTENU — des lignes horodatées d'aucune famille : bloquant, et dit précisément
    assert verdict["un_dossier_sans_regle/export.jsonl"] == "DONNEES_SANS_FAMILLE"
    t = r["totaux"]
    assert t["SCELLE_SELON_ETAT"]["fichiers"] == 1
    assert t["SCELLE_SELON_ARCHIVEUR"]["fichiers"] == 1  # garantie historique, octets non relus
    assert t["EN_COURS"]["fichiers"] == 1 and t["VIDE"]["fichiers"] == 1 and t["EXTERNE_VALIDE"]["fichiers"] == 1
    assert t["PAR_CONCEPTION"]["fichiers"] == 2               # le plan du collecteur + la sortie du labo
    assert "runtime/data/market_ticks" in r["non_parcourus"]
    assert r["fichiers_de_donnees"] == 11 and not r["cent_pour_cent"]             # le magasin n'est pas compté


def test_une_archive_compressee_est_reconnue_scellee_par_son_index(tmp_path):
    session = tmp_path / "runtime/archive/session_20261109_100000/asset_ctx_tape.jsonl"    # avant la règle
    brut = _ecrire(session, 50)
    _etat(tmp_path, {"runtime\\data\\asset_ctx_tape.jsonl": {
        "taille": 1, "prefixes_precedents": [[len(brut), hashlib.sha256(brut).hexdigest()]]}})
    A.remplacer_par_archive(session)
    r = R.recenser(tmp_path)
    assert r["totaux"] == {"SCELLE_SELON_INDEX": {
        "fichiers": 1, "octets": (session.with_name(session.name + ".gz")).stat().st_size}}
    assert r["preuves_non_relues"] == 1 and not r["cent_pour_cent"]
    assert R.recenser(tmp_path, verifier_sha=True)["totaux"]["SCELLE"]["fichiers"] == 1
    archive = session.with_name(session.name + ".gz")
    compresse = archive.read_bytes()
    archive.write_bytes(b"x" + compresse[1:])
    assert R.recenser(tmp_path)["totaux"]["SCELLE_SELON_INDEX"]["fichiers"] == 1
    assert R.recenser(tmp_path, verifier_sha=True)["totaux"]["A_PROUVER"]["fichiers"] == 1


def test_une_rotation_d_un_ruban_deja_scelle_se_prouve_et_ne_se_scelle_jamais_a_l_aveugle(tmp_path):
    """23/11/2026 : deux rotations BBO du 13/11, sans trace exacte dans l'état mais issues d'un ruban scellé au fil
    de l'eau, ont été prises pour des oubliées. Les sceller en entier redéposerait ce que le coffre a déjà."""
    rotation = tmp_path / "runtime/data/bbo_shards_archive/bbo_tape_1794923250698696700.jsonl.gz"
    rotation.parent.mkdir(parents=True)
    with gzip.open(rotation, "wb") as g:
        g.write(_ecrire(tmp_path / "tmp.jsonl", 5))
    (tmp_path / "tmp.jsonl").unlink()
    _etat(tmp_path, {"runtime\\data\\bbo_tape.jsonl": {"taille": 10, "prefixe_octets": 10, "prefixe_sha256": "x"}})
    r = R.recenser(tmp_path)
    assert r["totaux"] == {"A_PROUVER": {"fichiers": 1, "octets": rotation.stat().st_size}}
    assert r["a_sceller"] == []                                      # jamais « à sceller » à l'aveugle…
    assert [x["fichier"] for x in r["a_prouver_gz"]] == [             # …mais le certificateur la PROUVE (identités
        "runtime/data/bbo_shards_archive/bbo_tape_1794923250698696700.jsonl.gz"]   # préchargées sur sa période)


def test_une_session_recente_compressee_reste_scellee_par_l_archiveur(tmp_path):
    """23/11/2026 : la règle des rotations (« à prouver ») avait fait perdre leur garantie à 255 archives de session
    compressées. Une session postérieure à la règle de l'archiveur reste scellée, compressée ou non."""
    session = tmp_path / "runtime/archive/session_20261120_100000/bbo_tape.jsonl"
    _ecrire(session, 50)
    A.remplacer_par_archive(session)
    _etat(tmp_path, {"runtime\\data\\bbo_tape.jsonl": {"taille": 10, "prefixe_octets": 10, "prefixe_sha256": "x"}})
    r = R.recenser(tmp_path)
    assert list(r["totaux"]) == ["SCELLE_SELON_ARCHIVEUR"]
    assert r["preuves_non_relues"] == 1 and not r["cent_pour_cent"]


def test_un_ruban_clair_de_meme_taille_ne_devient_pas_une_preuve_physique(tmp_path):
    chemin = tmp_path / "runtime/data/asset_ctx_tape.jsonl"
    original = _ecrire(chemin)
    rel = chemin.relative_to(tmp_path).as_posix()
    _etat(tmp_path, {rel: {"taille": len(original), "sha256": hashlib.sha256(original).hexdigest(),
                           "prefixe_octets": len(original),
                           "prefixe_sha256": hashlib.sha256(original).hexdigest()}})

    rapide = R.recenser(tmp_path)
    assert rapide["totaux"]["SCELLE_SELON_ETAT"]["fichiers"] == 1
    assert rapide["preuves_non_relues"] == 1 and not rapide["cent_pour_cent"]
    assert R.recenser(tmp_path, verifier_sha=True)["totaux"]["SCELLE"]["fichiers"] == 1

    chemin.write_bytes(original.replace(b"ETH", b"BTC"))  # même taille, empreinte différente
    assert R.recenser(tmp_path)["totaux"]["SCELLE_SELON_ETAT"]["fichiers"] == 1
    assert R.recenser(tmp_path, verifier_sha=True)["totaux"]["A_PROUVER"]["fichiers"] == 1


def test_un_ruban_en_cours_ne_compte_pas_comme_couverture_terminee(tmp_path):
    chemin = tmp_path / "runtime/data/asset_ctx_tape.jsonl"
    brut = _ecrire(chemin)
    _etat(tmp_path, {chemin.relative_to(tmp_path).as_posix(): {
        "taille": len(brut) - 1, "prefixe_octets": len(brut) - 1,
        "prefixe_sha256": hashlib.sha256(brut[:-1]).hexdigest()}})
    rapport = R.recenser(tmp_path)
    assert rapport["totaux"]["EN_COURS"]["fichiers"] == 1
    assert rapport["couverture_pct"] == 0.0
    assert not rapport["cent_pour_cent_parcours"]


def test_le_recensement_n_utilise_pas_la_decouverte_du_certificateur(tmp_path, monkeypatch):
    import sceller_coffre_local as S

    def interdit(*a, **k):
        raise AssertionError("le recensement a appelé la découverte du certificateur")

    monkeypatch.setattr(S, "collecter_fichiers", interdit)
    _ecrire(tmp_path / "runtime/data/asset_ctx_tape.jsonl")
    assert R.recenser(tmp_path)["fichiers_de_donnees"] == 1


def test_un_projet_vide_ne_peut_pas_etre_certifie_100(tmp_path):
    rapport = R.recenser(tmp_path)

    assert rapport["fichiers_de_donnees"] == 0
    assert rapport["couverture_pct"] == 0.0
    assert rapport["complet"] is True
    assert rapport["cent_pour_cent"] is False


def test_une_erreur_de_parcours_invalide_la_couverture(tmp_path, monkeypatch):
    _ecrire(tmp_path / "runtime/data/asset_ctx_tape.jsonl")
    scandir_reel = R.os.scandir
    inaccessible = tmp_path / "runtime/data"

    def scandir_avec_erreur(path):
        if Path(path) == inaccessible:
            raise PermissionError("accès de test refusé")
        return scandir_reel(path)

    monkeypatch.setattr(R.os, "scandir", scandir_avec_erreur)
    rapport = R.recenser(tmp_path)

    assert rapport["complet"] is False
    assert rapport["cent_pour_cent"] is False
    assert rapport["couverture_pct"] is None
    assert rapport["erreurs_parcours"]["count"] == 1
    assert rapport["erreurs_parcours"]["samples"][0]["path"] == "runtime/data"


def test_le_certificateur_scelle_la_donnee_oubliee_et_la_couverture_atteint_100(tmp_path):
    import sceller_coffre_local as S

    oublie = tmp_path / "runtime/data/bbo_shards/asset_ctx_tape_1795000000000.jsonl.gz"   # sous-dossier : oublié
    oublie.parent.mkdir(parents=True)
    with gzip.open(oublie, "wb") as g:
        g.write(_ecrire(tmp_path / "tmp_source.jsonl", 20))
    (tmp_path / "tmp_source.jsonl").unlink()
    assert R.recenser(tmp_path)["totaux"]["A_SCELLER"]["fichiers"] == 1
    assert S.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0                  # passage habituel : l'oublie
    assert R.recenser(tmp_path)["totaux"]["A_SCELLER"]["fichiers"] == 1
    assert S.main(["--root", str(tmp_path), "--now-ms", str(NOW), "--recensement"]) == 0
    rapport = json.loads((tmp_path / R.RAPPORT).read_text(encoding="utf-8"))
    assert rapport["cent_pour_cent_parcours"] and rapport["couverture_pct"] == 100.0
    assert not rapport["cent_pour_cent"]  # le coffre local reste hors de ce parcours
    assert "runtime/coffre_certifie/local" in rapport["magasins_non_verifies"]
    assert rapport["avant_ce_passage"]["totaux"]["A_SCELLER"]["fichiers"] == 1
    index = json.loads((tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").read_text(encoding="utf-8"))
    assert sum(s["deposes"] for s in index["shards"]) == 20


def test_magasin_hors_parcours_ne_devient_pas_certifie_par_la_presence_d_un_index(tmp_path):
    _ecrire(tmp_path / "runtime/reports/derive.jsonl")
    _ecrire(tmp_path / "runtime/data/market_ticks/hl/shard_oublie.jsonl.gz")
    preuve = tmp_path / R.PREUVES_INDICATIVES_MAGASINS["runtime/data/market_ticks"]
    preuve.parent.mkdir(parents=True, exist_ok=True)
    preuve.write_text("{}", encoding="utf-8")  # un index présent ne prouve pas ce shard

    rapport = R.recenser(tmp_path)

    assert rapport["fichiers_de_donnees"] == 1
    assert rapport["couverture_pct"] == 100.0
    assert rapport["cent_pour_cent_parcours"] is True
    assert rapport["cent_pour_cent"] is False
    assert rapport["couverture_globale_pct"] is None
    magasin = rapport["magasins_non_verifies"]["runtime/data/market_ticks"]
    assert magasin["statut"] == "EXHAUSTIVITE_NON_PROUVEE"
    assert magasin["preuve_presente"] is True
    assert magasin["preuve_indicative"] == "runtime/coffre_certifie/MARKET_TICKS_INDEX.json"


def test_archives_microstructure_sont_a_prouver_et_transmises_au_certificateur(tmp_path):
    archive = tmp_path / "runtime/research_lab/archives/micro_bbo_1795000000000.jsonl.gz"
    _ecrire(archive)
    _etat(tmp_path, {"runtime\\research_lab\\data\\micro_bbo.jsonl": {
        "taille": 10, "prefixe_octets": 10, "prefixe_sha256": "ancien"}})

    rapport = R.recenser(tmp_path)

    assert "runtime/research_lab/archives" not in rapport["non_parcourus"]
    assert rapport["totaux"]["A_PROUVER"]["fichiers"] == 1
    assert [item["fichier"] for item in rapport["a_prouver_gz"]] == [archive.relative_to(tmp_path).as_posix()]
    assert rapport["cent_pour_cent"] is False


def test_une_archive_de_meme_taille_n_est_scellee_qu_apres_comparaison_sha(tmp_path):
    archive = tmp_path / "runtime/research_lab/archives/micro_bbo_1795000000000.jsonl.gz"
    brut = _ecrire(tmp_path / "source.jsonl")
    archive.parent.mkdir(parents=True)
    with gzip.open(archive, "wb") as flux:
        flux.write(brut)
    (tmp_path / "source.jsonl").unlink()
    taille = archive.stat().st_size
    rel = archive.relative_to(tmp_path).as_posix()
    _etat(tmp_path, {rel.replace("/", "\\"): {"taille": taille,
                                                "sha256": hashlib.sha256(brut).hexdigest()}})

    assert R.recenser(tmp_path)["totaux"]["SCELLE_SELON_ETAT"]["fichiers"] == 1
    assert R.recenser(tmp_path, verifier_sha=True)["totaux"]["SCELLE"]["fichiers"] == 1
    compresse = archive.read_bytes()
    archive.write_bytes(b"x" + compresse[1:])  # même longueur, contenu gzip corrompu
    assert R.recenser(tmp_path, verifier_sha=True)["totaux"]["A_PROUVER"]["fichiers"] == 1


def test_recus_des_magasins_restent_distincts_de_la_preuve_d_exhaustivite(tmp_path):
    catalogue = tmp_path / "catalog/DATA_INDEX.json"
    catalogue.parent.mkdir(parents=True)
    catalogue.write_text("{}", encoding="utf-8")
    _ecrire(tmp_path / "datasets/safe/shard.jsonl")
    _ecrire(tmp_path / "runtime/recovery/full/shard.jsonl")
    _ecrire(tmp_path / "runtime/data/market_ticks/hl/shard.jsonl.gz")
    index = tmp_path / "runtime/coffre_certifie/COFFRE_INDEX.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(json.dumps({"tiers": {
        "SAFE_CLOUD": {
            "catalog_sha256": hashlib.sha256(catalogue.read_bytes()).hexdigest(),
            "catalogue_statut": "PARTITIONS_VERIFIEES",
            "alinasync": {"restauration": {"statut": "ANCIEN_CATALOGUE"}}},
        "MARKET_TICKS_STORE": {"anomalies": 0, "complet": False},
    }}), encoding="utf-8")
    magasins = R.recenser(tmp_path)["magasins_non_verifies"]
    assert magasins["catalog"]["recu_statut"] == "RACINE_CATALOGUE_LIEE_SELON_RECU"
    assert magasins["datasets"]["statut"] == "EXHAUSTIVITE_NON_PROUVEE"
    assert magasins["runtime/recovery"]["recu_statut"] == "ANCIEN_CATALOGUE"
    assert magasins["runtime/data/market_ticks"]["recu_statut"] == "VERIFICATION_PARTIELLE"
    catalogue.write_text('{"nouveau": true}', encoding="utf-8")
    assert R.recenser(tmp_path)["magasins_non_verifies"]["catalog"]["recu_statut"] == "CATALOGUE_NON_PROUVE_COURANT"


def _catalogue_partitionne(root: Path) -> Path:
    from hl_observer.dataset.partitioned_data_index import partition_index

    catalogue = root / "catalog/DATA_INDEX.json"
    catalogue.parent.mkdir(parents=True, exist_ok=True)
    plan, parts = partition_index({"schema": "hypersmart.data_index.v1", "shards": [
        {"dataset_id": "fixture-1", "quality_status": "SAFE", "family": "fills"},
        {"dataset_id": "fixture-2", "quality_status": "PARTIAL", "family": "book_l2"},
    ]})
    catalogue.write_text(json.dumps(plan), encoding="utf-8")
    for relative, data in parts.items():
        destination = catalogue.parent / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    return catalogue


def test_catalogue_safe_complet_verifie_toutes_les_partitions_et_identites(tmp_path):
    catalogue = _catalogue_partitionne(tmp_path)
    progress = []

    rapport = R.recenser(tmp_path, progress_callback=progress.append)

    assert rapport["catalogue_safe"]["statut"] == "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES"
    assert rapport["catalogue_safe"]["partitions_vérifiées"] == 1
    assert rapport["catalogue_safe"]["lignes_vérifiées"] == 2
    assert rapport["catalogue_safe"]["qualité"] == {"PARTIAL": 1, "SAFE": 1}
    assert any(item.get("stage") == "CATALOGUE_SAFE" for item in progress)
    assert len(rapport["catalogue_safe"]["sha256_data_index"]) == 64
    assert catalogue.is_file()


def test_recensement_annonce_immediatement_le_parcours_local(tmp_path):
    progress = []

    R.recenser(tmp_path, progress_callback=progress.append)

    parcours = [item for item in progress if item.get("stage") == "PARCOURS_PROJET"]
    assert parcours
    assert parcours[0]["entrees_vues"] == 0
    assert parcours[0]["chemin"] == "."


def test_progression_rattrapage_est_classee_comme_fichier_de_controle():
    assert R.est_fichier_controle("rattrapage_progression.json")
    assert not R.est_donnee("rattrapage_progression.json")


def test_catalogue_safe_corrompu_ne_peut_pas_etre_declare_complet(tmp_path):
    catalogue = _catalogue_partitionne(tmp_path)
    index = json.loads(catalogue.read_text(encoding="utf-8"))
    partition = catalogue.parent / index["partitions"][0]["path"]
    partition.write_bytes(partition.read_bytes() + b" ")

    rapport = R.recenser(tmp_path)

    assert rapport["catalogue_safe"]["statut"] == "ÉCHEC_VÉRIFICATION_CATALOGUE"
    assert "PARTITION_PARITY_SIZE_MISMATCH" in rapport["catalogue_safe"]["erreur"]
    assert rapport["cent_pour_cent"] is False
    assert rapport["couverture_globale_pct"] is None


def test_index_local_signale_tous_les_shards_absents_et_physiques_non_indexes(tmp_path):
    import gzip

    store = tmp_path / "runtime/coffre_certifie/local/shards/fills"
    bon = store / "good.jsonl.gz"
    orphan = store / "orphan.jsonl.gz"
    bon.parent.mkdir(parents=True)
    bon_bytes = gzip.compress(b'{"coin":"BTC"}\n', mtime=0)
    bon.write_bytes(bon_bytes)
    orphan.write_bytes(gzip.compress(b'{"coin":"ETH"}\n', mtime=0))
    index_path = tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    missing = "runtime/coffre_certifie/local/shards/fills/missing.jsonl.gz"
    index_path.write_text(json.dumps({"shards": [
        {"shard": bon.relative_to(tmp_path).as_posix(), "octets": len(bon_bytes),
         "sha256": hashlib.sha256(bon_bytes).hexdigest()},
        {"shard": missing, "octets": 7, "sha256": "a" * 64},
    ], "shards_remplaces": []}), encoding="utf-8")

    rapport = R.recenser(tmp_path, verifier_sha=True)
    local = rapport["magasins_non_verifies"]["runtime/coffre_certifie/local"][
        "inventaire_physique"]["réconciliation_local_index"]

    assert local["shards_actifs"] == 2
    assert local["shards_physiques"] == 2
    assert local["shards_actifs_absents"] == 1
    assert local["shards_physiques_non_indexés"] == 1
    assert local["sha_vérifiés"] == 1
    assert local["statut"] == "ÉCARTS_PHYSIQUES_DÉTECTÉS"
    assert local["exemples_absents"] == [missing]
    assert local["exemples_non_indexés"] == [orphan.relative_to(tmp_path).as_posix()]



def _index_avec_un_shard_parti_sur_github(tmp_path, sha_en_ligne):
    """15/12/2026 : le coffre vit sur GitHub. Un shard actif retiré du disque mais inscrit en ligne."""
    import gzip

    store = tmp_path / "runtime/coffre_certifie/local/shards/fills"
    store.mkdir(parents=True)
    bon_bytes = gzip.compress(b'{"coin":"BTC"}\n', mtime=0)
    (store / "good.jsonl.gz").write_bytes(bon_bytes)
    parti = "runtime/coffre_certifie/local/shards/fills/parti.jsonl.gz"
    (tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").write_text(json.dumps({"shards": [
        {"shard": (store / "good.jsonl.gz").relative_to(tmp_path).as_posix(), "octets": len(bon_bytes),
         "sha256": hashlib.sha256(bon_bytes).hexdigest()},
        {"shard": parti, "octets": 7, "sha256": "a" * 64},
    ], "shards_remplaces": []}), encoding="utf-8")
    en_ligne = tmp_path / "runtime/donnees_en_ligne/EN_LIGNE.ndjson"
    en_ligne.parent.mkdir(parents=True)
    en_ligne.write_text(json.dumps({"tag": "coffre-local-fills", "piece": "fills__2026-11-18__p1.tar",
                                    "sha256_piece": "b" * 64, "taille_piece": 10,
                                    "fichiers": [{"chemin": parti, "octets": 7, "sha256": sha_en_ligne}]}) + "\n",
                        encoding="utf-8")
    rapport = R.recenser(tmp_path, verifier_sha=True)
    return rapport["magasins_non_verifies"]["runtime/coffre_certifie/local"]["inventaire_physique"][
        "réconciliation_local_index"]


def test_un_shard_parti_sur_github_a_l_identique_n_est_pas_un_ecart(tmp_path):
    local = _index_avec_un_shard_parti_sur_github(tmp_path, "a" * 64)
    assert local["shards_actifs_absents"] == 0 and local["shards_actifs_en_ligne"] == 1
    assert local["statut"] == "PARITÉ_ET_SHA_VÉRIFIÉS"


def test_un_shard_en_ligne_sous_une_autre_empreinte_reste_un_ecart(tmp_path):
    local = _index_avec_un_shard_parti_sur_github(tmp_path, "c" * 64)
    assert local["shards_actifs_absents"] == 1 and local["shards_actifs_en_ligne"] == 0
    assert local["statut"] == "ÉCARTS_PHYSIQUES_DÉTECTÉS"

def _reçus_alinasync_fixture(root, catalog_sha):
    import hashlib

    recovery = root / "runtime/recovery/full"
    recovery.mkdir(parents=True)
    restore = {
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "status": "REPLAY_READY_COMPLETE",
        "selection_scope": "ALL_SAFE_REPLAYABLE",
        "source_inventory_sha256": "c" * 64,
        "classification": {
            "materialization_complete": True, "failures": [],
            "usable_shards": 2, "usable_bytes": 200,
        },
        "catalog_verification": {"source_index_sha256": catalog_sha},
    }
    restore_bytes = json.dumps(restore, sort_keys=True).encode()
    (recovery / "RESTORE_REPORT.json").write_bytes(restore_bytes)
    unpack = {
        "schema": "alina.safe_unpack_report.v1",
        "status": "SAFE_UNPACK_COMPLETE", "mode": "FULL_JSONL",
        "selection_scope": "ALL_SAFE_REPLAYABLE",
        "physical_jsonl_available": True, "replay_read_mode": "JSONL",
        "streamable_gzip_available": True,
        "catalog_index_sha256": catalog_sha, "certified_shards": 2,
        "unpacked_shards": 2, "unpack_scope": "COPY_VAULT_ONLY",
        "unpack_scope_shards": 2, "streamable_shards": 2,
        "restore_report_sha256": hashlib.sha256(restore_bytes).hexdigest(),
    }
    (recovery / "UNPACK_REPORT.json").write_text(json.dumps(unpack), encoding="utf-8")
    _ecrire_sync_alinasync(recovery)
    return {
        "safe_gzip_fichiers": 2, "safe_gzip_octets": 200, "safe_gzip_partiels": 0,
        "jsonl_fichiers": 2, "preuves_fichiers": 2, "jsonl_sans_preuve": 0,
        "preuves_sans_jsonl": 0, "fichiers_partiels": 0,
    }


def _ecrire_sync_alinasync(recovery):
    import hashlib

    from hl_observer.datasets.alina_unpack_contract import unpack_report_contract

    restore_bytes = (recovery / "RESTORE_REPORT.json").read_bytes()
    unpack_bytes = (recovery / "UNPACK_REPORT.json").read_bytes()
    restore = json.loads(restore_bytes)
    unpack = json.loads(unpack_bytes)
    sync = {
        "schema": "alina.main_sync.v1",
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "branch": "main", "status": "REPLAY_READY_COMPLETE",
        "restore_report_status": "REPLAY_READY_COMPLETE",
        "restore_report": "RESTORE_REPORT.json",
        "restore_report_sha256": hashlib.sha256(restore_bytes).hexdigest(),
        "source_inventory_sha256": restore["source_inventory_sha256"],
        "catalog_index_sha256": restore["catalog_verification"]["source_index_sha256"],
        "selection_scope": restore["selection_scope"],
        "safe_replayable_shards": restore["classification"]["usable_shards"],
        "unpack_requested": True,
        "unpack_report": "UNPACK_REPORT.json",
        "unpack_report_sha256": hashlib.sha256(unpack_bytes).hexdigest(),
        **unpack_report_contract(unpack),
    }
    (recovery / "SYNC_REPORT.json").write_text(json.dumps(sync), encoding="utf-8")


def test_alinasync_reçus_sont_lies_au_catalogue_et_entre_eux(tmp_path):
    catalog_sha = "a" * 64
    physical = _reçus_alinasync_fixture(tmp_path, catalog_sha)
    catalog = {"statut": "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES",
               "sha256_data_index": catalog_sha}

    report = R._auditer_chaine_alinasync(tmp_path, catalog, physical)
    assert report["statut"] == "ALINASYNC_IDENTITES_PAR_SHARD_NON_VERIFIEES"
    assert report["statut_presence_physique"] == "ALINASYNC_LIE_PRESENCE_SEULEMENT"
    restore = tmp_path / "runtime/recovery/full/RESTORE_REPORT.json"
    restore.write_bytes(restore.read_bytes() + b" ")
    assert R._auditer_chaine_alinasync(tmp_path, catalog, physical)["statut"] ==         "ALINASYNC_CHAINE_DE_RECUS_ROMPUE"


def test_alinasync_refuse_un_sync_report_perime_ou_desaccorde(tmp_path):
    catalog_sha = "a" * 64
    physical = _reçus_alinasync_fixture(tmp_path, catalog_sha)
    catalog = {"statut": "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES",
               "sha256_data_index": catalog_sha}
    sync_path = tmp_path / "runtime/recovery/full/SYNC_REPORT.json"
    sync = json.loads(sync_path.read_text(encoding="utf-8"))
    sync["unpack_unpacked_shards"] = 1
    sync_path.write_text(json.dumps(sync), encoding="utf-8")

    result = R._auditer_chaine_alinasync(tmp_path, catalog, physical)

    assert result["statut"] == "ALINASYNC_CHAINE_DE_RECUS_ROMPUE"
    assert "SYNC_REPORT absent, périmé ou incohérent" in result["raison"]


def test_alinasync_refuse_reçu_catalogue_perime_et_sorties_non_paritaires(tmp_path):
    catalog_sha = "a" * 64
    physical = _reçus_alinasync_fixture(tmp_path, catalog_sha)
    catalog = {"statut": "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES",
               "sha256_data_index": "b" * 64}
    assert R._auditer_chaine_alinasync(tmp_path, catalog, physical)["statut"] ==         "ALINASYNC_RESTAURATION_PERIMEE_OU_INCOMPLETE"

    catalog["sha256_data_index"] = catalog_sha
    physical["preuves_fichiers"] = 1
    assert R._auditer_chaine_alinasync(tmp_path, catalog, physical)["statut"] ==         "ALINASYNC_SORTIES_PHYSIQUES_NON_RECONCILIEES"


def test_alinasync_seal_only_ne_confond_pas_sceaux_et_jsonl_physiques(tmp_path):
    catalog_sha = "a" * 64
    _reçus_alinasync_fixture(tmp_path, catalog_sha)
    unpack_path = tmp_path / "runtime/recovery/full/UNPACK_REPORT.json"
    unpack = json.loads(unpack_path.read_text(encoding="utf-8"))
    unpack.update({
        "status": "SAFE_SEAL_CERTIFICATION_COMPLETE", "mode": "SEAL_ONLY",
        "physical_jsonl_available": False, "replay_read_mode": "GZIP_STREAM",
        "unpacked_shards": 0,
    })
    unpack_path.write_text(json.dumps(unpack), encoding="utf-8")
    _ecrire_sync_alinasync(unpack_path.parent)
    catalog = {"statut": "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES",
               "sha256_data_index": catalog_sha}
    physical = {
        "safe_gzip_fichiers": 2, "safe_gzip_octets": 200, "safe_gzip_partiels": 0,
        "jsonl_fichiers": 0, "preuves_fichiers": 2, "jsonl_sans_preuve": 0,
        "preuves_sans_jsonl": 2, "fichiers_partiels": 0,
    }

    report = R._auditer_chaine_alinasync(tmp_path, catalog, physical)
    assert report["statut"] == "ALINASYNC_IDENTITES_PAR_SHARD_NON_VERIFIEES"
    assert report["statut_presence_physique"] == "ALINASYNC_LIE_GZIP_EN_FLUX"

    unpack["unpacked_shards"] = 1
    unpack_path.write_text(json.dumps(unpack), encoding="utf-8")
    _ecrire_sync_alinasync(unpack_path.parent)
    physical["jsonl_fichiers"] = 1
    physical["preuves_sans_jsonl"] = 1
    report = R._auditer_chaine_alinasync(tmp_path, catalog, physical)
    assert report["statut"] == "ALINASYNC_IDENTITES_PAR_SHARD_NON_VERIFIEES"
    assert report["statut_presence_physique"] == "ALINASYNC_LIE_GZIP_EN_FLUX"

    physical["jsonl_fichiers"] = 2
    physical["preuves_sans_jsonl"] = 0
    assert R._auditer_chaine_alinasync(tmp_path, catalog, physical)["statut"] == \
        "ALINASYNC_SORTIES_PHYSIQUES_NON_RECONCILIEES"


def test_alinasync_refuse_ecart_de_shards_safe_compresses_physiques(tmp_path):
    catalog_sha = "a" * 64
    physical = _reçus_alinasync_fixture(tmp_path, catalog_sha)
    catalog = {"statut": "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES",
               "sha256_data_index": catalog_sha}

    physical["safe_gzip_fichiers"] = 1
    report = R._auditer_chaine_alinasync(tmp_path, catalog, physical)

    assert report["statut"] == "ALINASYNC_SHARDS_PHYSIQUES_NON_RECONCILIES"


def test_audit_physique_rattrapage_compte_jsonl_preuves_et_partiels_alinasync(tmp_path):
    unpacked = tmp_path / "runtime/recovery/full/usable/unpacked/release"
    unpacked.mkdir(parents=True)
    materialized = tmp_path / "runtime/recovery/full/usable/shards/release"
    materialized.mkdir(parents=True)
    (materialized / "safe.jsonl.gz").write_bytes(b"compressed")
    (materialized / "pending.jsonl.gz.partial").write_bytes(b"partial")
    one = b'{"x":1}\n'
    (unpacked / "one.jsonl").write_bytes(one)
    (unpacked / "one.jsonl.alina.json").write_text(json.dumps({
        "schema": "alina.safe_jsonl_proof.v1",
        "compressed_sha256": "a" * 64,
        "jsonl_sha256": hashlib.sha256(one).hexdigest(),
        "jsonl_bytes": len(one),
    }), encoding="utf-8")
    (unpacked / "orphan.jsonl").write_bytes(b'{"x":2}\n')
    (unpacked / "pending.partial").write_bytes(b"partial")
    magasins = {"runtime/recovery": {}}

    erreurs = R._auditer_magasins_physiques(
        tmp_path, magasins, verifier_sha=False, max_listes=10, progress_callback=None,
    )

    assert erreurs == 0
    physical = magasins["runtime/recovery"]["inventaire_physique"]["sorties_alinasync"]
    assert physical["jsonl_fichiers"] == 2
    assert physical["preuves_fichiers"] == 1
    assert physical["jsonl_sans_preuve"] == 1
    assert physical["preuves_sans_jsonl"] == 0
    assert physical["fichiers_partiels"] == 1
    assert physical["jsonl_octets"] == 16
    assert physical["preuves_invalides"] == 0
    assert physical["jsonl_octets_incoherents"] == 0
    assert physical["safe_gzip_fichiers"] == 1
    assert physical["safe_gzip_octets"] == len(b"compressed")
    assert physical["safe_gzip_partiels"] == 1


def test_audit_alinasync_lit_les_preuves_sur_chemin_windows_long(tmp_path):
    from restore_alina import _windows_io_path

    unpacked = tmp_path / "runtime/recovery/full/usable/unpacked"
    prefix_len = len(str(unpacked))
    component_len = min(200, max(24, 245 - prefix_len - 1))
    long_dir = unpacked / ("r" * component_len)
    assert len(str(long_dir)) < 260
    _windows_io_path(long_dir).mkdir(parents=True)

    content = b'{"event":"long-path-safe"}\n'
    shard = long_dir / "dataset.jsonl"
    proof_path = long_dir / "dataset.jsonl.alina.json"
    _windows_io_path(shard).write_bytes(content)
    _windows_io_path(proof_path).write_text(json.dumps({
        "schema": "alina.safe_jsonl_proof.v1",
        "compressed_sha256": "a" * 64,
        "jsonl_sha256": hashlib.sha256(content).hexdigest(),
        "jsonl_bytes": len(content),
    }), encoding="utf-8")
    assert len(str(proof_path)) > 260
    magasins = {"runtime/recovery": {}}

    erreurs = R._auditer_magasins_physiques(
        tmp_path, magasins, verifier_sha=True, max_listes=10, progress_callback=None,
    )

    physical = magasins["runtime/recovery"]["inventaire_physique"]["sorties_alinasync"]
    assert erreurs == 0
    assert physical["preuves_invalides"] == 0
    assert physical["jsonl_octets_incoherents"] == 0
    assert physical["jsonl_sha_verifies"] == 1
    assert physical["jsonl_sha_differents"] == 0
    assert physical["jsonl_sha_erreurs"] == 0


def test_audit_alinasync_refuse_un_recu_physique_malforme(tmp_path):
    unpacked = tmp_path / "runtime/recovery/full/usable/unpacked/release"
    unpacked.mkdir(parents=True)
    content = b'{"event":"verified"}\n'
    shard = unpacked / "dataset.jsonl"
    shard.write_bytes(content)
    (unpacked / "dataset.jsonl.alina.json").write_text(
        json.dumps({
            "schema": "alina.safe_jsonl_proof.v1",
            "compressed_sha256": "invalide",
            "jsonl_sha256": "b" * 64,
            "jsonl_bytes": len(content) + 1,
        }),
        encoding="utf-8",
    )
    magasins = {"runtime/recovery": {}}

    erreurs = R._auditer_magasins_physiques(
        tmp_path, magasins, verifier_sha=False, max_listes=10, progress_callback=None,
    )

    physical = magasins["runtime/recovery"]["inventaire_physique"]["sorties_alinasync"]
    assert erreurs >= 1
    assert physical["preuves_invalides"] == 1


def test_audit_alinasync_rehash_jsonl_sur_demande(tmp_path):
    unpacked = tmp_path / "runtime/recovery/full/usable/unpacked/release"
    unpacked.mkdir(parents=True)
    content = b'{"event":"verified"}\n'
    shard = unpacked / "dataset.jsonl"
    shard.write_bytes(content)
    (unpacked / "dataset.jsonl.alina.json").write_text(
        json.dumps({
            "schema": "alina.safe_jsonl_proof.v1",
            "compressed_sha256": "a" * 64,
            "jsonl_sha256": hashlib.sha256(content).hexdigest(),
            "jsonl_bytes": len(content),
        }),
        encoding="utf-8",
    )
    shard.write_bytes(b'{"event":"tampered"}\n')  # même taille : le contrôle de taille seul ne suffit pas
    magasins = {"runtime/recovery": {}}

    erreurs = R._auditer_magasins_physiques(
        tmp_path, magasins, verifier_sha=True, max_listes=10, progress_callback=None,
    )

    physical = magasins["runtime/recovery"]["inventaire_physique"]["sorties_alinasync"]
    assert erreurs == 1
    assert physical["jsonl_sha_differents"] == 1


def test_recensement_ne_cache_pas_les_liens_symboliques_non_parcourus(tmp_path, monkeypatch):
    class FakeSymlinkEntry:
        name = "external-link"

        @staticmethod
        def is_symlink():
            return True

    class FakeScandir:
        def __init__(self):
            self.entries = iter([FakeSymlinkEntry()])

        def __iter__(self):
            return self

        def __next__(self):
            return next(self.entries)

        @staticmethod
        def close():
            pass

    runtime_data = tmp_path / "runtime/data"
    runtime_data.mkdir(parents=True)
    scandir_reel = R.os.scandir

    def scandir_avec_lien(path):
        if Path(path) == runtime_data:
            return FakeScandir()
        return scandir_reel(path)

    monkeypatch.setattr(R.os, "scandir", scandir_avec_lien)

    report = R.recenser(tmp_path)

    assert report["complet"] is False
    assert report["liens_symboliques_non_suivis"] == 1
    assert report["echantillons_liens_symboliques"] == ["runtime/data/external-link"]


def test_recensement_inclut_json_et_archives_parmi_les_donnees(tmp_path):
    json_data = tmp_path / "unmapped/data.json"
    archive = tmp_path / "unmapped/evidence.tar.gz"
    json_data.parent.mkdir(parents=True)
    json_data.write_text('{"records": [1, 2]}', encoding="utf-8")
    archive.write_bytes(b"archive-placeholder")

    report = R.recenser(tmp_path)

    assert report["fichiers_de_donnees"] == 2
    # 6/12/2026 : le JSON est LU — un objet sans aucune observation horodatée est un état (motif dit) ; l'archive,
    # que le détecteur ne lit pas, reste INCONNU
    assert report["totaux"]["INCONNU"]["fichiers"] == 1
    assert report["listes"]["INCONNU"][0]["fichier"] == "unmapped/evidence.tar.gz"
    assert report["totaux"]["PAR_CONCEPTION"]["fichiers"] == 1


def test_rapport_garde_l_ancien_recu_et_nettoie_son_temporaire_si_le_remplacement_echoue(tmp_path, monkeypatch):
    chemin = tmp_path / R.RAPPORT
    chemin.parent.mkdir(parents=True)
    chemin.write_text('{"ancien": true}', encoding="utf-8")
    monkeypatch.setattr(R.time, "sleep", lambda _: None)
    tentatives = []

    def acces_refuse(source, destination):
        tentatives.append(Path(source))
        assert Path(destination) == chemin
        raise PermissionError("rapport ouvert par un autre processus")

    monkeypatch.setattr(R.os, "replace", acces_refuse)
    import pytest
    with pytest.raises(PermissionError):
        R.ecrire_rapport(tmp_path, {"nouveau": True})
    assert len(tentatives) == 8 and len(set(tentatives)) == 1
    assert chemin.read_text(encoding="utf-8") == '{"ancien": true}'
    assert not list(chemin.parent.glob(chemin.name + ".*.tmp"))


def test_rapport_nettoie_son_temporaire_si_la_synchronisation_disque_echoue(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(R.os, "fsync", lambda _: (_ for _ in ()).throw(OSError("disque indisponible")))
    with pytest.raises(OSError, match="disque indisponible"):
        R.ecrire_rapport(tmp_path, {"nouveau": True})
    parent = (tmp_path / R.RAPPORT).parent
    assert not list(parent.glob("COUVERTURE_PROJET.json.*.tmp"))
    assert not (tmp_path / R.RAPPORT).exists()

def test_les_caches_du_labo_sont_des_derives_jamais_a_sceller():
    """26/11/2026 : 4 294 caches du labo (demi-écarts, mids, funding, fills par SHA de shard) sortaient en INCONNU
    (couverture 87,4 %). Ce sont des dérivés recalculables depuis le coffre : jamais à sceller, jamais inconnus."""
    for rel in ("runtime/research_lab/data/copiabilite_cache/panneau_mids.npz",
                "runtime/research_lab/data/copiabilite_cache/mids/mids-par-shard-v1-" + "a" * 64 + ".npz",
                "runtime/research_lab/data/copiabilite_cache/funding/funding-v1-" + "b" * 64 + ".npz",
                "runtime/research_lab/data/copiabilite_cache/demi_spreads/demi-spreads-v1-s5-" + "c" * 64 + ".npz"):
        assert R.zone_de(rel).genre == "DERIVE", rel
    assert R.zone_de("runtime/research_lab/data/micro_bbo.jsonl").genre == "COLLECTE"      # le ruban reste a sceller

def test_les_rubans_cross_venue_sont_hors_perimetre_et_jamais_inconnus():
    """26/11/2026 : paires Hyperliquid + Binance de collecter_bbo.py, en INCONNU. Famille Cross-Venue (hors CopyVault),
    source externe à validation séparée : écartés PAR CONCEPTION, avec leur motif, jamais scellés au coffre."""
    from hl_observer.datasets.coffre_registre_fichiers import motif_non_certifie
    for nom in ("bbo_synchro.jsonl", "cross_venue_atomic_bbo.jsonl", "cross_venue_atomic_bbo.jsonl.gz"):
        assert motif_non_certifie(nom)[0] == "HORS_PERIMETRE", nom
    assert motif_non_certifie("bbo_tape.jsonl") is None                 # la BBO Hyperliquid reste certifiee


def test_sans_audit_des_magasins_le_parcours_rend_les_memes_verdicts_sans_toucher_aux_magasins(tmp_path, monkeypatch):
    """6/12/2026 (Florent : « Le rattrapage doit être ultra rapide sans casser les données, certification aussi »).
    Mesuré : l'audit des magasins dure 24 à 27 min et le rattrapage le refaisait à chaque lancement pour un RAPPORT que
    rien ne lit (seul un message d'erreur du lanceur le cite) ; le scelleur refait le recensement complet dans le même
    passage. Sans audit des magasins : mêmes verdicts fichier par fichier, magasins dits « non vérifiés ici »."""
    _ecrire(tmp_path / "runtime/data/asset_ctx_tape.jsonl")
    _ecrire(tmp_path / "runtime/data/liquidations_confirmees.jsonl")
    _ecrire(tmp_path / "un_dossier_sans_regle/export.jsonl")
    _ecrire(tmp_path / "runtime/data/market_ticks/hl/btc.jsonl.gz")
    complet = R.recenser(tmp_path)

    def interdit(*a, **k):
        raise AssertionError("les magasins ne doivent pas être audités")

    monkeypatch.setattr(R, "auditer_magasins_et_catalogue", interdit)
    monkeypatch.setattr(R, "_auditer_chaine_alinasync", interdit)
    rapide = R.recenser(tmp_path, audit_des_magasins=False)
    for cle in ("totaux", "zones", "listes", "a_sceller", "a_prouver_gz", "fichiers_de_donnees", "non_parcourus"):
        assert rapide[cle] == complet[cle], cle
    assert not rapide["cent_pour_cent"] and rapide["magasins_non_verifies"], "jamais 100 % sans l'audit des magasins"


def test_le_scelleur_ne_fait_l_audit_complet_qu_une_fois_et_ecrit_toujours_une_couverture_complete(tmp_path, monkeypatch):
    """6/12/2026 (« certification aussi » ultra rapide) : le recensement d'AVANT le scellement ne sert qu'à trouver les
    fichiers à sceller ou à prouver (le parcours) ; l'audit des magasins (24 à 27 min) n'y servait pas. Il reste fait
    pour la couverture officielle : APRÈS le scellement, ou, s'il n'y a rien de nouveau, juste avant de l'écrire."""
    import sceller_coffre_local as S

    oublie = tmp_path / "runtime/data/bbo_shards/asset_ctx_tape_1795000000000.jsonl.gz"
    oublie.parent.mkdir(parents=True)
    with gzip.open(oublie, "wb") as g:
        g.write(_ecrire(tmp_path / "tmp_source.jsonl", 20))
    (tmp_path / "tmp_source.jsonl").unlink()
    vrai = R.recenser
    appels: list[bool] = []
    monkeypatch.setattr(R, "recenser", lambda root, **k: (appels.append(k.get("audit_des_magasins", True)),
                                                          vrai(root, **k))[1])
    assert S.main(["--root", str(tmp_path), "--now-ms", str(NOW), "--recensement"]) == 0
    assert appels == [False, True], "avant : parcours seul ; après : audit complet"
    rapport = json.loads((tmp_path / R.RAPPORT).read_text(encoding="utf-8"))
    assert rapport["couverture_pct"] == 100.0 and rapport["catalogue_safe"] is not None
    assert "runtime/coffre_certifie/local" in rapport["magasins_non_verifies"]
    appels.clear()
    assert S.main(["--root", str(tmp_path), "--now-ms", str(NOW), "--recensement"]) == 0      # rien de nouveau
    assert appels == [False, True], "rien de nouveau : l'audit complet juste avant d'écrire la couverture"
    index = json.loads((tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").read_text(encoding="utf-8"))
    assert sum(s["deposes"] for s in index["shards"]) == 20, "rien en double"


def test_le_comparatif_d_index_du_labo_est_un_espace_de_travail_derive():
    """12/12/2026 : 94 fichiers de ``runtime/comparatif_index_labo_20261209_181151`` (carnets, méta-ordres, bilans de
    phase 1 recalculés depuis le coffre le 9/12) sortaient INCONNU / SANS FAMILLE. Ce sont les mêmes sorties que les
    tranches ``runtime/labo_*`` : un espace de travail du labo, dérivé, jamais une observation à sceller."""
    for rel in ("runtime/comparatif_index_labo_20261209_181151/reference/phase1/t047_1796076000000_1796126399999/"
                "carnets.jsonl",
                "runtime/comparatif_index_labo_20261209_181151/bilan_court_carnets.json"):
        assert R.zone_de(rel).genre == "DERIVE", rel


def test_un_fichier_vide_hors_regle_est_vide_pas_inconnu(tmp_path):
    """12/12/2026 : un JSON de 0 octet dans ``runtime/backups/...`` (dossier sans règle) sortait INCONNU « document
    JSON illisible ». Vide = rien à certifier, comme dans toutes les autres zones."""
    (tmp_path / "runtime/backups/catalogue_x").mkdir(parents=True)
    (tmp_path / "runtime/backups/catalogue_x/campagne.json").write_bytes(b"")
    r = R.recenser(tmp_path)
    verdict = {x["fichier"]: v for v, liste in r["listes"].items() for x in liste}
    assert "runtime/backups/catalogue_x/campagne.json" not in verdict          # aucune liste de bloquants
    assert r["totaux"]["VIDE"]["fichiers"] == 1
    assert "INCONNU" not in r["totaux"]


def test_le_recoupement_ironflow_est_un_fichier_de_controle():
    """12/12/2026 : ``runtime/history/ironflow/RECOUPEMENT.json`` (rapport de ``tools/recouper_ironflow.py`` : écarts
    entre nos bougies/funding et ceux d'Ironflow) sortait EXTERNE_NON_MANIFESTE. C'est un rapport de contrôle de la
    source, pas une donnée de la source."""
    assert R.est_fichier_controle("RECOUPEMENT.json")
    assert not R.est_donnee("RECOUPEMENT.json")
