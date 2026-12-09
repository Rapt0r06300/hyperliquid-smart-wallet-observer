r"""VERSER AU COFFRE les exécutions qui n'existent plus que dans le point de reprise du 30/10 (9/12/2026). PAPER.

Le point de reprise d'un ancien constructeur d'épisodes (``runtime/data/copy_vault_episode_stream_checkpoint.json.sqlite3``,
écrit le 30/10/2026 ; l'outil a été retiré depuis) garde 30 069 exécutions RÉELLES récupérées auprès d'Hyperliquid
(REST, 14 vaults, 14 → 28/10). Mesuré le 9/12/2026 : 24 757 d'entre elles (3 vaults, 14 → 27/10) n'avaient AUCUNE
ligne au coffre portant leur numéro de transaction, et leur fichier d'origine a disparu.

« On invente pas on rattrape ! » : chaque exécution est certifiée avec les règles d'aujourd'hui (famille
``fills_backfill``) et son IDENTITÉ est cherchée au coffre ; seules les absentes sont versées, UNE fois, annotées
``verse_depuis_point_de_reprise``, dans un ruban de transit de ``runtime/history`` que l'étape de scellement du
Certificateur dépose au coffre. L'outil ne scelle jamais lui-même ; la base n'est jamais modifiée ; les épisodes
(dérivés des exécutions, recalculables) ne sont pas versés.

    tools\python\python.exe tools\verser_point_de_reprise.py --plan   compte, n'écrit rien
    tools\python\python.exe tools\verser_point_de_reprise.py          verse les seules absentes (le Certificateur scelle)
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sqlite3
import sys
import time
import zlib
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import prouver_scellement as P  # noqa: E402

from hl_observer.datasets import coffre_certifie as C  # noqa: E402
from hl_observer.datasets.flux_compresse import ouvrir_lecture  # noqa: E402

BASE = Path("runtime") / "data" / "copy_vault_episode_stream_checkpoint.json.sqlite3"
FAMILLE, SOURCE, MARQUE = "fills_backfill", "REST_BACKFILL", "verse_depuis_point_de_reprise"
#: Préfixe fixe des rubans de cet outil : « vault_fills » + 10 chiffres, reconnu fills_backfill par le Certificateur.
PREFIXE = f"vault_fills_{zlib.crc32(b'point_de_reprise_20261030'):010d}"


def _identite(rec: dict, now_ms: int) -> bytes | None:
    norm, decision, _raison = C.certifier_record(rec, famille=FAMILLE, source=str(rec.get("source") or SOURCE),
                                                 now_ms=now_ms)
    return None if decision == C.QUARANTAINE else P._emp(C.identite(norm, FAMILLE))


def _en_attente(root: Path, now_ms: int) -> set[bytes]:
    """Identités déjà versées par cet outil dont le ruban attend encore le Certificateur : jamais versées deux fois."""
    vues: set[bytes] = set()
    for chemin in sorted((root / P.HISTOIRE).glob(PREFIXE + "*")):
        if chemin.name.endswith(".part"):
            continue
        with ouvrir_lecture(chemin, "rt", encoding="utf-8") as g:
            for ligne in g:
                cle = _identite(json.loads(ligne), now_ms)
                if cle is not None:
                    vues.add(cle)
    return vues


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        try:  # noqa: SIM105
            flux.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--plan", action="store_true", help="compte, n'écrit rien")
    p.add_argument("--now-ms", type=int, default=0)
    a = p.parse_args(argv)
    root = Path(a.racine).resolve()
    now_ms = a.now_ms or int(time.time() * 1000)
    base = root / BASE
    if not base.exists():
        print("  aucun point de reprise : rien à verser", flush=True)
        return 0
    cx = sqlite3.connect(f"file:{base.as_posix()}?mode=ro", uri=True)      # lecture seule : la base ne change jamais
    try:
        recs = [json.loads(x) for (x,) in cx.execute("SELECT payload FROM fill_rows ORDER BY seq")]
    finally:
        cx.close()
    bilan: Counter = Counter(lues=len(recs))
    lignes: list[tuple[int, bytes, dict]] = []
    for rec in recs:
        cle = _identite(rec, now_ms)
        if cle is None:
            bilan["refusees_par_le_certificateur"] += 1
        else:
            lignes.append((int(rec["ts_ms"]), cle, rec))
    connues: set[bytes] = set()
    if lignes:
        coffre = P.Coffre(root)
        for s in coffre.shards(FAMILLE, min(t for t, _, _ in lignes), max(t for t, _, _ in lignes)):
            connues |= coffre.empreintes(s, FAMILLE)
    attente = _en_attente(root, now_ms)
    absentes: list[dict] = []
    vues: set[bytes] = set()
    for _t, cle, rec in lignes:
        if cle in connues:
            bilan["deja_au_coffre"] += 1
        elif cle in attente:
            bilan["deja_versees_en_attente_du_certificateur"] += 1
        elif cle in vues:
            bilan["doublons_dans_la_base"] += 1
        else:
            vues.add(cle)
            absentes.append(rec)
    bilan["absentes"] = len(absentes)
    if absentes and not a.plan:
        from reparer_quarantaine import annoter  # même règle : jamais toucher un checksum

        nom = f"{PREFIXE}{int(time.time() * 1000) % 10**13:013d}.jsonl.gz"  # zstd-ok: fragment gzip, converti ensuite
        detecte = C.detecter_famille(nom)
        if detecte is None or detecte[0] != FAMILLE:
            print(f"  [REFUS] le ruban {nom} ne serait pas reconnu ({detecte}) : rien n'est versé", flush=True)
            return 2
        part = root / P.HISTOIRE / (nom + ".part")
        part.parent.mkdir(parents=True, exist_ok=True)
        try:
            with gzip.open(part, "wt", encoding="utf-8", newline="\n") as g:  # zstd-ok: ruban de transit gzip
                for rec in absentes:
                    g.write(json.dumps(annoter(rec, MARQUE, {"base": BASE.as_posix(),
                                                             "outil": "tools/verser_point_de_reprise.py"}),
                                       ensure_ascii=False, separators=(",", ":")) + "\n")
            os.replace(part, root / P.HISTOIRE / nom)
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        print(f"  {len(absentes):,} exécution(s) absente(s) du coffre versée(s) dans runtime/history/{nom} : "
              "déposées au coffre par l'étape de scellement du Certificateur", flush=True)
    for cle_bilan, valeur in sorted(bilan.items()):
        print(f"  {cle_bilan:<45} {valeur:>10,}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
