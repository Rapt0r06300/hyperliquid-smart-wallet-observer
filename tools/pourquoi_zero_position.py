#!/usr/bin/env python3
"""POURQUOI LE BOT N'OUVRE RIEN -- la reponse, avec les chiffres (2026-07-11).

Un bot qui refuse tout ressemble a un bot casse. Ce script fait la difference entre les deux.

    python tools/pourquoi_zero_position.py

LECTURE SEULE. Aucun ordre, aucune cle, aucune signature.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hl_observer.edge.empirical_edge import (  # noqa: E402
    ENV_REQUIRE_EMPIRICAL,
    load_calibration,
)
from hl_observer.strategies.engine_economics import cout_aller_retour_bps  # noqa: E402


def _inventorier_fichiers(root: Path, *, repertoire: str, motifs: tuple[str, ...]) -> list[tuple[Path, int, float]]:
    """Retourne les métadonnées des fichiers connus sans lire ni hacher leur contenu."""
    dossier = root / repertoire
    trouves: list[tuple[Path, int, float]] = []
    for motif in motifs:
        try:
            candidats = dossier.glob(motif)
            for chemin in candidats:
                try:
                    if chemin.is_symlink() or not chemin.is_file():
                        continue
                    info = chemin.stat()
                except OSError:
                    continue
                trouves.append((chemin, info.st_size, info.st_mtime))
        except OSError:
            continue
    return trouves


def _familles_index_coffre(root: Path, familles: tuple[str, ...]) -> dict[str, dict[str, int]] | None:
    """Compte les références de LOCAL_INDEX; ne revalide pas les octets ni leurs SHA-256."""
    index = root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"
    try:
        if index.is_symlink() or not index.is_file():
            return None
        data = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    rows = data.get("shards") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    result = {
        family: {"shards": 0, "octets_declares": 0, "local_certified": 0}
        for family in familles
    }
    for row in rows:
        if not isinstance(row, dict):
            continue
        family = row.get("famille")
        if family not in result:
            continue
        result[family]["shards"] += 1
        size = row.get("octets")
        if type(size) is int and size >= 0:
            result[family]["octets_declares"] += size
        if row.get("quality_status") == "LOCAL_CERTIFIED":
            result[family]["local_certified"] += 1
    return result


def _afficher_inventaire(label: str, fichiers: list[tuple[Path, int, float]]) -> None:
    if not fichiers:
        print(f"  {label} : aucun fichier dans les emplacements verifies.")
        return
    octets = sum(taille for _, taille, _ in fichiers)
    derniere_ecriture = max(modifie for _, _, modifie in fichiers)
    utc = datetime.fromtimestamp(derniere_ecriture, tz=timezone.utc).isoformat(timespec="seconds")
    print(
        f"  {label} : {len(fichiers)} fichier(s), {octets / (1024 ** 3):.2f} GiB ; "
        f"derniere ecriture {utc}."
    )


def main() -> int:
    print("\n" + "=" * 78)
    print("  POURQUOI LE BOT N'OUVRE AUCUNE POSITION ?")
    print("=" * 78)

    strict = str(os.environ.get(ENV_REQUIRE_EMPIRICAL, "1")).strip().lower() in {"1", "true", "on", "yes"}
    table = load_calibration()
    cout = cout_aller_retour_bps(spread_bps=2.0, slippage_bps=2.0)

    print(f"\n  Verrou d'edge empirique : {'ACTIF' if strict else 'DESACTIVE (mode A/B)'}")
    print(
        f"  Cout aller-retour modele : {cout:.1f} bps "
        "(4,5 bps taker par cote + hypotheses de 2 bps spread et 2 bps slippage)"
    )

    if not table or not table.get("bands"):
        print("\n  >>> AUCUNE TABLE D'EDGE MESUREE.")
        print("      Le bot refuse tout, non pas parce que l'edge est mauvais, mais parce qu'il")
        print("      ne le CONNAIT PAS. Construis-la :")
        print("          python tools/construire_calibration_edge.py")
        print()
        return 2

    print(f"  Table mesuree le        : {table.get('measured_at', '?')}")
    horizon_ms = table.get("horizon_ms")
    if type(horizon_ms) is int and horizon_ms > 0:
        print(f"  Horizon mesure          : {horizon_ms / 1000:g} s")
    print(f"  Source                  : {table.get('source', '?')}\n")
    print(
        "  Lecture historique : cette mesure ne prouve pas l'absence d'edge pour toute "
        "strategie ni sa validite actuelle.\n"
    )

    print(f"  {'fraicheur du signal':>22} {'n':>7} {'edge MESURE':>13} {'net modele':>13}   verdict")
    print(f"  {'-'*22} {'-'*7} {'-'*13} {'-'*13}   {'-'*24}")

    un_seul_positif = False
    for b in table["bands"]:
        amin, amax = float(b["age_min_ms"]), float(b["age_max_ms"])
        edge, n = float(b["edge_bps"]), int(b["sample_size"])
        net = edge - cout
        lib = f"{amin/1000:.0f}-{amax/1000:.0f} s"
        verdict = "positif avant autres gates" if net > 0 else "refuse (edge < cout modele)"
        if net > 0:
            un_seul_positif = True
        print(f"  {lib:>22} {n:>7} {edge:>+12.2f}b {net:>+12.2f}b   {verdict}")

    print()
    if un_seul_positif:
        print("  >>> Au moins une bande est rentable. Si le bot n'ouvre toujours rien, la cause")
        print("      est AILLEURS (liquidite, exposition, caps, fraicheur). Regarde les refus.")
        return 0

    print("  " + "-" * 74)
    print("  >>> VERDICT DE CETTE MESURE : le refus est coherent avec les donnees lues.")
    print("  " + "-" * 74)
    print()
    print("  Les bandes de cette calibration donnent un edge brut negatif. Avec le cout modele")
    print(f"  affiche plus haut, leur resultat net estime reste negatif (aller-retour {cout:.0f} bps).")
    print()
    print("  Chaque position qu'il n'ouvre pas est de l'argent qu'il ne perd pas.")
    print()
    print("  Ce resultat ne condamne pas tout Copy-Vault : il concerne uniquement cette mesure,")
    print("  ses bandes et ce modele de couts. Les nouvelles donnees doivent etre recertifiees et")
    print("  rejouees avant toute conclusion economique.")
    print()

    # Les flux collecteurs sont distincts des exports de replay. Les tailles et horodatages
    # n'attestent ni l'intégrité, ni la certification, ni la lisibilité économique.
    l2_source = _inventorier_fichiers(
        ROOT,
        repertoire="runtime/data",
        motifs=("copy_vault_l2_lane.jsonl", "copy_vault_l2_tape.jsonl"),
    )
    bbo_source = _inventorier_fichiers(
        ROOT,
        repertoire="runtime/data",
        motifs=("copy_vault_bbo_lane.jsonl", "copy_vault_bbo_tape.jsonl"),
    )
    replay_l2 = _inventorier_fichiers(
        ROOT,
        repertoire="runtime/replay",
        motifs=("l2_book*.jsonl",),
    )
    print("\n  Presence locale (stat des fichiers seulement, contenu non relu) :")
    _afficher_inventaire("Flux L2 collecteur", l2_source)
    _afficher_inventaire("Flux BBO collecteur", bbo_source)
    index_familles = _familles_index_coffre(ROOT, ("book_l2", "bbo"))
    if index_familles is None:
        print("  LOCAL_INDEX du coffre : absent ou illisible ; compte des shards inconnu.")
    else:
        for famille in ("book_l2", "bbo"):
            releve = index_familles[famille]
            print(
                f"  LOCAL_INDEX {famille} : {releve['shards']} shard(s) references, "
                f"{releve['local_certified']} etiquetes LOCAL_CERTIFIED, "
                f"{releve['octets_declares']} octets declares."
            )
    _afficher_inventaire("Exports L2 au format replay", replay_l2)
    print(
        "  LOCAL_CERTIFIED est distinct de SAFE : le pont local du labo charge ces shards "
        "en recherche exploratoire. Les SHA-256/contenus ne sont pas relus ici."
    )
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
