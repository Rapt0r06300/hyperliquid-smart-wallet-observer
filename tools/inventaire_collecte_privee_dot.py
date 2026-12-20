"""Read-only inventory of archive routes and live collection inputs. Never sends files."""
import argparse
import collections
import datetime as dt
import json
import pathlib

from archiver_collecte_privee_dot import CHANNELS, PRIVATE, STORE

# Each entry survives in the inventory even if a collector or proven upload route is missing.
FAMILIES = {
    "ticks_trades_natfs": ("collecte directe + RATTRAPAGE.CMD par identifiant natif", ("copy_vault_trades_lane.jsonl",), "sealed_tick_preview"),
    "secondes_et_horloge_de_reception": ("collecte directe; historique distinct de la reception locale", ("copy_vault_l2_tape.jsonl", "copy_vault_trades_lane.jsonl"), "partial"),
    "bbo": ("collecte directe; marque distincte pour BBO derive", ("bbo_tape.jsonl", "copy_vault_bbo_lane.jsonl"), "sealed_tick_preview"),
    "carnets_L2": ("collecte directe + RATTRAPAGE.CMD; snapshots et deltas distincts", ("copy_vault_l2_tape.jsonl",), "verified_historical_route"),
    "carnets_L3": ("RATTRAPAGE.CMD sur source native et creneau exact", (), "source_and_coverage_open"),
    "carnets_L4": ("RATTRAPAGE.CMD sur source native et creneau exact", (), "source_and_coverage_open"),
    "bougies_ohlcv": ("collecte directe + RATTRAPAGE.CMD par intervalle ferme", ("copy_vault_candle_lane.jsonl",), "verified_historical_1h_route"),
    "funding_taux_observes": ("collecte asset ctx, puis historique officiel par marche", ("asset_ctx_tape.jsonl",), "context_tape_preview"),
    "funding_paiements_wallet": ("RATTRAPAGE.CMD par wallet; ne jamais deduire d'un taux", (), "local_only"),
    "prix_mark_oracle": ("collecte asset ctx; historique compare par source", ("asset_ctx_tape.jsonl",), "context_tape_preview"),
    "interet_ouvert_premium_volume": ("collecte asset ctx; historique compare par source", ("asset_ctx_tape.jsonl",), "context_tape_preview"),
    "liquidations": ("collecte directe + rattrapage si archive native", ("liq_*.jsonl",), "publication_pending"),
    "fills_leaders": ("collecte directe par wallet + RATTRAPAGE.CMD", ("vault_fills_poll.jsonl",), "publication_pending"),
    "ordres_et_positions_leaders": ("positions collectees; ordres seulement avec preuve native", ("copy_vault_positions_lane.jsonl",), "publication_pending"),
    "frais_et_specifications_marche": ("collecte direct des specs; historique des frais a qualifier", (), "fees_open"),
    "connexions_et_sequencement": ("collecte directe; reperer les coupures sans inventer des ticks", (), "publication_pending"),
    "snapshots_comptant_et_autres_places": ("collecte par marche et plateforme; rattrapage distinct", ("copy_vault_comptant_trades_lane.jsonl", "copy_vault_comptant_bbo_lane.jsonl"), "publication_pending"),
}


def inventory(root):
    data = root / "runtime/data"
    found = {f.name for f in data.iterdir() if f.is_file() and not f.is_symlink()}
    import fnmatch
    families = {name: {"acquisition": acquisition, "fichiers_reperes": sorted({
        f for f in found for pat in patterns if fnmatch.fnmatchcase(f, pat)}), "preuve_publication": state}
        for name, (acquisition, patterns, state) in FAMILIES.items()}
    observed = collections.Counter()
    ticks = root / STORE
    if ticks.is_dir():
        for venue in ticks.iterdir():
            if venue.is_dir() and not venue.is_symlink():
                observed.update(p.name for p in venue.iterdir() if p.is_dir() and not p.is_symlink())
    return {"destination": PRIVATE, "autorise_public": False, "suppression_locale": False,
            "familles": families, "canaux_ticks_non_raccordes": sorted(set(observed) - CHANNELS),
            "canaux_ticks_observes": dict(sorted(observed.items())), "complet": False}


def probe_context(root, cap=2_000_000):
    """Validate terminal records in an append-only live tape, without copying the whole tape."""
    from decimal import Decimal
    if not 4096 <= cap <= 4_000_000:
        raise ValueError("Invalid probe size")
    p = root / "runtime/data/asset_ctx_tape.jsonl"
    if p.is_symlink():
        raise ValueError("Linked context tape")
    with p.open("rb") as f:
        end = f.seek(0, 2)
        start = max(0, end - cap)
        f.seek(start)
        if start:
            f.readline(cap)
        chunk = f.read(end-f.tell())
    if not chunk.endswith(b"\n"):
        chunk = chunk.rsplit(b"\n", 1)[0] if b"\n" in chunk else b""
    markets = set()
    seen = set()
    for line in chunk.splitlines():
        r = json.loads(line)
        if (r.get("source") != "metaAndAssetCtxs" or r.get("read_only") is not True
                or r.get("real_execution") is not False or type(r.get("ts_ms")) is not int
                or type(r.get("received_at_ms")) is not int or r["received_at_ms"] < r["ts_ms"]
                or not isinstance(r.get("coin"), str) or not r["coin"]
                or not all(Decimal(str(r[k])).is_finite() for k in ("mark", "oracle", "oi", "funding"))):
            raise ValueError("Unverified market context row")
        key = (r["ts_ms"], r["coin"])
        if key in seen:
            raise ValueError("Duplicate market context row")
        seen.add(key)
        markets.add(r["coin"])
    if not seen:
        raise ValueError("Empty context probe")
    return {"lignes_completes": len(seen), "marches": len(markets),
            "taux_observes_seulement": True, "paiements_funding": False, "publie": False}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--context", action="store_true")
    args = p.parse_args()
    root = pathlib.Path(__file__).resolve().parents[1]
    result = probe_context(root) if args.context else inventory(root)
    print(json.dumps(result, ensure_ascii=False))
