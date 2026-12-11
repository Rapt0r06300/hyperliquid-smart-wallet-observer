"""MOTEUR D'EXÉCUTION PROD-TRUTH (Flo 26/07, LABO-CONTINU-PROD-TRUTH PT-3/PT-6).

Prix RÉELLEMENT exécutables, PnL calculé DIRECTEMENT depuis entry_px/exit_px (jamais mid→mid avec un seul
demi-spread) :
  - taker LONG  : entrée = ASK (on croise), sortie = BID futur exécutable ;
  - taker SHORT : entrée = BID (on croise), sortie = ASK futur exécutable ;
  - maker       : entrée passive (BID pour long, ASK pour short) selon fraction de remplissage.
Le spread est donc PAYÉ dans la différence de prix (jamais soustrait une 2ᵉ fois). On rapporte en plus, de
façon SÉPARÉE : frais (entrée+sortie, profil versionné, coût conservateur si userFees manque), spread effectif,
slippage de profondeur (VWAP par notionnel), impact, funding (sur la durée de détention), latence.

Chaque évaluation renvoie UN OBJET PAR ÉPISODE avec identité stable (episode_id, entry_ts, exit_ts, status).
`evaluer_episodes` renvoie une liste de MÊME longueur que le corpus : UNMEASURABLE / NO_FILL / NO_DATA gardent
leur identité — on ne filtre jamais pour re-zipper ensuite. Une latence absente n'est pas zéro ; une latence
positive sans carnets horodatés aux instants d'exécution n'est pas mesurable. 0 réseau, 0 ordre, paper-only.
"""
from __future__ import annotations

import hashlib
import math
import time

# ─────────── profils de frais VERSIONNÉS/DATÉS (bps par jambe) ───────────
#: défaut PERP CONSERVATEUR quand userFees manque : taker 4,5 bps / maker 1,5 bp par jambe (2026-07-26).
#: maker peut être un rebate ailleurs mais on ne l'exploite pas par défaut (conservateur). taker = payé.
PROFILS_FRAIS = {
    "hl_perp_2026_07_conservateur": {"maker_bps": 1.5, "taker_bps": 4.5, "date": "2026-07-26",
                                     "source": "défaut conservateur (userFees absents)"},
    "hl_perp_2026_07_standard":     {"maker_bps": 1.0, "taker_bps": 2.5, "date": "2026-07-26", "source": "grille HL standard"},
    "hl_perp_2026_07_vip":          {"maker_bps": 0.0, "taker_bps": 2.0, "date": "2026-07-26", "source": "grille HL réduite"},
}
PROFIL_DEFAUT = "hl_perp_2026_07_conservateur"
SOURCE_DOC_FRAIS = "https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees"


def frais_par_jambe(profil: str, *, maker: bool, user_fees_bps=None) -> float:
    """bps d'une jambe. Les taux de profil sont des hypothèses scénarios; un nom inconnu est refusé."""
    if user_fees_bps is not None:
        try:
            value = float(user_fees_bps)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("FEE_RATE_INVALID") from exc
        if isinstance(user_fees_bps, bool) or not math.isfinite(value) or value < 0:
            raise ValueError("FEE_RATE_INVALID")
        return value
    if not isinstance(profil, str) or profil not in PROFILS_FRAIS:
        raise ValueError("FEE_PROFILE_UNKNOWN")
    if type(maker) is not bool:
        raise ValueError("FEE_ROLE_INVALID")
    p = PROFILS_FRAIS[profil]
    try:
        value = float(p["maker_bps"] if maker else p["taker_bps"])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("FEE_PROFILE_INVALID") from exc
    if not math.isfinite(value) or value < 0:
        raise ValueError("FEE_PROFILE_INVALID")
    return value


def _num(x):
    try:
        value = float(x)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def vwap_profondeur(niveaux, notional_usd: float) -> dict:
    """VWAP pour remplir `notional_usd` en marchant les niveaux [[px, size], ...] (size en unités de base).
    Rend le prix, les dollars et les unités réellement disponibles. Un niveau invalide ou dupliqué rend la
    mesure inexploitable; la profondeur inconnue n'est jamais complétée par hypothèse."""
    requested = _num(notional_usd)
    empty = {
        "vwap": None,
        "rempli_frac": 0.0,
        "filled_notional_usd": 0.0,
        "filled_quantity": 0.0,
        "px_top": None,
        "valid": False,
        "reason": "REQUESTED_NOTIONAL_INVALID",
    }
    if requested is None or requested <= 0.0:
        return empty
    if not niveaux:
        return {**empty, "valid": True, "reason": "DEPTH_EMPTY"}

    seen_prices: set[float] = set()
    px_top = None
    filled_notional = 0.0
    filled_quantity = 0.0
    for level in niveaux:
        if not isinstance(level, (tuple, list)) or len(level) < 2:
            return {**empty, "reason": "DEPTH_LEVEL_INVALID"}
        price, size = _num(level[0]), _num(level[1])
        if price is None or size is None or price <= 0.0 or size <= 0.0:
            return {**empty, "reason": "DEPTH_LEVEL_INVALID"}
        if px_top is None:
            px_top = price
        price_key = round(price, 12)
        if price_key in seen_prices:
            return {**empty, "px_top": px_top, "reason": "DEPTH_DUPLICATE_PRICE"}
        seen_prices.add(price_key)
        visible_notional = price * size
        if not math.isfinite(visible_notional) or visible_notional <= 0.0:
            return {**empty, "px_top": px_top, "reason": "DEPTH_LEVEL_INVALID"}
        take = min(visible_notional, requested - filled_notional)
        if take <= 0.0:
            break
        filled_notional += take
        filled_quantity += take / price
        if filled_notional >= requested - 1e-9:
            break

    if not math.isfinite(filled_quantity) or filled_quantity <= 0.0:
        return {**empty, "px_top": px_top, "valid": True, "reason": "DEPTH_EMPTY"}
    vwap = filled_notional / filled_quantity
    return {
        "vwap": vwap,
        "rempli_frac": min(1.0, filled_notional / requested),
        "filled_notional_usd": filled_notional,
        "filled_quantity": filled_quantity,
        "px_top": px_top,
        "valid": True,
        "reason": None,
    }


def _bid_ask(ep):
    bid, ask = _num(ep.get("bid")), _num(ep.get("ask"))
    if bid is None or ask is None or not (ask > bid > 0):
        return None, None
    return bid, ask


def _fwd(ep, cle, horizon_ms):
    d = ep.get(cle) or {}
    if not isinstance(d, dict):
        return None
    return _num(d.get(horizon_ms) if horizon_ms in d else d.get(str(horizon_ms)))


def _fwd_present(ep, cle, horizon_ms):
    d = ep.get(cle)
    if isinstance(d, dict):
        return horizon_ms in d or str(horizon_ms) in d
    return d is not None


def prix_exit_executable(ep, *, sens: int, horizon_ms: int):
    """Prix de SORTIE exécutable : BID futur pour un long, ASK futur pour un short. Utilise fwd_bid/fwd_ask
    si présents (vrais niveaux futurs), sinon dérive depuis fwd_mid ∓ demi-spread courant (approximation
    documentée). Rend (exit_px, source) ou (None, 'UNMEASURABLE')."""
    has_bid = _fwd_present(ep, "fwd_bid", horizon_ms)
    has_ask = _fwd_present(ep, "fwd_ask", horizon_ms)
    if has_bid or has_ask:
        fb = _fwd(ep, "fwd_bid", horizon_ms)
        fa = _fwd(ep, "fwd_ask", horizon_ms)
        if fb is None or fa is None or not (fa > fb > 0.0):
            return None, "INVALID_FWD_BOOK"
        return (fb if sens > 0 else fa), "FWD_BOOK"
    fmid = _fwd(ep, "fwd_mid", horizon_ms)
    if fmid is None:
        return None, "UNMEASURABLE"
    bid, ask = _bid_ask(ep)
    if bid is None:
        return None, "NO_DATA"
    demi = (ask - bid) / 2.0
    return (fmid - demi if sens > 0 else fmid + demi), "FWD_MID_MOINS_DEMISPREAD"


def evaluer_episode(ep: dict, *, sens: int, horizon_ms: int, modele_exec: str = "taker",
                    notional_usd: float = 100.0, profil: str = PROFIL_DEFAUT,
                    min_fill_ratio: float = 0.85) -> dict:
    """UN objet par épisode. status ∈ OK / UNMEASURABLE / NO_FILL / NO_DATA. PnL depuis entry_px/exit_px."""
    coin = ep.get("coin")
    ts = _num(ep.get("ts_ms")) or 0.0
    latence_declared = "latence_ms" in ep and ep.get("latence_ms") is not None
    latence_ms = _num(ep.get("latence_ms"))
    latence_valid = latence_ms is not None and latence_ms >= 0.0 and not isinstance(ep.get("latence_ms"), bool)
    requested_notional = _num(notional_usd)
    minimum_fill = _num(min_fill_ratio)
    eid = ep.get("episode_id") or hashlib.sha256(
        ("%s|%s|%s|%s" % (coin, ts, sens, horizon_ms)).encode()).hexdigest()[:16]
    base = {"episode_id": eid, "coin": coin, "sens": sens, "horizon_ms": horizon_ms,
            "entry_ts": ts + latence_ms if latence_valid else None,
            "exit_ts": ts + latence_ms + horizon_ms if latence_valid else None,
            "modele": modele_exec,
            "requested_notional_usd": requested_notional}
    if requested_notional is None or requested_notional <= 0.0:
        return {**base, "status": "UNMEASURABLE", "reason": "REQUESTED_NOTIONAL_INVALID", "net_bps": None}
    if minimum_fill is None or not 0.0 < minimum_fill <= 1.0:
        return {**base, "status": "UNMEASURABLE", "reason": "MIN_FILL_RATIO_INVALID", "net_bps": None}
    if not latence_declared:
        return {**base, "status": "UNMEASURABLE", "reason": "LATENCY_UNKNOWN", "net_bps": None,
                "latence_ms": None, "promotable": False}
    if not latence_valid:
        return {**base, "status": "UNMEASURABLE", "reason": "LATENCY_INVALID", "net_bps": None,
                "latence_ms": ep.get("latence_ms"), "promotable": False}
    if latence_ms > 0.0:
        # Current episode schema has an event-time entry book and an exit book keyed only by horizon.
        # Neither proves the book available at t+latency or t+latency+horizon, so never reuse them.
        return {**base, "status": "UNMEASURABLE", "reason": "LATENCY_ALIGNED_OBSERVATIONS_MISSING",
                "net_bps": None, "latence_ms": latence_ms, "promotable": False}
    base["latence_ms"] = latence_ms
    bid, ask = _bid_ask(ep)
    if bid is None:
        return {**base, "status": "NO_DATA", "reason": "ENTRY_BBO_INVALID", "net_bps": None}
    mid = (bid + ask) / 2.0
    maker = modele_exec != "taker"
    filled_notional = 0.0
    filled_quantity = 0.0
    frac = 0.0
    exit_px, src_exit = prix_exit_executable(ep, sens=sens, horizon_ms=horizon_ms)
    # ── ENTRÉE exécutable ──
    if maker:
        entry_px = bid if sens > 0 else ask          # passif : on POSTE du bon côté (économise le spread d'entrée)
    else:
        entry_px = ask if sens > 0 else bid          # taker : on CROISE
    # slippage de profondeur (VWAP par notionnel) si le carnet est fourni. ANTI-DOUBLE-COMPTAGE :
    # si l'entrée exécute au VWAP, le coût de profondeur est DÉJÀ dans entry_px -> on ne le soustrait PAS une 2e fois.
    slippage_dans_prix = False
    cote_entree = (ep.get("asks") if sens > 0 else ep.get("bids")) if not maker else None
    if not maker:
        if not cote_entree:
            return {**base, "status": "UNMEASURABLE", "reason": "ENTRY_DEPTH_MISSING", "net_bps": None,
                    "fill": 0.0, "filled_notional_usd": 0.0, "filled_quantity": 0.0,
                    "exit_source": src_exit, "exit_px": exit_px,
                    "approximate": src_exit != "FWD_BOOK", "promotable": False}
        vp = vwap_profondeur(cote_entree, requested_notional)
        if not vp["valid"]:
            return {**base, "status": "UNMEASURABLE", "reason": vp["reason"], "net_bps": None,
                    "fill": 0.0, "filled_notional_usd": 0.0, "filled_quantity": 0.0,
                    "exit_source": src_exit, "exit_px": exit_px,
                    "approximate": src_exit != "FWD_BOOK", "promotable": False}
        available_fill_frac = float(vp["rempli_frac"])
        if vp["vwap"] is None or available_fill_frac + 1e-12 < minimum_fill:
            return {**base, "status": "NO_FILL", "reason": "BELOW_MIN_FILL_RATIO", "net_bps": None,
                    "fill": 0.0, "available_fill_frac": available_fill_frac,
                    "available_notional_usd": vp["filled_notional_usd"],
                    "filled_notional_usd": 0.0, "filled_quantity": 0.0,
                    "entry_px": vp["vwap"]}
        entry_px = vp["vwap"]
        frac = available_fill_frac
        filled_notional = float(vp["filled_notional_usd"])
        filled_quantity = float(vp["filled_quantity"])
        slippage_dans_prix = True
        slippage_bps = 0.0
    else:
        slippage_bps = _num(ep.get("slippage_bps")) or 0.0
    # ── SORTIE exécutable ──
    if exit_px is None:
        return {**base, "status": src_exit if src_exit == "NO_DATA" else "UNMEASURABLE",
                "reason": src_exit, "net_bps": None, "entry_px": entry_px,
                "fill": frac, "filled_notional_usd": filled_notional,
                "filled_quantity": filled_quantity}
    # ── remplissage (maker probabiliste) ──
    if maker:
        from recherche_mecanismes import maker_risk_averse_fill, maker_probabiliste_fill
        f = maker_risk_averse_fill if modele_exec == "maker_risk_averse" else maker_probabiliste_fill
        frac = float(f(_num(ep.get("queue_devant_sz")) or 0.0, _num(ep.get("vol_traversant_sz")) or 0.0))
        if not math.isfinite(frac) or frac < minimum_fill or frac > 1.0:
            return {**base, "status": "NO_FILL", "net_bps": None, "fill": 0.0,
                    "reason": "INVALID_MAKER_FILL_RATIO" if frac > 1.0 else "BELOW_MIN_FILL_RATIO",
                    "available_fill_frac": max(0.0, frac),
                    "filled_notional_usd": 0.0, "filled_quantity": 0.0,
                    "entry_px": entry_px, "exit_px": exit_px}
        filled_notional = requested_notional * frac
        filled_quantity = filled_notional / entry_px
    # ── PnL BRUT depuis les prix exécutables (le spread est DÉJÀ payé dans entry/exit) ──
    if sens > 0:
        gross_bps = (exit_px - entry_px) / entry_px * 1e4
    else:
        gross_bps = (entry_px - exit_px) / entry_px * 1e4
    # ── coûts SÉPARÉS au-delà du prix ──
    user_fee_in = ep.get("user_fee_in_bps")
    user_fee_out = ep.get("user_fee_out_bps")
    try:
        fee_in = frais_par_jambe(profil, maker=maker, user_fees_bps=user_fee_in)
        fee_out = frais_par_jambe(profil, maker=False, user_fees_bps=user_fee_out)  # sortie taker
    except ValueError as exc:
        reason = str(exc)
        return {**base, "status": "UNMEASURABLE", "reason": reason, "net_bps": None,
                "exit_source": src_exit, "exit_px": exit_px, "promotable": False,
                "fee_evidence_status": "INVALID_OR_UNVERIFIED_FEE_INPUT"}
    fees_bps = fee_in + fee_out
    profile = PROFILS_FRAIS.get(profil)
    fee_provenance = {
        "entry": ({"basis": "UNVERIFIED_EPISODE_FIELD", "fee_bps": fee_in, "role": "entry"}
                   if user_fee_in is not None else
                   {"basis": "VERSIONED_STRESS_PROFILE", "fee_bps": fee_in, "role": "entry",
                    "profile": profil, "source_date": profile["date"], "source": profile["source"],
                    "source_url": SOURCE_DOC_FRAIS}),
        "exit": ({"basis": "UNVERIFIED_EPISODE_FIELD", "fee_bps": fee_out, "role": "exit"}
                 if user_fee_out is not None else
                 {"basis": "VERSIONED_STRESS_PROFILE", "fee_bps": fee_out, "role": "exit",
                  "profile": profil, "source_date": profile["date"], "source": profile["source"],
                  "source_url": SOURCE_DOC_FRAIS}),
    }
    fee_sources = {fee_provenance[leg]["basis"] for leg in ("entry", "exit")}
    fee_evidence_status = (
        "STRESS_SCENARIO_ONLY" if fee_sources == {"VERSIONED_STRESS_PROFILE"} else
        "USER_RATE_UNVERIFIED" if fee_sources == {"UNVERIFIED_EPISODE_FIELD"} else
        "MIXED_UNVERIFIED_AND_SCENARIO"
    )
    impact_bps = _num(ep.get("impact_bps")) or 0.0
    latence_bps = _num(ep.get("latence_bps")) or 0.0
    # funding sur la durée de détention (funding_bps_par_h × heures), signé selon le sens
    fbph = _num(ep.get("funding_bps_par_h"))
    heures = horizon_ms / 3_600_000.0
    funding_bps = (abs(fbph) * heures) if fbph is not None else 0.0   # coût conservateur : on paie le funding
    spread_effectif_bps = (ask - bid) / mid * 1e4                     # transparence (déjà dans le prix)
    net_bps_filled = gross_bps - fees_bps - slippage_bps - impact_bps - latence_bps - funding_bps
    net_bps = net_bps_filled * frac
    # exit reconstruit depuis fwd_mid ± demi-spread = APPROXIMATE -> ne peut PAS promouvoir une pépite.
    approximate = src_exit != "FWD_BOOK"
    quantity_verified = not maker
    return {**base, "status": "OK", "entry_px": entry_px, "exit_px": exit_px,
            "exit_source": src_exit, "approximate": approximate,
            "promotable": (not approximate and quantity_verified),
            "economic_proof_admissible": fee_evidence_status == "EXACT_VERIFIED",
            "quantity_verified": quantity_verified,
            "quantity_source": "L2_DEPTH" if quantity_verified else "MAKER_QUEUE_MODEL",
            "filled_notional_usd": filled_notional, "filled_quantity": filled_quantity,
            "net_bps_filled_notional": round(net_bps_filled, 4),
            "slippage_source": ("DANS_PRIX_VWAP" if slippage_dans_prix else "SEPARE"),
            "gross_bps": round(gross_bps, 4), "fees_bps": round(fees_bps, 4),
            "spread_bps": round(spread_effectif_bps, 4), "slippage_bps": round(slippage_bps, 4),
            "impact_bps": round(impact_bps, 4), "funding_bps": round(funding_bps, 4),
            "latency_bps": round(latence_bps, 4), "fill": round(frac, 4), "profil_frais": profil,
            "fee_evidence_status": fee_evidence_status, "fee_provenance": fee_provenance,
            "net_bps": round(net_bps, 4)}


def evaluer_episodes(
    corpus,
    *,
    sens: int,
    horizon_ms: int,
    modele_exec: str = "taker",
    notional_usd: float = 100.0,
    profil: str = PROFIL_DEFAUT,
    min_fill_ratio: float = 0.85,
    stop_event=None,
    progress_callback=None,
    progress_every: int = 8192,
    progress_interval_s: float = 0.5,
) -> list:
    """Liste de MÊME longueur que `corpus` : chaque épisode garde son identité et son status (jamais de
    filtrage-puis-zip). Si ``stop_event`` est positionné, retourne le préfixe déjà
    calculé : l'appelant marque alors explicitement le trial ``interrompu`` et ne
    le promeut pas. Le résultat reste complet quand aucun arrêt n'est demandé.
    """
    total = len(corpus) if hasattr(corpus, "__len__") else None
    pas = max(128, int(progress_every or 8192))
    intervalle = max(0.1, float(progress_interval_s or 0.5))
    prochain_signal_temps = time.monotonic()
    out = []
    for i, ep in enumerate(corpus):
        if i % 128 == 0 and stop_event is not None and stop_event.is_set():
            break
        out.append(
            evaluer_episode(
                ep,
                sens=sens,
                horizon_ms=horizon_ms,
                modele_exec=modele_exec,
                notional_usd=notional_usd,
                profil=profil,
                min_fill_ratio=min_fill_ratio,
            )
        )
        maintenant = time.monotonic()
        if progress_callback is not None and (
            i % pas == 0
            or maintenant >= prochain_signal_temps
            or (total is not None and i + 1 == total)
        ):
            progress_callback(i + 1, total)
            prochain_signal_temps = maintenant + intervalle
    return out


def nets_mesures(episodes) -> list:
    """Extrait les net_bps des seuls épisodes réellement mesurés (status OK). Les UNMEASURABLE/NO_FILL ne
    deviennent JAMAIS 0."""
    return [o["net_bps"] for o in episodes if o.get("status") == "OK" and o.get("net_bps") is not None]


NOTIONALS_CAPACITE = (10, 25, 50, 100, 250, 500, 1000)


def courbe_capacite(corpus, *, sens: int, horizon_ms: int, notionals=NOTIONALS_CAPACITE, profil: str = PROFIL_DEFAUT) -> list:
    """Vraie courbe de capacité : à chaque taille de notionnel, on rejoue le corpus (le VWAP de profondeur
    fait monter le coût avec la taille) et on rend la médiane du net + le remplissage moyen. Un edge « capable »
    garde un net positif quand la taille monte ; sinon la capacité est faible (honnête)."""
    import statistics
    out = []
    for N in notionals:
        eps = evaluer_episodes(corpus, sens=sens, horizon_ms=horizon_ms, notional_usd=float(N), profil=profil)
        nets = nets_mesures(eps)
        fills = [o.get("fill", 1.0) for o in eps if o.get("status") == "OK"]
        out.append({"notional_usd": N, "n": len(nets),
                    "net_median_bps": (round(statistics.median(nets), 4) if nets else None),
                    "fill_moyen": (round(statistics.fmean(fills), 4) if fills else None)})
    return out


__all__ = ["PROFILS_FRAIS", "PROFIL_DEFAUT", "frais_par_jambe", "vwap_profondeur", "prix_exit_executable",
           "evaluer_episode", "evaluer_episodes", "nets_mesures", "courbe_capacite", "NOTIONALS_CAPACITE"]
