r"""Index des tables de decisions du moteur de decouverte (Labo 47, 30/11/2026).

POURQUOI. Treize etudes prennent « la table la plus recente » en triant ``table_*.parquet`` par date de fichier, puis
l'ouvrent en entier pour savoir ce qu'elle contient. L'index le dit sans l'ouvrir : lignes, colonnes, jours couverts,
taille, version des sources, et si le recu du moteur est present. Il ne lit que les METADONNEES parquet (quelques
Ko par table) : aucune ligne n'est chargee. Lecture seule sur les tables ; ecrit seulement l'index.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
CACHE = Path("runtime/research_lab/data/decouverte_cache")
INDEX = "TABLES_MOTEUR_INDEX.json"


def _jours(meta: Any, colonne: str = "jour") -> tuple[int | None, int | None]:
    """Min et max d'une colonne entiere depuis les statistiques des groupes de lignes (sans lire les donnees)."""
    try:
        i = meta.schema.to_arrow_schema().get_field_index(colonne)
    except Exception:  # noqa: BLE001
        return None, None
    if i < 0:
        return None, None
    bas, haut = None, None
    for g in range(meta.num_row_groups):
        st = meta.row_group(g).column(i).statistics
        if st is None or not st.has_min_max:
            return None, None                      # une statistique manque : on ne devine pas
        bas = st.min if bas is None else min(bas, st.min)
        haut = st.max if haut is None else max(haut, st.max)
    return (int(bas) if bas is not None else None), (int(haut) if haut is not None else None)


def decrire(chemin: Path) -> dict[str, Any]:
    import pyarrow.parquet as pq

    st = chemin.stat()
    ligne: dict[str, Any] = {"fichier": chemin.name, "cle": chemin.stem.removeprefix("table_"), "octets": st.st_size,
                             "modifie_ms": int(st.st_mtime * 1000)}
    try:
        meta = pq.ParquetFile(chemin).metadata
    except Exception as erreur:  # noqa: BLE001 -- une table illisible est signalee, jamais ignoree en silence
        ligne["illisible"] = type(erreur).__name__
        return ligne
    ligne["lignes"] = int(meta.num_rows)
    ligne["colonnes"] = list(meta.schema.to_arrow_schema().names)
    ligne["jour_min"], ligne["jour_max"] = _jours(meta)
    recu = chemin.with_suffix(".json")
    ligne["recu"] = recu.is_file()
    if recu.is_file():
        try:
            extra = json.loads(recu.read_text(encoding="utf-8")).get("extra") or {}
            for k in ("sources", "juge_version", "schema"):
                if k in extra:
                    ligne[k] = extra[k]
        except (OSError, ValueError, AttributeError):
            ligne["recu"] = "illisible"
    return ligne


def indexer(root: Path = RACINE, *, ecrire: bool = True) -> dict[str, Any]:
    dossier = root / CACHE
    tables = sorted(dossier.glob("table_*.parquet"), key=lambda p: p.stat().st_mtime) if dossier.is_dir() else []
    lignes = [decrire(p) for p in tables]
    lisibles = [x for x in lignes if "illisible" not in x]
    index = {"schema": "index-tables-moteur.v1", "calcule_ms": int(time.time() * 1000), "dossier": str(CACHE),
             "tables": lignes, "courante": lisibles[-1]["fichier"] if lisibles else None,
             "octets_total": sum(x["octets"] for x in lignes)}
    if ecrire and dossier.is_dir():
        tmp = dossier / f".{INDEX}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, dossier / INDEX)
    return index


def table_courante(root: Path = RACINE) -> Path | None:
    """La table la plus recente LISIBLE selon l'index (recalcule l'index s'il manque)."""
    chemin = root / CACHE / INDEX
    try:
        index = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        index = indexer(root)
    nom = index.get("courante")
    if nom and (root / CACHE / nom).is_file():
        return root / CACHE / nom
    nom = indexer(root).get("courante")
    return (root / CACHE / nom) if nom else None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Index des tables du moteur (metadonnees seulement).")
    p.add_argument("--root", default=str(RACINE))
    a = p.parse_args(argv)
    index = indexer(Path(a.root))
    for t in index["tables"]:
        print(f"{t['fichier'][:40]:40s} {t.get('lignes', '?'):>9} lignes  {t['octets'] / 1e6:8.1f} Mo  "
              f"jours {t.get('jour_min')}..{t.get('jour_max')}  {t.get('illisible', '')}")
    print(f"courante : {index['courante']}  ({len(index['tables'])} tables, {index['octets_total'] / 1e9:.2f} Go)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
