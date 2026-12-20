"""VÃ©rifie sur un coffre temporaire qu'un SHA ancien ne valide pas un fichier modifiÃ©."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.backtesting import coffre_tranches as tranches  # noqa: E402


def verifier(module=tranches) -> dict:
    with tempfile.TemporaryDirectory(prefix="alina-sha-test-") as dossier:
        racine = Path(dossier)
        rel = "runtime/coffre_certifie/local/shards/funding_history/p.jsonl"
        chemin = racine / rel
        chemin.parent.mkdir(parents=True)
        original = b'{"coin":"BTC","ts_ms":3600000,"funding":0.0001,"interval":"1h"}\n'
        modifie = original.replace(b"0001", b"0009")
        chemin.write_bytes(original)
        stat = chemin.stat()
        shard = {"shard": rel, "famille": "funding_history", "octets": len(original),
                 "sha256": hashlib.sha256(original).hexdigest()}
        premiere = list(module.flux(racine, [shard], famille="funding_history", verifier_sha=True))
        if not premiere:
            return {"status": "INCONCLUSIVE", "reason": "initial_read_empty"}
        chemin.write_bytes(modifie)
        os.utime(chemin, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        if chemin.stat().st_mtime_ns != stat.st_mtime_ns:
            return {"status": "INCONCLUSIVE", "reason": "mtime_not_preserved"}
        compteurs = {}
        try:
            seconde = list(module.flux(racine, [shard], famille="funding_history",
                                       verifier_sha=True, compteurs=compteurs))
        except module.TrancheInvalide:
            motifs = [r.get("motif") for r in compteurs.get("shards_refuses", [])]
            return {"status": "PASS" if "SHA_DIVERGENT" in motifs else "INCONCLUSIVE",
                    "motifs": motifs}
        return {"status": "FAIL", "reason": "modified_bytes_accepted",
                "modified_rows": seconde, "disk_sha_matches": False}


def verifier_releve(module=tranches, *, verifier_sha=True) -> dict:
    """Un relevé de filtrage doit appartenir aux octets de la génération courante."""
    with tempfile.TemporaryDirectory(prefix="alina-releve-test-") as dossier:
        racine = Path(dossier)
        rel = "runtime/coffre_certifie/local/shards/funding_history/p.jsonl"
        chemin = racine / rel
        chemin.parent.mkdir(parents=True)
        original = b'{"coin":"BTC","ts_ms":3600000,"funding":0.0001,"interval":"1h"}\n'
        modifie = original.replace(b"BTC", b"ETH")
        chemin.write_bytes(original)
        stat = chemin.stat()
        shard = {"shard": rel, "famille": "funding_history",
                 "sha256": hashlib.sha256(original).hexdigest()}
        premiere = list(module.flux(racine, [shard], famille="funding_history", coins=["BTC"],
                                    verifier_sha=verifier_sha))
        if not premiere:
            return {"status": "INCONCLUSIVE", "reason": "initial_read_empty"}
        chemin.write_bytes(modifie)
        os.utime(chemin, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        if chemin.stat().st_mtime_ns != stat.st_mtime_ns:
            return {"status": "INCONCLUSIVE", "reason": "mtime_not_preserved"}
        shard["sha256"] = hashlib.sha256(modifie).hexdigest()
        # Simuler aussi l'éviction normale du cache des SHA.
        getattr(module, "_CACHE_SHA", {}).clear()
        seconde = list(module.flux(racine, [shard], famille="funding_history", coins=["BTC"],
                                   verifier_sha=verifier_sha))
        return {"status": "PASS" if not seconde else "FAIL", "rows_for_wrong_coin": seconde}


if __name__ == "__main__":
    resultats = {"sha": verifier(), "releve": verifier_releve(),
                 "releve_sans_sha": verifier_releve(verifier_sha=False)}
    print(json.dumps(resultats, ensure_ascii=False))
    statuses = {r["status"] for r in resultats.values()}
    raise SystemExit(1 if "FAIL" in statuses else 2 if "INCONCLUSIVE" in statuses else 0)
