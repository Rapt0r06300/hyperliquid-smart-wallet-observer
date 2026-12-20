"""Inventorie les candidats asset_ctx locaux sans télécharger ni certifier leur contenu."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.backtesting.coffre_tranches import selectionner  # noqa: E402


def inventorier(index: dict[str, Any], racine: Path, coin: str, instant_ms: int) -> dict[str, Any]:
    """Les métadonnées ne prouvent ni le prix oracle ni l'intégrité physique."""
    if not isinstance(coin, str) or not coin.strip() or type(instant_ms) is not int or instant_ms <= 0:
        raise ValueError("marché ou instant invalide")
    rows = index.get("shards") or index.get("entrees")
    if isinstance(rows, dict):
        rows = list(rows.values())
    if not isinstance(rows, list) or not rows:
        raise ValueError("index de coffre absent ou invalide")
    selection = selectionner(rows, famille="asset_ctx", coins=[coin],
                             debut_ms=instant_ms, fin_ms=instant_ms)
    candidats = []
    for row in selection["retenus"]:
        rel = row.get("shard")
        chemin = None
        if isinstance(rel, str) and rel:
            candidat = racine / rel
            try:
                candidat.resolve().relative_to(racine.resolve())
            except ValueError:
                pass
            else:
                if not candidat.is_symlink() and candidat.is_file():
                    chemin = candidat
        admissible = (row.get("quality_status") == "SAFE" and row.get("asset_verified") is True
                      and row.get("replay_compatible") is True and row.get("validation_allowed") is True)
        candidats.append({
            "shard": rel, "sha256_declare": row.get("sha256"),
            "quality_status": row.get("quality_status") or "UNKNOWN",
            "meta_safe_replay": admissible, "fichier_local": chemin is not None,
            "sha256_physique_verifie": False,
            "coins_explicitement_declares": bool(row.get("coins")),
        })
    return {
        "coin": coin, "instant_ms": instant_ms, "famille": "asset_ctx",
        "candidats": candidats,
        "sans_bornes": len(selection["sans_bornes"]),
        "qualites": dict(Counter(c["quality_status"] for c in candidats)),
        "candidats_meta_safe": sum(c["meta_safe_replay"] for c in candidats),
        "prix_oracle_au_reglement_prouve": False,
        "preuve_economique": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--racine", type=Path, default=RACINE)
    parser.add_argument("--coin", required=True)
    parser.add_argument("--instant-ms", type=int, required=True)
    parser.add_argument("--sortie", type=Path, required=True)
    args = parser.parse_args()
    index = args.racine / "runtime/coffre_certifie/LOCAL_INDEX.json"
    brut = index.read_bytes()
    empreinte = hashlib.sha256(brut).hexdigest()
    rapport = inventorier(json.loads(brut), args.racine, args.coin, args.instant_ms)
    with index.open("rb") as flux:
        if hashlib.file_digest(flux, "sha256").hexdigest() != empreinte:
            raise ValueError("index modifié pendant l'inventaire")
    rapport["index_sha256"] = empreinte
    rapport["outil_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(rapport, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({k: rapport[k] for k in ("qualites", "sans_bornes", "candidats_meta_safe")}))


if __name__ == "__main__":
    main()
