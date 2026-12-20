"""Verify the sealed files of one lab slice without copying or publishing them."""
import argparse
import hashlib
import json
from pathlib import Path

FIELDS = {"carnets.jsonl": "sha256_carnets",
          "metaordres.jsonl": "sha256_metaordres"}


def verify(root):
    root = Path(root)
    report = {"tranche": root.name, "local_ok": False,
              "restauration_github_prouvee": False, "fichiers": {}, "refus": []}
    bad = report["refus"]
    mf = root / "MANIFESTE.json"
    try:
        raw = mf.read_bytes()
        manifest = json.loads(raw)
        start, end = manifest["tranche_debut_ms"], manifest["tranche_fin_ms"]
        scope = manifest["source_du_corpus"]
        if type(start) is not int or type(end) is not int or not 0 < start <= end:
            raise ValueError("intervalle inadmissible")
        if not isinstance(scope, str) or not scope:
            raise ValueError("source inadmissible")
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        bad.append("MANIFESTE.json: absent ou invalide")
        return report
    report["intervalle_ms"] = [start, end]
    fields = dict(FIELDS)
    if scope == "TELECHARGEMENTS":
        fields["PROVENANCE_TELECHARGEMENTS.json"] = "sha256_provenance_telechargements"
    report["fichiers"][mf.name] = {"octets": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    for name, field in fields.items():
        path = root / name
        try:
            digest, n = hashlib.sha256(), 0
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
                    n += len(chunk)
        except OSError:
            bad.append(f"{name}: absent ou illisible")
            continue
        if n == 0 or digest.hexdigest() != manifest.get(field):
            bad.append(f"{name}: empreinte non conforme")
            continue
        report["fichiers"][name] = {"octets": n, "sha256": digest.hexdigest()}
    try:
        if mf.read_bytes() != raw:
            bad.append("MANIFESTE.json: modifie pendant la verification")
    except OSError:
        bad.append("MANIFESTE.json: devenu illisible")
    report["local_ok"] = not bad
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tranche", type=Path)
    result = verify(parser.parse_args().tranche)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["local_ok"] else 2)
