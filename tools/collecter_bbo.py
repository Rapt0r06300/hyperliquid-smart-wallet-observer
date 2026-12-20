"""COLLECTEUR BBO RAPIDE HL↔Binance — PERSISTANT, horloge MONOTONE (23/07, chantier ARB).

POURQUOI CETTE VERSION (correction critique de Flo). Pour mesurer un lead-lag de ~100-700 ms :
  * le processus doit être VRAIMENT PERSISTANT — pas relancé toutes les 300 s (ça briserait la
    continuité). Il reconnecte SEULEMENT sur panne, garde son état (`MagasinBBO`), et est supervisé
    par HEARTBEAT + garde anti-orphelin interne (il sort si la session du lanceur a changé) ;
  * chaque message HL et Binance est horodaté DÈS SA RÉCEPTION avec **la même horloge MONOTONE locale**
    (`time.monotonic_ns()`). L'âge et la synchro se calculent sur CETTE horloge, jamais sur les
    timestamps exchange (skew entre venues). *Sans ça, un décalage d'horloge ressemble à un edge.*
  * on conserve AUSSI les timestamps EXCHANGE quand ils existent, les UPDATE IDs (Binance `u`), le
    compte de RECONNEXIONS et les TROUS de données — pour que la qualité soit auditable, pas supposée.

Le lead-lag se mesure ENSUITE sur ces snapshots (`lead_lag_shadow.py`), en shadow, jamais un ordre.
READ-ONLY / PAPER-ONLY : deux flux PUBLICS en lecture. Aucune clé, aucun ordre, aucune signature.
"""
from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))
sys.path.insert(0, str(RACINE / "src"))
import heartbeat_collecteur as HB  # noqa: E402

from hl_observer.collection.bounded_tick_queue import (  # noqa: E402
    BoundedTickEnvelopeQueue,
)
from hl_observer.collection.bounded_tick_queue import (  # noqa: E402
    estimate_tick_envelope_bytes as _estimated_tick_envelope_bytes,
)
from hl_observer.config.cross_venue_instruments import (  # noqa: E402
    ATOMIC_BBO_SOURCE_MODE,
    MAPPING_SCHEMA_VERSION,
    binance_perp_symbol,
    mapping_record,
)

WS_HL = "wss://api.hyperliquid.xyz/ws"
INFO_HL = "https://api.hyperliquid.xyz/info"
# USD-M production only. Binance's official Futures connector documents
# wss://fstream.binance.com as Main UM and wss://stream.binancefuture.com
# as Testnet UM. Replay-grade evidence must never cross that boundary.
BINANCE_WS_HOSTS = ("wss://fstream.binance.com",)
BINANCE_PUBLIC_WS_CANDIDATES = tuple(
    f"{host}/public/stream" for host in BINANCE_WS_HOSTS
)
BINANCE_MARKET_WS_CANDIDATES = tuple(
    f"{host}/market/stream" for host in BINANCE_WS_HOSTS
)
WS_BINANCE_PUBLIC = BINANCE_PUBLIC_WS_CANDIDATES[0]
WS_BINANCE_MARKET = BINANCE_MARKET_WS_CANDIDATES[0]
SORTIE = Path("runtime") / "data" / "bbo_synchro.jsonl"
TAPE = Path("runtime") / "data" / "bbo_tape.jsonl"     # chaque message BBO (monotone) -> lead-lag fin
ATOMIC_BBO_TAPE = Path("runtime") / "data" / "cross_venue_atomic_bbo.jsonl"
HEARTBEAT = Path("runtime") / "data" / "bbo_heartbeat.json"
FEED_QUALITY = Path("runtime") / "data" / "feed_quality.json"
TICK_DATASET_DIR = Path("runtime") / "data" / "market_ticks"
MARQUEUR = Path("runtime") / "data" / "lanceur_session_marqueur.txt"
AGE_MAX_MS = 750.0                 # au-delà (horloge MONOTONE), quote périmée -> rejet
FENETRE_SYNCHRO_MS = 250.0         # HL et Binance frais à moins de ça l'un de l'autre (monotone)
GAP_MS = 5000.0                    # aucun message d'une venue pendant ça = TROU de données noté
#: 🔴 garde-fou DISQUE + PREUVES. La tape brute grossit ~1 Go/h. Plutot que RENOMMER (qui DETRUIT
#: l'historique au-dela de 2×), on SCELLE la tape vivante en SHARD COMPRESSE IMMUABLE (.jsonl.gz,
#: ~10× plus petit) quand elle depasse SHARD_OCTETS, puis retention BORNEE (purge du plus vieux au-dela
#: de MAX_SHARDS). Ainsi on garde des JOURS d'historique pour le forward/OOS sans jamais remplir le disque.
SHARDS_DIR = Path("runtime") / "data" / "bbo_shards"
ARCHIVE_DIR = Path("runtime") / "data" / "bbo_shards_archive"   # historique PRÉSERVÉ (jamais supprimé, Flo 25/07)
SHARD_OCTETS = 80 * 1024 * 1024
MAX_SHARDS = 60                    # ~60 shards gz (~0,6-1 Go compresses, plusieurs jours) puis purge FIFO
# 13/12/2026 15:35 (Florent : « Il ne faut rien perdre !! ») : 8,8 % jetées pendant que le Certificateur écrit
# ~8,5 Mo/s ; ~1 720 lignes/s à ~7,7 Kio estimés, 256 Mio / 100 000 ne tenaient que ~20 s de calage de l'écrivain.
# Même parade que le collecteur natif (11/12, 0 jeté depuis) : ~60 s de réserve, mémoire toujours bornée.
# [ANCIEN, conservé] TICK_QUEUE_MAX = 100_000 ; TICK_QUEUE_MAX_BYTES = 256 * 1024 * 1024
TICK_QUEUE_MAX = 150_000           # plafond d'événements; toute éviction dégrade la qualité
TICK_QUEUE_MAX_BYTES = 768 * 1024 * 1024  # borne mémoire estimée, en plus du nombre d'événements
# 12/12/2026 : index de partition réécrit au plus toutes les 30 s (et à chaque fermeture de morceau) ; à 5 s,
# les fils d'écriture restaient bloqués à ouvrir ces index (123 partitions, 42 Mo) et le BBO jetait ~1/3 de ses lignes.
INTERVALLE_INDEX_PARTITION_S = 30.0
# 19/12/2026 21:20 — une partition n'est forcée sur le disque qu'à partir de 5 s d'écritures non forcées (et
# toujours avant son index et sa fermeture). Mesuré sur le BBO : ~45 % du fil des lots à attendre les forçages
# de ~250 partitions par lot, lots toutes les 1-2 s. Une coupure de courant perd au plus ~5 s ; un arrêt du
# processus, rien (tests/test_tick_dataset_forcage_espace.py).
FORCAGE_MIN_S = 5.0
# 13/12/2026 : un lot brut prend TOUTE la file. Chaque lot paie un fsync par partition touchée quelle que soit sa
# taille ; plafonné à 5 000 lignes / 32 Mio estimés (~4 300 lignes), l'écrivain ne suivait plus sur disque lent
# (minutes à 33-80 % jetées). Même correction que le collecteur natif le 11/12 ; mémoire bornée par la file.
TICK_QUEUE_BATCH_MAX_ITEMS = TICK_QUEUE_MAX
TICK_QUEUE_BATCH_MAX_BYTES = TICK_QUEUE_MAX_BYTES
# sous ce reste, la vidange attend 0,25 s avant le lot suivant (même rythme qu'avant, pas plus de fsync)
VIDANGE_SANS_ATTENTE_LIGNES = 5_000
VIDANGE_SANS_ATTENTE_OCTETS = 32 * 1024 * 1024
FEED_QUALITY_PUBLISH_INTERVAL_S = 1.0
BBO_HEARTBEAT_PUBLISH_INTERVAL_S = 2.0


def _interval_due(now_ns: int, last_ns: int, interval_s: float) -> bool:
    """Use monotonic time for bounded diagnostic publication cadence."""
    if last_ns <= 0:
        return True
    return now_ns - last_ns >= int(max(0.0, float(interval_s)) * 1_000_000_000)


#: LIQUIDATION_LIVE_COVERAGE_V1 (25/07). Le HL WS bbo couvre N'IMPORTE QUEL coin (memes inclus) ; la
#: jointure Binance est ignorée si le coin n'y est pas. On garde donc un BBO/L2 synchronisé sur les coins
#: où les liquidations ARRIVENT — sinon 0 couverture (les 71 épisodes étaient sur ONDO/AAVE/HYPE/memes,
#: hors des 8 majors). La tape bbo_tape.jsonl EST le ring-buffer (continu, avant + après l'événement).
MAJORS_BBO = ("BTC", "ETH", "SOL", "INJ", "DASH", "NEO", "AVAX", "LINK")
LIQ_CONFIRMEES_REL = Path("runtime") / "data" / "liquidations_confirmees.jsonl"
LEAD_LAG_CONFIG_REL = Path("runtime") / "data" / "lead_lag_config_gele.json"


def extraire_symboles_hyperliquid(meta: Any) -> list[str]:
    """Return case-sensitive perpetual symbols exposed by ``/info meta``."""

    if not isinstance(meta, dict) or not isinstance(meta.get("universe"), list):
        raise ValueError("reponse /info meta invalide")
    symbols: list[str] = []
    seen: set[str] = set()
    for item in meta["universe"]:
        name = str(item.get("name") or "").strip() if isinstance(item, dict) else ""
        key = name
        if name and key not in seen:
            symbols.append(name)
            seen.add(key)
    if not symbols:
        raise ValueError("univers Hyperliquid vide")
    return symbols


def charger_meta_hyperliquid(*, timeout: float = 8.0) -> dict[str, Any]:
    """Read the raw public Hyperliquid perpetual metadata through /info."""
    import urllib.request

    request = urllib.request.Request(
        INFO_HL,
        data=json.dumps({"type": "meta"}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed HTTPS URL
        payload = json.loads(response.read().decode("utf-8-sig"))
    if not isinstance(payload, dict) or not isinstance(payload.get("universe"), list):
        raise ValueError("reponse /info meta invalide")
    return payload


def charger_symboles_hyperliquid(*, timeout: float = 8.0) -> list[str]:
    """Read the live universe through Hyperliquid's read-only /info API."""
    return extraire_symboles_hyperliquid(charger_meta_hyperliquid(timeout=timeout))


def resoudre_symboles_hyperliquid(
    coins: list[str],
    universe: list[str],
) -> tuple[list[str], list[str]]:
    """Resolve normalized local names to exact WS names; omit unknown coins."""

    exact_symbols = {
        str(symbol).strip()
        for symbol in universe
        if str(symbol).strip()
    }
    by_normalized: dict[str, set[str]] = {}
    for symbol in exact_symbols:
        by_normalized.setdefault(symbol.upper(), set()).add(symbol)
    selected: list[str] = []
    rejected: list[str] = []
    seen: set[str] = set()
    for raw_coin in coins:
        requested = str(raw_coin or "").strip()
        if not requested or requested in seen:
            continue
        seen.add(requested)
        if requested in exact_symbols:
            selected.append(requested)
            continue
        matches = by_normalized.get(requested.upper(), set())
        if len(matches) == 1:
            selected.append(next(iter(matches)))
        else:
            rejected.append(requested.upper())
    return selected, rejected


def _planifier_abonnements_hyperliquid(coins: list[str]) -> tuple[list[str], list[dict[str, Any]]]:
    """Prepare exact venue-native subscription names for the selected universe."""

    selected = list(dict.fromkeys(
        str(coin or "").strip() for coin in coins if str(coin or "").strip()
    ))
    subscriptions = [
        {"method": "subscribe", "subscription": {"type": channel, "coin": coin}}
        for coin in selected
        for channel in ("bbo", "l2Book", "trades", "activeAssetCtx")
    ]
    return selected, subscriptions


def coins_lead_lag_promus(root: Path | str = ".") -> list[str]:
    """Return coins from the validated frozen Lead-Lag evidence, or none.

    Invalid/unfrozen evidence never expands live subscriptions. This is coverage
    only: it cannot create a paper decision and has no execution surface.
    """
    path = Path(root) / LEAD_LAG_CONFIG_REL
    if not path.is_file():
        return []
    try:
        from hl_observer.backtesting.lead_lag_evidence import load_frozen_evidence
        config = load_frozen_evidence(path)
    except Exception as exc:  # evidence invalid => fail closed, but observable
        import logging
        logging.getLogger(__name__).warning(
            "lead-lag frozen coverage ignored: %s", exc.__class__.__name__
        )
        return []
    selected: list[str] = []
    for raw in config.get("coins") or []:
        coin = str(raw or "").strip()
        if coin and coin not in selected:
            selected.append(coin)
    return selected


def coins_couverture(root: Path | str = ".", *, k: int = 16) -> list[str]:
    """Majors + les K coins les PLUS FRÉQUENTS des liquidations confirmées (journal). Relu à CHAQUE
    démarrage -> tout NOUVEAU coin de liquidation entre dans la couverture. Borné (majors + K). Pur."""
    import collections
    coins = list(MAJORS_BBO)
    try:
        recs = [
            json.loads(line)
            for line in (Path(root) / LIQ_CONFIRMEES_REL).open(encoding="utf-8")
            if line.strip()
        ]
        for coin, _ in collections.Counter(r.get("coin") for r in recs if r.get("coin")).most_common(k):
            cu = str(coin or "").strip()
            if cu and cu not in coins:
                coins.append(cu)
    except (OSError, ValueError):
        import logging
        logging.getLogger(__name__).debug("liquidation coverage journal unavailable", exc_info=True)
    # A frozen/promoted Lead-Lag coin must never be absent merely because it is
    # neither a hard-coded major nor a frequent liquidation coin.
    for coin in coins_lead_lag_promus(root):
        if coin not in coins:
            coins.append(coin)
    return coins


def symbole_binance(coin_hl: str) -> str | None:
    """Symbole perp Binance correspondant EXACTEMENT au coin HL, ou None si non mappable (refus)."""
    return binance_perp_symbol(coin_hl)


def _f(x: Any) -> float | None:
    try:
        v = float(x)
        return v if v == v and v > 0 else None
    except (TypeError, ValueError):
        return None


def parser_bbo_hl(msg: Any) -> dict | None:
    """WS HL `bbo` -> {coin, bid, ask, bid_sz, ask_sz, ts_ex}. Autre message -> None."""
    if not isinstance(msg, dict) or msg.get("channel") != "bbo":
        return None
    d = msg.get("data") or {}
    bbo = d.get("bbo") or []
    try:
        bid, ask = bbo[0], bbo[1]
        b, a = _f(bid.get("px")), _f(ask.get("px"))
    except (IndexError, AttributeError, TypeError):
        return None
    if b is None or a is None or a < b:
        return None
    return {"coin": str(d.get("coin") or "").strip(), "bid": b, "ask": a,
            "bid_sz": _f(bid.get("sz")) or 0.0, "ask_sz": _f(ask.get("sz")) or 0.0,
            "ts_ex": float(d.get("time") or 0.0)}


def parser_l2_hl(msg: Any) -> dict | None:
    """WS HL ``l2Book`` -> full snapshot, never an invented incremental update."""
    if not isinstance(msg, dict) or msg.get("channel") != "l2Book":
        return None
    data = msg.get("data") or {}
    levels = data.get("levels") or []
    if not isinstance(levels, list) or len(levels) < 2:
        return None
    bids = levels[0] if isinstance(levels[0], list) else []
    asks = levels[1] if isinstance(levels[1], list) else []
    if not bids or not asks:
        return None
    return {
        "coin": str(data.get("coin") or "").strip(),
        "bids": bids,
        "asks": asks,
        "ts_ex": int(float(data.get("time") or 0.0)),
    }


def parser_active_asset_ctx_hl(msg: Any) -> dict | None:
    """Normalize public Hyperliquid activeAssetCtx without inventing a timestamp."""
    if not isinstance(msg, dict) or msg.get("channel") != "activeAssetCtx":
        return None
    data = msg.get("data")
    if not isinstance(data, dict):
        return None
    coin = str(data.get("coin") or "").strip()
    ctx = data.get("ctx")
    if not coin or not isinstance(ctx, dict):
        return None

    def number(name: str) -> float | None:
        try:
            value = ctx.get(name)
            return float(value) if value is not None else None
        except (TypeError, ValueError, OverflowError):
            return None

    return {
        "coin": coin,
        "mark_px": number("markPx"),
        "mid_px": number("midPx"),
        "oracle_px": number("oraclePx"),
        "funding_rate": number("funding"),
        "open_interest": number("openInterest"),
        "premium": number("premium"),
        "day_notional_volume": number("dayNtlVlm"),
        "prev_day_px": number("prevDayPx"),
    }

def parser_trades_hl(msg: Any) -> list[dict]:
    """WS HL public ``trades`` -> independent exchange events.

    The channel is not labelled as an initial snapshot by Hyperliquid, so this
    parser never guesses ``isSnapshot`` from "first message on a connection".
    """
    if not isinstance(msg, dict) or msg.get("channel") != "trades":
        return []
    data = msg.get("data") or []
    if not isinstance(data, list):
        return []
    return [trade for trade in data if isinstance(trade, dict)]


def parser_bookticker_binance(msg: Any) -> dict | None:
    """WS Binance `<sym>@bookTicker` -> {symbol, bid, ask, bid_sz, ask_sz, ts_ex, update_id}."""
    d = msg.get("data") if isinstance(msg, dict) and "data" in msg else msg
    if not isinstance(d, dict) or "s" not in d:
        return None
    b, a = _f(d.get("b")), _f(d.get("a"))
    if b is None or a is None or a < b:
        return None
    return {"symbol": str(d.get("s")).upper(), "bid": b, "ask": a,
            "bid_sz": _f(d.get("B")) or 0.0, "ask_sz": _f(d.get("A")) or 0.0,
            "ts_ex": float(d.get("T") or d.get("E") or 0.0), "update_id": d.get("u")}


def build_binance_bbo_tape_record(
    quote: dict[str, Any],
    *,
    coin: str,
    recu_ns: int,
    recv_wall_ms: int,
    connection_id: str,
    sequence: int,
) -> dict[str, Any]:
    """Materialize one raw Binance BBO row without dropping queue capacity."""

    return {
        "venue": "BIN",
        "coin": coin,
        "recu_ns": recu_ns,
        "mid": (quote["bid"] + quote["ask"]) / 2,
        "bid": quote["bid"],
        "ask": quote["ask"],
        "bid_sz": quote["bid_sz"],
        "ask_sz": quote["ask_sz"],
        "ts_wall_ms": recv_wall_ms,
        "recv_wall_ts_ms": recv_wall_ms,
        "connection_id": connection_id,
        "sequence": sequence,
        "event_id": f"bin-bbo:{quote['symbol']}:{quote.get('update_id') or recv_wall_ms}",
        "ts_ex": quote["ts_ex"],
        "update_id": quote.get("update_id"),
    }


def parser_aggtrade_binance(msg: Any) -> dict | None:
    """WS Binance `<sym>@trade` (ou `@aggTrade`) -> {symbol, px, sz, side, ts_ex}. Le CHOC exécutable
    (Flo : détecter le choc sur les TRADES, pas le mid). `m`=True -> l'agressif est le VENDEUR.
    🔴 23/07 PROUVÉ AU NAVIGATEUR (même réseau que le bot) : `fstream …@aggTrade` ouvre mais ne pousse
    ZÉRO frame (0 vs 9827 bookTicker en 6 s), alors que `@trade` en pousse 548/6 s. On accepte donc les
    DEUX `e` : `trade` (utilisé, trades individuels, plus granulaires) et `aggTrade` (si jamais rétabli)."""
    d = msg.get("data") if isinstance(msg, dict) and "data" in msg else msg
    if not isinstance(d, dict) or d.get("e") not in ("trade", "aggTrade") or "p" not in d:
        return None
    px = _f(d.get("p"))
    if px is None:
        return None
    # 21/11/2026 -- TROIS REFUS MANQUES dans une seule ligne de retour, sur le detecteur
    # de CHOC EXECUTABLE qui alimente le lead-lag. Chacun transformait une absence en
    # affirmation, et la fonction savait deja refuser (elle rend `None` sur un prix
    # illisible) : le consommateur teste `if t and ...`.
    taille = _f(d.get("q"))
    if taille is None or taille <= 0:
        # Comptee 0, elle fabriquait un trade fantome de taille nulle.
        return None
    agressif_vendeur = d.get("m")
    if agressif_vendeur is None:
        # `m` absent valait << ACHAT >>. Or `m` DECIDE qui est l agresseur : un sens
        # invente retourne le signe du choc, donc la mesure de lead-lag.
        return None
    horodatage = _f(d.get("T"))
    if horodatage is None or horodatage <= 0:
        # 0.0 = 1970 : ce trade trierait AVANT toute l histoire et rendrait n importe
        # quelle latence absurde. Un instant inconnu n est pas un instant ancien.
        return None
    symbole = str(d.get("s") or "").upper()
    if not symbole:
        return None
    return {"symbol": symbole, "px": px, "sz": taille,
            "side": "SELL" if agressif_vendeur else "BUY", "ts_ex": float(horodatage)}


def dispatch_lead_lag_trade(
    runtime: Any,
    trade_event: dict[str, Any],
    hl_quote: dict[str, Any] | None,
    *,
    now_ms: int,
) -> Any:
    """Dispatch inline; a diagnostic failure must never stop market capture."""

    try:
        return runtime.on_trade(trade_event, hl_quote, now_ms=now_ms)
    except Exception:
        return None


class MagasinBBO:
    """Dernier BBO de chaque venue par coin, horodaté sur l'horloge MONOTONE de réception. Ne produit
    un snapshot SYNCHRONISÉ que si les DEUX venues sont FRAÎCHES (âge monotone < AGE_MAX) et proches."""

    def __init__(self, *, age_max_ms: float = AGE_MAX_MS, fenetre_ms: float = FENETRE_SYNCHRO_MS):
        self.hl: dict[str, dict] = {}
        self.bin: dict[str, dict] = {}
        self.age_max_ms = age_max_ms
        self.fenetre_ms = fenetre_ms

    def maj_hl(
        self,
        q: dict,
        *,
        recu_mono_ns: int,
        recu_wall_ms: int,
        connection_id: str | None = None,
        sequence: int | None = None,
    ) -> None:
        self.hl[q["coin"]] = {
            **q,
            "recu_ns": recu_mono_ns,
            "recv_wall_ts_ms": int(recu_wall_ms),
            "connection_id": connection_id,
            "sequence": sequence,
        }

    def maj_binance(
        self,
        q: dict,
        coin_hl: str,
        *,
        recu_mono_ns: int,
        recu_wall_ms: int,
        connection_id: str | None = None,
        sequence: int | None = None,
    ) -> None:
        self.bin[coin_hl] = {
            **q,
            "recu_ns": recu_mono_ns,
            "recv_wall_ts_ms": int(recu_wall_ms),
            "connection_id": connection_id,
            "sequence": sequence,
        }

    def snapshot(self, coin: str, *, now_mono_ns: int, ts_wall_ms: float) -> dict | None:
        """Snapshot synchronisé FRAIS, âges/synchro sur l'horloge MONOTONE. None si rejeté."""
        h, b = self.hl.get(coin), self.bin.get(coin)
        if not h or not b:
            return None
        age_h = (now_mono_ns - h["recu_ns"]) / 1e6
        age_b = (now_mono_ns - b["recu_ns"]) / 1e6
        if age_h > self.age_max_ms or age_b > self.age_max_ms:
            return None                                        # quote périmée -> rejet
        desync = abs(h["recu_ns"] - b["recu_ns"]) / 1e6
        if desync > self.fenetre_ms:
            return None                                        # pas assez synchrones -> rejet
        hmid, bmid = (h["bid"] + h["ask"]) / 2, (b["bid"] + b["ask"]) / 2
        mapping = mapping_record(coin, b.get("symbol"))
        four_side_capacities = (
            h["bid"] * h["bid_sz"],
            h["ask"] * h["ask_sz"],
            b["bid"] * b["bid_sz"],
            b["ask"] * b["ask_sz"],
        )
        minimum_four_side_capacity = min(four_side_capacities)
        atomic_bbo_certified = bool(
            mapping["exact"] is True
            and minimum_four_side_capacity > 0.0
            and h["ask"] > h["bid"]
            and b["ask"] > b["bid"]
        )
        snapshot_wall_ts_ms = int(ts_wall_ms)
        event_id = (
            f"bbo_pair:{coin}:{h['recv_wall_ts_ms']}:{b['recv_wall_ts_ms']}:"
            f"{h['recu_ns']}:{b['recu_ns']}"
        )
        return {"coin": coin, "ts_ms": snapshot_wall_ts_ms,
                 "snapshot_wall_ts_ms": snapshot_wall_ts_ms,
                "write_wall_ts_ms": snapshot_wall_ts_ms,
                "event_id": event_id,
                 "hl_bid": h["bid"], "hl_ask": h["ask"], "bin_bid": b["bid"], "bin_ask": b["ask"],
                 "hl_bid_sz": h["bid_sz"], "hl_ask_sz": h["ask_sz"],
                 "bin_bid_sz": b["bid_sz"], "bin_ask_sz": b["ask_sz"],
                 "binance_symbol": b.get("symbol"),
                 "instrument_mapping_schema": MAPPING_SCHEMA_VERSION,
                 "instrument_mapping_exact": mapping["exact"] is True,
                 "hl_mid": hmid, "bin_mid": bmid, "ecart_mid_bps": round(1e4 * (hmid - bmid) / bmid, 3),
                 "taille_top_usd": round(minimum_four_side_capacity, 8),
                 "minimum_four_side_top_capacity_usd": round(minimum_four_side_capacity, 8),
                "ts_ex_hl": h.get("ts_ex"), "ts_ex_bin": b.get("ts_ex"),
                "exchange_ts_hl_ms": h.get("ts_ex"), "exchange_ts_bin_ms": b.get("ts_ex"),
                 "recv_wall_hl_ms": h["recv_wall_ts_ms"],
                 "recv_wall_bin_ms": b["recv_wall_ts_ms"],
                 "hl_received_at_ms": h["recv_wall_ts_ms"],
                 "bin_received_at_ms": b["recv_wall_ts_ms"],
                "connection_id_hl": h.get("connection_id"),
                "connection_id_bin": b.get("connection_id"),
                "sequence_hl": h.get("sequence"), "sequence_bin": b.get("sequence"),
                "update_id_bin": b.get("update_id"),
                "recu_mono_hl_ns": h["recu_ns"], "recu_mono_bin_ns": b["recu_ns"],
                 "age_hl_ms": round(age_h, 2), "age_bin_ms": round(age_b, 2), "desync_ms": round(desync, 2),
                 "source_mode": ATOMIC_BBO_SOURCE_MODE if atomic_bbo_certified else "SYNCHRONIZED_BBO_DIAGNOSTIC_V1",
                 "atomic_bbo_certified": atomic_bbo_certified,
                 "read_only": True, "real_execution": False}


def mesurer_lead_lag(series: list[tuple[float, float, float]], *, lag_ms: float) -> float | None:
    """Corrélation Δ(mid Binance) à t vs Δ(mid HL) à t+lag, sur (ts_mono_ms, hl_mid, bin_mid).
    > 0 croissant avec lag -> Binance MÈNE HL. None si pas assez de points."""
    s = sorted(series)
    if len(s) < 30:
        return None
    import bisect
    ts = [x[0] for x in s]
    dbin, dhl = [], []
    for i in range(1, len(s)):
        db = s[i][2] - s[i - 1][2]
        j = bisect.bisect_left(ts, s[i][0] + lag_ms)
        if j <= 0 or j >= len(s):
            continue
        dbin.append(db)
        dhl.append(s[j][1] - s[j - 1][1])
    if len(dbin) < 20:
        return None
    import statistics as st
    mb, mh = st.mean(dbin), st.mean(dhl)
    num = sum((dbin[k] - mb) * (dhl[k] - mh) for k in range(len(dbin)))
    den = (sum((x - mb) ** 2 for x in dbin) * sum((x - mh) ** 2 for x in dhl)) ** 0.5
    return round(num / den, 4) if den > 0 else None


def _lire_marqueur(defaut: str) -> str:
    """Marqueur de session du lanceur (anti-orphelin) ; `defaut` s'il n'existe pas. Lu dans un fil depuis le
    13/12/2026 : sur disque saturé, même cette petite lecture ne doit pas arrêter la boucle principale."""
    return MARQUEUR.read_text(encoding="utf-8").strip() if MARQUEUR.exists() else defaut


def sceller_shard(root: Path, *, seuil_octets: int = SHARD_OCTETS, max_shards: int = MAX_SHARDS) -> str | None:
    """SCELLE la tape vivante en shard IMMUABLE compresse (gzip) + retention FIFO bornee. Preserve
    l'historique pour le forward/OOS sans laisser le disque exploser. None si la tape est trop petite.
    Appelee UNIQUEMENT depuis la tache d'ecriture, juste apres un flush (aucune ecriture concurrente
    du fichier entre le flush et le scellement : cette tache est le seul ecrivain de la tape et attend la fin du
    scellement -- lance dans un fil depuis le 13/12/2026 -- avant son prochain flush)."""
    import gzip
    import os
    src = root / TAPE
    if not src.exists() or src.stat().st_size < seuil_octets:
        return None
    dossier = root / SHARDS_DIR
    dossier.mkdir(parents=True, exist_ok=True)
    nom = f"bbo_tape_{time.time_ns()}.jsonl.gz"
    tmp = dossier / (nom + ".tmp")
    with src.open("rb") as fi, gzip.open(tmp, "wb") as fo:    # compresse ~10×
        while True:
            buf = fi.read(1 << 20)
            if not buf:
                break
            fo.write(buf)
    final = dossier / nom
    os.replace(tmp, final)                                    # atomique -> shard IMMUABLE
    import hashlib
    digest = hashlib.sha256()
    with final.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    manifest = {
        "schema_version": "alina.bbo_shard_manifest.v2",
        "file_name": nom,
        "sha256": digest.hexdigest(),
        "bytes": final.stat().st_size,
        "source": "hyperliquid_binance_synchronized_bbo",
        "read_only": True,
        "real_execution": False,
    }
    sidecar = final.with_name(final.name + ".manifest.json")
    sidecar_tmp = sidecar.with_suffix(sidecar.suffix + ".tmp")
    sidecar_tmp.write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2),
        encoding="utf-8",
    )
    os.replace(sidecar_tmp, sidecar)
    src.write_text("", encoding="utf-8")                      # la tape vivante repart a zero (= recent)
    # PRÉSERVATION : le set de travail reste borné ; les vieux shards + manifests
    # sont déplacés ensemble vers l'archive, jamais supprimés.
    shards = sorted(dossier.glob("bbo_tape_*.jsonl.gz"))
    archive = root / ARCHIVE_DIR
    for vieux in shards[:-max_shards]:
        try:
            archive.mkdir(parents=True, exist_ok=True)
            os.replace(vieux, archive / vieux.name)
            vieux_manifest = vieux.with_name(vieux.name + ".manifest.json")
            if vieux_manifest.exists():
                os.replace(vieux_manifest, archive / vieux_manifest.name)
        except OSError:
            pass
    return nom


# ─────────────────────────────── boucle WS PERSISTANTE (asyncio) ───────────────────────────────

async def _boucle(
    root: Path,
    coins: list[str],
    *,
    duration_s: float = 0.0,
    hl_meta: Mapping[str, Any] | None = None,
    hl_meta_received_ts_ms: int | None = None,
    hl_meta_receive_mono_ns: int | None = None,
) -> None:  # pragma: no cover (I/O réseau)
    import asyncio

    import websockets

    from hl_observer.collection.binance_depth_live import BinanceDepthLiveCollector
    from hl_observer.collection.binance_funding_history import (
        fetch_binance_funding_settlements,
    )
    from hl_observer.collection.binance_market_context import BinanceMarketContextCollector
    from hl_observer.collection.hyperliquid_funding_history import (
        fetch_hyperliquid_funding_settlements,
    )
    from hl_observer.collection.lead_lag_causal_checkpoints import (
        LeadLagCheckpointRequest,
        RollingShockCheckpointDetector,
        validate_l2_book_payload,
    )
    from hl_observer.collection.partitioned_tick_dataset import PartitionedTickDatasetWriter
    from hl_observer.collection.tick_dataset import TickEnvelope
    from hl_observer.datasets.v2_pipeline import build_bundle
    from hl_observer.hyperliquid.rest_info_client import HyperliquidInfoClient
    from hl_observer.normalization.market_events import (
        CanonicalEventWriter,
        canonicalize_tick_record,
    )
    from hl_observer.realtime.feed_quality import (
        FeedEventKind,
        FeedMode,
        FeedQualityConfig,
        FeedQualityGate,
        stable_event_id,
    )
    from hl_observer.runtime.lead_lag_event_runtime import LeadLagEventPaperRuntime

    collection_start_wall_ms = int(time.time() * 1000)

    # Preserve venue-native identifiers through subscriptions, joins and shard keys.
    coins, hl_subscriptions = _planifier_abonnements_hyperliquid(coins)
    mag = MagasinBBO()
    lead_lag_runtime = LeadLagEventPaperRuntime(root, ecriture_en_fond=True)   # 13/12 : disque hors fil principal
    sym = {c: symbole_binance(c) for c in coins if symbole_binance(c)}
    coins_set = set(coins)   # LIQUIDATION_LIVE_COVERAGE : le HL bbo est écrit pour TOUS les coins (memes/HL-only
    hl_instrument_meta: dict[str, dict[str, Any]] = {}
    if isinstance(hl_meta, Mapping) and isinstance(hl_meta.get("universe"), list):
        for raw_meta in hl_meta["universe"]:
            if not isinstance(raw_meta, Mapping):
                continue
            meta_coin = str(raw_meta.get("name") or "").strip()
            if meta_coin in coins_set:
                hl_instrument_meta[meta_coin] = {
                    "name": raw_meta.get("name"),
                    "sz_decimals": raw_meta.get("szDecimals"),
                    "max_leverage": raw_meta.get("maxLeverage"),
                    "only_isolated": raw_meta.get("onlyIsolated"),
                    "margin_table_id": raw_meta.get("marginTableId"),
                    "is_delisted": raw_meta.get("isDelisted"),
                    "observed_receive_ts_ms": hl_meta_received_ts_ms,
                }
    #                          inclus) ; la jambe Binance (sym) ne couvre que les coins réellement listés là-bas.
    from hl_observer.collection import collecte_fiable as CF
    cache = CF.CacheDedup()
    atomic_bbo_cache = CF.CacheDedup()
    # Data batches stay fsynced; refresh derived manifests at most every 30s (12/12/2026, was 5s),
    # or on first write / shard rotation, instead of every 250ms.
    dataset = PartitionedTickDatasetWriter(
        root / TICK_DATASET_DIR,
        flush_every=100_000,
        manifest_interval_s=INTERVALLE_INDEX_PARTITION_S,
        forcage_min_s=FORCAGE_MIN_S,
    )
    # Canonical event ledger is a disk audit trail only — replays and backtests
    # never read it back. It is disabled by default to avoid a multi-GB file;
    # set ALINA_CANONICAL_EVENT_LEDGER=1 to re-enable the on-disk ledger.
    canonical_writer = CanonicalEventWriter(
        root / "runtime" / "data" / "canonical_events" / "canonical_market_events.jsonl",
        enabled=os.environ.get("ALINA_CANONICAL_EVENT_LEDGER", "0") == "1",
    )
    raw_queue = BoundedTickEnvelopeQueue(
        max_items=TICK_QUEUE_MAX,
        max_estimated_bytes=TICK_QUEUE_MAX_BYTES,
    )
    hl_asset_ctx: dict[str, dict[str, Any]] = {}
    lead_lag_checkpoint_queue: asyncio.Queue[LeadLagCheckpointRequest] = asyncio.Queue(
        maxsize=128
    )
    lead_lag_checkpoint_detector = RollingShockCheckpointDetector()
    quality_config = FeedQualityConfig(
        max_age_ms=1_500.0,
        heartbeat_max_age_ms=3_000.0,
        max_gap_ms=GAP_MS,
        max_jitter_ms=1_000.0,
        max_latency_ms=1_500.0,
        max_spread_bps=1_000.0,
        max_mid_jump_fraction=0.15,
        min_coherent_events=2,
        min_score=75.0,
    )
    quality_gates: dict[tuple[str, str], FeedQualityGate] = {}
    for coin in coins:
        for channel, mode in (
            ("bbo", FeedMode.FULL_SNAPSHOT),
            ("l2Book", FeedMode.FULL_SNAPSHOT),
            ("trades", FeedMode.EVENT_STREAM),
        ):
            quality_gates[(channel, coin)] = FeedQualityGate(
                source_id="hyperliquid_mainnet_readonly",
                channel=channel,
                instrument=coin,
                mode=mode,
                config=quality_config,
            )
    local_sequences: dict[tuple[str, str], int] = {}
    hl_connection_serial = 0
    bin_bbo_connection_serial = 0
    bin_trade_connection_serial = 0
    #: TAPE BRUTE par message (horloge MONOTONE) — indispensable pour un lead-lag à 50/100 ms : un
    #: snapshot échantillonné à 250 ms ne peut PAS mesurer une réaction sous 250 ms. On enregistre
    #: chaque BBO reçu ; `lead_lag_shadow` reconstruit ensuite la réaction HL à n'importe quel horizon.
    tape: list[dict] = []
    stats = {"ecrits": 0, "rejets": 0, "reconnexions_hl": 0, "reconnexions_bin": 0, "trous": 0,
             "frames_bookticker": 0, "frames_trades": 0, "shards_scelles": 0,
             "frames_l2_hl": 0, "frames_l2_bin": 0, "frames_trades_hl": 0,
             "hl_funding_settlements": 0, "hl_funding_history_error": "",
             "binance_funding_settlements": 0, "binance_funding_history_error": "",
             "binance_l2_publications": 0, "binance_l2_full_publications": 0,
             "binance_l2_partial_publications": 0, "raw_frames_received": 0,
             "binance_bbo_ws_url": WS_BINANCE_PUBLIC,
             "binance_bbo_last_error": "",
             "binance_trade_ws_url": WS_BINANCE_MARKET,
             "binance_trade_last_error": "",
             "raw_records_written": 0, "raw_queue_drops": 0, "raw_queue_oversized": 0,
             "parse_errors_hl": 0,
             "canonical_events_written": 0, "canonical_events_rejected": 0,
             "certified_atomic_bbo_written": 0,
             "lead_lag_checkpoint_requests": 0,
             "lead_lag_checkpoint_captures": 0,
             "lead_lag_checkpoint_failures": 0,
             "lead_lag_checkpoint_drops": 0,
             "lead_lag_checkpoint_last_latency_ms": None,
             "lead_lag_checkpoint_last_error": "",
             "dernier_hl_ns": 0, "dernier_bin_ns": 0, "debut_mono_ns": time.monotonic_ns()}
    heartbeat_canonique = {"dernier_ecrit": 0, "dernier_ts_ns": 0}
    publication_diagnostics: dict[str, Any] = {
        "quality_ns": 0,
        "heartbeat_ns": 0,
        "feed_snapshots": {},
        "quality_payload": {"ready_feeds": 0, "total_feeds": len(quality_gates)},
    }
    marqueur0 = MARQUEUR.read_text(encoding="utf-8").strip() if MARQUEUR.exists() else ""

    def next_sequence(channel: str, coin: str) -> int:
        key = (channel, coin)
        value = local_sequences.get(key, 0) + 1
        local_sequences[key] = value
        return value

    def queue_raw(envelope: TickEnvelope) -> None:
        def mark_dropped(dropped: TickEnvelope) -> None:
            stats["raw_queue_drops"] += 1
            gate = quality_gates.get((dropped.channel, dropped.instrument))
            if gate is not None:
                gate.mark_gap(reason="LOCAL_RAW_QUEUE_OVERFLOW")

        accepted = raw_queue.append(envelope, on_drop=mark_dropped)
        if not accepted:
            stats["raw_queue_oversized"] += 1

    def take_raw_batch() -> list[TickEnvelope]:
        return raw_queue.pop_batch(
            max_items=TICK_QUEUE_BATCH_MAX_ITEMS,
            max_estimated_bytes=TICK_QUEUE_BATCH_MAX_BYTES,
        )

    def queue_hyperliquid_instrument_metadata() -> int:
        if not isinstance(hl_meta, Mapping):
            return 0
        universe = hl_meta.get("universe")
        if not isinstance(universe, list):
            return 0
        received_ts_ms = (
            int(hl_meta_received_ts_ms)
            if hl_meta_received_ts_ms is not None
            else int(time.time() * 1000)
        )
        receive_mono_ns = (
            int(hl_meta_receive_mono_ns)
            if hl_meta_receive_mono_ns is not None
            else time.monotonic_ns()
        )
        emitted = 0
        for raw in universe:
            if not isinstance(raw, Mapping):
                continue
            exact_name = str(raw.get("name") or "").strip()
            coin = exact_name
            if not exact_name or coin not in coins_set:
                continue
            queue_raw(
                TickEnvelope(
                    source_id="hyperliquid_public_rest",
                    channel="instrument_metadata",
                    instrument=coin,
                    event_kind=FeedEventKind.SNAPSHOT,
                    raw_payload=dict(raw),
                    exchange_ts_ms=None,
                    received_ts_ms=received_ts_ms,
                    local_monotonic_ns=receive_mono_ns,
                    connection_id=None,
                    sequence=None,
                    provenance={
                        "url": INFO_HL,
                        "network": "mainnet",
                        "access": "read_only",
                        "transport": "https",
                        "authenticated": False,
                        "request_type": "meta",
                    },
                    parsed_summary={
                        "name": exact_name,
                        "sz_decimals": raw.get("szDecimals"),
                        "max_leverage": raw.get("maxLeverage"),
                        "only_isolated": raw.get("onlyIsolated"),
                        "margin_table_id": raw.get("marginTableId"),
                        "data_gate_ready": False,
                    },
                )
            )
            emitted += 1
        return emitted

    queue_hyperliquid_instrument_metadata()

    binance_l2_latest: dict[str, dict[str, Any]] = {}

    def publish_binance_l2(symbol: str, publication: Any) -> None:
        row = dict(publication)
        binance_l2_latest[str(symbol).upper()] = row
        stats["binance_l2_publications"] += 1
        if row.get("quality") == "PARTIAL_L2_FALLBACK":
            stats["binance_l2_partial_publications"] += 1
        else:
            stats["binance_l2_full_publications"] += 1
        if row.get("quality") == "EXPLOITABLE":
            stats["frames_l2_bin"] += 1

    binance_depth_collector = BinanceDepthLiveCollector(
        sym.values(),
        snapshot_limit=1000,
        publication_depth=200,
        tick_sink=queue_raw,
        publication_sink=publish_binance_l2,
    )

    async def binance_depth() -> None:
        await binance_depth_collector.run()

    binance_market_context_collector = BinanceMarketContextCollector(
        sym.values(),
        tick_sink=queue_raw,
        clock_sync_provider=binance_depth_collector.clock_evidence,
    )

    async def binance_market_context() -> None:
        await binance_market_context_collector.run()

    def mark_hl_gap(*, received_ts_ms: int, connection_id: str, gap_ms: float) -> None:
        for gate in quality_gates.values():
            gate.mark_gap(reason="HYPERLIQUID_WS_TEMPORAL_GAP")
        queue_raw(
            TickEnvelope(
                source_id="hyperliquid_mainnet_readonly",
                channel="connection",
                instrument="*",
                event_kind=FeedEventKind.GAP,
                raw_payload={
                    "gap_ms": round(gap_ms, 3),
                    "reason": "HYPERLIQUID_WS_TEMPORAL_GAP",
                },
                received_ts_ms=received_ts_ms,
                local_monotonic_ns=time.monotonic_ns(),
                connection_id=connection_id,
                reconnect_count=stats["reconnexions_hl"],
                gap_count=stats["trous"],
                provenance={
                    "url": WS_HL,
                    "network": "mainnet",
                    "access": "read_only",
                    "transport": "websocket",
                    "authenticated": False,
                },
            )
        )

    async def hl_legacy():
        while True:
            try:
                async with websockets.connect(WS_HL, ping_interval=20) as ws:
                    for c in coins:                          # HL bbo pour TOUS les coins (HL-only inclus)
                        await ws.send(json.dumps({"method": "subscribe",
                                                  "subscription": {"type": "bbo", "coin": c}}))
                    async for raw in ws:
                        r = time.monotonic_ns()
                        recv_wall_ms = int(time.time() * 1000)
                        if stats["dernier_hl_ns"] and (r - stats["dernier_hl_ns"]) / 1e6 > GAP_MS:
                            stats["trous"] += 1
                        stats["dernier_hl_ns"] = r
                        q = parser_bbo_hl(json.loads(raw))
                        if q and q["coin"] in coins_set:      # écrit le bid/ask HL des coins de liquidation
                            mag.maj_hl(
                                q,
                                recu_mono_ns=r,
                                recu_wall_ms=recv_wall_ms,
                                connection_id="hl-legacy",
                            )
                            tape.append({"venue": "HL", "coin": q["coin"], "recu_ns": r,
                                         "mid": (q["bid"] + q["ask"]) / 2, "bid": q["bid"], "ask": q["ask"],
                                         "bid_sz": q["bid_sz"], "ask_sz": q["ask_sz"],
                                         "ts_wall_ms": recv_wall_ms,
                                         "recv_wall_ts_ms": recv_wall_ms,
                                         "connection_id": "hl-legacy", "ts_ex": q["ts_ex"]})
            except Exception:  # noqa: BLE001 — reconnecte SEULEMENT sur panne
                stats["reconnexions_hl"] += 1
                await asyncio.sleep(1.0)

    def hl_provenance(channel: str) -> dict[str, Any]:
        return {
            "url": WS_HL,
            "network": "mainnet",
            "access": "read_only",
            "transport": "websocket",
            "authenticated": False,
            "channel_semantics": (
                "full_snapshot" if channel in {"bbo", "l2Book"} else "event_stream"
            ),
        }

    def latest_hl_asset_ctx(coin: str, *, received_ts_ms: int) -> dict[str, Any] | None:
        row = hl_asset_ctx.get(str(coin).strip())
        if not row:
            return None
        observed = int(row.get("observed_receive_ts_ms") or 0)
        if observed <= 0 or observed > received_ts_ms:
            return None
        return {
            **row,
            "asset_ctx_age_ms": max(0, received_ts_ms - observed),
        }

    async def hl():
        nonlocal hl_connection_serial
        while True:
            try:
                async with websockets.connect(WS_HL, ping_interval=20) as ws:
                    hl_connection_serial += 1
                    connection_id = f"hl-{int(time.time() * 1000)}-{hl_connection_serial}"
                    if hl_connection_serial > 1:
                        reconnect_ts = int(time.time() * 1000)
                        for gate in quality_gates.values():
                            gate.mark_reconnect(
                                received_ts_ms=reconnect_ts,
                                connection_id=connection_id,
                            )
                        queue_raw(
                            TickEnvelope(
                                source_id="hyperliquid_mainnet_readonly",
                                channel="connection",
                                instrument="*",
                                event_kind=FeedEventKind.RECONNECT,
                                raw_payload={
                                    "connection_id": connection_id,
                                    "reconnect_count": stats["reconnexions_hl"],
                                },
                                received_ts_ms=reconnect_ts,
                                local_monotonic_ns=time.monotonic_ns(),
                                connection_id=connection_id,
                                reconnect_count=stats["reconnexions_hl"],
                                gap_count=stats["trous"],
                                provenance=hl_provenance("connection"),
                            )
                        )
                    for subscription in hl_subscriptions:
                        await ws.send(json.dumps(subscription))
                    async for raw in ws:
                        received_mono_ns = time.monotonic_ns()
                        received_ts_ms = int(time.time() * 1000)
                        gap_ms = (
                            (received_mono_ns - stats["dernier_hl_ns"]) / 1e6
                            if stats["dernier_hl_ns"]
                            else 0.0
                        )
                        if gap_ms > GAP_MS:
                            stats["trous"] += 1
                            mark_hl_gap(
                                received_ts_ms=received_ts_ms,
                                connection_id=connection_id,
                                gap_ms=gap_ms,
                            )
                        stats["dernier_hl_ns"] = received_mono_ns
                        stats["raw_frames_received"] += 1
                        try:
                            message = json.loads(raw)
                        except (TypeError, ValueError):
                            stats["parse_errors_hl"] += 1
                            queue_raw(
                                TickEnvelope(
                                    source_id="hyperliquid_mainnet_readonly",
                                    channel="invalid_json",
                                    instrument="*",
                                    event_kind=FeedEventKind.EVENT,
                                    raw_payload=raw,
                                    received_ts_ms=received_ts_ms,
                                    local_monotonic_ns=received_mono_ns,
                                    connection_id=connection_id,
                                    reconnect_count=stats["reconnexions_hl"],
                                    gap_count=stats["trous"],
                                    provenance=hl_provenance("invalid_json"),
                                )
                            )
                            continue

                        channel = str(message.get("channel") or "control")
                        data = message.get("data")
                        coin_name = ""
                        if isinstance(data, dict):
                            coin_name = str(data.get("coin") or "").strip()
                        elif isinstance(data, list) and data and isinstance(data[0], dict):
                            coin_name = str(data[0].get("coin") or "").strip()
                        exchange_ts_ms: int | None = None
                        if isinstance(data, dict) and data.get("time") is not None:
                            exchange_ts_ms = int(float(data["time"]))
                        elif isinstance(data, list):
                            exchange_times = [
                                int(float(item["time"]))
                                for item in data
                                if isinstance(item, dict) and item.get("time") is not None
                            ]
                            exchange_ts_ms = max(exchange_times) if exchange_times else None
                        sequence = next_sequence(channel, coin_name or "*")
                        envelope = TickEnvelope(
                            source_id="hyperliquid_mainnet_readonly",
                            channel=channel,
                            instrument=coin_name or "*",
                            event_kind=(
                                FeedEventKind.SNAPSHOT
                                if channel in {"bbo", "l2Book"}
                                else FeedEventKind.EVENT
                            ),
                            raw_payload=raw,
                            exchange_ts_ms=exchange_ts_ms,
                            received_ts_ms=received_ts_ms,
                            local_monotonic_ns=received_mono_ns,
                            connection_id=connection_id,
                            sequence=sequence,
                            reconnect_count=stats["reconnexions_hl"],
                            gap_count=stats["trous"],
                            provenance=hl_provenance(channel),
                        )
                        queue_raw(envelope)

                        asset_ctx = parser_active_asset_ctx_hl(message)
                        if asset_ctx and asset_ctx["coin"] in coins_set:
                            asset_ctx = {
                                **asset_ctx,
                                "observed_receive_ts_ms": received_ts_ms,
                                "observed_mono_ns": received_mono_ns,
                                "connection_id": connection_id,
                            }
                            hl_asset_ctx[asset_ctx["coin"]] = asset_ctx
                            envelope.parsed_summary = {
                                **asset_ctx,
                                "timestamp_basis": "local_receive_time",
                                "exchange_timestamp_available": False,
                                "data_gate_ready": False,
                            }
                            continue

                        quote = parser_bbo_hl(message)
                        if quote and quote["coin"] in coins_set:
                            gate = quality_gates[("bbo", quote["coin"])]
                            gate.mark_heartbeat(received_ts_ms=received_ts_ms)
                            quality = gate.ingest_book_snapshot(
                                bids=[{"px": quote["bid"], "sz": quote["bid_sz"]}],
                                asks=[{"px": quote["ask"], "sz": quote["ask_sz"]}],
                                exchange_ts_ms=int(quote["ts_ex"] or received_ts_ms),
                                received_ts_ms=received_ts_ms,
                                event_id=stable_event_id(message),
                                sequence=sequence,
                            )
                            envelope.parsed_summary = {
                                "best_bid": quote["bid"],
                                "best_ask": quote["ask"],
                                "bid_size": quote["bid_sz"],
                                "ask_size": quote["ask_sz"],
                                "feed_quality_score": quality.feed_quality_score,
                                "data_gate_ready": quality.ready,
                                "quality_reasons": list(quality.reasons),
                                "asset_ctx": latest_hl_asset_ctx(
                                    quote["coin"],
                                    received_ts_ms=received_ts_ms,
                                ),
                                "instrument_metadata": hl_instrument_meta.get(quote["coin"]),
                            }
                            mag.maj_hl(
                                quote,
                                recu_mono_ns=received_mono_ns,
                                recu_wall_ms=received_ts_ms,
                                connection_id=connection_id,
                                sequence=sequence,
                            )
                            tape.append(
                                {
                                    "venue": "HL",
                                    "coin": quote["coin"],
                                    "recu_ns": received_mono_ns,
                                    "mid": (quote["bid"] + quote["ask"]) / 2,
                                    "bid": quote["bid"],
                                    "ask": quote["ask"],
                                    "bid_sz": quote["bid_sz"],
                                    "ask_sz": quote["ask_sz"],
                                    "ts_wall_ms": received_ts_ms,
                                    "recv_wall_ts_ms": received_ts_ms,
                                    "connection_id": connection_id,
                                    "sequence": sequence,
                                    "event_id": stable_event_id(message),
                                    "ts_ex": quote["ts_ex"],
                                }
                            )
                            continue

                        book = parser_l2_hl(message)
                        if book and book["coin"] in coins_set:
                            stats["frames_l2_hl"] += 1
                            gate = quality_gates[("l2Book", book["coin"])]
                            gate.mark_heartbeat(received_ts_ms=received_ts_ms)
                            quality = gate.ingest_book_snapshot(
                                bids=book["bids"],
                                asks=book["asks"],
                                exchange_ts_ms=book["ts_ex"] or received_ts_ms,
                                received_ts_ms=received_ts_ms,
                                event_id=stable_event_id(message),
                                sequence=sequence,
                            )
                            try:
                                bid_depth_usd = sum(
                                    float(level["px"]) * float(level["sz"])
                                    for level in book["bids"]
                                )
                                ask_depth_usd = sum(
                                    float(level["px"]) * float(level["sz"])
                                    for level in book["asks"]
                                )
                            except (KeyError, TypeError, ValueError):
                                bid_depth_usd = ask_depth_usd = 0.0
                            envelope.parsed_summary = {
                                "bid_levels": len(book["bids"]),
                                "ask_levels": len(book["asks"]),
                                "bid_depth_usd": round(bid_depth_usd, 6),
                                "ask_depth_usd": round(ask_depth_usd, 6),
                                "feed_quality_score": quality.feed_quality_score,
                                "data_gate_ready": quality.ready,
                                "quality_reasons": list(quality.reasons),
                                "asset_ctx": latest_hl_asset_ctx(
                                    book["coin"],
                                    received_ts_ms=received_ts_ms,
                                ),
                                "instrument_metadata": hl_instrument_meta.get(book["coin"]),
                            }
                            continue

                        trades = parser_trades_hl(message)
                        if trades:
                            stats["frames_trades_hl"] += 1
                            quality_by_coin: dict[str, dict[str, Any]] = {}
                            for trade in trades:
                                trade_coin = str(trade.get("coin") or coin_name).strip()
                                gate = quality_gates.get(("trades", trade_coin))
                                if gate is None:
                                    continue
                                gate.mark_heartbeat(received_ts_ms=received_ts_ms)
                                trade_ts = int(float(trade.get("time") or received_ts_ms))
                                trade_id = (
                                    f"{trade_ts}|{trade_coin}|"
                                    f"{trade.get('tid', trade.get('hash', ''))}"
                                )
                                quality = gate.ingest_event(
                                    payload=trade,
                                    exchange_ts_ms=trade_ts,
                                    received_ts_ms=received_ts_ms,
                                    event_id=trade_id,
                                )
                                quality_by_coin[trade_coin] = {
                                    "feed_quality_score": quality.feed_quality_score,
                                    "data_gate_ready": quality.ready,
                                    "quality_reasons": list(quality.reasons),
                                }
                            envelope.parsed_summary = {
                                "trade_count": len(trades),
                                "quality_by_coin": quality_by_coin,
                                "asset_ctx_by_coin": {
                                    trade_coin: latest_hl_asset_ctx(
                                        trade_coin,
                                        received_ts_ms=received_ts_ms,
                                    )
                                    for trade_coin in quality_by_coin
                                },
                                "instrument_metadata_by_coin": {
                                    trade_coin: hl_instrument_meta.get(trade_coin)
                                    for trade_coin in quality_by_coin
                                },
                            }
            except Exception:  # noqa: BLE001 - reconnect only after a real failure
                stats["reconnexions_hl"] += 1
                await asyncio.sleep(1.0)

    inv = {s.upper(): c for c, s in sym.items()}

    async def binance_bt():
        nonlocal bin_bbo_connection_serial
        # bookTicker (entrée exécutable) sur SA connexion. Séparée de l'aggTrade : la très haute
        # fréquence du bookTicker ne peut plus AFFAMER l'aggTrade (cause probable des 0 trades captés).
        streams = "/".join(f"{symbol.lower()}@bookTicker" for symbol in sym.values())
        endpoint_index = 0
        while True:
            endpoint = BINANCE_PUBLIC_WS_CANDIDATES[
                endpoint_index % len(BINANCE_PUBLIC_WS_CANDIDATES)
            ]
            stats["binance_bbo_ws_url"] = endpoint
            try:
                async with websockets.connect(
                    f"{endpoint}?streams={streams}",
                    ping_interval=20,
                ) as ws:
                    stats["binance_bbo_last_error"] = ""
                    bin_bbo_connection_serial += 1
                    connection_id = (
                        f"bin-bbo-{int(time.time() * 1000)}-{bin_bbo_connection_serial}"
                    )
                    async for raw in ws:
                        r = time.monotonic_ns()
                        recv_wall_ms = int(time.time() * 1000)
                        gap_ms = (
                            (r - stats["dernier_bin_ns"]) / 1e6
                            if stats["dernier_bin_ns"]
                            else 0.0
                        )
                        if gap_ms > GAP_MS:
                            stats["trous"] += 1
                            queue_raw(
                                TickEnvelope(
                                    source_id="binance_usdm_public_readonly",
                                    channel="connection",
                                    instrument="*",
                                    event_kind=FeedEventKind.GAP,
                                    raw_payload={
                                        "gap_ms": round(gap_ms, 3),
                                        "reason": "BINANCE_BBO_WS_TEMPORAL_GAP",
                                    },
                                    received_ts_ms=recv_wall_ms,
                                    local_monotonic_ns=r,
                                    connection_id=connection_id,
                                    reconnect_count=stats["reconnexions_bin"],
                                    gap_count=stats["trous"],
                                    provenance={
                                        "url": endpoint,
                                        "network": "mainnet",
                                        "access": "read_only",
                                        "transport": "websocket",
                                        "authenticated": False,
                                    },
                                )
                            )
                        stats["dernier_bin_ns"] = r
                        stats["raw_frames_received"] += 1
                        message = json.loads(raw)
                        q = parser_bookticker_binance(message)
                        if q and q["symbol"] in inv:
                            stats["frames_bookticker"] += 1
                            coin_name = inv[q["symbol"]]
                            sequence = next_sequence("binance_bbo", coin_name)
                            queue_raw(
                                TickEnvelope(
                                    source_id="binance_usdm_public_readonly",
                                    channel="bbo",
                                    instrument=coin_name,
                                    # Binance bookTicker carries the complete top-of-book state.
                                    event_kind=FeedEventKind.SNAPSHOT,
                                    # Keep the already-decoded wire frame as text. Retaining its
                                    # Python dict for every queued trade/BBO event multiplies RAM;
                                    # TickEnvelope accepts the original frame without schema loss.
                                    raw_payload=raw,
                                    exchange_ts_ms=(
                                        int(q["ts_ex"]) if q.get("ts_ex") else None
                                    ),
                                    received_ts_ms=recv_wall_ms,
                                    local_monotonic_ns=r,
                                    connection_id=connection_id,
                                    sequence=(
                                        int(q["update_id"])
                                        if q.get("update_id") is not None
                                        else sequence
                                    ),
                                    reconnect_count=stats["reconnexions_bin"],
                                    gap_count=stats["trous"],
                                    provenance={
                                        "url": endpoint,
                                        "network": "mainnet",
                                        "access": "read_only",
                                        "transport": "websocket",
                                        "authenticated": False,
                                        "channel_semantics": "full_top_of_book",
                                    },
                                    parsed_summary={
                                        **binance_depth_collector.clock_evidence(),
                                        "best_bid": q["bid"],
                                        "best_ask": q["ask"],
                                        "bid_size": q["bid_sz"],
                                        "ask_size": q["ask_sz"],
                                        "update_id": q.get("update_id"),
                                        "data_gate_ready": False,
                                    },
                                )
                            )
                            mag.maj_binance(
                                q,
                                coin_name,
                                recu_mono_ns=r,
                                recu_wall_ms=recv_wall_ms,
                                connection_id=connection_id,
                                sequence=sequence,
                            )
                            tape.append(
                                build_binance_bbo_tape_record(
                                    q,
                                    coin=coin_name,
                                    recu_ns=r,
                                    recv_wall_ms=recv_wall_ms,
                                    connection_id=connection_id,
                                    sequence=sequence,
                                )
                            )
            except Exception as exc:  # noqa: BLE001 — reconnecte SEULEMENT sur panne
                stats["reconnexions_bin"] += 1
                stats["binance_bbo_last_error"] = (
                    f"{type(exc).__name__}: {exc}"
                )[:500]
                endpoint_index += 1
                await asyncio.sleep(1.0)

    async def binance_ag():
        nonlocal bin_trade_connection_serial
        # TRADES = le CHOC exécutable (jamais le mid, qui reste un simple CONTRÔLE dans lead_lag).
        # Depuis le split Binance USD-M 2026, le flux marché officiel est <symbol>@aggTrade
        # sur /market. Le parseur accepte encore "trade" pour compatibilité historique.
        streams = "/".join(f"{symbol.lower()}@aggTrade" for symbol in sym.values())
        endpoint_index = 0
        while True:
            endpoint = BINANCE_MARKET_WS_CANDIDATES[
                endpoint_index % len(BINANCE_MARKET_WS_CANDIDATES)
            ]
            stats["binance_trade_ws_url"] = endpoint
            try:
                async with websockets.connect(
                    f"{endpoint}?streams={streams}",
                    ping_interval=20,
                ) as ws:
                    stats["binance_trade_last_error"] = ""
                    bin_trade_connection_serial += 1
                    connection_id = (
                        f"bin-trade-{int(time.time() * 1000)}-{bin_trade_connection_serial}"
                    )
                    async for raw in ws:
                        r = time.monotonic_ns()
                        recv_wall_ms = int(time.time() * 1000)
                        stats["raw_frames_received"] += 1
                        message = json.loads(raw)
                        t = parser_aggtrade_binance(message)
                        if t and t["symbol"] in inv:
                            stats["frames_trades"] += 1
                            coin_name = inv[t["symbol"]]
                            sequence = next_sequence("binance_trade", coin_name)
                            queue_raw(
                                TickEnvelope(
                                    source_id="binance_usdm_public_readonly",
                                    channel="trades",
                                    instrument=coin_name,
                                    event_kind=FeedEventKind.EVENT,
                                    raw_payload=raw,
                                    exchange_ts_ms=(
                                        int(t["ts_ex"]) if t.get("ts_ex") else None
                                    ),
                                    received_ts_ms=recv_wall_ms,
                                    local_monotonic_ns=r,
                                    connection_id=connection_id,
                                    sequence=sequence,
                                    reconnect_count=stats["reconnexions_bin"],
                                    gap_count=stats["trous"],
                                    provenance={
                                        "url": endpoint,
                                        "network": "mainnet",
                                        "access": "read_only",
                                        "transport": "websocket",
                                        "authenticated": False,
                                        "channel_semantics": "event_stream",
                                    },
                                    parsed_summary={
                                        **binance_depth_collector.clock_evidence(),
                                        "price": t["px"],
                                        "size": t["sz"],
                                        "aggressor_side": t["side"],
                                        "data_gate_ready": False,
                                    },
                                )
                            )
                            trade_event = {
                                "venue": "BIN_TRADE",
                                "coin": coin_name,
                                "recu_ns": r,
                                "px": t["px"],
                                "sz": t["sz"],
                                "side": t["side"],
                                "ts_wall_ms": recv_wall_ms,
                                "recv_wall_ts_ms": recv_wall_ms,
                                "connection_id": connection_id,
                                "sequence": sequence,
                                "event_id": (
                                    f"bin-trade:{t['symbol']}:"
                                    f"{t.get('ts_ex') or recv_wall_ms}:{sequence}"
                                ),
                                "ts_ex": t["ts_ex"],
                            }
                            tape.append(trade_event)
                            checkpoint = lead_lag_checkpoint_detector.observe(
                                coin=coin_name,
                                price=t["px"],
                                received_monotonic_ns=r,
                                received_wall_ms=recv_wall_ms,
                                event_id=trade_event["event_id"],
                            )
                            if checkpoint is not None:
                                try:
                                    lead_lag_checkpoint_queue.put_nowait(checkpoint)
                                    stats["lead_lag_checkpoint_requests"] += 1
                                except asyncio.QueueFull:
                                    stats["lead_lag_checkpoint_drops"] += 1
                            dispatch_lead_lag_trade(
                                lead_lag_runtime,
                                trade_event,
                                mag.hl.get(coin_name),
                                now_ms=recv_wall_ms,
                            )
            except Exception as exc:  # noqa: BLE001
                stats["reconnexions_bin"] += 1
                stats["binance_trade_last_error"] = (
                    f"{type(exc).__name__}: {exc}"
                )[:500]
                endpoint_index += 1
                await asyncio.sleep(1.0)

    async def lead_lag_checkpoint_worker() -> None:
        """Persist post-shock public L2 evidence without blocking either WS."""

        async with HyperliquidInfoClient(
            INFO_HL,
            timeout_seconds=2.0,
            max_retries=0,
        ) as client:
            while True:
                request = await lead_lag_checkpoint_queue.get()
                try:
                    payload = await client.l2_book(request.coin)
                    received_mono_ns = time.monotonic_ns()
                    received_ts_ms = int(time.time() * 1000)
                    book = validate_l2_book_payload(
                        payload,
                        expected_coin=request.coin,
                    )
                    message = book.wrapped_message(request)
                    sequence = next_sequence("l2Book", request.coin)
                    gate = quality_gates[("l2Book", request.coin)]
                    gate.mark_heartbeat(received_ts_ms=received_ts_ms)
                    quality = gate.ingest_book_snapshot(
                        bids=book.bids,
                        asks=book.asks,
                        exchange_ts_ms=book.exchange_ts_ms,
                        received_ts_ms=received_ts_ms,
                        event_id=stable_event_id(message),
                        sequence=sequence,
                    )
                    latency_ms = max(
                        0.0,
                        (received_mono_ns - request.trigger_monotonic_ns) / 1_000_000.0,
                    )
                    queue_raw(
                        TickEnvelope(
                            source_id="hyperliquid_mainnet_readonly",
                            channel="l2Book",
                            instrument=request.coin,
                            event_kind=FeedEventKind.SNAPSHOT,
                            raw_payload=message,
                            exchange_ts_ms=book.exchange_ts_ms,
                            received_ts_ms=received_ts_ms,
                            local_monotonic_ns=received_mono_ns,
                            connection_id="hl-info-lead-lag-checkpoint",
                            sequence=sequence,
                            reconnect_count=stats["reconnexions_hl"],
                            gap_count=stats["trous"],
                            provenance={
                                "url": INFO_HL,
                                "endpoint": "/info",
                                "request_type": "l2Book",
                                "network": "mainnet",
                                "access": "read_only",
                                "transport": "http",
                                "authenticated": False,
                                "purpose": "lead_lag_causal_checkpoint",
                                "trigger": request.as_dict(),
                            },
                            parsed_summary={
                                "bid_levels": len(book.bids),
                                "ask_levels": len(book.asks),
                                "bid_depth_usd": round(book.bid_depth_usd, 6),
                                "ask_depth_usd": round(book.ask_depth_usd, 6),
                                "checkpoint_latency_ms": round(latency_ms, 3),
                                "feed_quality_score": quality.feed_quality_score,
                                "data_gate_ready": quality.ready,
                                "quality_reasons": list(quality.reasons),
                            },
                        )
                    )
                    stats["lead_lag_checkpoint_captures"] += 1
                    stats["lead_lag_checkpoint_last_latency_ms"] = round(latency_ms, 3)
                    stats["lead_lag_checkpoint_last_error"] = ""
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - fail closed, keep collector alive
                    stats["lead_lag_checkpoint_failures"] += 1
                    stats["lead_lag_checkpoint_last_error"] = (
                        f"{type(exc).__name__}: {exc}"
                    )[:500]
                finally:
                    lead_lag_checkpoint_queue.task_done()

    # 13/12/2026 : la file brute a SA tâche de vidange. Avant, elle n'était vidée qu'une fois par tour de
    # ecrire_et_superviser, APRÈS les ajouts avec fsync (bbo_synchro, bandes, scellement) : un disque lent
    # retenait la vidange, et la file (environ 18 s de réserve) débordait par rafales. Ici, les lots pleins
    # s'enchaînent sans attendre ; sinon, un lot toutes les 0,25 s comme avant (pas plus de fsync). Seule cette
    # tâche écrit dans `dataset` pendant la collecte ; à l'arrêt elle est attendue, jamais annulée en plein lot.
    arret_vidange = asyncio.Event()

    def canoniser_et_ajouter(durable_records: list[dict[str, Any]]) -> tuple[int, int]:
        """Même calcul et même ordre qu'avant, mais appelé dans un fil (13/12/2026) : avec des lots qui prennent
        toute la file, une empreinte par ligne sur la boucle principale l'aurait tenue plusieurs secondes."""
        canonical_results = [canonicalize_tick_record(record) for record in durable_records]
        canonical_events = [
            result.event for result in canonical_results if result.event is not None
        ]
        rejetes = sum(1 for result in canonical_results if result.event is None)
        return canonical_writer.append(canonical_events), rejetes

    async def vider_la_file_brute():
        while True:
            if raw_queue:
                batch = take_raw_batch()                       # toute la file : un seul tour de fsync
                durable_records = await asyncio.to_thread(
                    dataset.append_batch_records,
                    batch,
                )
                stats["raw_records_written"] += len(durable_records)
                ecrits, rejetes = await asyncio.to_thread(canoniser_et_ajouter, durable_records)
                stats["canonical_events_rejected"] += rejetes
                stats["canonical_events_written"] += ecrits
            if arret_vidange.is_set():
                if not raw_queue:
                    return
            elif (
                len(raw_queue) < VIDANGE_SANS_ATTENTE_LIGNES
                and raw_queue.estimated_bytes < VIDANGE_SANS_ATTENTE_OCTETS
            ):
                await asyncio.sleep(0.25)

    async def ecrire_et_superviser():
        while True:
            await asyncio.sleep(0.25)
            now_ns = time.monotonic_ns()
            snaps = [s for c in sym if (s := mag.snapshot(c, now_mono_ns=now_ns, ts_wall_ms=time.time() * 1000))]
            # une paire connue mais rejetée (périmée/désynchro) = donnée rejetée -> on la compte
            stats["rejets"] += sum(1 for c in sym if (mag.hl.get(c) and mag.bin.get(c)) and c not in {s["coin"] for s in snaps})
            if snaps:
                propres = CF.collecter_proprement(snaps, source="bbo_hl_bin",
                                                  champs_cle=("coin", "ts_ms"), cache=cache)
                # 13/12/2026 : écritures (avec fsync) hors du fil principal ; une ouverture de fichier sur disque
                # saturé y tenait toute la boucle (jusqu'à 20 s relevées). Même ordre : chaque écriture est attendue,
                # et cette tâche est le seul écrivain de ces fichiers.
                stats["ecrits"] += await asyncio.to_thread(CF.append_jsonl, root / SORTIE, propres)
                certified = []
                for row in propres:
                    event_id = str(row.get("event_id") or "")
                    if (
                        row.get("atomic_bbo_certified") is True
                        and event_id
                        and atomic_bbo_cache.neuf(event_id)
                    ):
                        certified.append(row)
                if certified:
                    stats["certified_atomic_bbo_written"] += await asyncio.to_thread(
                        CF.append_jsonl,
                        root / ATOMIC_BBO_TAPE,
                        certified,
                    )
            if tape:                                           # flush de la TAPE brute (lead-lag fin)
                tape_batch = list(tape)
                tape.clear()
                await asyncio.to_thread(CF.append_jsonl, root / TAPE, tape_batch)
                # scelle un shard gz immuable si la tape est pleine ; 80 Mio compressés HORS du fil principal. La
                # tape n'est écrite que par cette tâche, qui attend la fin du scellement avant son prochain flush.
                if await asyncio.to_thread(sceller_shard, root):
                    stats["shards_scelles"] += 1
            if tache_vidange.done():
                # 13/12/2026 : la vidange de la file brute ne s'arrête jamais seule pendant la collecte. Son
                # erreur arrête le collecteur comme avant (son lanceur le relance) : jamais de file morte en silence.
                tache_vidange.result()
                raise RuntimeError("VIDANGE_DE_LA_FILE_BRUTE_ARRETEE")
            duree_s = (now_ns - stats["debut_mono_ns"]) / 1e9
            if _interval_due(
                now_ns,
                publication_diagnostics["quality_ns"],
                FEED_QUALITY_PUBLISH_INTERVAL_S,
            ):
                now_wall_ms = int(time.time() * 1000)
                feed_snapshots = {
                    f"hyperliquid:{channel}:{coin}": gate.snapshot(
                        now_ms=now_wall_ms
                    ).as_dict()
                    for (channel, coin), gate in quality_gates.items()
                }
                quality_payload = {
                    "schema_version": "hypersmart.feed_quality.v1",
                    "generated_at_ms": now_wall_ms,
                    "feeds": feed_snapshots,
                    "ready_feeds": sum(
                        1 for snapshot in feed_snapshots.values() if snapshot["ready"]
                    ),
                    "total_feeds": len(feed_snapshots),
                    "raw_queue_depth": len(raw_queue),
                    "raw_queue_estimated_bytes": raw_queue.estimated_bytes,
                    "raw_queue_estimated_byte_limit": raw_queue.max_estimated_bytes,
                    "raw_queue_drops": stats["raw_queue_drops"],
                    "raw_queue_oversized": stats["raw_queue_oversized"],
                    "lead_lag_causal_checkpoints": {
                        "pending": lead_lag_checkpoint_queue.qsize(),
                        "requests": stats["lead_lag_checkpoint_requests"],
                        "captures": stats["lead_lag_checkpoint_captures"],
                        "failures": stats["lead_lag_checkpoint_failures"],
                        "drops": stats["lead_lag_checkpoint_drops"],
                        "last_latency_ms": stats["lead_lag_checkpoint_last_latency_ms"],
                        "last_error": stats["lead_lag_checkpoint_last_error"],
                        "endpoint": "/info",
                        "access": "read_only",
                    },
                    "binance_deep_l2": {
                        **binance_depth_collector.health(),
                        "latest_symbols": len(binance_l2_latest),
                    },
                    "binance_market_context": binance_market_context_collector.health(),
                    "dataset": dataset.stats(),
                    "canonical_events": {
                        "path": str(canonical_writer.path),
                        "written": canonical_writer.written,
                        "duplicates": canonical_writer.duplicates,
                        "rejected_by_quality_gate": stats["canonical_events_rejected"],
                    },
                    "read_only": True,
                    "real_execution": False,
                }
                await asyncio.to_thread(
                    CF.ecrire_atomique,
                    root / FEED_QUALITY,
                    json.dumps(quality_payload, ensure_ascii=False),
                )
                publication_diagnostics["feed_snapshots"] = feed_snapshots
                publication_diagnostics["quality_payload"] = quality_payload
                publication_diagnostics["quality_ns"] = now_ns

            if _interval_due(
                now_ns,
                publication_diagnostics["heartbeat_ns"],
                BBO_HEARTBEAT_PUBLISH_INTERVAL_S,
            ):
                feed_snapshots = publication_diagnostics["feed_snapshots"]
                quality_payload = publication_diagnostics["quality_payload"]
                hb = {"ts": time.time(), "duree_continue_s": round(duree_s, 1), **stats,
                      "taux_rejet": round(stats["rejets"] / max(1, stats["ecrits"] + stats["rejets"]), 4),
                      # 22/11/2026 : `taux_rejet` ne compte que les paires BBO atomiques. Le 22/11 il valait
                      # 0.0 pendant que 76 251 evenements canoniques sur 90 269 (84 %) etaient refuses par la
                      # porte de qualite. Ce second taux dit ce que l'autre taisait ; `None` = rien a juger.
                      "taux_rejet_canonique": (
                          round(stats["canonical_events_rejected"]
                                / (stats["canonical_events_written"] + stats["canonical_events_rejected"]), 4)
                          if (stats["canonical_events_written"] + stats["canonical_events_rejected"]) > 0 else None),
                      "raw_queue_depth": len(raw_queue),
                      "raw_queue_estimated_bytes": raw_queue.estimated_bytes,
                      "raw_queue_estimated_byte_limit": raw_queue.max_estimated_bytes,
                      "feed_quality_ready": quality_payload["ready_feeds"],
                      "feed_quality_total": quality_payload["total_feeds"],
                      "binance_clock_sync": binance_depth_collector.clock_evidence(),
                      "binance_deep_l2": binance_depth_collector.health(),
                      "tick_dataset": dataset.stats()}
                await asyncio.to_thread(
                    CF.ecrire_atomique,
                    root / HEARTBEAT,
                    json.dumps(hb, ensure_ascii=False),
                )
                publication_diagnostics["heartbeat_ns"] = now_ns

            if _interval_due(
                now_ns,
                heartbeat_canonique["dernier_ts_ns"],
                BBO_HEARTBEAT_PUBLISH_INTERVAL_S,
            ):
                total_ecrit = int(stats["canonical_events_written"])
                delta_ecrit = max(0, total_ecrit - int(heartbeat_canonique["dernier_ecrit"]))
                exchange_timestamps = [
                    int(snapshot["last_exchange_ts_ms"])
                    for snapshot in feed_snapshots.values()
                    if snapshot.get("last_exchange_ts_ms") is not None
                ]
                # 13/12/2026 08:30 : relevé : 6 s d'affilée dans cette écriture (verrou + remplacement de fichier,
                # disque saturé), pendant une rafale de pertes. Elle passe par un fil, comme les autres.
                await asyncio.to_thread(
                    HB.battre,
                    root,
                    "bbo-collector",
                    pid=os.getppid(),
                    n_ecrites=delta_ecrit,
                    dernier_exchange_ts=max(exchange_timestamps) if exchange_timestamps else None,
                    souscription_ack=bool(stats["raw_frames_received"]),
                    note=f"{total_ecrit} canonical market events",
                    metriques={
                        "gaps_critiques": int(stats["raw_queue_drops"]),
                        "reconnects": int(stats["reconnexions_hl"]),
                        "stale": not bool(stats["raw_frames_received"]),
                    },
                )
                heartbeat_canonique["dernier_ecrit"] = total_ecrit
                heartbeat_canonique["dernier_ts_ns"] = now_ns
            if duration_s > 0 and duree_s >= float(duration_s):
                return
            marq = await asyncio.to_thread(_lire_marqueur, marqueur0)
            if marq != marqueur0:                              # anti-orphelin : la session a changé -> stop
                return

    # 🔴 SORTIE PROPRE (bug corrige le 23/07). Avant : `gather(hl, binance_bt, binance_ag, superviseur)`.
    # Quand le superviseur RETOURNE (marqueur de session change), les 3 coroutines WS tournaient a
    # l'INFINI via gather -> le process ne mourait JAMAIS -> a la relance suivante, un ZOMBIE gardait
    # les WS ouverts et le heartbeat/tape se figeait (« fichier utilise par un autre processus »).
    # Desormais on n'attend QUE le superviseur, puis on ANNULE les WS -> le process sort et libere tout.
    taches = [
        asyncio.create_task(c())
        for c in (hl, binance_bt, binance_ag, lead_lag_checkpoint_worker)
    ]
    if sym:
        taches.append(asyncio.create_task(binance_depth()))
        taches.append(asyncio.create_task(binance_market_context()))
    tache_vidange = asyncio.create_task(vider_la_file_brute())   # hors de `taches` : jamais annulée
    try:
        await ecrire_et_superviser()
    finally:
        for t in taches:
            t.cancel()
        await asyncio.gather(*taches, return_exceptions=True)
        try:
            funding_rows = await fetch_hyperliquid_funding_settlements(
                coins,
                start_ms=collection_start_wall_ms,
                end_ms=int(time.time() * 1000),
            )
            for funding_envelope in funding_rows:
                queue_raw(funding_envelope)
            stats["hl_funding_settlements"] = len(funding_rows)
            stats["hl_funding_history_error"] = ""
        except Exception as exc:  # bounded public backfill; absence stays observable
            stats["hl_funding_history_error"] = (
                f"{type(exc).__name__}: {exc}"
            )[:500]
        try:
            binance_funding_rows = await fetch_binance_funding_settlements(
                sym.values(),
                start_ms=collection_start_wall_ms,
                end_ms=int(time.time() * 1000),
            )
            for funding_envelope in binance_funding_rows:
                queue_raw(funding_envelope)
            stats["binance_funding_settlements"] = len(binance_funding_rows)
            stats["binance_funding_history_error"] = ""
        except Exception as exc:
            stats["binance_funding_history_error"] = (
                f"{type(exc).__name__}: {exc}"
            )[:500]
        # la vidange finit son lot en cours et vide la file (règlements de funding compris), puis s'arrête ;
        # la boucle ci-dessous ne reprend qu'ensuite : jamais deux écrivains dans `dataset`.
        arret_vidange.set()
        try:
            await asyncio.shield(tache_vidange)
        except Exception as exc:  # noqa: BLE001 - déjà remontée par ecrire_et_superviser ; on vide quand même
            stats["raw_drain_error"] = f"{type(exc).__name__}: {exc}"[:500]
        while raw_queue:
            batch = take_raw_batch()
            durable_records = await asyncio.to_thread(
                dataset.append_batch_records,
                batch,
            )
            stats["raw_records_written"] += len(durable_records)
            canonical_results = [
                canonicalize_tick_record(record) for record in durable_records
            ]
            canonical_events = [
                result.event for result in canonical_results if result.event is not None
            ]
            stats["canonical_events_rejected"] += sum(
                1 for result in canonical_results if result.event is None
            )
            stats["canonical_events_written"] += await asyncio.to_thread(
                canonical_writer.append,
                canonical_events,
            )
        # 13/12/2026 : le lead-lag écrit en fond ; son fil (démon) écrit ce qui reste AVANT la fin du processus.
        if not await asyncio.to_thread(lead_lag_runtime.fermer_ecritures):
            print("[bbo] ecritures du lead-lag non terminees a l'arret (voir son statut)", flush=True)
        await asyncio.to_thread(dataset.rotate_all)
        collector_version = (
            str(os.getenv("ALINA_COLLECTOR_VERSION") or "").strip()
            or str(os.getenv("GITHUB_SHA") or "").strip()
            or "unversioned"
        )
        await asyncio.to_thread(
            build_bundle,
            root / TICK_DATASET_DIR,
            root / "runtime" / "data" / "dataset_v2_bundle" / "bbo",
            collector_version=collector_version,
            compact_target_bytes=64 * 1024 * 1024,
            replay_admission_only=True,
        )


def main(argv: list[str] | None = None) -> int:  # pragma: no cover
    import argparse
    import asyncio
    p = argparse.ArgumentParser(description="Collecteur BBO rapide HL/Binance (PERSISTANT, lecture seule).")
    p.add_argument("--root", default=".")
    p.add_argument("--coins", default="AUTO")   # AUTO = majors + coins fréquents des liquidations (journal)
    p.add_argument(
        "--coin-shard-count",
        type=int,
        default=1,
        help="Découpe déterministe des marchés HL/Binance sur N runners.",
    )
    p.add_argument(
        "--coin-shard-index",
        type=int,
        default=0,
        help="Index 0-based du shard de marchés à collecter.",
    )
    p.add_argument(
        "--duration-s",
        type=float,
        default=0.0,
        help="0 = persistant; >0 = arrêt propre après cette durée (runner GitHub).",
    )
    a = p.parse_args(argv)
    if a.coins.strip().upper() == "AUTO":
        # Wider universe = more independent trades/day across more markets,
        # which shortens the calendar time needed to reach a statistically
        # measurable Copy-Vault edge. 8 majors + top-40 liquidation coins
        # (+ promoted lead-lag) ~= 45-50 instruments, well within HL's per-
        # connection subscription budget (3 streams/coin).
        requested_coins = coins_couverture(a.root, k=40)
    else:
        requested_coins = [c.strip() for c in a.coins.split(",") if c.strip()]
    try:
        hl_meta_receive_mono_ns = time.monotonic_ns()
        hl_meta = charger_meta_hyperliquid()
        hl_meta_received_ts_ms = int(time.time() * 1000)
        universe = extraire_symboles_hyperliquid(hl_meta)
        coins, rejected = resoudre_symboles_hyperliquid(requested_coins, universe)
        coin_shard_count = max(1, int(a.coin_shard_count))
        coin_shard_index = int(a.coin_shard_index)
        if not 0 <= coin_shard_index < coin_shard_count:
            print("[bbo] --coin-shard-index hors borne.", flush=True)
            return 2
        coins = coins[coin_shard_index::coin_shard_count]
    except Exception as exc:  # noqa: BLE001 - required live source must fail visibly
        print(f"[bbo] /info meta indisponible ou invalide: {exc!r}", flush=True)
        return 2
    if rejected:
        print(
            f"[bbo] marches ignorees (absentes de /info meta): {', '.join(rejected)}",
            flush=True,
        )
    if not coins:
        print("[bbo] aucune marche Hyperliquid valide a surveiller.", flush=True)
        return 2
    try:                                                     # 🔴 sans `websockets`, RIEN ne se collecte
        import websockets  # noqa: F401
    except ImportError:
        print("[bbo] MODULE `websockets` MANQUANT -> lance:  pip install websockets  (collecteur inactif "
              "tant qu'il n'est pas installe).", flush=True)
        return 0
    print(
        f"[bbo] demarrage PERSISTANT : {len(coins)} coins, WS HL bbo+l2Book+trades + "
        "Binance bookTicker+depth100ms+trades+mark/funding/OI/liquidations...",
        flush=True,
    )
    try:
        asyncio.run(
            _boucle(
                Path(a.root),
                coins,
                duration_s=max(0.0, float(a.duration_s)),
                hl_meta=hl_meta,
                hl_meta_received_ts_ms=hl_meta_received_ts_ms,
                hl_meta_receive_mono_ns=hl_meta_receive_mono_ns,
            )
        )
    except KeyboardInterrupt:
        return 0
    except Exception as exc:                                 # noqa: BLE001 — une panne DOIT etre visible
        import traceback
        print(f"[bbo] ARRET sur exception: {exc!r}", flush=True)
        traceback.print_exc()
        return 1
    print("[bbo] boucle terminee (fin de session).", flush=True)
    return 0


def resume(root: str | Path = ".") -> dict[str, Any]:
    """État du BBO pour le rapport : durée continue, événements propres, taux de rejet, reconnexions."""
    p = Path(root) / HEARTBEAT
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"duree_continue_s": 0, "ecrits": 0, "taux_rejet": None, "verdict": "PAS_ENCORE_LANCE"}


__all__ = ["symbole_binance", "extraire_symboles_hyperliquid", "charger_meta_hyperliquid", "charger_symboles_hyperliquid",
           "resoudre_symboles_hyperliquid", "parser_bbo_hl", "parser_l2_hl", "parser_active_asset_ctx_hl", "parser_trades_hl",
           "parser_bookticker_binance", "parser_aggtrade_binance", "dispatch_lead_lag_trade",
           "MagasinBBO", "mesurer_lead_lag", "sceller_shard", "resume",
           "BoundedTickEnvelopeQueue", "_estimated_tick_envelope_bytes",
           "AGE_MAX_MS", "FENETRE_SYNCHRO_MS", "GAP_MS", "SHARD_OCTETS", "MAX_SHARDS",
           "SORTIE", "ATOMIC_BBO_TAPE", "FEED_QUALITY", "TICK_DATASET_DIR", "TICK_QUEUE_MAX",
           "TICK_QUEUE_MAX_BYTES", "TICK_QUEUE_BATCH_MAX_BYTES"]


if __name__ == "__main__":                                 # 🔴 MANQUAIT : sans ce garde, le script
    raise SystemExit(main())                               # definissait tout et sortait sans lancer main()
