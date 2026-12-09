"""CORPUS CANONIQUE 18 h (LOT18H-DATA-COMPLETE, Flo 26/07). Transforme les sources cataloguées en un corpus
RÉELLEMENT consommé par FAST_SCREEN et EXACT_REPLAY. Chaque événement conserve sa PROVENANCE complète et la
déduplication est SELON LA SOURCE (jamais « même coin+ts => doublon »). Comptabilise events lus/filtrés/
dédupliqués/utilisés + couverture. 0 réseau, 0 écriture sur les originaux.

Types couverts : L2/BBO, trades, OI/funding/asset context, liquidations, wallets/vaults/fills, décisions/
refus, positions/exécutions paper, logs. Les épisodes de marché (BBO + prix forward causaux) alimentent le
moteur exact ; les autres types sont normalisés et rendus disponibles avec leur lignée.
"""
from __future__ import annotations

from bisect import bisect_left
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import lecteurs_recherche as LEC  # noqa: E402

HORIZONS_MS = (100, 250, 500, 1000, 2000, 3000, 5000, 10000, 15000, 30000, 60000,
               120000, 300000, 900000, 1800000, 3600000)


def _publier_progression(callback, *, courant: int, total: int | None, detail: str, unite: str) -> None:
    if callback is None:
        return
    try:
        callback(courant=courant, total=total, detail=detail, unite=unite)
    except TypeError:
        callback(courant, total, detail)


def _num(d: dict, *cles):
    for k in cles:
        v = d.get(k)
        if isinstance(v, (int, float)):
            return float(v)
    return None


def _coin(d):
    c = d.get("coin") or d.get("symbol") or d.get("asset")
    return str(c).upper() if c else None


def classer_type(d: dict, source: str) -> str:
    """Type canonique d'un événement d'après ses champs (jamais deviné à partir du seul nom de fichier)."""
    if ("bid" in d and "ask" in d) or ("hl_bid" in d and "hl_ask" in d):
        return "BBO"
    if any(k in d for k in ("levels", "l2", "bids", "asks")):
        return "L2"
    if d.get("venue") in ("BIN_TRADE",) or (("px" in d or "price" in d) and ("side" in d or "sz" in d)):
        return "TRADE"
    if any(k in d for k in ("funding", "predicted_funding", "openInterest", "open_interest", "oi")):
        return "CTX"
    if d.get("liquidation") is not None or "liquidation" in str(d.get("kind", "")).lower():
        return "LIQUIDATION"
    if any(k in d for k in ("vault", "szi", "positions")):
        return "VAULT"
    if d.get("kind") in ("OPEN", "ADD", "REDUCE", "CLOSE", "FLIP") or "realized_net_pnl_usdc" in d:
        return "PAPER"
    if d.get("motif") or d.get("refus") or d.get("raison") or "gate" in str(d.get("kind", "")).lower():
        return "DECISION"
    return "AUTRE"


def provenance(d: dict, *, source: str, sha: str, offset, typ: str) -> dict:
    return {
        "source": source, "source_sha256": sha, "offset": offset, "type": typ, "coin": _coin(d),
        "run_id": d.get("run_id") or d.get("run"), "exchange_ts": _num(d, "exchange_ts", "ts_ex"),
        "recv_ts": _num(d, "recv_ts", "recu_ns", "ts_wall_ms"), "write_ts": _num(d, "write_ts"),
        "payload_hash": LEC.payload_hash(d), "reconnect_id": d.get("reconnect_id") or d.get("reconnect"),
        "isSnapshot": bool(d.get("isSnapshot") or d.get("is_snapshot")),
        "quality": _quality(d),
    }


def _quality(d: dict) -> list[str]:
    q = []
    b, a = _num(d, "bid", "hl_bid"), _num(d, "ask", "hl_ask")
    if b is not None and a is not None and a > 0 and b > a:
        q.append("CROSSED_BOOK")
    import math
    for k in ("bid", "ask", "px", "net_median_bps"):
        v = d.get(k)
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            q.append("NAN_INF")
    return q


def cle_dedup(d: dict, typ: str, prov: dict) -> tuple:
    """Clé de déduplication SELON LA SOURCE. Trades : tid/oid/hash sinon time+side+price+size. L2/BBO :
    coin+exchange_ts+payload_hash+reconnect_id+isSnapshot. Ne fusionne JAMAIS deux events sur le seul coin+ts."""
    if typ == "TRADE":
        for k in ("tid", "oid", "hash", "trade_id"):
            if d.get(k) is not None:
                return ("TRADE", d.get(k))
        return ("TRADE", prov["coin"], _num(d, "time", "ts_ms", "recu_ns"), d.get("side"),
                _num(d, "px", "price"), _num(d, "sz", "size"))
    if typ in ("BBO", "L2"):
        return (typ, prov["coin"], prov["exchange_ts"], prov["payload_hash"], prov["reconnect_id"], prov["isSnapshot"])
    return (typ, prov["payload_hash"])


def construire(
    sources: list[dict],
    *,
    root: Path,
    max_par_source: int | None = 200_000,
    progress_callback=None,
    stop_event=None,
) -> dict:
    """Lit les sources (chemins + format + sha), normalise, DÉDUPLIQUE selon la source, agrège par coin, et
    construit les épisodes BBO avec prix forward causaux. Rend {episodes, comptes, par_source, lineage_seeds}."""
    root = Path(root)
    vus = set()
    bbo_par_coin: dict[str, list] = {}
    comptes = {"lus": 0, "filtres": 0, "dedup": 0, "utilises": 0, "par_type": {}}
    par_source = {}
    lineage_seeds = []
    total_sources = len(sources)
    dernier_affichage = 0.0
    for numero_source, s in enumerate(sources, 1):
        if stop_event is not None and stop_event.is_set():
            comptes["arret_demande"] = True
            break
        fmt = s.get("format")
        chemin = root / s["chemin"] if not Path(s["chemin"]).is_absolute() else Path(s["chemin"])
        lecteur = LEC.LECTEURS.get(fmt)
        if lecteur is None or not chemin.exists():
            continue
        sha = s.get("sha256") or ""
        cs = {"lus": 0, "dedup": 0, "utilises": 0}
        try:
            it = lecteur(chemin, max_records=max_par_source)
            for offset, d in it:
                if stop_event is not None and stop_event.is_set():
                    comptes["arret_demande"] = True
                    break
                if not isinstance(d, dict) or d.get("_invalide"):
                    comptes["filtres"] += 1
                    continue
                comptes["lus"] += 1
                cs["lus"] += 1
                typ = classer_type(d, s["chemin"])
                comptes["par_type"][typ] = comptes["par_type"].get(typ, 0) + 1
                prov = provenance(d, source=s["chemin"], sha=sha, offset=offset, typ=typ)
                cle = cle_dedup(d, typ, prov)
                if cle in vus:
                    comptes["dedup"] += 1
                    cs["dedup"] += 1
                    continue
                vus.add(cle)
                comptes["utilises"] += 1
                cs["utilises"] += 1
                if typ == "BBO":
                    b, a = _num(d, "bid", "hl_bid"), _num(d, "ask", "hl_ask")
                    # 8/12/2026 : les VRAIES tailles du meilleur niveau (nos lignes BBO les portent) ; absentes = None
                    bs, az = _num(d, "bid_sz", "hl_bid_sz"), _num(d, "ask_sz", "hl_ask_sz")
                    ts = prov["recv_ts"] or prov["exchange_ts"]
                    if b and a and a > b > 0 and ts is not None:
                        c = prov["coin"] or "?"
                        bbo_par_coin.setdefault(c, []).append(
                            (float(ts) / (1e6 if ts > 1e14 else 1.0), b, a, prov,
                             bs if bs and bs > 0 else None, az if az and az > 0 else None)
                        )
                if len(lineage_seeds) < 50:
                    lineage_seeds.append(prov)
                maintenant = time.monotonic()
                if maintenant - dernier_affichage >= 0.5:
                    _publier_progression(
                        progress_callback,
                        courant=comptes["lus"],
                        total=None,
                        detail=(
                            f"normalisation source {numero_source}/{total_sources} "
                            f"{chemin.name} : {cs['lus']} événements"
                        ),
                        unite="evenements",
                    )
                    dernier_affichage = maintenant
        except Exception as e:  # noqa: BLE001 — une source illisible est comptée+EXCLUE, jamais ignorée en silence
            par_source[s["chemin"]] = {"erreur": str(e)[:120], "exclue": True}
            continue
        par_source[s["chemin"]] = cs
        _publier_progression(
            progress_callback,
            courant=comptes["lus"],
            total=None,
            detail=(
                f"source {numero_source}/{total_sources} terminée : "
                f"{cs['lus']} lus, {cs['utilises']} utiles, {cs['dedup']} doublons"
            ),
            unite="evenements",
        )
    episodes = _episodes_depuis_bbo(
        bbo_par_coin,
        progress_callback=progress_callback,
        stop_event=stop_event,
    )
    comptes["episodes"] = len(episodes)
    return {"episodes": episodes, "comptes": comptes, "par_source": par_source, "lineage_seeds": lineage_seeds}


def _episodes_depuis_bbo(bbo_par_coin: dict, *, progress_callback=None, stop_event=None) -> list[dict]:
    eps = []
    total_ticks = sum(len(ticks) for ticks in bbo_par_coin.values())
    faits = 0
    dernier_affichage = 0.0
    for coin, ticks in bbo_par_coin.items():
        if stop_event is not None and stop_event.is_set():
            break
        ticks.sort(key=lambda x: x[0])
        mids = [(ts, (b + a) / 2.0, b, a, prov, bs, az) for ts, b, a, prov, bs, az in ticks]
        timestamps = [ligne[0] for ligne in mids]
        for i, (ts, mid, bid, ask, prov, bid_sz, ask_sz) in enumerate(mids):
            if stop_event is not None and stop_event.is_set():
                break
            faits += 1
            fwd, fwd_b, fwd_a = {}, {}, {}
            for h in HORIZONS_MS:
                j = bisect_left(timestamps, ts + h, lo=i)
                if j < len(mids):
                    fwd[h] = mids[j][1]
                    fwd_b[h] = mids[j][2]                     # vrai BID futur du tick ultérieur (FWD_BOOK causal)
                    fwd_a[h] = mids[j][3]                     # vrai ASK futur -> exit exécutable, PROMOUVABLE
            if not fwd or mid <= 0:
                continue
            spread = (ask - bid) / mid
            # 8/12/2026 (« aucune donnée inventée ») : avant, bid_sz/ask_sz = 3000, file 200 et flux 600 INVENTÉS ; le
            # moteur d'exécution (durci le 6/12) refuse une profondeur complétée par hypothèse, donc TOUTE entrée
            # preneuse était non mesurable. Désormais : la profondeur est le meilleur niveau OBSERVÉ avec sa vraie
            # taille ; sans taille, pas de profondeur (non mesurable, dit) ; file et flux inconnus = None (le modèle
            # « faiseur » prudent ne remplit alors rien).
            episode = {"coin": coin, "regime": ("vol" if spread > 0.0006 else "calme"), "ts_ms": ts,
                       "bid": bid, "ask": ask, "bid_sz": bid_sz, "ask_sz": ask_sz,
                       "queue_devant_sz": None, "vol_traversant_sz": None,
                       "fees_bps": 1.5, "slippage_bps": 0.8, "impact_bps": 0.2, "latence_bps": 0.3,
                       "fwd_mid": fwd, "fwd_bid": fwd_b, "fwd_ask": fwd_a, "provenance": prov}
            if ask_sz:
                episode["asks"] = [[ask, ask_sz]]
            if bid_sz:
                episode["bids"] = [[bid, bid_sz]]
            eps.append(episode)
            maintenant = time.monotonic()
            if maintenant - dernier_affichage >= 0.5:
                _publier_progression(
                    progress_callback,
                    courant=faits,
                    total=total_ticks,
                    detail=(
                        f"reconstruction causale {coin} : {faits}/{total_ticks} ticks, "
                        f"{len(eps)} épisodes exploitables"
                    ),
                    unite="ticks",
                )
                dernier_affichage = maintenant
    _publier_progression(
        progress_callback,
        courant=faits,
        total=total_ticks,
        detail=f"reconstruction terminée : {len(eps)} épisodes sur {faits} ticks",
        unite="ticks",
    )
    return eps


__all__ = ["construire", "classer_type", "provenance", "cle_dedup", "HORIZONS_MS"]
