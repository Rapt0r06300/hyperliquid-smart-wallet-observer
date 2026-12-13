"""Vérification par référence du magasin de ticks natifs : rien n'échappe, rien n'est recopié."""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))

import verifier_store_ticks as V  # noqa: E402


def _shard(root: Path, source: str, canal: str, instrument: str, nom: str, *, lignes: int = 3, manifeste: bool = True):
    dossier = root / V.STORE / source / canal / instrument
    (dossier / "shards").mkdir(parents=True, exist_ok=True)
    chemin = dossier / "shards" / nom
    with gzip.open(chemin, "wt", encoding="utf-8") as h:
        for i in range(lignes):
            h.write(json.dumps({
                "schema_version": V.TICK_RECORD_SCHEMA,
                "instrument": instrument, "channel": canal, "i": i, "nom": nom,
                "received_ts_ms": 1000 + i,
            }) + "\n")
    if manifeste:
        chemin.with_name(nom + ".manifest.json").write_text(json.dumps({
            "bytes": chemin.stat().st_size, "event_count": lignes, "file_name": nom,
            "first_received_ts_ms": 1000 if lignes else None,
            "last_received_ts_ms": 999 + lignes if lignes else None,
        "sha256": hashlib.sha256(chemin.read_bytes()).hexdigest(),
        "schema_version": "alina.tick_shard_manifest.v2", "stream_name": "ticks",
        "read_only": True, "real_execution": False,
        }), encoding="utf-8")
    _toucher_manifeste(dossier)
    return chemin


def _toucher_manifeste(dossier: Path) -> None:
    """Le collecteur réécrit ticks.manifest.json à chaque rotation : c'est le signal « du nouveau »."""
    shards = sorted(p.name for p in (dossier / "shards").glob("*.jsonl.gz"))
    (dossier / "ticks.manifest.json").write_text(json.dumps({"immutable_shards": shards}), encoding="utf-8")


def _tenir_verrou_interprocessus(etat_path: str, acquis) -> None:
    import time

    with V._verrou_passage(Path(etat_path)):
        acquis.set()
        time.sleep(60)


def test_verifie_reference_et_ne_recopie_rien(tmp_path):
    _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1-2.3.jsonl.gz", lignes=5)
    _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "kPEPE", "ticks.1-2.4.jsonl.gz")
    _shard(tmp_path, "binance_usdm_public", "l2Book", "BTCUSDT", "ticks.1-2.5.jsonl.gz")
    actif = tmp_path / V.STORE / "binance_usdm_public" / "l2Book" / "BTCUSDT" / "ticks.current.jsonl"
    actif.write_text('{"en":"cours"}\n', encoding="utf-8")
    avant = sorted(p.relative_to(tmp_path).as_posix() for p in (tmp_path / V.STORE).rglob("*") if p.is_file())
    resume = V.verifier_store(tmp_path)
    assert resume["complet"] and resume["shards_verifies"] == 3 and resume["anomalies"] == 0
    par_flux = {(f["source"], f["canal"]): f for f in resume["par_flux"]}
    assert par_flux[("hyperliquid_mainnet_readonly", "bbo")]["evenements"] == 8
    assert par_flux[("binance_usdm_public", "l2Book")]["rubans_en_cours"] == 1      # recensé, pas encore immuable
    assert resume["mode"] == "VERIFIE_ET_REFERENCE_EN_PLACE"
    # le magasin n'est ni modifié ni recopié : mêmes fichiers, aucun shard dans le coffre
    assert sorted(p.relative_to(tmp_path).as_posix() for p in (tmp_path / V.STORE).rglob("*") if p.is_file()) == avant
    assert not (tmp_path / "runtime" / "coffre_certifie" / "local").exists()
    assert json.loads((tmp_path / V.INDEX).read_text(encoding="utf-8"))["shards_verifies"] == 3


def test_shard_altere_tronque_ou_sans_manifeste_est_signale(tmp_path):
    bon = _shard(tmp_path, "hyperliquid_mainnet_readonly", "trades", "ETH", "ticks.1-2.1.jsonl.gz")
    altere = _shard(tmp_path, "hyperliquid_mainnet_readonly", "trades", "ETH", "ticks.1-2.2.jsonl.gz")
    tronque = _shard(tmp_path, "hyperliquid_mainnet_readonly", "trades", "ETH", "ticks.1-2.3.jsonl.gz")
    _shard(tmp_path, "hyperliquid_mainnet_readonly", "trades", "ETH", "ticks.1-2.4.jsonl.gz", manifeste=False)
    sidecar_altere = altere.with_name(altere.name + ".manifest.json")
    meta_altere = json.loads(sidecar_altere.read_text(encoding="utf-8"))
    meta_altere["sha256"] = "0" * 64                               # archive valide, SHA annoncé faux
    sidecar_altere.write_text(json.dumps(meta_altere), encoding="utf-8")
    tronque.write_bytes(tronque.read_bytes()[:-4])                  # fichier incomplet
    resume = V.verifier_store(tmp_path)
    statuts = {Path(a["shard"]).name: a["statut"] for a in resume["liste_anomalies"]}
    assert statuts == {
        "ticks.1-2.2.jsonl.gz": V.SHA_DIFFERENT, "ticks.1-2.3.jsonl.gz": V.TAILLE_DIFFERENTE,
        "ticks.1-2.4.jsonl.gz": V.MANIFESTE_ABSENT,
    }
    assert resume["anomalies"] == 3 and V.verifier_shard(bon)[0] == V.OK
    assert resume["shards_controles"] == 4 and resume["shards_verifies"] == 1
    assert resume["octets_verifies"] == bon.stat().st_size
    octets_controles = sum(
        chemin.stat().st_size
        for chemin in (bon, altere, tronque, bon.with_name("ticks.1-2.4.jsonl.gz"))
    )
    assert resume["octets_controles"] == octets_controles
    assert V.main(["--root", str(tmp_path)]) == 4                   # une anomalie n'est jamais silencieuse


def test_manifest_de_shard_arrive_apres_le_scan_sans_changer_le_manifest_de_dossier(tmp_path):
    shard = _shard(
        tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz",
        manifeste=False,
    )
    index_dossier = shard.parents[1] / "ticks.manifest.json"
    empreinte_dossier = hashlib.sha256(index_dossier.read_bytes()).hexdigest()
    premier = V.verifier_store(tmp_path, budget_s=1e9)
    assert premier["anomalies"] == 1 and premier["verifies_ce_passage"] == 0

    sidecar = shard.with_name(shard.name + ".manifest.json")
    sidecar.write_text(json.dumps({
        "bytes": shard.stat().st_size, "event_count": 3, "file_name": shard.name,
        "first_received_ts_ms": 1000, "last_received_ts_ms": 1002,
        "sha256": hashlib.sha256(shard.read_bytes()).hexdigest(),
        "schema_version": "alina.tick_shard_manifest.v2", "stream_name": "ticks",
        "read_only": True, "real_execution": False,
    }), encoding="utf-8")
    assert hashlib.sha256(index_dossier.read_bytes()).hexdigest() == empreinte_dossier

    reprise = V.verifier_store(tmp_path, budget_s=1e9)
    assert reprise["verifies_ce_passage"] == 1
    assert reprise["anomalies"] == 0 and reprise["shards_verifies"] == 1


def test_retrait_et_reparation_du_sidecar_reouvrent_la_preuve_du_shard(tmp_path):
    shard = _shard(
        tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz"
    )
    sidecar = shard.with_name(shard.name + ".manifest.json")
    sidecar_initial = sidecar.read_bytes()

    premier = V.verifier_store(tmp_path, budget_s=1e9)
    assert premier["complet"] and premier["shards_verifies"] == 1

    sidecar.unlink()
    absent = V.verifier_store(tmp_path, budget_s=1e9)
    assert absent["anomalies"] == 1
    assert absent["liste_anomalies"][0]["statut"] == V.MANIFESTE_ABSENT
    assert absent["shards_verifies"] == 0

    sidecar.write_bytes(sidecar_initial)
    retabli = V.verifier_store(tmp_path, budget_s=1e9)
    assert retabli["complet"] and retabli["anomalies"] == 0
    assert retabli["shards_verifies"] == 1 and retabli["verifies_ce_passage"] == 1


def test_un_shard_physique_n_est_pas_cache_par_une_generation_meme_taille_et_mtime(tmp_path):
    premier_shard = _shard(
        tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz"
    )
    premier = V.verifier_store(tmp_path, budget_s=1e9)
    assert premier["shards_verifies"] == 1

    index_dossier = premier_shard.parents[1] / "ticks.manifest.json"
    ancien_contenu = index_dossier.read_bytes()
    ancienne_stat = index_dossier.stat()
    _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.2001-3000.2.jsonl.gz")
    index_dossier.write_bytes(ancien_contenu)
    V.os.utime(index_dossier, ns=(ancienne_stat.st_atime_ns, ancienne_stat.st_mtime_ns))
    assert index_dossier.stat().st_size == ancienne_stat.st_size
    assert index_dossier.stat().st_mtime_ns == ancienne_stat.st_mtime_ns

    reprise = V.verifier_store(tmp_path, budget_s=1e9)
    assert reprise["shards_verifies"] == 2 and reprise["shards_controles"] == 2
    assert reprise["verifies_ce_passage"] == 1 and reprise["anomalies"] == 0
    assert reprise["complet"] is False
    assert any(e["code"] == "SHARD_INVENTORY_MISMATCH" for e in reprise["erreurs_inventaire"])

    _toucher_manifeste(premier_shard.parents[1])
    corrige = V.verifier_store(tmp_path, budget_s=1e9)
    assert corrige["complet"] and corrige["shards_verifies"] == 2
    assert corrige["verifies_ce_passage"] == 0


def test_manifest_change_meme_taille_et_mtime_invalide_la_generation(tmp_path, monkeypatch):
    shard = _shard(
        tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz"
    )
    assert V.verifier_store(tmp_path, budget_s=1e9)["complet"]
    manifest = shard.parents[1] / "ticks.manifest.json"
    ancien = manifest.read_bytes()
    avant = manifest.stat()
    # Même longueur et timestamp, mais un contenu réellement différent.
    nouveau = ancien.replace(b'"immutable_shards"', b'"immutable_shardx"')
    assert len(nouveau) == len(ancien) and nouveau != ancien
    manifest.write_bytes(nouveau)
    V.os.utime(manifest, ns=(avant.st_atime_ns, avant.st_mtime_ns))
    assert manifest.stat().st_size == avant.st_size
    assert manifest.stat().st_mtime_ns == avant.st_mtime_ns

    scans = []
    snapshot_original = V._snapshot_repertoire_ntfs

    def tracer(path):
        if Path(path) == shard.parent:
            scans.append(Path(path))
        return snapshot_original(path)

    with monkeypatch.context() as patch:
        patch.setattr(V, "_snapshot_repertoire_ntfs", tracer)
        resume = V.verifier_store(tmp_path, budget_s=1e9)
    assert scans
    assert resume["complet"] is False
    assert any(e["code"] == "SHARD_INVENTORY_INVALID" for e in resume["erreurs_inventaire"])


def test_shard_modifie_meme_taille_et_mtime_force_un_nouveau_sha(tmp_path):
    shard = _shard(
        tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz"
    )
    assert V.verifier_store(tmp_path, budget_s=1e9)["shards_verifies"] == 1
    avant = shard.stat()
    payload = bytearray(shard.read_bytes())
    payload[4] ^= 0x01  # change l'en-tête gzip, sans changer la taille ni le flux décompressé
    assert len(payload) == avant.st_size
    shard.write_bytes(bytes(payload))
    V.os.utime(shard, ns=(avant.st_atime_ns, avant.st_mtime_ns))
    assert shard.stat().st_size == avant.st_size
    assert shard.stat().st_mtime_ns == avant.st_mtime_ns

    reprise = V.verifier_store(tmp_path, budget_s=1e9)
    assert reprise["anomalies"] == 1
    assert reprise["verifies_ce_passage"] == 0
    assert reprise["liste_anomalies"][0]["statut"] == V.SHA_DIFFERENT


def test_changement_des_regles_invalide_les_preuves_et_la_generation(tmp_path, monkeypatch):
    shard = _shard(
        tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz"
    )
    premiere = V.verifier_store(tmp_path, budget_s=1e9)
    assert premiere["complet"] and premiere["verifies_ce_passage"] == 1

    regles_initiales = V.REGLES_VERIFICATION
    nouvelles_regles = regles_initiales + ":test-version"
    appels = []
    verifier_original = V.verifier_shard

    def compter_verifications(*args, **kwargs):
        appels.append(Path(args[0]))
        return verifier_original(*args, **kwargs)

    monkeypatch.setattr(V, "verifier_shard", compter_verifications)
    monkeypatch.setattr(V, "REGLES_VERIFICATION", nouvelles_regles)
    reprise = V.verifier_store(tmp_path, budget_s=1e9)
    assert reprise["complet"] and reprise["verifies_ce_passage"] == 1
    assert appels == [shard]

    with __import__("sqlite3").connect(tmp_path / V.ETAT) as cnx:
        preuve = cnx.execute(
            "SELECT regles_verification FROM shards WHERE chemin LIKE '%ticks.1000-2000.1.jsonl.gz'"
        ).fetchone()
        generation = cnx.execute(
            "SELECT regles_verification FROM generations"
        ).fetchone()
    assert preuve == (nouvelles_regles,)
    assert generation == (nouvelles_regles,)


def test_migration_generation_ancienne_preserve_la_ligne_mais_invalide_le_raccourci(tmp_path):
    import sqlite3

    db_path = tmp_path / V.ETAT
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as cnx:
        cnx.execute(
            "CREATE TABLE generations (chemin TEXT PRIMARY KEY, manifeste_sha256 TEXT NOT NULL, "
            "repertoire_fingerprint TEXT NOT NULL, inventaire_sha256 TEXT NOT NULL, preuve_ms INTEGER NOT NULL)"
        )
        cnx.execute(
            "INSERT INTO generations VALUES ('old/path', 'manifest', 'directory', 'inventory', 123)"
        )

    with V._connexion(db_path) as cnx:
        generation = cnx.execute(
            "SELECT chemin,manifeste_sha256,repertoire_fingerprint,inventaire_sha256,"
            "regles_verification,preuve_ms FROM generations"
        ).fetchone()
    assert generation == ("old/path", "manifest", "directory", "inventory", "", 123)


def test_un_sidecar_symbolique_hors_du_coffre_est_refuse(tmp_path):
    import pytest

    shard = _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz")
    sidecar = shard.with_name(shard.name + ".manifest.json")
    externe = tmp_path / "sidecar-externe.json"
    externe.write_bytes(sidecar.read_bytes())
    sidecar.unlink()
    try:
        sidecar.symlink_to(externe)
    except OSError as exc:
        pytest.skip(f"création de lien symbolique indisponible sur cet environnement : {exc}")

    statut_direct, infos_direct = V.verifier_shard(shard)
    assert statut_direct == V.MANIFESTE_ILLISIBLE
    assert infos_direct["metadata_issues"] == ["manifest_not_readable_regular_file"]

    resume = V.verifier_store(tmp_path, budget_s=1e9)
    assert not resume["complet"]
    assert resume["shards_verifies"] == 0 and resume["anomalies"] == 1
    assert resume["liste_anomalies"][0]["statut"] == V.MANIFESTE_ILLISIBLE
    assert any(e["phase"] == "sidecar_type" for e in resume["erreurs_inventaire"])


def test_verificateur_refuse_un_sidecar_reparse_avant_lecture(tmp_path, monkeypatch):
    shard = _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz")
    sidecar = shard.with_name(shard.name + ".manifest.json")
    stat_original = V._stat_fichier_regulier_sans_lien

    def stat_reparse(path):
        if Path(path) == sidecar:
            raise OSError("reparse point de test")
        return stat_original(Path(path))

    def lecture_interdite(_path):
        raise AssertionError("le sidecar reparse ne doit jamais être lu")

    monkeypatch.setattr(V, "_stat_fichier_regulier_sans_lien", stat_reparse)
    monkeypatch.setattr(Path, "read_bytes", lecture_interdite)
    statut, infos = V.verifier_shard(shard)
    assert statut == V.MANIFESTE_ILLISIBLE
    assert infos["metadata_issues"] == ["manifest_not_readable_regular_file"]


def test_version_du_schema_verifiee_reste_celle_du_producteur():
    from hl_observer.collection.tick_dataset import SCHEMA_VERSION

    assert V.TICK_RECORD_SCHEMA == SCHEMA_VERSION


def test_scanner_ne_suit_pas_un_reparse_point_de_repertoire(tmp_path, monkeypatch):
    from types import SimpleNamespace

    store = tmp_path / V.STORE
    store.mkdir(parents=True)
    entree = SimpleNamespace(
        name="external-alias", path=str(store / "external-alias"),
        stat=lambda *, follow_symlinks: SimpleNamespace(
            st_mode=V.stat.S_IFDIR, st_file_attributes=0x400,
        ),
    )

    class ScandirFactice:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def __iter__(self):
            return iter((entree,))

    monkeypatch.setattr(V.os, "scandir", lambda _path: ScandirFactice())
    erreurs = []
    scannes = set()
    assert list(V._dossiers_instrument(store, tmp_path, scannes, erreurs)) == []
    assert scannes == set()
    assert erreurs[0]["code"] == "INVENTORY_UNREADABLE"
    assert erreurs[0]["type"] == "ReparsePointNotFollowed"


def test_ruban_courant_reparse_n_est_pas_compte_ni_declare_complet(tmp_path, monkeypatch):
    from types import SimpleNamespace

    _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz")
    courant = tmp_path / V.STORE / "hyperliquid_mainnet_readonly" / "bbo" / "BTC" / "ticks.current.jsonl"
    courant.write_text('{"outside":true}\n', encoding="utf-8")
    stat_original = Path.stat

    def stat_reparse(path, *args, **kwargs):
        if Path(path) == courant and kwargs.get("follow_symlinks") is False:
            return SimpleNamespace(st_mode=V.stat.S_IFREG, st_file_attributes=0x400, st_size=123)
        return stat_original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat_reparse)
    resume = V.verifier_store(tmp_path, budget_s=1e9)
    assert not resume["complet"] and resume["shards_verifies"] == 1
    assert resume["rubans_en_cours"] == resume["octets_en_cours"] == 0
    assert any(e["phase"] == "current_stat" for e in resume["erreurs_inventaire"])


def test_lien_de_repertoire_dans_le_magasin_n_est_pas_suivi(tmp_path):
    import shutil

    import pytest

    _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz")
    magasin = tmp_path / V.STORE
    externe = magasin / "external-payload"
    _shard(tmp_path, "external-payload", "trades", "NOT_IN_STORE", "ticks.1-2.99.jsonl.gz")
    shutil.move(str(externe), str(tmp_path / "external-payload"))
    externe = tmp_path / "external-payload"
    try:
        (magasin / "external-alias").symlink_to(externe, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"création de lien symbolique indisponible sur cet environnement : {exc}")

    resume = V.verifier_store(tmp_path, budget_s=1e9)
    assert not resume["complet"]
    assert resume["shards_verifies"] == 1
    assert all(flux["source"] != "external-alias" for flux in resume["par_flux"])
    assert any(e["type"] == "ReparsePointNotFollowed" for e in resume["erreurs_inventaire"])


def test_fichier_disparu_sort_du_stock_courant_sans_effacer_sa_preuve(tmp_path):
    conserve = _shard(
        tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz"
    )
    disparu = _shard(
        tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.2001-3000.2.jsonl.gz"
    )
    assert V.verifier_store(tmp_path, budget_s=1e9)["shards_verifies"] == 2
    octets_disparus = disparu.stat().st_size
    disparu.with_name(disparu.name + ".manifest.json").unlink()
    disparu.unlink()
    _toucher_manifeste(disparu.parent.parent)

    reprise = V.verifier_store(tmp_path, budget_s=1e9)
    assert reprise["shards_controles"] == 1 and reprise["shards_verifies"] == 1
    assert reprise["shards_historique_absents"] == 1
    assert reprise["octets_verifies"] == conserve.stat().st_size
    assert reprise["octets_historique_absents"] == octets_disparus
    import sqlite3

    chemin_disparu = disparu.relative_to(tmp_path).as_posix()
    cnx = sqlite3.connect(tmp_path / V.ETAT)
    try:
        ligne = cnx.execute(
            "SELECT statut,present,disparu_reason FROM shards WHERE chemin = ?", (chemin_disparu,)
        ).fetchone()
    finally:
        cnx.close()
    assert ligne == (V.OK, 0, "SOURCE_FILE_MISSING")

    revenu = _shard(
        tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.2001-3000.2.jsonl.gz"
    )
    reapparition = V.verifier_store(tmp_path, budget_s=1e9)
    assert reapparition["shards_controles"] == 2 and reapparition["shards_verifies"] == 2
    assert reapparition["shards_historique_absents"] == 0
    assert revenu.exists()


def test_shard_deplace_sort_de_l_ancien_chemin_sans_perdre_l_historique(tmp_path):
    ancien = _shard(
        tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz"
    )
    assert V.verifier_store(tmp_path, budget_s=1e9)["shards_verifies"] == 1

    nouveau = ancien.with_name("ticks.1000-2000.2.jsonl.gz")
    ancien_sidecar = ancien.with_name(ancien.name + ".manifest.json")
    nouveau_sidecar = nouveau.with_name(nouveau.name + ".manifest.json")
    metadata = json.loads(ancien_sidecar.read_text(encoding="utf-8"))
    ancien.rename(nouveau)
    ancien_sidecar.unlink()
    metadata["file_name"] = nouveau.name
    nouveau_sidecar.write_text(json.dumps(metadata), encoding="utf-8")
    _toucher_manifeste(nouveau.parent.parent)

    reprise = V.verifier_store(tmp_path, budget_s=1e9)
    assert reprise["complet"] and reprise["shards_verifies"] == 1
    assert reprise["shards_historique_absents"] == 1
    import sqlite3

    with sqlite3.connect(tmp_path / V.ETAT) as cnx:
        lignes = cnx.execute(
            "SELECT chemin,statut,present,disparu_reason FROM shards ORDER BY chemin"
        ).fetchall()
    ancien_rel = ancien.relative_to(tmp_path).as_posix()
    nouveau_rel = nouveau.relative_to(tmp_path).as_posix()
    assert lignes == [
        (ancien_rel, V.OK, 0, "SOURCE_FILE_MISSING"),
        (nouveau_rel, V.OK, 1, None),
    ]


def test_dossier_instrument_disparu_est_reconcilie_apres_inventaire_global_complet(tmp_path):
    import shutil
    import sqlite3

    _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz")
    disparu = _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "ETH", "ticks.1000-2000.2.jsonl.gz")
    assert V.verifier_store(tmp_path, budget_s=1e9)["shards_verifies"] == 2
    octets_disparus = disparu.stat().st_size
    shutil.rmtree(disparu.parents[1])

    resume = V.verifier_store(tmp_path, budget_s=1e9)
    assert resume["complet"] and resume["shards_controles"] == 1 and resume["shards_verifies"] == 1
    assert resume["shards_historique_absents"] == 1 and resume["octets_historique_absents"] == octets_disparus
    cnx = sqlite3.connect(tmp_path / V.ETAT)
    try:
        raisons = [ligne[0] for ligne in cnx.execute("SELECT disparu_reason FROM shards WHERE present=0")]
    finally:
        cnx.close()
    assert raisons == ["SOURCE_DIRECTORY_MISSING"]


def test_magasin_absent_ne_reutilise_pas_un_stock_historique_comme_courant(tmp_path):
    import shutil

    shard = _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz")
    assert V.verifier_store(tmp_path, budget_s=1e9)["shards_verifies"] == 1
    detached = tmp_path / "detached_market_ticks"
    shutil.move(str(tmp_path / V.STORE), detached)

    resume = V.verifier_store(tmp_path, budget_s=1e9)
    assert resume["present"] is False and resume["complet"] is False
    assert resume["shards_controles"] == resume["shards_verifies"] == 0
    assert resume["shards_historique_absents"] == 1
    assert resume["erreurs_inventaire"][0]["code"] == "STORE_ROOT_MISSING"
    assert (detached / shard.relative_to(tmp_path / V.STORE)).is_file()


def test_rapprochement_magasin_absent_prend_aussi_le_verrou_global(tmp_path, monkeypatch):
    import shutil

    import pytest

    _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz")
    assert V.verifier_store(tmp_path, budget_s=1e9)["complet"]
    shutil.rmtree(tmp_path / V.STORE)
    index_avant = (tmp_path / V.INDEX).read_bytes()
    monkeypatch.setattr(V, "ATTENTE_VERROU_S", 0.1)

    with V._verrou_passage(tmp_path / V.ETAT), pytest.raises(V.VerificationEnCours):
        V.verifier_store(tmp_path)
    assert (tmp_path / V.INDEX).read_bytes() == index_avant


def test_sha_correct_ne_rend_pas_valides_des_compteurs_et_timestamps_impossibles(tmp_path):
    shard = _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz")
    sidecar = shard.with_name(shard.name + ".manifest.json")
    meta = json.loads(sidecar.read_text(encoding="utf-8"))
    meta.update(event_count=-4, first_received_ts_ms=2000, last_received_ts_ms=1000)
    sidecar.write_text(json.dumps(meta), encoding="utf-8")

    statut, infos = V.verifier_shard(shard)
    assert statut == V.METADATA_INVALID
    assert infos["integrite_sha256"] == "OK"
    assert set(infos["metadata_issues"]) == {
        "event_count_negative", "received_time_inverted", "received_bounds_mismatch",
    }

    resume = V.verifier_store(tmp_path, budget_s=1e9)
    assert resume["anomalies"] == 1 and resume["complet"]
    assert resume["shards_controles"] == 1 and resume["shards_verifies"] == 0
    assert resume["octets_verifies"] == 0 and resume["octets_controles"] == shard.stat().st_size
    anomalie = resume["liste_anomalies"][0]
    assert anomalie["statut"] == V.METADATA_INVALID
    assert anomalie["integrite_sha256"] == "OK"
    assert anomalie["metadata_issues"] == sorted(infos["metadata_issues"])


def test_compteur_et_bornes_correspondent_au_contenu_decompresse(tmp_path):
    shard = _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz")
    sidecar = shard.with_name(shard.name + ".manifest.json")
    meta = json.loads(sidecar.read_text(encoding="utf-8"))
    meta["event_count"] += 1
    sidecar.write_text(json.dumps(meta), encoding="utf-8")

    statut, infos = V.verifier_shard(shard)
    assert statut == V.METADATA_INVALID
    assert infos["integrite_sha256"] == "OK"
    assert infos["evenements_lus"] == 3
    assert infos["metadata_issues"] == ["event_count_mismatch"]


def test_archive_ticks_vide_est_valide_avec_compteurs_vides(tmp_path):
    import gzip

    dossier = tmp_path / V.STORE / "hyperliquid_mainnet_readonly" / "bbo" / "BTC"
    shards = dossier / "shards"
    shards.mkdir(parents=True)
    chemin = shards / "ticks.1000-1000.1.jsonl.gz"
    chemin.write_bytes(gzip.compress(b"", mtime=0))
    chemin.with_name(chemin.name + ".manifest.json").write_text(json.dumps({
        "schema_version": "alina.tick_shard_manifest.v2", "stream_name": "ticks",
        "file_name": chemin.name, "sha256": hashlib.sha256(chemin.read_bytes()).hexdigest(),
        "bytes": chemin.stat().st_size, "event_count": 0,
        "first_received_ts_ms": None, "last_received_ts_ms": None,
        "read_only": True, "real_execution": False,
    }), encoding="utf-8")
    _toucher_manifeste(dossier)

    statut, infos = V.verifier_shard(chemin)
    assert statut == V.OK
    assert infos["evenements_lus"] == 0
    assert infos["premier_ms_lu"] is infos["dernier_ms_lu"] is None


def test_archive_gzip_illisible_est_un_rejet_explicite(tmp_path):
    shard = _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz")
    sidecar = shard.with_name(shard.name + ".manifest.json")
    sidecar_meta = json.loads(sidecar.read_text(encoding="utf-8"))
    shard.write_bytes(b"not a gzip stream")
    sidecar_meta["bytes"] = shard.stat().st_size
    sidecar_meta["sha256"] = hashlib.sha256(shard.read_bytes()).hexdigest()
    sidecar.write_text(json.dumps(sidecar_meta), encoding="utf-8")

    statut, infos = V.verifier_shard(shard)
    assert statut == V.PAYLOAD_INVALID
    assert infos["integrite_sha256"] == "INCONNU"
    assert "payload_invalid:BadGzipFile" in infos["metadata_issues"]


def test_bilan_sql_reconcilie_exactement_totaux_historiques_et_200_anomalies(tmp_path):

    dossier = tmp_path / V.STORE / "venue" / "trades" / "BTC"
    (dossier / "shards").mkdir(parents=True)
    db_path = tmp_path / V.ETAT
    cnx = V._connexion(db_path)
    base = dossier.relative_to(tmp_path).as_posix() + "/shards/"
    lignes = []
    for i in range(206):
        statut = V.OK if i == 205 else (None if i == 204 else V.SHA_DIFFERENT if i % 2 else V.MANIFESTE_ABSENT)
        lignes.append((
            f"{base}item-{i:03}.jsonl.gz", "venue", "trades", i + 1, i, "a" * 64,
            1 if statut == V.OK else None, 1000 if statut == V.OK else None,
            1000 if statut == V.OK else None, statut, "OK" if statut == V.OK else "INCONNU",
            "OK" if statut == V.OK else "INCONNU", "a" * 64 if statut == V.OK else None,
            "[]", 1, None, None, f"file-{i}", f"manifest-{i}", "b" * 64,
        ))
    lignes.extend([
        (f"{base}historical-a.jsonl.gz", "venue", "trades", 9, 1, "c" * 64, None, None, None,
         V.SHA_DIFFERENT, "INCONNU", "INCONNU", None, "[]", 0, 1, "SOURCE_FILE_MISSING", None, None, None),
        (f"{base}historical-b.jsonl.gz", "venue", "trades", 11, 2, "d" * 64, None, None, None,
         V.MANIFESTE_ABSENT, "INCONNU", "INCONNU", None, "[]", 0, 2, "SOURCE_FILE_MISSING", None, None, None),
    ])
    cnx.executemany(
        "INSERT INTO shards (chemin,source,canal,octets,mtime_ns,sha256,evenements,premier_ms,dernier_ms,statut,"
        "integrite_sha256,integrite_taille,sha256_actuel,metadata_issues_json,present,disparu_ms,disparu_reason,"
        "empreinte_shard,empreinte_manifeste,sha256_manifeste) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        lignes,
    )
    reference = cnx.execute(
        "SELECT COUNT(*), SUM(statut='OK'), SUM(CASE WHEN statut='OK' THEN octets ELSE 0 END), "
        "SUM(octets), SUM(CASE WHEN statut IS NOT 'OK' THEN 1 ELSE 0 END) "
        "FROM shards WHERE present=1"
    ).fetchone()
    reference_historique = cnx.execute("SELECT COUNT(*), SUM(octets) FROM shards WHERE present=0").fetchone()
    reference_anomalies = cnx.execute(
        "SELECT chemin,statut FROM shards WHERE " + V._PREDICAT_SQL_ANOMALIES + " ORDER BY chemin LIMIT 200"
    ).fetchall()
    plan_anomalies = " ".join(str(row[-1]) for row in cnx.execute(
        "EXPLAIN QUERY PLAN SELECT chemin,statut FROM shards "
        "WHERE " + V._PREDICAT_SQL_ANOMALIES + " ORDER BY chemin LIMIT 200"
    ))
    plan_historique = " ".join(str(row[-1]) for row in cnx.execute(
        "EXPLAIN QUERY PLAN SELECT COUNT(*),SUM(octets) FROM shards WHERE present=0"
    ))
    cnx.commit()
    cnx.close()

    resume = V.verifier_store(tmp_path, budget_s=-1)
    assert (
        resume["shards_controles"], resume["shards_verifies"], resume["octets_verifies"],
        resume["octets_controles"], resume["anomalies"],
    ) == (reference[0], reference[1], reference[2], reference[3], reference[4])
    assert (resume["shards_historique_absents"], resume["octets_historique_absents"]) == reference_historique
    assert [(row["shard"], row["statut"]) for row in resume["liste_anomalies"]] == reference_anomalies
    assert len(reference_anomalies) == 200 and resume["anomalies"] == 205
    assert "shards_anomalies" in plan_anomalies
    assert "sqlite_autoindex_shards_1" not in plan_anomalies
    assert "shards_absents_stock" in plan_historique


def test_migration_index_anomalies_remplace_le_predicat_qui_forcait_un_scan(tmp_path):
    db_path = tmp_path / V.ETAT
    cnx = V._connexion(db_path)
    cnx.execute("DROP INDEX shards_anomalies")
    cnx.execute(
        "CREATE INDEX shards_anomalies ON shards (chemin) "
        "WHERE present=1 AND statut IS NOT 'OK'"
    )
    cnx.close()

    cnx = V._connexion(db_path)
    try:
        definition = cnx.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name='shards_anomalies'"
        ).fetchone()[0]
        plan = " ".join(str(row[-1]) for row in cnx.execute(
            "EXPLAIN QUERY PLAN SELECT chemin,statut FROM shards WHERE "
            + V._PREDICAT_SQL_ANOMALIES + " ORDER BY chemin LIMIT 200"
        ))
        version_schema = cnx.execute("PRAGMA schema_version").fetchone()[0]
    finally:
        cnx.close()
    assert "COALESCE(statut, '') NOT IN" in definition
    assert "shards_anomalies" in plan
    assert "sqlite_autoindex_shards_1" not in plan

    cnx = V._connexion(db_path)
    try:
        assert cnx.execute("PRAGMA schema_version").fetchone()[0] == version_schema
    finally:
        cnx.close()


def test_incremental_et_reprise_apres_budget_epuise(tmp_path):
    for i in range(6):
        _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", f"C{i}", f"ticks.1-2.{i}.jsonl.gz")
    tic = iter(range(0, 10_000, 10))                                # chaque lecture d'horloge avance de 10 s
    partiel = V.verifier_store(tmp_path, budget_s=25.0, horloge=lambda: next(tic))
    assert not partiel["complet"] and 0 < partiel["shards_verifies"] < 6 and partiel["dossiers_restants"] > 0
    complet = V.verifier_store(tmp_path, budget_s=1e9)
    assert complet["complet"] and complet["shards_verifies"] == 6
    assert complet["verifies_ce_passage"] == 6 - partiel["shards_verifies"]   # reprise, pas de recommencement
    encore = V.verifier_store(tmp_path, budget_s=1e9)
    assert encore["verifies_ce_passage"] == 0                       # rien de nouveau : rien n'est relu
    nouveau = _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "C0", "ticks.3-4.9.jsonl.gz")
    apres = V.verifier_store(tmp_path, budget_s=1e9)
    assert apres["verifies_ce_passage"] == 1 and apres["shards_verifies"] == 7
    # un shard modifié APRÈS sa vérification est relu et signalé
    octets = bytearray(nouveau.read_bytes())
    octets[-1] ^= 0xFF
    stat_avant = nouveau.stat()
    nouveau.write_bytes(bytes(octets))
    V.os.utime(nouveau, ns=(stat_avant.st_atime_ns, stat_avant.st_mtime_ns))
    _toucher_manifeste(nouveau.parent.parent)
    assert V.verifier_store(tmp_path, budget_s=1e9)["anomalies"] == 1


def test_reprise_durable_apres_coupure_dans_un_lot_et_rotation(tmp_path, monkeypatch):
    """Un fragment validé survit à la coupure, mais la génération partielle reste non complète."""
    import sqlite3

    import pytest

    source = "hyperliquid_mainnet_readonly"
    premier = _shard(tmp_path, source, "bbo", "BTC", "ticks.1-2.1.jsonl.gz")
    initial = V.verifier_store(tmp_path, budget_s=1e9)
    assert initial["complet"] and initial["shards_verifies"] == 1
    second = _shard(tmp_path, source, "bbo", "BTC", "ticks.3-4.2.jsonl.gz")
    troisieme = _shard(tmp_path, source, "bbo", "BTC", "ticks.5-6.3.jsonl.gz")
    verifier_original = V.verifier_shard
    visites = []

    def interrompre_avant_second(shard, **kwargs):
        visites.append(Path(shard).name)
        if len(visites) == 2:
            raise RuntimeError("coupure simulée après checkpoint du premier fragment")
        return verifier_original(shard, **kwargs)

    monkeypatch.setattr(V, "verifier_shard", interrompre_avant_second)
    with pytest.raises(RuntimeError, match="coupure simulée"):
        V.verifier_store(tmp_path, budget_s=1e9)

    index = json.loads((tmp_path / V.INDEX).read_text(encoding="utf-8"))
    assert index["complet"] is False and index["scan_en_cours"] is True
    assert index["derniere_preuve_ms"] == initial["genere_ms"]
    cnx = sqlite3.connect(tmp_path / V.ETAT)
    try:
        ligne = cnx.execute("SELECT statut,sha256 FROM shards WHERE chemin LIKE '%ticks.1-2.1.jsonl.gz'").fetchone()
    finally:
        cnx.close()
    assert ligne and ligne[0] == V.OK and len(ligne[1]) == 64

    # Rotation pendant la reprise : l'inventaire doit inclure le nouveau fragment même
    # si des fragments anciens du même instrument ont déjà leur SHA durable.
    quatrieme = _shard(tmp_path, source, "bbo", "BTC", "ticks.7-8.4.jsonl.gz")
    visites.clear()

    def tracer_reprise(shard, **kwargs):
        visites.append(Path(shard).name)
        return verifier_original(shard, **kwargs)

    monkeypatch.setattr(V, "verifier_shard", tracer_reprise)
    reprise = V.verifier_store(tmp_path, budget_s=1e9)
    assert reprise["complet"] and reprise["shards_verifies"] == 4
    assert reprise["verifies_ce_passage"] == 2
    assert visites == [troisieme.name, quatrieme.name]
    cnx = sqlite3.connect(tmp_path / V.ETAT)
    try:
        chemins = {row[0] for row in cnx.execute(
            "SELECT substr(chemin,instr(chemin,'shards/')+7) FROM shards WHERE present=1"
        )}
    finally:
        cnx.close()
    assert {premier.name, second.name, troisieme.name, quatrieme.name} == chemins
    mesures = reprise["mesures_passage"]
    assert mesures["octets_lus_sha_ce_passage"] == troisieme.stat().st_size + quatrieme.stat().st_size
    assert mesures["lecture_compressee_s"] >= 0 and mesures["sha256_s"] >= 0
    assert mesures["decompression_validation_s"] >= 0 and mesures["decouverte_repertoires_s"] >= 0
    index_final = json.loads((tmp_path / V.INDEX).read_text(encoding="utf-8"))
    assert index_final["scan_en_cours"] is False and index_final["dossiers_restants_exact"] is True
    assert index_final["derniere_preuve_ms"] == reprise["genere_ms"]


def test_un_dossier_illisible_reste_incomplet_puis_reprend_sans_perdre_la_preuve(tmp_path, monkeypatch):
    """Une panne de parcours ne devient jamais un inventaire complet mémorisé."""
    import sqlite3

    for niveau in ("racine", "canal", "shards"):
        root = tmp_path / niveau
        shard = _shard(root, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1-2.1.jsonl.gz")
        premier = V.verifier_store(root, budget_s=1e9)
        assert premier["complet"] and premier["shards_verifies"] == 1
        dossier = shard.parents[1]
        manifeste = dossier / "ticks.manifest.json"
        manifeste.write_text(manifeste.read_text(encoding="utf-8") + " ", encoding="utf-8")
        cibles = {
            "racine": root / V.STORE,
            "canal": root / V.STORE / "hyperliquid_mainnet_readonly" / "bbo",
            "shards": dossier / "shards",
        }
        cible = cibles[niveau].resolve()
        scandir_original = V.os.scandir
        snapshot_original = V._snapshot_repertoire_ntfs

        def refuser_cible(path, *, cible=cible, scandir_original=scandir_original):
            if Path(path).resolve() == cible:
                raise PermissionError(13, "accès refusé pour le test isolé", str(cible))
            return scandir_original(path)

        def repli_sur_scan(path, *, cible=cible, snapshot_original=snapshot_original):
            if Path(path).resolve() == cible:
                return None
            return snapshot_original(path)

        with monkeypatch.context() as patch:
            patch.setattr(V.os, "scandir", refuser_cible)
            patch.setattr(V, "_snapshot_repertoire_ntfs", repli_sur_scan)
            incomplet = V.verifier_store(root, budget_s=1e9)

        assert incomplet["complet"] is False, niveau
        assert incomplet["dossiers_restants"] > 0, niveau
        assert incomplet["shards_verifies"] == 1, niveau
        assert any(e["phase"] for e in incomplet["erreurs_inventaire"]), niveau
        cnx = sqlite3.connect(root / V.ETAT)
        try:
            etat = cnx.execute(
                "SELECT derniere_preuve_ms, erreur_code FROM dossiers_scan "
                "WHERE chemin = ?", (cible.relative_to(root).as_posix(),)
            ).fetchone()
        finally:
            cnx.close()
        assert etat is not None and etat[0] is not None and etat[1] == "INVENTORY_UNREADABLE", niveau

        reprise = V.verifier_store(root, budget_s=1e9)
        assert reprise["complet"] is True and reprise["dossiers_restants"] == 0, niveau
        assert reprise["shards_verifies"] == 1 and reprise["anomalies"] == 0, niveau
        cnx = sqlite3.connect(root / V.ETAT)
        try:
            etat_repris = cnx.execute(
                "SELECT derniere_preuve_ms, erreur_code FROM dossiers_scan "
                "WHERE chemin = ?", (cible.relative_to(root).as_posix(),)
            ).fetchone()
        finally:
            cnx.close()
        assert etat_repris is not None and etat_repris[0] >= etat[0] and etat_repris[1] is None, niveau


def test_sans_magasin_ni_erreur_ni_fichier_cree(tmp_path):
    assert V.verifier_store(tmp_path) == {"present": False}
    assert not (tmp_path / "runtime").exists() and V.main(["--root", str(tmp_path)]) == 0


def test_le_certificateur_verifie_le_magasin_de_ticks_a_chaque_passage(tmp_path):
    """Déclenché à la fermeture des collecteurs : le magasin natif n'échappe plus au certificateur."""
    import sceller_coffre_local as scl

    now = 1_800_000_000_000
    bon = _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1-2.3.jsonl.gz")
    data = tmp_path / "runtime" / "data"
    fill = {"coin": "MINA", "px": "0.05", "sz": "3.0", "side": "B", "time": now - 1000, "tid": 1,
            "vault": "0x07fd993f0fa3a185f7207adccd29f7a87404689d", "source": "LIVE_POLL",
            "isSnapshot": False, "observed_at_ms": now - 500}
    (data / "vault_fills_poll.jsonl").write_text(json.dumps(fill) + "\n", encoding="utf-8")
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(now)]) == 0
    coffre = tmp_path / "runtime" / "coffre_certifie"
    tier = json.loads((coffre / "COFFRE_INDEX.json").read_text(encoding="utf-8"))["tiers"]["MARKET_TICKS_STORE"]
    assert tier["shards_verifies"] == 1 and tier["anomalies"] == 0 and tier["complet"] is True
    # second passage sans nouveau ruban : le magasin est quand même contrôlé (nouveau shard altéré)
    mauvais = _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.3-4.5.jsonl.gz")
    mauvais.write_bytes(mauvais.read_bytes()[:-3])
    assert scl.main(["--root", str(tmp_path), "--now-ms", str(now)]) == 0
    index = json.loads((tmp_path / V.INDEX).read_text(encoding="utf-8"))
    assert index["shards_controles"] == 2 and index["shards_verifies"] == 1 and index["anomalies"] == 1
    coffre_index = json.loads((tmp_path / "runtime" / "coffre_certifie" / "COFFRE_INDEX.json").read_text(
        encoding="utf-8"
    ))
    tier = coffre_index["tiers"]["MARKET_TICKS_STORE"]
    assert tier["shards_verifies"] == 1 and tier["anomalies"] == 1
    assert tier["octets_verifies"] == bon.stat().st_size


def test_deux_verifications_croisees_la_seconde_renonce_proprement(tmp_path, monkeypatch):
    """Certificateur lancé pendant un passage long : pas de « database is locked » opaque, aucun dégât."""
    import sqlite3

    import pytest

    assert V.ATTENTE_VERROU_S >= 30                       # on attend vraiment avant de renoncer
    (tmp_path / V.STORE / "hyperliquid" / "trades" / "BTC" / "shards").mkdir(parents=True)
    premier = V.verifier_store(tmp_path, budget_s=1e9)    # crée la base d'état et l'index
    index_avant = (tmp_path / V.INDEX).read_bytes()
    autre = sqlite3.connect(tmp_path / V.ETAT)            # une autre vérification écrit en ce moment
    autre.execute("BEGIN IMMEDIATE")
    autre.execute("INSERT OR REPLACE INTO dossiers VALUES ('x', 1, 1, 0)")
    (tmp_path / V.STORE / "hyperliquid" / "trades" / "ETH" / "shards").mkdir(parents=True)
    monkeypatch.setattr(V, "ATTENTE_VERROU_S", 0.2)
    try:
        with pytest.raises(V.VerificationEnCours):
            V.verifier_store(tmp_path, budget_s=1e9)
        assert (tmp_path / V.INDEX).read_bytes() == index_avant      # l'index n'a pas été touché
        assert V.main(["--root", str(tmp_path)]) == 0                # pas un échec du lanceur
    finally:
        autre.rollback()
        autre.close()
    apres = V.verifier_store(tmp_path, budget_s=1e9)                 # verrou relâché : le passage reprend
    assert apres["present"] and apres["complet"] and apres["anomalies"] == premier["anomalies"] == 0


def test_verrou_couvre_le_passage_entier_et_index_est_empreinte(tmp_path, monkeypatch):
    import concurrent.futures
    import threading

    _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz")
    debut_premier = threading.Event()
    liberer_premier = threading.Event()
    verifier_original = V._verifier
    monkeypatch.setattr(V, "ATTENTE_VERROU_S", 0.15)

    def verifier_bloquant(*args, **kwargs):
        debut_premier.set()
        if not liberer_premier.wait(timeout=5):
            raise TimeoutError("le test isolé n'a pas libéré son premier passage")
        return verifier_original(*args, **kwargs)

    monkeypatch.setattr(V, "_verifier", verifier_bloquant)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        premier = pool.submit(V.verifier_store, tmp_path, budget_s=1e9)
        assert debut_premier.wait(timeout=2)
        try:
            import pytest

            with pytest.raises(V.VerificationEnCours):
                V.verifier_store(tmp_path, budget_s=1e9)
        finally:
            liberer_premier.set()
        assert premier.result(timeout=3)["complet"]

    index = json.loads((tmp_path / V.INDEX).read_text(encoding="utf-8"))
    generation = index.pop("generation_sha256")
    canonique = json.dumps(index, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    assert generation == hashlib.sha256(canonique).hexdigest()


def test_verrou_interprocessus_est_libere_apres_arret_et_reprise_garde_les_preuves(tmp_path, monkeypatch):
    import multiprocessing

    import pytest

    premier_shard = _shard(
        tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1000-2000.1.jsonl.gz"
    )
    initial = V.verifier_store(tmp_path, budget_s=1e9)
    assert initial["complet"] and initial["verifies_ce_passage"] == 1
    _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.2001-3000.2.jsonl.gz")
    index_avant = (tmp_path / V.INDEX).read_bytes()

    contexte = multiprocessing.get_context("spawn")
    acquis = contexte.Event()
    detenteur = contexte.Process(
        target=_tenir_verrou_interprocessus,
        args=(str(tmp_path / V.ETAT), acquis),
    )
    detenteur.start()
    try:
        assert acquis.wait(timeout=15), "le processus enfant n'a pas acquis le verrou"
        monkeypatch.setattr(V, "ATTENTE_VERROU_S", 0.15)
        with pytest.raises(V.VerificationEnCours):
            V.verifier_store(tmp_path, budget_s=1e9)
        assert (tmp_path / V.INDEX).read_bytes() == index_avant
    finally:
        if detenteur.is_alive():
            detenteur.terminate()
        detenteur.join(timeout=10)
        if detenteur.is_alive():
            detenteur.kill()
            detenteur.join(timeout=5)

    assert not detenteur.is_alive()
    reprise = V.verifier_store(tmp_path, budget_s=1e9)
    assert reprise["complet"] and reprise["anomalies"] == 0
    assert reprise["shards_verifies"] == 2
    assert reprise["verifies_ce_passage"] == 1  # le premier SHA reste acquis après l'arrêt
    assert premier_shard.is_file()


def test_le_budget_borne_aussi_les_dossiers_sans_rien_de_nouveau(tmp_path):
    """Défaut réel du 22/11/2026 : à l'arrêt des collecteurs, l'étape 3 du certificateur a duré
    3 min 29 s pour un budget de 45 s. Le budget n'était regardé qu'en tombant sur un shard NON
    vérifié ; un dossier actif (manifeste réécrit à chaque rotation, rien de neuf à vérifier)
    était relisté sans jamais consulter l'horloge."""
    for i in range(6):
        _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", f"C{i}", f"ticks.1-2.{i}.jsonl.gz")
    assert V.verifier_store(tmp_path, budget_s=1e9)["complet"]
    for i in range(6):                                              # six dossiers « touchés », aucun nouveau shard
        dossier = tmp_path / V.STORE / "hyperliquid_mainnet_readonly" / "bbo" / f"C{i}"
        manifest = dossier / "ticks.manifest.json"
        meta = json.loads(manifest.read_text(encoding="utf-8"))
        meta["rotation"] = i
        manifest.write_text(json.dumps(meta), encoding="utf-8")
    tic = iter(range(0, 10_000, 10))
    borne = V.verifier_store(tmp_path, budget_s=25.0, horloge=lambda: next(tic))
    assert borne["dossiers_restants"] > 0 and not borne["complet"]  # le passage s'arrête, il ne déborde pas
    assert borne["shards_verifies"] == 6 and borne["anomalies"] == 0   # rien de déjà acquis n'est perdu
    assert V.verifier_store(tmp_path, budget_s=1e9)["complet"]      # et le passage suivant termine


def test_les_shards_d_un_dossier_se_lisent_par_l_index_pas_par_un_balayage(tmp_path):
    """La requête `LIKE 'dossier/shards/%'` relisait TOUTE la table à chaque dossier : 166 ms sur
    581 578 lignes, contre 0,03 ms par plage — mesuré sur la vraie base."""
    _shard(tmp_path, "s", "bbo", "C1", "ticks.1-2.a.jsonl.gz")
    _shard(tmp_path, "s", "bbo", "C1", "ticks.3-4.b.jsonl.gz")
    _shard(tmp_path, "s", "bbo", "C10", "ticks.1-2.c.jsonl.gz")     # même début de nom : ne doit pas déborder
    assert V.verifier_store(tmp_path, budget_s=1e9)["shards_verifies"] == 3
    cnx = V._connexion(tmp_path / V.ETAT)
    try:
        relatif = (tmp_path / V.STORE / "s" / "bbo" / "C1").relative_to(tmp_path).as_posix()
        connus = V.shards_connus(cnx, relatif)
        assert sorted(Path(c).name for c in connus) == ["ticks.1-2.a.jsonl.gz", "ticks.3-4.b.jsonl.gz"]
        plan = " ".join(str(row[-1]) for row in cnx.execute(
            "EXPLAIN QUERY PLAN " + V.REQUETE_SHARDS_DU_DOSSIER, ("a", "b")))
        assert "SEARCH" in plan and "SCAN" not in plan
    finally:
        cnx.close()
