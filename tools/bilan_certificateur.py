"""Bilan de fin de passage du Certificateur (5/12/2026).

Florent : « le certificateur ne dois pas tourner en boucle ! Il doit faire une passe entière avec tous les autres cmd
et s'arrêter proprement quand tout est mis dans le coffre fort ». Le lanceur fait UNE passe puis s'arrête ; ce bilan dit,
juste avant l'arrêt, ce qui est au coffre, ce qui est compressé, ce qui reste à faire et pourquoi. Lecture seule.

Usage : ``bilan_certificateur.py --root <dépôt> --codes "scellement=0 zstd=0 catalogue=0 ..."``
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
INDEX = Path("runtime") / "coffre_certifie" / "LOCAL_INDEX.json"
ZSTD = Path("runtime") / "coffre_certifie" / "ZSTD_DERNIER_PASSAGE.json"
#: étapes dont l'échec rend le passage incomplet (« saute » = non lancée parce qu'une étape d'avant n'a pas réussi)
# 5/12/2026 : le rattrapage et les dérivés vont jusqu'au bout ; s'ils ont été coupés, le passage n'est pas complet.
OBLIGATOIRES = ("rattrapage", "preuves", "scellement", "zstd", "derives", "catalogue")


#: 5/12/2026 (audit de vitesse, « Fais un audit […] beaucoup plus rapide ») : la durée réelle de chaque étape, lue dans
#: le journal du lanceur (un RESULT par étape, horodaté), depuis le DERNIER départ du Certificateur.
JOURNAL_LANCEUR = Path("runtime") / "logs" / "launchers" / "Certificateur Coffre Fort.log"


def durees_des_etapes(root: Path) -> list[tuple[str, float]]:
    """[(étape, secondes)] du passage en cours : écart entre chaque résultat d'étape et le précédent. Lecture seule ;
    journal absent ou illisible : liste vide."""
    import datetime as dt
    import re

    try:
        lignes = (Path(root) / JOURNAL_LANCEUR).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    evenements: list[tuple[dt.datetime, str, str]] = []
    for ligne in lignes:
        champs = dict(re.findall(r'(\w+)="([^"]*)"', ligne))
        try:
            quand = dt.datetime.strptime(champs.get("timestamp_local", "").replace(",", "."), "%d/%m/%Y %H:%M:%S.%f")
        except ValueError:
            continue
        evenements.append((quand, champs.get("event", ""), champs.get("phase", "")))
    departs = [i for i, (_q, ev, phase) in enumerate(evenements) if ev == "START" and phase == "preflight"]
    if not departs:
        return []
    durees: list[tuple[str, float]] = []
    precedent = evenements[departs[-1]][0]
    for quand, ev, phase in evenements[departs[-1] + 1:]:
        if ev == "RESULT":
            durees.append((phase, round((quand - precedent).total_seconds(), 1)))
            precedent = quand
    return durees


def _duree(secondes: float) -> str:
    minutes = int(round(secondes / 60.0))
    return f"{minutes // 60} h {minutes % 60:02d}" if minutes >= 60 else (f"{minutes} min" if minutes else f"{secondes:.0f} s")


def _lire(chemin: Path) -> Any:
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _go(octets: float) -> str:
    return f"{octets / 1e9:.2f}".replace(".", ",") + " Go"


def _index_valide(index: Any) -> bool:
    """An absent, malformed, or partially shaped index cannot prove a completed pass."""
    if not isinstance(index, dict) or not isinstance(index.get("shards"), list):
        return False
    return all(
        isinstance(shard, dict)
        and isinstance(shard.get("shard"), str) and bool(shard["shard"].strip())
        and isinstance(shard.get("famille"), str) and bool(shard["famille"].strip())
        for shard in index["shards"]
    )


def bilan(root: Path, *, codes: dict[str, str], dire: Callable[[str], Any] = print) -> dict[str, Any]:
    root = Path(root)
    dire("")
    dire("=" * 78)
    dire("  BILAN DE CE PASSAGE DU CERTIFICATEUR")
    dire("=" * 78)
    index = _lire(root / INDEX)
    shards = [e for e in index.get("shards", []) if isinstance(e, dict)] if isinstance(index, dict) else []
    zst = [e for e in shards if str(e.get("shard", "")).endswith(".zst")]
    gz = [e for e in shards if str(e.get("shard", "")).endswith(".gz")]  # zstd-ok: compte des fragments encore en gzip pour le bilan
    index_valide = _index_valide(index)
    if not index_valide:
        dire("  [!] index du coffre absent ou invalide (LOCAL_INDEX.json illisible ou shards mal formés)")
    else:
        dire(f"  Coffre : {len(shards)} fragments, {_go(sum(int(e.get('octets') or 0) for e in shards))} sur le disque")
        dire(f"  Compression : {len(zst)} en zstd ({_go(sum(int(e.get('octets') or 0) for e in zst))}), "
             f"{len(gz)} encore en gzip ({_go(sum(int(e.get('octets') or 0) for e in gz))})")
    z = _lire(root / ZSTD)
    if isinstance(z, dict) and z.get("statut"):
        gagne = int(z.get("octets_avant") or 0) - int(z.get("octets_apres") or 0)
        ecartes = ", ".join(f"{k} {v}" for k, v in sorted((z.get("ecartes") or {}).items())) or "aucun"
        dire(f"  Dernière conversion zstd : {z.get('statut')}, {z.get('convertis', 0)} fragment(s), {_go(gagne)} gagnés"
             f", laissés pour plus tard : {ecartes}"
             + (f" ; {z.get('restants')} restant(s)" if z.get("restants") else ""))
    dire("  Étapes : " + " ; ".join(f"{k} : {'ok' if v == '0' else ('code ' + v if v.lstrip('-').isdigit() else v)}"
                                    for k, v in codes.items()))
    durees = durees_des_etapes(root)
    if durees:
        dire("  Durées réelles : " + " ; ".join(f"{nom} {_duree(s)}" for nom, s in durees)
             + f" — total {_duree(sum(s for _n, s in durees))}")
    absentes = [k for k in OBLIGATOIRES if k not in codes]
    en_echec = [k for k in OBLIGATOIRES if k in codes and codes[k] != "0"]
    complet = index_valide and not absentes and not en_echec
    dire("-" * 78)
    if complet:
        dire("  PASSAGE TERMINÉ : tout ce qui était prêt est scellé au coffre. Le Certificateur s'arrête ;")
        dire("  les nouvelles données attendront le prochain lancement. Tu peux fermer cette fenêtre.")
    else:
        raisons = ([f"codes absents: {', '.join(absentes)}"] if absentes else [])
        raisons += ([f"codes non réussis: {', '.join(en_echec)}"] if en_echec else [])
        if not index_valide:
            raisons.append("index absent/invalide")
        dire(f"  PASSAGE INCOMPLET ({'; '.join(raisons)}) : rien n'est perdu, la suite reprendra au prochain lancement.")
        dire("  Le Certificateur s'arrête quand même : il ne tourne jamais en boucle.")
    dire("=" * 78)
    return {"fragments": len(shards), "zstd": len(zst), "gzip": len(gz), "complet": complet,
            "index_valide": index_valide, "etapes_absentes": absentes, "etapes_en_echec": en_echec}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--codes", default="", help='ex. "scellement=0 zstd=0 catalogue=0"')
    a = p.parse_args(argv)
    codes = dict(x.split("=", 1) for x in a.codes.split() if "=" in x)
    bilan(Path(a.root), codes=codes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
