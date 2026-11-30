from __future__ import annotations

import collections
import gzip
import hashlib
import json
from pathlib import Path

import pytest

import tools.unpack_verified_safe as unpack_module
from tools.restore_alina import _windows_io_path as canonical_windows_io_path
from tools.unpack_verified_safe import SafeUnpackError, expand_safe_corpus


def fixture(root):
    path = root / "usable" / "shards" / "release-one" / "safe.jsonl.gz"
    path.parent.mkdir(parents=True)
    canonical_windows_io_path(path).write_bytes(gzip.compress(b'{"px":100}\n', mtime=0))
    _bind_catalog(root, path, "safe")


def _digest(root):
    return hashlib.sha256((root / "catalog" / "DATA_INDEX.json").read_bytes()).hexdigest()


def _bind_catalog(root, source, dataset_id):
    _bind_catalog_entries(root, [(source, dataset_id)])


def _bind_catalog_entries(root, entries, *, family="trades"):
    index = root / "catalog" / "DATA_INDEX.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for source, dataset_id in entries:
        rows.append({
            "dataset_id": dataset_id,
            "family": family,
            "release_tag": source.parent.name,
            "release_asset": source.name,
            "quality_status": "SAFE",
            "replay_compatible": True,
            "sha256": hashlib.sha256(canonical_windows_io_path(source).read_bytes()).hexdigest(),
            "bytes": canonical_windows_io_path(source).stat().st_size,
        })
    canonical_windows_io_path(index).write_text(json.dumps({
        "schema": "alina.data_index.v2",
        "shards": rows,
    }), encoding="utf-8")
    canonical_windows_io_path(root / "RESTORE_REPORT.json").write_text(json.dumps({
        "status": "REPLAY_READY_COMPLETE",
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "classification": {"materialization_complete": True, "usable_shards": len(rows)},
        "catalog_verification": {"source_index_sha256": _digest(root)},
    }), encoding="utf-8")



def _disque_insuffisant(monkeypatch):
    """Fait croire a 1 Ko de libre : la place manque, comme sur la machine reelle."""
    import shutil
    Usage = collections.namedtuple("Usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: Usage(10**12, 10**12, 1024))


def test_sans_place_on_bascule_en_SCEAU_SEUL_au_lieu_de_refuser(tmp_path, monkeypatch, capsys):
    """LE cul-de-sac repare (20/11/2026).

    Extraire le corpus reel reclame 2,31 To quand la machine en offre 705 Go. Refuser
    laissait 1 792 577 shards INVISIBLES au labo, sans qu aucune action de l operateur ne
    puisse y changer quoi que ce soit. On bascule desormais en sceau seul : toutes les
    preuves sont conservees, seul le JSONL n est pas ecrit -- le pont le relit en flux.
    """
    fixture(tmp_path)
    _disque_insuffisant(monkeypatch)

    rapport = _expand(tmp_path)
    publie = json.loads((tmp_path / "UNPACK_REPORT.json").read_text(encoding="utf-8"))

    assert rapport["status"] == "SAFE_SEAL_CERTIFICATION_COMPLETE"
    assert rapport["mode"] == "SEAL_ONLY"
    assert rapport["physical_jsonl_available"] is False
    assert rapport["streamable_gzip_available"] is True
    assert publie == rapport
    from tools.sync_complete_clone import _unpack_report_contract
    contrat = _unpack_report_contract(publie)
    assert contrat["unpack_certified"] is True
    assert contrat["unpack_complete"] is False
    assert contrat["unpack_unpacked_shards"] == 0
    assert contrat["unpack_scope_shards"] == 1
    assert contrat["unpack_streamable_shards"] == 1
    assert "ALINA_UNPACK_SEAL_ONLY_FALLBACK" in capsys.readouterr().err


def test_la_bascule_ecrit_le_sceau_mais_PAS_le_jsonl(tmp_path, monkeypatch):
    fixture(tmp_path)
    _disque_insuffisant(monkeypatch)
    _expand(tmp_path)
    dossier = tmp_path / "usable" / "unpacked" / "release-one"
    assert (dossier / "safe.jsonl.alina.json").is_file(), "le sceau doit exister"
    assert not (dossier / "safe.jsonl").exists(), "le JSONL ne doit PAS etre ecrit"


def test_le_sceau_de_la_bascule_porte_les_MEMES_preuves(tmp_path, monkeypatch, tmp_path_factory):
    """Le sceau doit etre identique a celui du mode complet : sinon la preuve differe."""
    complet = tmp_path_factory.mktemp("complet")
    fixture(complet)
    _expand(complet)
    ref = json.loads((complet / "usable" / "unpacked" / "release-one"
                      / "safe.jsonl.alina.json").read_text(encoding="utf-8"))

    fixture(tmp_path)
    _disque_insuffisant(monkeypatch)
    _expand(tmp_path)
    sceau = json.loads((tmp_path / "usable" / "unpacked" / "release-one"
                        / "safe.jsonl.alina.json").read_text(encoding="utf-8"))

    assert sceau == ref, "le sceau du mode sceau seul doit etre identique au mode complet"


def test_la_reprise_en_sceau_seul_ne_met_PAS_le_sceau_en_quarantaine(tmp_path, monkeypatch):
    """Un sceau sans son JSONL est NORMAL ici ; le code l aurait mis en quarantaine."""
    fixture(tmp_path)
    _disque_insuffisant(monkeypatch)
    _expand(tmp_path)
    rapport = _expand(tmp_path)   # second passage : il doit REUTILISER
    assert rapport["status"] == "SAFE_SEAL_CERTIFICATION_COMPLETE"
    quarantaine = tmp_path / "quarantine"
    orphelins = [f for f in quarantaine.rglob("*") if f.is_file()] if quarantaine.exists() else []
    assert not orphelins, f"le sceau a ete mis en quarantaine : {orphelins}"
    assert rapport["reused_verified"] >= 1, "le second passage doit REUTILISER le sceau"
    assert rapport["physical_jsonl_available"] is False
    assert rapport["quarantined_unsealed_outputs"] == 0
    assert rapport["certified_shards"] >= 1

def _expand(root, *, catalog_sha256=None):
    return expand_safe_corpus(
        root,
        catalog_sha256=catalog_sha256 if catalog_sha256 is not None else _digest(root),
        catalog_path=root / "catalog" / "DATA_INDEX.json",
    )


def test_planning_progress_is_truthful_and_regular(tmp_path, capsys):
    entries = []
    for number in range(1, 4):
        source = tmp_path / "usable" / "shards" / f"release-{number}" / f"safe-{number}.jsonl.gz"
        source.parent.mkdir(parents=True)
        canonical_windows_io_path(source).write_bytes(
            gzip.compress(f'{{"row":{number}}}\n'.encode(), mtime=0)
        )
        entries.append((source, f"safe-{number}"))
    _bind_catalog_entries(tmp_path, entries, family="copy_vault_fills")

    report = _expand(tmp_path)

    output = capsys.readouterr().err
    assert report["status"] == "SAFE_UNPACK_COMPLETE"
    assert "ALINA_UNPACK_PLANNING verified=0/3 next=1" in output
    assert "ALINA_UNPACK_PLANNING verified=1/3 next=2" in output
    assert "ALINA_UNPACK_PLANNED verified=3/3" in output
    assert "eta_est_s=" in output


def test_unpacked_safe_is_verified_and_resumable(tmp_path):
    fixture(tmp_path)
    report = _expand(tmp_path)
    published = json.loads((tmp_path / "UNPACK_REPORT.json").read_text(encoding="utf-8"))
    target = tmp_path / "usable" / "unpacked" / "release-one" / "safe.jsonl"
    assert report["status"] == "SAFE_UNPACK_COMPLETE"
    assert published == report
    assert report["restore_report_sha256"] == hashlib.sha256(
        (tmp_path / "RESTORE_REPORT.json").read_bytes()
    ).hexdigest()
    from tools.sync_complete_clone import _unpack_report_contract
    contract = _unpack_report_contract(published)
    assert contract["unpack_certified"] is True
    assert contract["unpack_complete"] is True
    assert target.read_bytes() == b'{"px":100}\n'
    assert _expand(tmp_path)["reused_verified"] == 1
    seal = json.loads(target.with_suffix(".jsonl.alina.json").read_text())
    assert seal["jsonl_sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()


def test_copy_vault_only_unpack_ignores_and_preserves_other_safe_families(tmp_path):
    selected = tmp_path / "usable" / "shards" / "cv-release" / "cv.jsonl.gz"
    unrelated = tmp_path / "usable" / "shards" / "other-release" / "trades.jsonl.gz"
    selected.parent.mkdir(parents=True)
    unrelated.parent.mkdir(parents=True)
    selected.write_bytes(gzip.compress(b'{"copy_vault":true}\n', mtime=0))
    unrelated.write_bytes(gzip.compress(b'{"other":true}\n', mtime=0))
    rows = []
    for dataset_id, family, source in (
        ("cv", "copy_vault_fills", selected),
        ("other", "trades", unrelated),
    ):
        rows.append({
            "dataset_id": dataset_id,
            "family": family,
            "release_tag": source.parent.name,
            "release_asset": source.name,
            "quality_status": "SAFE",
            "replay_compatible": True,
            "sha256": hashlib.sha256(canonical_windows_io_path(source).read_bytes()).hexdigest(),
            "bytes": canonical_windows_io_path(source).stat().st_size,
        })
    index = tmp_path / "catalog" / "DATA_INDEX.json"
    index.parent.mkdir(parents=True)
    canonical_windows_io_path(index).write_text(
        json.dumps({"schema": "alina.data_index.v2", "shards": rows}),
        encoding="utf-8",
    )
    digest = _digest(tmp_path)
    canonical_windows_io_path(tmp_path / "RESTORE_REPORT.json").write_text(json.dumps({
        "status": "REPLAY_READY_COMPLETE",
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "selection_scope": "COPY_VAULT_ONLY",
        "selection_families": ["copy_vault_fills"],
        "classification": {"materialization_complete": True, "usable_shards": 1},
        "catalog_verification": {
            "source_index_sha256": digest,
            "selection_scope": "COPY_VAULT_ONLY",
            "selection_families": ["copy_vault_fills"],
        },
    }), encoding="utf-8")

    report = _expand(tmp_path)

    assert report["status"] == "SAFE_UNPACK_COMPLETE"
    assert report["selection_scope"] == "COPY_VAULT_ONLY"
    assert report["selection_families"] == ["copy_vault_fills"]
    assert report["certified_shards"] == 1
    assert report["unpack_scope_shards"] == 1
    assert report["unpacked_shards"] == 1
    assert report["streamable_shards"] == 1
    assert (tmp_path / "usable" / "unpacked" / "cv-release" / "cv.jsonl").is_file()
    assert not (tmp_path / "usable" / "unpacked" / "other-release" / "trades.jsonl").exists()
    assert unrelated.is_file()


def test_full_jsonl_reports_copy_vault_subset_without_claiming_all_safe_was_unpacked(tmp_path):
    entries = []
    for dataset_id, family in (
        ("cv-fill", "copy_vault_fills"),
        ("cv-l2", "copy_vault_l2"),
        ("context-trades", "trades"),
    ):
        source = tmp_path / "usable" / "shards" / "release-mixed" / f"{dataset_id}.jsonl.gz"
        source.parent.mkdir(parents=True, exist_ok=True)
        canonical_windows_io_path(source).write_bytes(
            gzip.compress((json.dumps({"id": dataset_id}) + "\n").encode(), mtime=0)
        )
        entries.append((source, dataset_id, family))

    index = tmp_path / "catalog" / "DATA_INDEX.json"
    index.parent.mkdir(parents=True)
    rows = [{
        "dataset_id": dataset_id,
        "family": family,
        "release_tag": source.parent.name,
        "release_asset": source.name,
        "quality_status": "SAFE",
        "replay_compatible": True,
        "sha256": hashlib.sha256(canonical_windows_io_path(source).read_bytes()).hexdigest(),
        "bytes": canonical_windows_io_path(source).stat().st_size,
    } for source, dataset_id, family in entries]
    canonical_windows_io_path(index).write_text(json.dumps({"schema": "alina.data_index.v2", "shards": rows}))
    canonical_windows_io_path(tmp_path / "RESTORE_REPORT.json").write_text(json.dumps({
        "status": "REPLAY_READY_COMPLETE",
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "classification": {"materialization_complete": True, "usable_shards": 3},
        "catalog_verification": {"source_index_sha256": _digest(tmp_path)},
    }))

    report = _expand(tmp_path)
    from tools.sync_complete_clone import _unpack_report_contract

    contract = _unpack_report_contract(report)
    assert report["status"] == "SAFE_UNPACK_COMPLETE"
    assert report["selection_scope"] == "ALL_SAFE_REPLAYABLE"
    assert report["unpack_scope"] == "COPY_VAULT_ONLY"
    assert report["certified_shards"] == 3
    assert report["unpack_scope_shards"] == 2
    assert report["unpacked_shards"] == 2
    assert report["streamable_shards"] == 2
    assert contract["unpack_certified"] is True
    assert contract["unpack_scope_complete"] is True
    assert contract["unpack_complete"] is False


def test_unpack_binds_report_to_exact_restore_receipt_bytes(tmp_path):
    fixture(tmp_path)
    report = _expand(tmp_path)
    assert report["restore_report_sha256"] == hashlib.sha256(
        (tmp_path / "RESTORE_REPORT.json").read_bytes()
    ).hexdigest()


def test_unpack_fails_if_restore_receipt_changes_during_extraction(tmp_path, monkeypatch):
    fixture(tmp_path)
    original_hash = unpack_module._hash
    restore = tmp_path / "RESTORE_REPORT.json"

    def mutate_restore_at_final_check(path):
        if Path(path).name == "RESTORE_REPORT.json":
            restore.write_bytes(restore.read_bytes() + b" ")
        return original_hash(path)

    monkeypatch.setattr(unpack_module, "_hash", mutate_restore_at_final_check)
    with pytest.raises(SafeUnpackError, match="RESTORE_REPORT changed during"):
        _expand(tmp_path)
    report = json.loads((tmp_path / "UNPACK_REPORT.json").read_text())
    assert report["status"] == "UNPACK_IN_PROGRESS_NOT_CERTIFIED"


def test_tampered_unpacked_shard_fails_closed(tmp_path):
    fixture(tmp_path)
    with pytest.raises(SafeUnpackError, match="not certified"):
        _expand(tmp_path, catalog_sha256="b" * 64)
    _expand(tmp_path)
    target = tmp_path / "usable" / "unpacked" / "release-one" / "safe.jsonl"
    target.write_text("corrupt\n", encoding="utf-8")
    with pytest.raises(SafeUnpackError, match="changed"):
        _expand(tmp_path)
    assert json.loads((tmp_path / "UNPACK_REPORT.json").read_text())["status"] != "SAFE_UNPACK_COMPLETE"


def test_bad_gzip_does_not_produce_complete_report(tmp_path):
    fixture(tmp_path)
    path = tmp_path / "usable" / "shards" / "release-one" / "safe.jsonl.gz"
    damaged = bytearray(path.read_bytes())
    damaged[-8] ^= 17
    path.write_bytes(damaged)
    with pytest.raises((SafeUnpackError, gzip.BadGzipFile, OSError)):
        _expand(tmp_path)
    assert json.loads((tmp_path / "UNPACK_REPORT.json").read_text())["status"] != "SAFE_UNPACK_COMPLETE"


def test_unpack_flag_requires_explicit_safe_download():
    from tools.sync_complete_clone import main
    assert main(["--unpack-safe"]) == 2


def test_unselected_prior_jsonl_is_quarantined_not_mixed_or_deleted(tmp_path):
    fixture(tmp_path)
    _expand(tmp_path)
    old = tmp_path / "usable" / "unpacked" / "release-one" / "safe.jsonl"
    source = tmp_path / "usable" / "shards" / "release-one" / "safe.jsonl.gz"
    source.unlink()
    new = source.parent / "new.jsonl.gz"
    new.write_bytes(gzip.compress(b'{"px":200}\n', mtime=0))
    _bind_catalog(tmp_path, new, "new")
    outcome = _expand(tmp_path)
    assert outcome["quarantined_stale_outputs"] == 1
    assert not old.exists()
    assert list((tmp_path / "quarantine" / "stale_unpacked").rglob("*.stale"))
    assert (tmp_path / "usable" / "unpacked" / "release-one" / "new.jsonl").is_file()


def test_valid_gzip_with_invalid_jsonl_is_rejected(tmp_path):
    fixture(tmp_path)
    path = tmp_path / "usable" / "shards" / "release-one" / "safe.jsonl.gz"
    path.write_bytes(gzip.compress(b"this-is-not-json\n", mtime=0))
    _bind_catalog(tmp_path, path, "safe")
    with pytest.raises(SafeUnpackError, match="invalid JSONL"):
        _expand(tmp_path)
    assert json.loads((tmp_path / "UNPACK_REPORT.json").read_text())["status"] != "SAFE_UNPACK_COMPLETE"
    assert not (tmp_path / "usable" / "unpacked" / "release-one" / "safe.jsonl").exists()


def test_oversized_jsonl_record_is_bounded_before_reading(tmp_path, monkeypatch):
    fixture(tmp_path)
    monkeypatch.setattr(unpack_module, "MAX_JSONL_RECORD_BYTES", 8)

    with pytest.raises(SafeUnpackError, match="oversized JSONL record"):
        _expand(tmp_path)

    target = tmp_path / "usable" / "unpacked" / "release-one" / "safe.jsonl"
    assert not target.exists()
    assert not target.with_suffix(".jsonl.alina.json").exists()



def test_interrupted_unsealed_jsonl_quarantined_and_reconstructed(tmp_path):
    fixture(tmp_path)
    target = tmp_path / "usable" / "unpacked" / "release-one" / "safe.jsonl"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"partial crash output")
    result = _expand(tmp_path)
    assert result["status"] == "SAFE_UNPACK_COMPLETE"
    assert result["quarantined_unsealed_outputs"] == 1
    assert target.read_bytes() == b'{"px":100}\n'
    assert list((tmp_path / "quarantine" / "unsealed_unpacked").rglob("*.unsealed"))


def test_modified_but_valid_gzip_must_not_be_accepted_as_certified_safe(tmp_path):
    fixture(tmp_path)
    source = tmp_path / "usable" / "shards" / "release-one" / "safe.jsonl.gz"
    source.write_bytes(gzip.compress(b'{"px":999}\n', mtime=0))
    with pytest.raises(SafeUnpackError, match="SHA-256 changed"):
        _expand(tmp_path)
    assert json.loads((tmp_path / "UNPACK_REPORT.json").read_text())["status"] != "SAFE_UNPACK_COMPLETE"


def test_old_success_report_is_invalidated_on_missing_restore_certificate(tmp_path):
    fixture(tmp_path)
    _expand(tmp_path)
    certificate = tmp_path / "RESTORE_REPORT.json"
    certificate.unlink()
    with pytest.raises(SafeUnpackError, match="missing verified"):
        _expand(tmp_path)
    report = json.loads((tmp_path / "UNPACK_REPORT.json").read_text())
    assert report["status"] == "UNPACK_IN_PROGRESS_NOT_CERTIFIED"



def test_long_release_paths_are_normalized_before_unpack_io(tmp_path, monkeypatch):
    root = tmp_path / "copy-vault"
    release_tag = "r" * 180
    dataset_id = "d" * 180
    source = root / "usable" / "shards" / release_tag / f"{dataset_id}.jsonl.gz"
    canonical_windows_io_path(source).parent.mkdir(parents=True, exist_ok=True)
    canonical_windows_io_path(source).write_bytes(gzip.compress(b'{"px":123}\n', mtime=0))
    _bind_catalog(root, source, dataset_id)
    assert len(str(source)) > 260

    normalized = []
    original = unpack_module._windows_io_path

    def recording_normalizer(path):
        normalized.append(str(path))
        return original(path)

    monkeypatch.setattr(unpack_module, "_windows_io_path", recording_normalizer)
    report = _expand(root)

    target = root / "usable" / "unpacked" / release_tag / f"{dataset_id}.jsonl"
    assert report["status"] == "SAFE_UNPACK_COMPLETE"
    assert canonical_windows_io_path(target).read_bytes() == b'{"px":123}\n'
    assert any(Path(path).resolve() == root.resolve() for path in normalized)


def _corpus_complet_deux_familles(tmp_path):
    """Restauration TOUTES familles (ALL_SAFE_REPLAYABLE) : un shard CopyVault et un shard d'une autre famille."""
    cv = tmp_path / "usable" / "shards" / "cv-release" / "cv.jsonl.gz"
    autre = tmp_path / "usable" / "shards" / "other-release" / "other.jsonl.gz"
    for p, contenu in ((cv, b'{"copy_vault":true}\n'), (autre, b'{"other":true}\n')):
        p.parent.mkdir(parents=True)
        p.write_bytes(gzip.compress(contenu, mtime=0))
    rows = [{"dataset_id": i, "family": f, "release_tag": s.parent.name, "release_asset": s.name,
             "quality_status": "SAFE", "replay_compatible": True,
             "sha256": hashlib.sha256(s.read_bytes()).hexdigest(), "bytes": s.stat().st_size}
            for i, f, s in (("cv", "copy_vault_fills", cv), ("other", "trades", autre))]
    index = tmp_path / "catalog" / "DATA_INDEX.json"
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps({"schema": "alina.data_index.v2", "shards": rows}), encoding="utf-8")
    (tmp_path / "RESTORE_REPORT.json").write_text(json.dumps({
        "status": "REPLAY_READY_COMPLETE", "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "classification": {"materialization_complete": True, "usable_shards": 2},
        "catalog_verification": {"source_index_sha256": _digest(tmp_path), "selection_scope": "ALL_SAFE_REPLAYABLE"},
    }), encoding="utf-8")
    return cv, autre


def test_corpus_complet_ne_deballe_que_les_familles_actives(tmp_path, monkeypatch):
    """23/11/2026 : deballer les 1,77 M de shards hors CopyVault coutait des heures pour rien."""
    monkeypatch.delenv("ALINA_DEBALLER_TOUTES_FAMILLES", raising=False)
    _cv, autre = _corpus_complet_deux_familles(tmp_path)
    report = _expand(tmp_path)
    assert report["status"] == "SAFE_UNPACK_COMPLETE"
    assert report["certified_shards"] == 2 and report["unpacked_shards"] == 1
    assert report["unpack_scope"] == "COPY_VAULT_ONLY" and report["selection_scope"] == "ALL_SAFE_REPLAYABLE"
    assert (tmp_path / "usable" / "unpacked" / "cv-release" / "cv.jsonl").is_file()
    assert not (tmp_path / "usable" / "unpacked" / "other-release").exists()
    assert autre.is_file()                                     # rien n'est deplace ni supprime


def test_toutes_familles_sur_demande_explicite(tmp_path, monkeypatch):
    monkeypatch.setenv("ALINA_DEBALLER_TOUTES_FAMILLES", "1")
    _corpus_complet_deux_familles(tmp_path)
    report = _expand(tmp_path)
    assert report["unpack_scope"] == "ALL_SAFE_REPLAYABLE" and report["unpacked_shards"] == 2
    assert (tmp_path / "usable" / "unpacked" / "other-release" / "other.jsonl").is_file()
