import hashlib
import importlib.util
import json
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "probe_signal_open_add_dot",
    Path(__file__).resolve().parents[1] / "tools" / "probe_signal_open_add_dot.py",
)
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)
START = 1_798_000_000_000 // probe.DAY * probe.DAY


def row(action, coin="ATOM", ts=START + 1):
    return {"action": "ADD", "member_events": [{"action": action}],
            "coin": coin, "signal_ts_ms": ts}


def tape(path, rows, *, first=START, last=START + probe.DAY - 1):
    path.mkdir()
    data = b"".join(json.dumps(r).encode() + b"\n" for r in rows)
    (path / "metaordres.jsonl").write_bytes(data)
    books = b"{}\n"
    (path / "carnets.jsonl").write_bytes(books)
    source = json.dumps({"schema": "hypersmart.tranche_telechargee.v2",
                         "tranche": [first, last]}).encode()
    (path / "PROVENANCE_TELECHARGEMENTS.json").write_bytes(source)
    (path / "MANIFESTE.json").write_text(json.dumps({
        "tranche_debut_ms": first, "tranche_fin_ms": last,
        "metaordres": len(rows), "lignes_carnets": 1,
        "sha256_metaordres": hashlib.sha256(data).hexdigest(),
        "sha256_carnets": hashlib.sha256(books).hexdigest(),
        "source_du_corpus": "TELECHARGEMENTS",
        "sha256_provenance_telechargements": hashlib.sha256(source).hexdigest(),
    }))
    return path


def test_common_market_same_day_and_first_fill(tmp_path):
    p = tape(tmp_path / "p", [row("OPEN"), row("ADD"), row("CLOSE")])
    result = probe.inspect([p])
    assert result["precontrole_ok"] and not result["pnl_calcule"]
    assert list(result["marches_communs_par_jour_utc"].values()) == [
        {"ATOM": {"OPEN": 1, "ADD": 1}}
    ]
    assert result["refus"] == {"autre_geste": 1}


def test_add_only_or_disjoint_market(tmp_path):
    p = tape(tmp_path / "p", [row("ADD")])
    q = tape(tmp_path / "q", [row("ADD"), row("OPEN", "ETH")])
    for part in (p, q):
        result = probe.inspect([part])
        assert not result["precontrole_ok"]
        assert result["refus"]["aucun_marche_commun"] == 1


def test_different_days_do_not_match(tmp_path):
    p = tape(tmp_path / "p", [row("ADD")])
    next_day = START + probe.DAY
    q = tape(tmp_path / "q", [row("OPEN", ts=next_day + 1)],
             first=next_day, last=next_day + probe.DAY - 1)
    assert probe.inspect([p, q])["refus"]["aucun_marche_commun"] == 2


def test_invalid_timestamp_or_outside(tmp_path):
    p = tape(tmp_path / "p", [row("ADD"), row("OPEN", ts=True),
                              row("OPEN", ts=START + probe.DAY)])
    result = probe.inspect([p])
    assert not result["precontrole_ok"]
    assert result["refus"]["ligne_invalide"] == result["refus"]["hors_tranche"] == 1


def test_gapped_day_and_corrupt_tape(tmp_path):
    p = tape(tmp_path / "p", [row("ADD"), row("OPEN")], last=START + 4)
    assert "journee_incomplete" in probe.inspect([p])["refus"]
    with (p / "metaordres.jsonl").open("ab") as stream:
        stream.write(b"{}\n")
    assert "ruban_non_conforme" in probe.inspect([p])["refus"]

def test_book_integrity_success(tmp_path):
    p = tape(tmp_path / "p", [row("OPEN"), row("ADD")])
    result = probe.inspect([p])
    assert result["precontrole_ok"] and result["carnets_verifies"]
    assert not result["pnl_calcule"]


def test_rejects_book_hash_mismatch(tmp_path):
    p = tape(tmp_path / "p", [row("OPEN"), row("ADD")])
    (p / "carnets.jsonl").write_bytes(b"[]\n")
    result = probe.inspect([p])
    assert not result["precontrole_ok"] and not result["carnets_verifies"]
    assert result["refus"]["carnets_non_conformes"] == 1


def test_rejects_book_row_count_mismatch(tmp_path):
    p = tape(tmp_path / "p", [row("OPEN"), row("ADD")])
    m = p / "MANIFESTE.json"
    manifest = json.loads(m.read_bytes())
    manifest["lignes_carnets"] = 2
    m.write_text(json.dumps(manifest))
    result = probe.inspect([p])
    assert not result["precontrole_ok"] and not result["carnets_verifies"]
    assert result["refus"]["carnets_non_conformes"] == 1


def test_rejects_missing_book_hash(tmp_path):
    p = tape(tmp_path / "p", [row("OPEN"), row("ADD")])
    m = p / "MANIFESTE.json"
    manifest = json.loads(m.read_bytes())
    del manifest["sha256_carnets"]
    m.write_text(json.dumps(manifest))
    result = probe.inspect([p])
    assert not result["precontrole_ok"] and not result["carnets_verifies"]
    assert result["refus"]["carnets_non_conformes"] == 1

def test_refuse_absent_provenance(tmp_path):
    p = tape(tmp_path / "p", [row("OPEN"), row("ADD")])
    (p / "PROVENANCE_TELECHARGEMENTS.json").unlink()
    result = probe.inspect([p])
    assert not result["precontrole_ok"]
    assert result["refus"]["provenance_non_conforme"] == 1


def test_refuse_changed_provenance(tmp_path):
    p = tape(tmp_path / "p", [row("OPEN"), row("ADD")])
    with (p / "PROVENANCE_TELECHARGEMENTS.json").open("ab") as stream:
        stream.write(b" ")
    result = probe.inspect([p])
    assert not result["precontrole_ok"]
    assert result["refus"]["provenance_non_conforme"] == 1


def test_refuse_valid_hash_on_wrong_interval(tmp_path):
    p = tape(tmp_path / "p", [row("OPEN"), row("ADD")])
    rel = p / "PROVENANCE_TELECHARGEMENTS.json"
    rec = json.loads(rel.read_bytes())
    rec["tranche"][0] += 1
    data = json.dumps(rec).encode()
    rel.write_bytes(data)
    mf = p / "MANIFESTE.json"
    m = json.loads(mf.read_bytes())
    m["sha256_provenance_telechargements"] = hashlib.sha256(data).hexdigest()
    mf.write_text(json.dumps(m))
    result = probe.inspect([p])
    assert not result["precontrole_ok"]
    assert result["refus"]["provenance_non_conforme"] == 1
