#!/usr/bin/env python3
"""CONSTRUIT LA TABLE D'EDGE MESUREE (2026-07-11) -- a partir des VRAIS signaux enregistres.

Le bot refuse desormais tout edge qui n'a jamais touche un prix. Il lui faut donc une table
d'edge MESUREE, indexee par la fraicheur du signal.

Cette table n'est PAS un reglage. C'est un releve. Si le marche ne bouge pas apres un signal,
la table le dira, et le bot refusera -- ce qui est le comportement correct, pas une panne.

    python tools/construire_calibration_edge.py [dossier_replay]

LECTURE SEULE sur les donnees. Ecrit runtime/calibration/empirical_edge.json.
Aucun ordre, aucune cle, aucune signature.
"""
from __future__ import annotations

import bisect
import glob
import json
import math
import random
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Bandes de fraicheur. L'age est la SEULE dimension dont on ait prouve qu'elle compte.
BANDES = [(0, 1_000), (1_000, 5_000), (5_000, 15_000), (15_000, 60_000), (60_000, 300_000)]
HORIZON_MESURE_MS = 30_000       # a quel horizon on evalue le mouvement (le plus echantillonne)
MIN_ECHANTILLON = 200            # en dessous : la bande est declaree NON MESUREE
MIN_JOURS_UTC = 5                # évite qu'une rafale d'un seul jour fonde une bande
BOOTSTRAP_REPLICATES = 2_000


def _ms(v):
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (OverflowError, TypeError, ValueError):
        return None
    if not math.isfinite(x) or x <= 0:
        return None
    result = x * 1000.0 if x < 1e11 else x
    return result if math.isfinite(result) else None


def _lire(motif):
    out = []
    for f in sorted(glob.glob(str(ROOT / motif))):
        try:
            with open(f, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        try:
                            out.append(json.loads(line))
                        except json.JSONDecodeError:
                            pass
        except OSError:
            pass
    return out


def _identite_stable(row, *keys):
    """Retourne une identité explicite; ne synthétise jamais un ID depuis la ligne."""
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().casefold()
    return None


def _dedoublonner_episodes(observations):
    """Compte une seule observation par leader/épisode et exclut les conflits."""
    grouped = defaultdict(list)
    missing_identity = 0
    for item in observations:
        leader = _identite_stable(item, "leader_id", "wallet_id", "vault_id", "wallet", "vault")
        episode = _identite_stable(item, "episode_id", "signal_id")
        if leader is None or episode is None:
            missing_identity += 1
            continue
        grouped[(leader, episode)].append(item)

    unique = []
    duplicates = 0
    conflicts = 0
    identity_fields = ("day_utc", "band", "coin", "side", "edge_bps")
    for rows in grouped.values():
        first = rows[0]
        signature = tuple(first.get(field) for field in identity_fields)
        if any(tuple(row.get(field) for field in identity_fields) != signature for row in rows[1:]):
            conflicts += 1
            continue
        unique.append(first)
        duplicates += len(rows) - 1
    return unique, {
        "observations_without_stable_identity": missing_identity,
        "duplicate_observations_removed": duplicates,
        "conflicting_episode_identities_excluded": conflicts,
    }


def _percentile(sorted_values, probability):
    if not sorted_values:
        return None
    position = (len(sorted_values) - 1) * probability
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return sorted_values[lower]
    fraction = position - lower
    return sorted_values[lower] * (1.0 - fraction) + sorted_values[upper] * fraction


def _resume_bande(observations):
    """Résumé équilibré par jour UTC; les épisodes ne sont pas traités comme iid."""
    unique, counts = _dedoublonner_episodes(observations)
    by_day = defaultdict(list)
    for item in unique:
        by_day[item["day_utc"]].append(float(item["edge_bps"]))

    daily_medians = {
        day: statistics.median(values)
        for day, values in sorted(by_day.items())
    }
    day_count = len(daily_medians)
    episode_count = len(unique)
    result = {
        "sample_size_raw": len(observations),
        "sample_size_unique_episodes": episode_count,
        "effective_sample_size": day_count,
        "utc_day_cluster_count": day_count,
        "daily_median_edge_bps": {
            day: round(value, 8) for day, value in daily_medians.items()
        },
        **counts,
    }
    if episode_count < MIN_ECHANTILLON or day_count < MIN_JOURS_UTC:
        result.update({
            "measurable": False,
            "reason": "INSUFFICIENT_UNIQUE_EPISODES_OR_UTC_DAYS",
            "edge_bps": None,
            "bootstrap_ci_95_bps": None,
        })
        return result

    # Une médiane par journée donne le même poids à chaque journée. Le bootstrap
    # rééchantillonne des journées entières et reste un diagnostic, pas un reçu OOS.
    day_values = list(daily_medians.values())
    edge = statistics.median(day_values)
    seed_material = "|".join(
        f"{day}:{daily_medians[day]:.12g}" for day in sorted(daily_medians)
    )
    seed = int.from_bytes(seed_material.encode("utf-8"), "little") % (2**32)
    rng = random.Random(seed)
    bootstrap = sorted(
        statistics.median(rng.choices(day_values, k=day_count))
        for _ in range(BOOTSTRAP_REPLICATES)
    )
    result.update({
        "measurable": True,
        "reason": None,
        "edge_bps": round(edge, 4),
        "bootstrap_ci_95_bps": [
            round(_percentile(bootstrap, 0.025), 4),
            round(_percentile(bootstrap, 0.975), 4),
        ],
        "uncertainty_method": "DETERMINISTIC_UTC_DAY_CLUSTER_BOOTSTRAP_DIAGNOSTIC",
        "independence_caveat": "Les jours sont des clusters de rééchantillonnage; leur indépendance réelle n'est pas établie.",
    })
    return result


def main() -> int:
    dossier = sys.argv[1] if len(sys.argv) > 1 else "runtime/replay/_archive/run_20260709_152414"
    marks = _lire(f"{dossier}/marks*.jsonl")
    cands = _lire(f"{dossier}/candidates*.jsonl")
    print(f"\n  source : {dossier}")
    print(f"  {len(marks)} prix - {len(cands)} signaux")

    chemins = defaultdict(list)
    for m in marks:
        t, coin, mid = _ms(m.get("ts")), str(m.get("coin") or ""), m.get("mid")
        try:
            p = float(mid)
        except (TypeError, ValueError):
            continue
        if t is not None and coin and math.isfinite(p) and p > 0:
            chemins[coin].append((t, p))
    for c in chemins:
        chemins[c].sort()

    # mouvement realise, dans le sens du leader, par bande de fraicheur
    par_bande = defaultdict(list)
    exclusions_sans_identite = 0
    exclusions_jour_invalide = 0
    for c in cands:
        coin = str(c.get("coin") or "")
        side = str(c.get("direction") or c.get("side") or "").upper()
        t0 = _ms(c.get("recorded_at"))
        age = c.get("signal_age_ms")
        try:
            prix0 = float(c.get("current_mid") or 0.0)
            age = float(age)
        except (OverflowError, TypeError, ValueError):
            continue
        if (not coin or side not in {"LONG", "SHORT"} or t0 is None or not math.isfinite(prix0)
                or not math.isfinite(age) or age < 0 or prix0 <= 0 or coin not in chemins):
            continue

        serie = chemins[coin]
        i = bisect.bisect_left(serie, (t0 + HORIZON_MESURE_MS, float("-inf")))
        if i >= len(serie) or (serie[i][0] - t0) > HORIZON_MESURE_MS * 1.5:
            continue                       # pas de prix a cet horizon : on n'invente pas
        prix1 = serie[i][1]
        sens = 1.0 if side == "LONG" else -1.0
        bps = (prix1 - prix0) / prix0 * 10_000.0 * sens        # dans le sens du leader
        if not math.isfinite(bps):
            continue

        leader_id = _identite_stable(c, "leader_id", "wallet_id", "vault_id", "wallet", "vault")
        episode_id = _identite_stable(c, "episode_id", "signal_id")
        if leader_id is None or episode_id is None:
            exclusions_sans_identite += 1
            continue
        try:
            day_utc = datetime.fromtimestamp(t0 / 1000.0, tz=timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            exclusions_jour_invalide += 1
            continue

        for amin, amax in BANDES:
            if amin <= age < amax:
                par_bande[(amin, amax)].append({
                    "leader_id": leader_id,
                    "episode_id": episode_id,
                    "day_utc": day_utc,
                    "band": [amin, amax],
                    "coin": coin.upper(),
                    "side": side,
                    "edge_bps": bps,
                })
                break

    bandes = []
    diagnostics_bandes = []
    print(f"\n  {'bande de fraicheur':>22} {'épisodes/j':>15} {'edge/j':>13}  statut")
    print(f"  {'-'*22} {'-'*6} {'-'*13}  {'-'*22}")
    for amin, amax in BANDES:
        resume = _resume_bande(par_bande.get((amin, amax), []))
        n = resume["sample_size_unique_episodes"]
        days = resume["utc_day_cluster_count"]
        lib = f"{amin/1000:.0f}-{amax/1000:.0f} s"
        diagnostics_bandes.append({"age_min_ms": amin, "age_max_ms": amax, **resume})
        if not resume["measurable"]:
            print(f"  {lib:>22} {n:>6}/{days:<8} {'--':>13}  NON MESUREE (refus)")
            continue                       # bande absente => le bot refusera : etat vide honnete
        med = resume["edge_bps"]
        bandes.append({
            "age_min_ms": amin, "age_max_ms": amax,
            "edge_bps": med,
            "sample_size": n,
            "sample_size_raw": resume["sample_size_raw"],
            "effective_sample_size": resume["effective_sample_size"],
            "utc_day_cluster_count": days,
            "bootstrap_ci_95_bps": resume["bootstrap_ci_95_bps"],
            "uncertainty_method": resume["uncertainty_method"],
            "horizon_ms": HORIZON_MESURE_MS,
        })
        print(f"  {lib:>22} {n:>6}/{days:<8} {med:>+12.2f}b  MESUREE (diagnostic)")

    table = {
        "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": dossier,
        "horizon_ms": HORIZON_MESURE_MS,
        "min_sample_size": MIN_ECHANTILLON,
        "min_utc_day_clusters": MIN_JOURS_UTC,
        "bands": bandes,
        "band_diagnostics": diagnostics_bandes,
        "observations_missing_identity_excluded": exclusions_sans_identite,
        "observations_invalid_utc_day_excluded": exclusions_jour_invalide,
        "effective_sample_definition": "nombre de clusters journée UTC après déduplication par identité stable leader+épisode; ce n'est pas une preuve d'indépendance statistique",
        "uncertainty_scope": "bootstrap descriptif par journée UTC; ne constitue pas une preuve économique ou OOS",
        "note": (
            "Releve, pas reglage. Un edge median proche de zero pour un cout de 13 bps signifie "
            "qu'il n'y a rien a copier -- le refus qui en decoule est CORRECT, pas une panne."
        ),
        "real_execution": False,
    }
    out = ROOT / "runtime" / "calibration" / "empirical_edge.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(table, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n  ecrit : {out.relative_to(ROOT)}  ({len(bandes)} bande(s) mesuree(s))\n")
    return 0 if bandes else 2


if __name__ == "__main__":
    sys.exit(main())
