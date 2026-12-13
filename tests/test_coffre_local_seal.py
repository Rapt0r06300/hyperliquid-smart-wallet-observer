"""Tests du module de certification + scelleur du coffre-fort local (tier LOCAL)."""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))
sys.path.insert(0, str(RACINE / "tools"))

from hl_observer.datasets.coffre_certifie import (  # noqa: E402
    FAMILLE_BOOK_L2, FAMILLE_FILLS_FORWARD, PASS, QUARANTAINE, REPARE,
    certifier_record, detecter_famille, identite,
)
import sceller_coffre_local as scl  # noqa: E402

NOW = 1_800_000_000_000  # horloge fixe pour des tests déterministes


def test_reprise_append_only_ruban_texte_hache_les_frontieres_en_une_lecture(tmp_path, monkeypatch):
    source = tmp_path / "runtime" / "data" / "bbo_tape.jsonl"
    source.parent.mkdir(parents=True)
    contenu = b"0123456789abcdef" * 8
    source.write_bytes(contenu)
    etat = {
        "runtime/data/bbo_tape_1794306635046325200.jsonl": {
            "certif_version": 1, "prefixe_octets": 128, "prefixe_sha256": "f" * 64,
        },
        "runtime/data/bbo_tape_1794306635046326200.jsonl": {
            "certif_version": 1, "prefixe_octets": 96,
            "prefixe_sha256": hashlib.sha256(contenu[:96]).hexdigest(),
        },
        "runtime/data/bbo_tape_1794306635046327200.jsonl": {
            "certif_version": 1, "prefixe_octets": 64, "prefixe_sha256": "e" * 64,
        },
    }
    ouvertures = []
    ouvrir_reel = scl.ouvrir_lecture

    def compter_ouverture(path, mode="rb"):
        ouvertures.append(Path(path))
        return ouvrir_reel(path, mode)

    monkeypatch.setattr(scl, "ouvrir_lecture", compter_ouverture)
    monkeypatch.setattr(
        scl, "_sha256_prefixe",
        lambda *_a, **_kw: pytest.fail("une frontière texte ne doit pas être relue séparément"),
    )

    debut = scl._reprise_append_only(source, 128, etat, essais=3)

    assert debut == 96  # premier match dans l'ordre historique 128, 96, 64
    assert ouvertures == [source]


def test_reprise_append_only_ruban_texte_sans_frontiere_connue_recommence_a_zero(tmp_path):
    source = tmp_path / "runtime" / "data" / "bbo_tape.jsonl"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"0123456789abcdef" * 8)
    etat = {
        "runtime/data/bbo_tape_1794306635046325200.jsonl": {
            "certif_version": 1, "prefixe_octets": 128, "prefixe_sha256": "f" * 64,
        },
        "runtime/data/bbo_tape_1794306635046326200.jsonl": {
            "certif_version": 1, "prefixe_octets": 96, "prefixe_sha256": "e" * 64,
        },
    }

    assert scl._reprise_append_only(source, 128, etat, essais=2) == 0


def test_index_registre_preserve_ordre_versions_et_mises_a_jour():
    source = Path("runtime/data/bbo_tape.jsonl")
    premier = "runtime/data/bbo_tape_1794306635046325200.jsonl"
    second = "runtime/data/bbo_tape_1794306635046326200.jsonl"
    etat = {
        premier: {"certif_version": 2, "sha256": "a" * 64,
                  "prefixe_octets": 128, "prefixe_sha256": "b" * 64,
                  "prefixes_precedents": [[64, "c" * 64]]},
        second: {"certif_version": 1, "sha256": "a" * 64,
                  "prefixe_octets": 96, "prefixe_sha256": "d" * 64,
                  "batch": "ancien"},
    }
    index = scl._IndexEtatSources(etat)

    assert index.prefixes(source, 2) == scl._prefixes_connus(source, etat, 2)
    assert index.prefixes_candidates(source, 2, 2) == scl._prefixes_connus(source, etat, 2)[:2]
    assert index.avec_sha("a" * 64) == list(etat.items())
    assert scl._lots_ayant_scelle(source, "a" * 64, 128, etat, index) == \
        scl._lots_ayant_scelle(source, "a" * 64, 128, etat)

    nouvelle_entree = {"certif_version": 2, "sha256": "e" * 64, "prefixe_octets": 80,
                       "prefixe_sha256": "f" * 64, "batch": "nouveau"}
    etat[premier] = nouvelle_entree
    index.mettre_a_jour(premier, nouvelle_entree)
    assert index.avec_sha("a" * 64) == [(second, etat[second])]
    assert index.prefixes(source, 2) == scl._prefixes_connus(source, etat, 2)
    assert index.prefixes_candidates(source, 2, 2) == scl._prefixes_connus(source, etat, 2)[:2]
    assert index.avec_sha("e" * 64) == [(premier, nouvelle_entree)]

    entree_reliee = {**nouvelle_entree, "sha256": "a" * 64}
    etat[premier] = entree_reliee
    index.mettre_a_jour(premier, entree_reliee)
    assert index.avec_sha("a" * 64) == [(premier, entree_reliee), (second, etat[second])]

    troisieme = "runtime/data/bbo_tape_1794306635046327200.jsonl"
    entree_ajoutee = {"certif_version": 2, "sha256": "g" * 64, "prefixe_octets": 112,
                      "prefixe_sha256": "h" * 64}
    etat[troisieme] = entree_ajoutee
    index.mettre_a_jour(troisieme, entree_ajoutee)
    assert index.prefixes(source, 2) == scl._prefixes_connus(source, etat, 2)
    assert index.prefixes_candidates(source, 2, 2) == scl._prefixes_connus(source, etat, 2)[:2]


def _fill(**kw):
    base = {"coin": "MINA", "px": "0.05307", "sz": "335.0", "side": "B",
            "time": NOW - 1000, "vault": "0x07fd993f0fa3a185f7207adccd29f7a87404689d",
            "source": "LIVE_POLL", "isSnapshot": False, "observed_at_ms": NOW - 500}
    base.update(kw)
    return base


def _book(**kw):
    base = {"coin": "XRP", "received_at_ms": NOW - 100, "exchange_ts_ms": NOW - 120,
            "bid": 1.2913, "ask": 1.2914,
            "bids5": [[1.2913, 1824.0], [1.2912, 10563.0]],
            "asks5": [[1.2914, 27409.0], [1.2915, 22559.0]]}
    base.update(kw)
    return base


def test_fill_forward_normalisation_est_pass():
    # format brut normal (px/sz texte, side="B") -> accepté (PASS), pas une "réparation"
    norm, decision, _ = certifier_record(_fill(), famille=FAMILLE_FILLS_FORWARD,
                                         source="LIVE_POLL", now_ms=NOW)
    assert decision == PASS
    assert isinstance(norm["px"], float) and isinstance(norm["sz"], float)
    assert norm["signe"] == 1 and norm["causal_forward_eligible"] is True


def test_fill_signe_reconstruit_depuis_dir_est_repare():
    # pas de side ni signe, mais dir="Close Long" -> sens reconstruit = RÉPARÉ
    norm, decision, _ = certifier_record(
        _fill(side=None, fill_side=None, dir="Close Long"),
        famille=FAMILLE_FILLS_FORWARD, source="LIVE_POLL", now_ms=NOW,
    )
    assert decision == REPARE and norm["signe"] == -1


def test_fill_forward_sans_observed_quarantaine():
    _, decision, raison = certifier_record(_fill(observed_at_ms=None),
                                           famille=FAMILLE_FILLS_FORWARD,
                                           source="LIVE_POLL", now_ms=NOW)
    assert decision == QUARANTAINE and raison == "forward_sans_observed_at_ms"


def test_fill_px_negatif_quarantaine():
    _, decision, raison = certifier_record(_fill(px="-1"), famille=FAMILLE_FILLS_FORWARD,
                                           source="LIVE_POLL", now_ms=NOW)
    assert decision == QUARANTAINE and raison == "px_invalide"


def test_fill_timestamp_futur_quarantaine():
    _, decision, raison = certifier_record(_fill(time=NOW + 10_000_000),
                                           famille=FAMILLE_FILLS_FORWARD,
                                           source="LIVE_POLL", now_ms=NOW)
    assert decision == QUARANTAINE and raison == "timestamp_futur"


def test_book_valide_pass():
    _, decision, _ = certifier_record(_book(), famille=FAMILLE_BOOK_L2, source="L2", now_ms=NOW)
    assert decision == PASS


def test_book_croise_quarantaine():
    b = _book(bids5=[[1.30, 10.0]], asks5=[[1.29, 10.0]], bid=1.30, ask=1.29)
    _, decision, raison = certifier_record(b, famille=FAMILLE_BOOK_L2, source="L2", now_ms=NOW)
    assert decision == QUARANTAINE and raison == "marche_croisee"


def test_book_lag_depasse_quarantaine():
    b = _book(received_at_ms=NOW, exchange_ts_ms=NOW - 10_000_000)
    _, decision, raison = certifier_record(b, famille=FAMILLE_BOOK_L2, source="L2", now_ms=NOW)
    assert decision == QUARANTAINE and raison in ("lag_causal_depasse", "timestamp_futur")


def test_detecter_famille():
    assert detecter_famille("vault_fills_poll.jsonl")[0] == FAMILLE_FILLS_FORWARD
    assert detecter_famille("copy_vault_l2_tape.jsonl")[0] == FAMILLE_BOOK_L2
    assert detecter_famille("vault_fills_poll.jsonl.gz")[0] == FAMILLE_FILLS_FORWARD
    assert detecter_famille("un_fichier_inconnu.jsonl") is None


def test_identite_dedup():
    a = certifier_record(_fill(), famille=FAMILLE_FILLS_FORWARD, source="LIVE_POLL", now_ms=NOW)[0]
    b = certifier_record(_fill(), famille=FAMILLE_FILLS_FORWARD, source="LIVE_POLL", now_ms=NOW)[0]
    assert identite(a, FAMILLE_FILLS_FORWARD) == identite(b, FAMILLE_FILLS_FORWARD)


def test_scellage_bout_en_bout(tmp_path):
    root = tmp_path
    data = root / "runtime" / "data"
    data.mkdir(parents=True)
    lignes = [
        json.dumps(_fill(tid=1)),               # bon (réparé)
        json.dumps(_fill(tid=1)),               # doublon
        json.dumps(_fill(tid=2, px="-5")),      # quarantaine px
        json.dumps(_fill(tid=3, observed_at_ms=None)),  # quarantaine forward
        "ligne non json",                       # quarantaine json
    ]
    # 23/11 : retour final, comme un vrai collecteur (une ligne sans retour est « en cours d'écriture »)
    (data / "vault_fills_poll.jsonl").write_text("\n".join(lignes) + "\n", encoding="utf-8")

    rc = scl.main(["--root", str(root), "--now-ms", str(NOW)])
    assert rc == 0

    coffre = root / "runtime" / "coffre_certifie"
    local_index = json.loads((coffre / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    assert len(local_index["shards"]) == 1
    shard = local_index["shards"][0]
    assert shard["deposes"] == 1 and shard["tier"] == "LOCAL"
    assert "MINA" in shard["coins"]

    # shard gzip contient 1 enregistrement étiqueté LOCAL
    shard_path = root / shard["shard"]
    with gzip.open(shard_path, "rt", encoding="utf-8") as h:
        deposes = [json.loads(l) for l in h if l.strip()]
    assert len(deposes) == 1 and deposes[0]["tier"] == "LOCAL"
    assert deposes[0]["reconciliation_status"] == "LOCAL_UNRECONCILED"

    # quarantaine : 3 rejets (px, forward, json) écrits avec raison
    quar_files = list((coffre / "quarantine").rglob("*.jsonl"))
    assert quar_files, "fichier de quarantaine attendu"
    rejets = [json.loads(l) for l in quar_files[0].read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(rejets) == 3
    assert {r["raison"] for r in rejets} == {"px_invalide", "forward_sans_observed_at_ms", "json_invalide"}

    # COFFRE_INDEX + journal présents
    coffre_index = json.loads((coffre / "COFFRE_INDEX.json").read_text(encoding="utf-8"))
    assert coffre_index["tiers"]["LOCAL"]["deposes"] == 1
    assert coffre_index["tiers"]["SAFE_CLOUD"]["catalogue"] == "catalog/DATA_INDEX.json"
    assert (coffre / "CERTIF_JOURNAL.jsonl").exists()


def test_scellage_avec_collecte_active_utilise_l_heure_du_snapshot_source(tmp_path, monkeypatch):
    data = tmp_path / "runtime" / "data"
    data.mkdir(parents=True)
    source = data / "vault_fills_poll.jsonl"
    source.write_text("\n".join(json.dumps(row) for row in (
        _fill(tid=1, time=NOW + 30_000, observed_at_ms=NOW + 30_000),
        _fill(tid=2, time=NOW + 90_000, observed_at_ms=NOW + 90_000),
    )) + "\n", encoding="utf-8")
    horloge = [NOW]
    monkeypatch.setattr(scl.time, "time", lambda: horloge[0] / 1000)
    etat_source = scl._etat_source

    def snapshot(path):
        result = etat_source(path)
        horloge[0] = NOW + 31_000  # le scan d'autres fichiers a pris 31 secondes
        return result

    monkeypatch.setattr(scl, "_etat_source", snapshot)
    assert scl.main(["--root", str(tmp_path)]) == 0
    manifests = list((tmp_path / "runtime" / "coffre_certifie" / "local" / "manifests").glob("*.json"))
    assert len(manifests) == 1
    manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
    assert manifest["genere_ms"] == NOW
    assert manifest["fichiers"][0]["source_cutoff_ms"] == NOW + 31_000
    assert manifest["total"]["deposes"] == 1
    assert manifest["total"]["quarantaine"] == 1
    assert manifest["total"]["raisons_top"]["timestamp_futur"] == 1


def test_scellage_refuse_une_source_reecrite_pendant_la_lecture(tmp_path, monkeypatch):
    data = tmp_path / "runtime" / "data"
    data.mkdir(parents=True)
    source = data / "vault_fills_poll.jsonl"
    source.write_text(json.dumps(_fill(tid=1)) + "\n", encoding="utf-8")
    lire_lignes = scl._lire_lignes

    def lecture_avec_reecriture(path, *, debut=0, fin=None, progression=None):
        for ligne in lire_lignes(path, debut=debut, fin=fin, progression=progression):
            yield ligne
            source.write_text(json.dumps(_fill(tid=2)) + "\n", encoding="utf-8")

    monkeypatch.setattr(scl, "_lire_lignes", lecture_avec_reecriture)
    with pytest.raises(RuntimeError, match="source modifiee pendant la certification"):
        scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)])
    coffre = tmp_path / "runtime" / "coffre_certifie"
    assert not list((coffre / "local" / "shards").rglob("*.jsonl.gz"))
    assert not (coffre / "SOURCES_TRAITEES.json").exists()


def test_scellage_fige_le_prefixe_si_le_collecteur_ajoute_une_ligne(tmp_path, monkeypatch):
    data = tmp_path / "runtime" / "data"
    data.mkdir(parents=True)
    source = data / "vault_fills_poll.jsonl"
    source.write_text(json.dumps(_fill(tid=1)) + "\n", encoding="utf-8")
    lire_lignes = scl._lire_lignes

    def lecture_avec_append(path, *, debut=0, fin=None, progression=None):
        for ligne in lire_lignes(path, debut=debut, fin=fin, progression=progression):
            yield ligne
            with source.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(_fill(tid=2)) + "\n")

    monkeypatch.setattr(scl, "_lire_lignes", lecture_avec_append)
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0
    monkeypatch.setattr(scl, "_lire_lignes", lire_lignes)
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0
    assert sorted(t for lot in _shards_fills(tmp_path) for t in lot) == [1, 2]


def test_scellage_idempotent(tmp_path):
    root = tmp_path
    data = root / "runtime" / "data"
    data.mkdir(parents=True)
    (data / "vault_fills_poll.jsonl").write_text(json.dumps(_fill(tid=7)) + "\n", encoding="utf-8")   # retour final
    assert scl.main(["--root", str(root), "--now-ms", str(NOW)]) == 0
    idx1 = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    # 2e passage : fichier inchangé -> sauté, pas de nouveau shard
    assert scl.main(["--root", str(root), "--now-ms", str(NOW)]) == 0
    idx2 = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    assert len(idx2["shards"]) == len(idx1["shards"]) == 1


def test_sniffer_fichier_nom_inconnu(tmp_path):
    """--tout attrape une donnée au NOM non standard, reconnue par son contenu."""
    root = tmp_path
    sousdossier = root / "vieilles_recoltes" / "2026-10"
    sousdossier.mkdir(parents=True)
    # nom arbitraire, contenu = fills forward valides, taille > 64 Ko (vrai flux)
    gros = "\n".join(json.dumps(_fill(tid=i)) for i in range(500))
    (sousdossier / "export_bizarre_123.jsonl").write_text(gros, encoding="utf-8")
    # un fichier jsonl NON-données (meme gros) ne doit PAS être pris
    bruit = "\n".join(json.dumps({"param": i, "autre": "x" * 200}) for i in range(500))
    (root / "config_truc.jsonl").write_text(bruit, encoding="utf-8")

    rc = scl.main(["--root", str(root), "--tout", "--now-ms", str(NOW)])
    assert rc == 0
    local_index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    sources = [s["shard"] for s in local_index["shards"]]
    assert any("export_bizarre_123" in s for s in sources), "le fichier au nom inconnu doit être certifié"
    assert not any("config_truc" in s for s in sources), "un jsonl non-données ne doit pas être pris"


def test_inventaire_safe_absent_est_failsoft(tmp_path):
    """Sans catalog/DATA_INDEX, l'inventaire SAFE est 'present: False' sans planter."""
    root = tmp_path
    data = root / "runtime" / "data"
    data.mkdir(parents=True)
    (data / "vault_fills_poll.jsonl").write_text(json.dumps(_fill(tid=5)), encoding="utf-8")
    assert scl.main(["--root", str(root), "--now-ms", str(NOW)]) == 0
    coffre_index = json.loads((root / "runtime" / "coffre_certifie" / "COFFRE_INDEX.json").read_text(encoding="utf-8"))
    assert coffre_index["tiers"]["SAFE_CLOUD"]["present"] is False


def test_inventaire_safe_compte_toutes_les_familles_et_compare_les_assets_sans_rebinding(
        tmp_path, monkeypatch):
    import hl_observer.dataset.partitioned_data_index as partitioned

    catalog = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_text("{}", encoding="utf-8")
    recovery = tmp_path / "runtime" / "recovery" / "full"
    recovery.mkdir(parents=True)
    actif = "a" * 64
    vieux = "d" * 64
    zip_sha = "b" * 64
    direct_sha = "c" * 64
    rows = [
        {
            "dataset_id": "trade-a", "quality_status": "SAFE", "family": "trades",
            "bytes": 20, "release_tag": "release-a", "release_asset": "member-a.gz",
            "release_container_asset": "packed.zip", "release_remote_size": 50,
            "release_remote_digest": f"sha256:{zip_sha}", "sha256": "1" * 64,
        },
        {
            "dataset_id": "trade-b", "quality_status": "SAFE", "family": "trades",
            "bytes": 30, "release_tag": "release-a", "release_asset": "member-b.gz",
            "release_container_asset": "packed.zip", "release_remote_size": 50,
            "release_remote_digest": f"sha256:{zip_sha}", "sha256": "2" * 64,
        },
        {
            "dataset_id": "copy-vault", "quality_status": "SAFE", "family": "copy_vault_fills",
            "bytes": 10, "release_tag": "release-b", "release_asset": "fills.gz",
            "sha256": direct_sha,
        },
    ]
    monkeypatch.setattr(partitioned, "index_file_sha256", lambda _path: actif)
    monkeypatch.setattr(partitioned, "iter_index_rows", lambda _path: iter(rows))
    (recovery / "RESTORE_REPORT.json").write_text(json.dumps({
        "status": "REPLAY_READY_COMPLETE", "selection_scope": "ALL_SAFE_REPLAYABLE",
        "verified_asset_count": 2, "verified_asset_bytes": 60,
        "catalog_verification": {"source_index_sha256": vieux},
        "releases": [
            {"assets": [
                {"release_tag": "release-a", "name": "packed.zip", "size_bytes": 50,
                 "expected_sha256": zip_sha, "status": "MATERIALIZED_VERIFIED",
                 "verification_status": "VERIFIED"},
                {"release_tag": "release-b", "name": "fills.gz", "size_bytes": 10,
                 "expected_sha256": direct_sha, "status": "MATERIALIZED_VERIFIED",
                 "verification_status": "VERIFIED"},
            ]},
        ],
    }), encoding="utf-8")
    (recovery / "UNPACK_REPORT.json").write_text(json.dumps({
        "status": "SAFE_UNPACK_COMPLETE", "catalog_index_sha256": vieux,
        "unpack_scope": "COPY_VAULT_ONLY", "unpacked_shards": 1,
        "certified_shards": 3, "physical_jsonl_available": True,
    }), encoding="utf-8")

    report = scl._inventaire_safe(tmp_path)

    assert report["catalogue_statut"] == "PARTITIONS_VERIFIEES"
    assert report["catalogue_lignes_verifiees"] == 3
    assert report["catalogue_safe_shards"] == 3
    assert report["catalogue_safe_octets_logiques"] == 60
    assert report["catalogue_safe_assets_exterieurs"] == 2
    assert report["catalogue_safe_par_famille"]["trades"]["shards"] == 2
    assert report["copy_vault"]["shards_safe"] == 1
    assert report["series_temporelles_pour_graphiques"]["shards"] == 2
    restore = report["alinasync"]["restauration"]
    assert restore["statut"] == "ANCIEN_CATALOGUE"
    assert restore["empreinte_assets_catalogue_alignee"] is True
    assert restore["assets_actifs_non_couverts_par_recu"] == 0
    assert report["alinasync"]["decompression"]["statut"] == "ANCIEN_CATALOGUE"


def test_inventaire_safe_exige_la_liaison_exacte_des_reçus_alinasync(tmp_path, monkeypatch):
    import hashlib

    import hl_observer.dataset.partitioned_data_index as partitioned

    catalog = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_text("{}", encoding="utf-8")
    active = "a" * 64
    monkeypatch.setattr(partitioned, "index_file_sha256", lambda _path: active)
    monkeypatch.setattr(partitioned, "iter_index_rows", lambda _path: iter(({
        "dataset_id": "copy-vault-1", "quality_status": "SAFE",
        "family": "copy_vault_fills", "bytes": 10,
        "release_tag": "release-a", "release_asset": "fills.jsonl.gz",
        "sha256": "c" * 64,
    },)))
    recovery = tmp_path / "runtime/recovery/full"
    recovery.mkdir(parents=True)
    restore = {
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "status": "REPLAY_READY_COMPLETE",
        "selection_scope": "ALL_SAFE_REPLAYABLE",
        "source_inventory_sha256": "b" * 64,
        "classification": {"materialization_complete": True, "failures": []},
        "catalog_verification": {"source_index_sha256": active},
    }
    restore_path = recovery / "RESTORE_REPORT.json"
    restore_path.write_text(json.dumps(restore), encoding="utf-8")
    unpack_path = recovery / "UNPACK_REPORT.json"
    unpack_path.write_text(json.dumps({
        "schema": "alina.safe_unpack_report.v1",
        "status": "SAFE_UNPACK_COMPLETE", "mode": "FULL_JSONL",
        "selection_scope": "ALL_SAFE_REPLAYABLE",
        "unpack_scope": "ALL_SAFE_REPLAYABLE",
        "certified_shards": 1, "unpack_scope_shards": 1,
        "unpacked_shards": 1, "streamable_shards": 1,
        "catalog_index_sha256": active, "restore_report_sha256": hashlib.sha256(
            restore_path.read_bytes()).hexdigest(),
        "physical_jsonl_available": True, "streamable_gzip_available": True,
        "replay_read_mode": "JSONL",
    }), encoding="utf-8")
    sync_path = recovery / "SYNC_REPORT.json"
    sync_path.write_text(json.dumps({
        "schema": "alina.main_sync.v1",
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "branch": "main", "status": "REPLAY_READY_COMPLETE",
        "catalog_index_sha256": active,
        "source_inventory_sha256": "b" * 64,
        "restore_exit_code": 0,
        "restore_report": "RESTORE_REPORT.json",
        "restore_report_status": "REPLAY_READY_COMPLETE",
        "unpack_requested": True,
        "unpack_report": "UNPACK_REPORT.json",
        "unpack_certified": True,
        "unpack_complete": True,
        "unpack_scope_complete": True,
        "unpack_selection_scope": "ALL_SAFE_REPLAYABLE",
        "unpack_scope": "ALL_SAFE_REPLAYABLE",
        "unpack_certified_shards": 1, "unpack_scope_shards": 1,
        "unpack_unpacked_shards": 1, "unpack_streamable_shards": 1,
        "unpack_status": "SAFE_UNPACK_COMPLETE",
        "unpack_physical_jsonl_available": True,
        "unpack_streamable_gzip_available": True,
        "unpack_read_mode": "JSONL",
        "l2_certification_status": "STALE_OR_INCOMPLETE",
        "l2_scope_complete": False,
        "l2_audited_shards": 0,
        "l2_indexed_shards": 0,
    }), encoding="utf-8")

    report = scl._inventaire_safe(tmp_path)
    assert report["alinasync"]["decompression"]["statut"] ==         "LIE_AU_CATALOGUE_ACTIF_SANS_REHASH"
    assert report["alinasync"]["decompression"]["liaison_restauration"] ==         "RECU_RESTAURATION_LIE_PAR_SHA256"
    sync = report["alinasync"]["synchronisation"]
    assert sync["statut"] == "CHAINE_ALINASYNC_INVALIDE"
    assert sync["liaison_synchronisation"] == "reçus de synchronisation incompatibles ou incomplets"
    assert sync["l2_statut"] == "STALE_OR_INCOMPLETE"
    assert sync["l2_scope_complete"] is False

    sync_payload = json.loads(sync_path.read_text(encoding="utf-8"))
    sync_payload["restore_report_sha256"] = hashlib.sha256(restore_path.read_bytes()).hexdigest()
    sync_payload["unpack_report_sha256"] = hashlib.sha256(unpack_path.read_bytes()).hexdigest()
    sync_path.write_text(json.dumps(sync_payload), encoding="utf-8")
    report = scl._inventaire_safe(tmp_path)
    assert report["alinasync"]["synchronisation"]["statut"] == "LIE_AU_CATALOGUE_ACTIF_SANS_REHASH"
    assert report["alinasync"]["synchronisation"]["liaison_synchronisation"] == "RECU_SYNC_LIE_PAR_SHA256"

    unpack_bytes = unpack_path.read_bytes()
    unpack_payload = json.loads(unpack_bytes)
    unpack_payload["unpacked_shards"] = 0
    unpack_path.write_text(json.dumps(unpack_payload), encoding="utf-8")
    report = scl._inventaire_safe(tmp_path)
    assert report["alinasync"]["decompression"]["statut"] == "CHAINE_ALINASYNC_INVALIDE"
    unpack_path.write_bytes(unpack_bytes)

    sync_payload["unpack_unpacked_shards"] = 0
    sync_path.write_text(json.dumps(sync_payload), encoding="utf-8")
    report = scl._inventaire_safe(tmp_path)
    assert report["alinasync"]["synchronisation"]["statut"] == "CHAINE_ALINASYNC_INVALIDE"

    sync_payload["unpack_unpacked_shards"] = 1
    sync_payload["restore_report_sha256"] = "0" * 64
    sync_path.write_text(json.dumps(sync_payload), encoding="utf-8")
    report = scl._inventaire_safe(tmp_path)
    assert report["alinasync"]["synchronisation"]["statut"] == "CHAINE_ALINASYNC_INVALIDE"

    restore_path.write_bytes(restore_path.read_bytes() + b" ")
    report = scl._inventaire_safe(tmp_path)
    assert report["alinasync"]["decompression"]["statut"] ==         "CHAINE_ALINASYNC_INVALIDE"


def test_inventaire_safe_n_expose_pas_un_decompte_partiel_si_partition_invalide(tmp_path, monkeypatch):
    import hl_observer.dataset.partitioned_data_index as partitioned

    catalog = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(partitioned, "index_file_sha256", lambda _path: "a" * 64)

    def invalid_rows(_path):
        yield {"dataset_id": "partial", "quality_status": "SAFE", "family": "trades"}
        raise ValueError("PARTITION_PARITY_GLOBAL_MISMATCH")

    monkeypatch.setattr(partitioned, "iter_index_rows", invalid_rows)
    report = scl._inventaire_safe(tmp_path)

    assert report["catalogue_statut"] == "INDEX_INVALIDE_OU_INCOMPLET"
    assert "catalogue_safe_shards" not in report


def test_inventaire_safe_signale_une_ligne_sans_preuve_de_release(tmp_path, monkeypatch):
    import hl_observer.dataset.partitioned_data_index as partitioned

    catalog = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_text("{}", encoding="utf-8")
    recovery = tmp_path / "runtime" / "recovery" / "full"
    recovery.mkdir(parents=True)
    digest = "a" * 64
    monkeypatch.setattr(partitioned, "index_file_sha256", lambda _path: digest)
    monkeypatch.setattr(partitioned, "iter_index_rows", lambda _path: iter([
        {"dataset_id": "unbound", "quality_status": "SAFE", "family": "trades", "bytes": 1,
         "release_tag": "release-a", "release_asset": "shard.gz", "sha256": "g" * 64},
    ]))
    (recovery / "RESTORE_REPORT.json").write_text(json.dumps({
        "status": "REPLAY_READY_COMPLETE",
        "catalog_verification": {"source_index_sha256": digest},
        "releases": [],
    }), encoding="utf-8")

    report = scl._inventaire_safe(tmp_path)

    assert report["catalogue_safe_lignes_sans_preuve_asset_complete"] == 1
    assert report["alinasync"]["restauration"]["empreinte_assets_catalogue_alignee"] is False


def test_reset_affichage_vide_le_brut(tmp_path):
    root = tmp_path
    data = root / "runtime" / "data"
    data.mkdir(parents=True)
    src = data / "vault_fills_poll.jsonl"
    src.write_text(json.dumps(_fill(tid=9)) + "\n", encoding="utf-8")   # retour final, comme un collecteur
    assert scl.main(["--root", str(root), "--now-ms", str(NOW), "--reset-affichage"]) == 0
    assert src.read_text(encoding="utf-8") == ""  # remis à zéro après scellage vérifié


# ───────────── reprise incrémentale, déplacement en archive, écriture atomique ─────────────

def _shards_fills(root):
    idx = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    out = []
    for shard in idx["shards"]:
        with gzip.open(root / shard["shard"], "rt", encoding="utf-8") as h:
            out.append([json.loads(l)["tid"] for l in h if l.strip()])
    return out


def test_ruban_qui_grossit_seule_la_suite_est_scellee_sans_doublon_entre_lots(tmp_path):
    data = tmp_path / "runtime" / "data"
    data.mkdir(parents=True)
    tape = data / "vault_fills_poll.jsonl"
    tape.write_text("".join(json.dumps(_fill(tid=i)) + "\n" for i in (1, 2, 3)), encoding="utf-8")
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0
    with tape.open("a", encoding="utf-8") as h:                       # le collecteur continue d'écrire
        h.write("".join(json.dumps(_fill(tid=i)) + "\n" for i in (4, 5)))
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0
    lots = _shards_fills(tmp_path)
    assert sorted(lots, key=len) == [[4, 5], [1, 2, 3]]               # aucun fill re-scellé
    assert sorted(t for lot in lots for t in lot) == [1, 2, 3, 4, 5]  # aucun fill perdu


def test_ligne_en_cours_d_ecriture_est_relue_complete_au_passage_suivant(tmp_path):
    data = tmp_path / "runtime" / "data"
    data.mkdir(parents=True)
    tape = data / "vault_fills_poll.jsonl"
    complet = json.dumps(_fill(tid=2))
    tape.write_text(json.dumps(_fill(tid=1)) + "\n" + complet[:40], encoding="utf-8")   # ligne coupée
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0
    tape.write_text(json.dumps(_fill(tid=1)) + "\n" + complet + "\n", encoding="utf-8")  # écriture terminée
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0
    assert sorted(t for lot in _shards_fills(tmp_path) for t in lot) == [1, 2]


def test_ruban_reecrit_est_rescelle_en_entier_jamais_saute(tmp_path):
    data = tmp_path / "runtime" / "data"
    data.mkdir(parents=True)
    tape = data / "vault_fills_poll.jsonl"
    tape.write_text("".join(json.dumps(_fill(tid=i)) + "\n" for i in (1, 2)), encoding="utf-8")
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0
    # nouvelle session : même nom, contenu différent et plus long -> aucun préfixe reconnu
    tape.write_text("".join(json.dumps(_fill(tid=i)) + "\n" for i in (7, 8, 9)), encoding="utf-8")
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0
    assert sorted(t for lot in _shards_fills(tmp_path) for t in lot) == [1, 2, 7, 8, 9]


def test_ruban_deplace_en_archive_n_est_pas_rescelle(tmp_path):
    data = tmp_path / "runtime" / "data"
    data.mkdir(parents=True)
    tape = data / "vault_fills_poll.jsonl"
    tape.write_text("".join(json.dumps(_fill(tid=i)) + "\n" for i in (1, 2)), encoding="utf-8")
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0
    archive = tmp_path / "runtime" / "archive" / "session-1"
    archive.mkdir(parents=True)
    tape.rename(archive / "vault_fills_poll.jsonl")
    assert scl.main(["--root", str(tmp_path), "--tout", "--now-ms", str(NOW)]) == 0
    assert _shards_fills(tmp_path) == [[1, 2]]                       # un seul lot, pas de doublon


def test_interruption_ne_laisse_aucun_shard_tronque(tmp_path, monkeypatch):
    data = tmp_path / "runtime" / "data"
    data.mkdir(parents=True)
    (data / "vault_fills_poll.jsonl").write_text(
        "".join(json.dumps(_fill(tid=i)) + "\n" for i in range(1, 6)), encoding="utf-8")
    vrai = scl.certifier_record
    appels = {"n": 0}

    def coupe(*a, **k):
        appels["n"] += 1
        if appels["n"] == 3:
            raise KeyboardInterrupt()                                  # Ctrl+C en plein scellage
        return vrai(*a, **k)

    monkeypatch.setattr(scl, "certifier_record", coupe)
    try:
        scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)])
    except KeyboardInterrupt:
        pass
    shards = tmp_path / "runtime" / "coffre_certifie" / "local" / "shards"
    assert [p for p in shards.rglob("*") if p.is_file()] == []        # ni shard partiel ni .partial
    monkeypatch.setattr(scl, "certifier_record", vrai)
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0   # reprise complète
    assert _shards_fills(tmp_path) == [[1, 2, 3, 4, 5]]


# ───────────── instantanés de portefeuille de vault (cible de la réplication d'inventaire) ─────────────

def _snap(**kw):
    base = {"vault": "0x1E37A337ED460039D1B15BD3BC489DE789768D5E", "ts_ms": NOW - 1000, "nav_usd": 1000.5,
            "positions": [{"coin": "BTC", "szi": 2.5, "entryPx": 79404.5}, {"coin": "kPEPE", "szi": "-100", "entryPx": 0.003}],
            "source": "clearinghouseState", "read_only": True}
    base.update(kw)
    return base


def test_snapshot_vault_portefeuille_complet_est_certifie():
    from hl_observer.datasets.coffre_certifie import FAMILLE_SNAPSHOT, SCHEMA_SNAPSHOT_VAULT

    norm, decision, raison = certifier_record(_snap(), famille=FAMILLE_SNAPSHOT, source="SNAPSHOT", now_ms=NOW)
    assert decision == REPARE and raison == ""                    # szi "-100" (texte) normalisé en nombre
    assert norm["vault"] == "0x1e37a337ed460039d1b15bd3bc489de789768d5e"
    assert norm["schema_version"] == SCHEMA_SNAPSHOT_VAULT and norm["n_positions"] == 2
    assert [(p["coin"], p["szi"]) for p in norm["positions"]] == [("BTC", 2.5), ("kPEPE", -100.0)]  # casse native
    a_plat, decision, _ = certifier_record(_snap(positions=[], nav_usd=None), famille=FAMILLE_SNAPSHOT,
                                           source="SNAPSHOT", now_ms=NOW)
    assert decision == PASS and a_plat["positions"] == [] and a_plat["nav_usd"] is None   # NAV inconnue : jamais 0
    assert identite(norm, FAMILLE_SNAPSHOT) == ("vault_snapshot", norm["vault"], NOW - 1000)


def test_snapshot_vault_ampute_ou_incoherent_est_quarantaine_en_entier():
    from hl_observer.datasets.coffre_certifie import FAMILLE_SNAPSHOT

    cas = {
        "vault_absent_ou_invalide": _snap(vault="pas-une-adresse"),
        "timestamp_absent": _snap(ts_ms=None),
        "timestamp_futur": _snap(ts_ms=NOW + 60_000),
        "positions_absentes": _snap(positions=None),
        "position_invalide": _snap(positions=["BTC"]),
        "position_coin_absent": _snap(positions=[{"szi": 1.0}]),
        "position_szi_invalide": _snap(positions=[{"coin": "BTC", "szi": 1.0}, {"coin": "ETH", "szi": "nan"}]),
        "position_coin_duplique": _snap(positions=[{"coin": "BTC", "szi": 1.0}, {"coin": "BTC", "szi": 2.0}]),
        "nav_invalide": _snap(nav_usd="beaucoup"),
    }
    for raison_attendue, record in cas.items():
        norm, decision, raison = certifier_record(record, famille=FAMILLE_SNAPSHOT, source="SNAPSHOT", now_ms=NOW)
        assert (norm, decision, raison) == (None, QUARANTAINE, raison_attendue)


def test_snapshots_deja_rejetes_par_l_ancienne_regle_sont_recertifies(tmp_path):
    """Un fichier « déjà traité » avec une version plus ancienne du certificateur est repris."""
    data = tmp_path / "runtime" / "data"
    data.mkdir(parents=True)
    snaps = data / "vault_snapshots.jsonl"
    snaps.write_text("".join(json.dumps(_snap(ts_ms=NOW - 1000 * i)) + "\n" for i in (3, 2, 1)), encoding="utf-8")
    fills = data / "vault_fills_poll.jsonl"
    fills.write_text(json.dumps(_fill(tid=1)) + "\n", encoding="utf-8")
    coffre = tmp_path / "runtime" / "coffre_certifie"
    coffre.mkdir(parents=True)
    # état hérité : les deux fichiers marqués traités, sans version (= version 1)
    (coffre / "SOURCES_TRAITEES.json").write_text(json.dumps({
        str(snaps.relative_to(tmp_path)): {"sha256": scl._sha256_fichier(snaps), "batch": "ancien"},
        str(fills.relative_to(tmp_path)): {"sha256": scl._sha256_fichier(fills), "batch": "ancien"},
    }), encoding="utf-8")
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0
    index = json.loads((coffre / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    assert [(s["famille"], s["deposes"]) for s in index["shards"]] == [("snapshot", 3)]   # fills non repris
    etat = json.loads((coffre / "SOURCES_TRAITEES.json").read_text(encoding="utf-8"))
    assert etat[str(snaps.relative_to(tmp_path))]["certif_version"] == 2
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0               # idempotent ensuite
    assert len(json.loads((coffre / "LOCAL_INDEX.json").read_text(encoding="utf-8"))["shards"]) == 1


def test_option_famille_ne_certifie_que_la_famille_demandee(tmp_path):
    data = tmp_path / "runtime" / "data"
    data.mkdir(parents=True)
    (data / "vault_snapshots.jsonl").write_text(json.dumps(_snap()) + "\n", encoding="utf-8")
    (data / "vault_fills_poll.jsonl").write_text(json.dumps(_fill(tid=1)) + "\n", encoding="utf-8")
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW), "--famille", "snapshot"]) == 0
    index = json.loads((tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    assert [s["famille"] for s in index["shards"]] == ["snapshot"]
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW)]) == 0               # le reste passe ensuite
    index = json.loads((tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    assert sorted(s["famille"] for s in index["shards"]) == ["fills_forward", "snapshot"]



def test_option_famille_accepte_une_liste_pour_la_voie_rapide_du_labo(tmp_path):
    # 13/12/2026 (Florent : « Il faut vraiment que ce CMD rattrape absolument toutes les données qu'on a besoin pour le
    # labo. Et on doit récupérer ces données ultra rapidement ») : RATTRAPAGE.cmd scelle en UN passage les familles du
    # labo, sans relire les rubans des autres ; une famille demandée mais absente ne gêne pas.
    data = tmp_path / "runtime" / "data"
    data.mkdir(parents=True)
    (data / "vault_snapshots.jsonl").write_text(json.dumps(_snap()) + "\n", encoding="utf-8")
    (data / "vault_fills_poll.jsonl").write_text(json.dumps(_fill(tid=1)) + "\n", encoding="utf-8")
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW), "--famille", "position,snapshot"]) == 0
    index = json.loads((tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    assert [s["famille"] for s in index["shards"]] == ["snapshot"]
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(NOW), "--famille", "snapshot, fills_forward"]) == 0
    index = json.loads((tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    assert sorted(s["famille"] for s in index["shards"]) == ["fills_forward", "snapshot"], "le snapshot n'est pas redéposé"


# ─────────────── 16/11 : deux familles étaient datées « jour inconnu » ───────────────
def test_position_et_trades_marche_sont_DATEES_et_non_0000_00_00():
    """DÉFAUT MESURÉ PAR LA MATRICE DU COFFRE, conséquence directe sur la recherche.

    `_ts_primaire` repliait sur `record["ts_ms"]`, que ces deux familles ne portent pas :
    `position` n'a que `received_at_ms`, `trades_marche` a `exchange_ts_ms`. Leurs 363 shards
    (870 142 + 24 095 493 lignes) étaient donc indexés avec `jours = ["0000-00-00"]`, le sentinelle
    « jour inconnu ». Aucune étude ne pouvait les découper par jour — alors que la seule hypothèse
    non réfutée par `docs/LOIS_MESUREES.md` (opérateurs lents, réplication d'inventaire) exige des
    TRANSITIONS DE POSITION sur des jours indépendants.
    """
    import importlib.util
    from pathlib import Path as _Path

    racine = _Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "sceller_pour_test", racine / "tools" / "sceller_coffre_local.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from hl_observer.datasets.coffre_certifie import FAMILLE_POSITION, FAMILLE_TRADES

    instant = 1_794_844_365_779            # 2026-11-16 UTC
    assert module._jour_utc(
        module._ts_primaire({"received_at_ms": instant}, FAMILLE_POSITION)) == "2026-11-16"
    assert module._jour_utc(
        module._ts_primaire({"exchange_ts_ms": instant, "received_at_ms": 1},
                            FAMILLE_TRADES)) == "2026-11-16"
    # repli explicite : un trade sans horloge d'echange garde sa reception
    assert module._jour_utc(
        module._ts_primaire({"received_at_ms": instant}, FAMILLE_TRADES)) == "2026-11-16"
    # une ligne SANS aucune horloge reste inconnue : on ne fabrique pas une date
    assert module._jour_utc(module._ts_primaire({}, FAMILLE_POSITION)) == "0000-00-00"
    # les familles deja correctes ne changent pas
    assert module._jour_utc(module._ts_primaire({"ts_ms": instant}, "fills_forward")) == "2026-11-16"
