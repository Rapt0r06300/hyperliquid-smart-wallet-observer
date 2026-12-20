"""Frozen Copy-Vault research cohorts. No network, orders or runtime config writes."""
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

ADDRESS = re.compile(r"0x[0-9a-f]{40}")
SHA = re.compile(r"[0-9a-f]{64}")
SOURCE = "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"


def freeze(raw, original, snapshot_name):
    r = json.loads(raw)
    if (r.get("schema") != "alina.watchlist-leaderboard.v1" or r.get("source") != SOURCE
            or r.get("admissible_pnl_oos") is not False
            or not isinstance(r.get("source_sha256"), str) or not SHA.fullmatch(r["source_sha256"])
            or snapshot_name != "LEADERS-OBSERVATION-" + r["source_sha256"][:16] + ".json"):
        raise ValueError("Instantane non reconnu")
    base = set(original)
    ranked = r["candidats"]
    cohort = r["wallets_observation"]
    new = r["nouveaux_wallets"]
    if (not isinstance(ranked, dict) or not isinstance(cohort, list) or not isinstance(new, list)
            or not 1 <= len(base) <= 300 or not 1 <= len(ranked) <= 600
            or len(cohort) > 650 or not all(isinstance(a, str) and ADDRESS.fullmatch(a)
                                          for a in [*base, *ranked, *cohort, *new])
            or len(cohort) != len(set(cohort)) or len(new) != len(set(new))
            or set(cohort) != base | ranked.keys() or set(new) != ranked.keys() - base
            or (r["actuels"], r["nouveaux"], r["univers_observation"]) != (len(base), len(new), len(cohort))):
        raise ValueError("Cohortes incoherentes")
    seen = datetime.fromisoformat(r["observe_utc"])
    if seen.utcoffset() != timedelta(0) or seen > datetime.now(timezone.utc):
        raise ValueError("Date de selection invalide")
    first = seen.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    return {
        "schema": "alina.copy-vault.wallet-cohorts.paper.v1",
        "paper_only": True, "capital_usd": 100, "execution_enabled": False,
        "rentabilite_prouvee": False, "exige_relecture_coffre": True,
        "exige_reception_observee": True,
        "couts_requis": ["frais", "spread", "slippage", "funding"],
        "comparaison": ["reference", "nouveaux", "elargi", "abstention"],
        "source_sha256": r["source_sha256"], "snapshot_sha256": hashlib.sha256(raw).hexdigest(),
        "selection_utc": seen.isoformat(), "premier_jour_signal_utc": first.date().isoformat(),
        "apprentissage_wallets": sorted(cohort),
        "signal_reference_wallets": sorted(base), "signal_nouveaux_wallets": sorted(new),
        "signal_elargi_wallets": sorted(cohort),
    }


def signal_arms(plan, address, received_ms):
    """The observed receipt must be supplied by the replay; exchange time is not a substitute."""
    lower = datetime.fromisoformat(plan["premier_jour_signal_utc"]).replace(tzinfo=timezone.utc)
    if type(received_ms) is not int or received_ms < int(lower.timestamp()) * 1000:
        return ()
    if address in plan["signal_reference_wallets"]:
        return ("reference", "elargi")
    if address in plan["signal_nouveaux_wallets"]:
        return ("nouveaux", "elargi")
    return ()


def run(root, state):
    candidates = list(state.glob("LEADERS-OBSERVATION-*.json"))
    if not candidates or len(candidates) > 200:
        raise ValueError("Instantane de classement manquant ou trop nombreux")
    def load(f):
        if f.is_symlink() or f.stat().st_size > 1 << 20:
            raise ValueError("Instantane hors limites")
        raw = f.read_bytes()
        stamp = datetime.fromisoformat(json.loads(raw)["observe_utc"])
        if stamp.utcoffset() != timedelta(0):
            raise ValueError("Date de selection non UTC")
        return stamp, f.name, raw
    _, name, raw = max(map(load, candidates))
    base = json.loads((root / "config/copy_vault_leaders.json").read_bytes())["vaults"]
    p = freeze(raw, [x.lower() for x in base], name)
    body = (json.dumps(p, sort_keys=True, indent=2) + "\n").encode()
    sha = hashlib.sha256(body).hexdigest()
    dest = state / ("COHORTES-PAPER-" + sha[:16] + ".json")
    try:
        with dest.open("xb") as h:
            h.write(body)
    except FileExistsError:
        pass
    if dest.is_symlink() or dest.read_bytes() != body:
        raise ValueError("Relecture des cohortes non conforme")
    return {"statut": "COHORTES_PAPER_RELUES", "sha256": sha,
            "apprentissage": len(p["apprentissage_wallets"]),
            "reference": len(p["signal_reference_wallets"]),
            "nouveaux": len(p["signal_nouveaux_wallets"]),
            "premier_jour_signal_utc": p["premier_jour_signal_utc"],
            "simulation_executee": False}
