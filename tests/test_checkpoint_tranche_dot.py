import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import checkpoint_tranche_dot as checkpoint


def _fixture(root):
    root.mkdir()
    manifest = {"source_du_corpus": "TELECHARGEMENTS", "tranche_debut_ms": 100,
                "tranche_fin_ms": 199}
    files = {"carnets.jsonl": ("sha256_carnets", b"one"),
             "metaordres.jsonl": ("sha256_metaordres", b"two"),
             "PROVENANCE_TELECHARGEMENTS.json": ("sha256_provenance_telechargements", b"three")}
    for name, (field, data) in files.items():
        (root / name).write_bytes(data)
        manifest[field] = hashlib.sha256(data).hexdigest()
    (root / "MANIFESTE.json").write_text(json.dumps(manifest))
    return root


def test_checkpoint_only_certifies_files_not_remote_restore(tmp_path):
    p = _fixture(tmp_path / "t145_100_199")
    r = checkpoint.verify(p)
    assert r["local_ok"] and not r["restauration_github_prouvee"]
    assert len(r["fichiers"]) == 4


def test_checkpoint_corruption_fail_closed(tmp_path):
    p = _fixture(tmp_path / "t145_100_199")
    (p / "carnets.jsonl").write_bytes(b"bad")
    r = checkpoint.verify(p)
    assert not r["local_ok"]
    assert r["refus"] == ["carnets.jsonl: empreinte non conforme"]


def test_checkpoint_missing_file_fail_closed(tmp_path):
    p = _fixture(tmp_path / "t145_100_199")
    (p / "metaordres.jsonl").unlink()
    r = checkpoint.verify(p)
    assert not r["local_ok"]
    assert r["refus"] == ["metaordres.jsonl: absent ou illisible"]
