"""[CABLAGE étage G] ORCHESTRATEUR : relie le CHEMIN PAPER de bout en bout, par TICK (tous les événements d'un
même ts_ms) —

    admission → copie Copy-Vault → netting/routing → budget global → risque → fill → PaperLedger → PnL

C'est ici que les pépites 201-300, jusque-là isolées, se composent réellement, sur UN SEUL ledger réconcilié :
 - deux leaders sur le même coin dans le même tick sont NETTÉS en un seul ordre single-venue ;
 - Cross-Venue est DISABLED_BY_SCOPE et ne peut pas créer de position ni de fill ;
 - un carnet croisé est REJETÉ à l'admission (NO_TRADE) ; un candidat hors plafond est REFUSÉ au risque ;
 - un carnet trop mince → MISSED_FILL ; un carnet/mid ABSENT → MORE_DATA (jamais un fill fabriqué) ;
 - toute nouvelle exposition est bornée par le capital courant et les marks disponibles ;
Le PnL final vient du VRAI ledger d'événements et se réconcilie (equity = start + realized + unrealized − fees +
funding). 0 réseau, 0 ordre réel.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import OrderedDict
from typing import Any

from hl_observer.contrat_paper import MAX_GROSS_EXPOSURE_USD, PAPER_EQUITY_USD
from hl_observer.mega_cablage.copy_stage import intent_copie
from hl_observer.mega_cablage.event_admission import admettre
from hl_observer.mega_cablage.fill_ledger_stage import ExecuteurPaper, normaliser_observation_mark
from hl_observer.mega_cablage.netting_routing_stage import netter_et_router
from hl_observer.mega_cablage.risk_stage import filtrer_risque
from hl_observer.strategies.active_scope import require_active_strategy


def _identite_carnet_execution(book: dict[str, Any], *, coin: str, decision_ts_ms: Any) -> str | None:
    exchange_ts_ms = book.get("exchange_ts_ms", book.get("ts_ex"))
    received_ts_ms = book.get("received_ts_ms")
    source = book.get("source")
    data_origin = book.get("data_origin")
    if (type(exchange_ts_ms) is not int or type(received_ts_ms) is not int
            or type(decision_ts_ms) is not int or exchange_ts_ms <= 0
            or received_ts_ms < exchange_ts_ms or decision_ts_ms < received_ts_ms
            or not isinstance(source, str) or not source.strip()
            or not isinstance(data_origin, str) or not data_origin.strip()):
        return None
    try:
        payload = json.dumps({"coin": coin, "book": book}, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, OverflowError):
        return None
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _preuve_execution(fill: Any, *, book: dict[str, Any], coin: str,
                      decision_ts_ms: Any, execution_accepted: Any) -> dict[str, Any]:
    snapshot_id = _identite_carnet_execution(book, coin=coin, decision_ts_ms=decision_ts_ms)
    requested = float(fill.requested_notional_usdc)
    filled = float(fill.filled_notional_usdc)
    ratio = float(fill.fill_ratio)
    return {
        "requested_notional": requested,
        "filled_notional": filled,
        "fill_ratio": ratio,
        "execute": execution_accepted is True and fill.missed is False and filled > 0,
        "partial": fill.partial is True,
        "missed": fill.missed is True,
        "reason": fill.reason,
        "replay_safe": fill.replay_safe is True and snapshot_id is not None,
        "snapshot_id": snapshot_id,
        "book_age_ms": fill.book_age_ms,
        "book_source": book.get("source"),
        "data_origin": book.get("data_origin"),
        "exchange_ts_ms": book.get("exchange_ts_ms", book.get("ts_ex")),
        "received_ts_ms": book.get("received_ts_ms"),
    }


class MegaCablage:
    """Orchestrateur stateful. Détient l'ExecuteurPaper (donc le PaperLedger partagé) et la trace par tick. Le
    sizing de copie utilise l'equity VIVANTE du ledger (pas une valeur figée). Cross-Venue est hors scope."""

    def __init__(self, *, notre_equity: float = PAPER_EQUITY_USD,
                 notional_max: float = MAX_GROSS_EXPOSURE_USD, fee_bps: float = 4.5,
                 venue: str = "HYPERLIQUID", min_fill_ratio: float = 0.85, verifier_unite: bool = True,
                 drawdown_gate: Any = None, verrou: Any = None, cross_venue_paper: bool = False,
                 seuil_edge_cross_venue_bps: float = 1.0) -> None:
        equity = float(notre_equity)
        plafond = float(notional_max)
        fee = float(fee_bps)
        if not math.isfinite(equity) or equity != PAPER_EQUITY_USD:
            raise ValueError(f"capital PAPER contractuel: {PAPER_EQUITY_USD:.2f} USD exactement")
        if not math.isfinite(plafond) or not 0 < plafond <= MAX_GROSS_EXPOSURE_USD:
            raise ValueError(f"notional_max doit être > 0 et <= {MAX_GROSS_EXPOSURE_USD:.2f} USD")
        if not math.isfinite(fee) or fee < 0:
            raise ValueError("fee_bps doit être fini et non négatif")
        if cross_venue_paper:
            require_active_strategy("cross_venue_dislocation")
        self.notional_max = float(notional_max)
        self.venue = str(venue).upper()
        self.verifier_unite = bool(verifier_unite)
        self.drawdown_gate = drawdown_gate
        self.verrou = verrou
        self.cross_venue_paper = False
        self.seuil_edge_cv = float(seuil_edge_cross_venue_bps)
        self.executeur = ExecuteurPaper(starting_balance_usdc=notre_equity, fee_bps=fee_bps,
                                        min_fill_ratio=min_fill_ratio)
        self.trace: list[dict[str, Any]] = []

    def traiter_tick(self, evenements: list[dict[str, Any]], *, leader_equity_par_vault: dict[str, Any],
                     routes_par_cle: dict[str, list] | None = None,
                     marks: dict[str, float] | None = None) -> dict[str, Any]:
        """Traite tous les événements d'un tick. Dérive prix/carnets des événements. Route chaque événement soit
        vers le netting single-venue, soit (cross_venue complet) vers l'exécution 2 jambes. Retourne la trace."""
        if not evenements:
            return {"ts_ms": None, "rejets": [], "notes": [], "fills": [], "cross_venue": [],
                    "n_candidats": 0, "self_trade": False, "pnl": self.executeur.pnl()}
        ts_ms = evenements[0].get("ts_ms")
        prix_par_coin: dict[str, Any] = {}
        books_par_coin: dict[str, Any] = {}
        market_marks: dict[str, float] = {}
        market_mark_observations: dict[str, dict[str, Any]] = {}
        intents: list[dict[str, Any]] = []
        rejets: list[dict[str, Any]] = []
        notes: list[dict[str, Any]] = []
        admitted_events: list[dict[str, Any]] = []
        for ev in evenements:
            coin = str(ev.get("coin", "")).upper()
            adm = admettre(ev, verifier_unite=self.verifier_unite)
            if not adm.get("admis"):
                rejets.append({"coin": coin, "raison": adm.get("raison")})
                continue
            if ev.get("ts_ms") != ts_ms:
                rejets.append({"coin": coin, "raison": "TICK_TIMESTAMP_MISMATCH"})
                continue
            admitted_events.append(ev)
            book = ev.get("book")
            event_mid = ev.get("mid", ev.get("px"))
            if isinstance(book, dict) and book.get("bids") and book.get("asks"):
                try:
                    bid = float(book["bids"][0][0])
                    ask = float(book["asks"][0][0])
                except (TypeError, ValueError, IndexError):
                    bid = ask = math.nan
                if math.isfinite(bid) and math.isfinite(ask) and 0 < bid <= ask:
                    event_mid = (bid + ask) / 2.0
                    books_par_coin[coin] = book
                    observation = normaliser_observation_mark(
                        {
                            "price": event_mid,
                            "exchange_ts_ms": book.get("exchange_ts_ms", book.get("ts_ex")),
                            "received_ts_ms": book.get("received_ts_ms"),
                            "source": book.get("source"),
                            "data_origin": book.get("data_origin"),
                        },
                        decision_ts_ms=ts_ms if type(ts_ms) is int else 0,
                    )
                    if observation is not None:
                        market_marks[coin] = event_mid
                        market_mark_observations[coin] = observation
                    else:
                        notes.append({"coin": coin, "raison": "BOOK_MARK_UNVERIFIED"})
            prix_par_coin[coin] = event_mid
        if marks is not None:
            for raw_coin, raw_observation in marks.items():
                coin = str(raw_coin).upper()
                observation = normaliser_observation_mark(
                    raw_observation,
                    decision_ts_ms=ts_ms if type(ts_ms) is int else 0,
                )
                if observation is None:
                    notes.append({"coin": coin, "raison": "MARK_OBSERVATION_UNVERIFIED"})
                    continue
                prior = market_mark_observations.get(coin)
                if prior is None or observation["received_ts_ms"] >= prior["received_ts_ms"]:
                    market_marks[coin] = observation["price"]
                    market_mark_observations[coin] = observation
        current_marked_coins = set(market_marks)
        if isinstance(ts_ms, (int, float)) and not isinstance(ts_ms, bool):
            self.executeur.marquer(market_marks, ts_ms=ts_ms,
                                   observations=market_mark_observations)
        equity_courante = self.executeur.ledger.equity_usdc
        for ev in admitted_events:
            coin = str(ev.get("coin", "")).upper()
            leader_equity = leader_equity_par_vault.get(ev.get("vault"))
            capital_dimensionnement = min(PAPER_EQUITY_USD, max(0.0, equity_courante))
            cp = intent_copie(ev, notre_equity=capital_dimensionnement,
                              leader_equity=leader_equity, venue=self.venue)
            if cp.get("refuse"):
                rejets.append({"coin": coin, "raison": f"COPY_{cp.get('raison')}"})
                continue
            cv = ev.get("cross_venue")
            if cv is not None or ev.get("cross_venue_edge_bps") is not None:
                notes.append({"coin": coin, "raison": "DISABLED_BY_SCOPE",
                              "famille": "cross_venue_dislocation"})
            intents.append(cp["intent"])
        nr = netter_et_router(intents, prix_par_coin=prix_par_coin, routes_par_cle=routes_par_cle)
        fills: list[dict[str, Any]] = []
        for c in nr["candidats"]:
            cand = c.get("candidat")
            if not cand or not cand.get("valide"):
                fills.append({"cle": c["cle"], "execute": False, "raison": c.get("raison")})
                continue
            if c.get("venue") != self.venue:
                fills.append({"cle": c["cle"], "execute": False, "raison": "VENUE_NON_PAPER"})
                continue
            book = books_par_coin.get(c["coin"])
            mid = prix_par_coin.get(c["coin"])
            if not book or not book.get("bids") or not book.get("asks") or not isinstance(mid, (int, float)):
                fills.append({"cle": c["cle"], "execute": False, "raison": "MORE_DATA"})
                continue
            candidate = dict(cand)
            current_side = self.executeur._side.get(c["coin"])
            wanted_side = "LONG" if candidate.get("cote") == "BUY" else "SHORT"
            is_reduction = current_side is not None and current_side != wanted_side
            reducible_notional = 0.0
            if is_reduction:
                reducible = self.executeur.exposition_coin_usdc(c["coin"])
                if reducible is None:
                    fills.append({"cle": c["cle"], "execute": False,
                                  "raison": "REDUCTION_EXPOSURE_UNAVAILABLE"})
                    continue
                reducible_notional = reducible
                requested = float(candidate.get("notional", 0.0))
                effective = min(requested, reducible_notional)
                if effective <= 0:
                    fills.append({"cle": c["cle"], "execute": False,
                                  "raison": "REDUCTION_EXPOSURE_UNAVAILABLE"})
                    continue
                candidate["notional"] = effective
                candidate["quantite"] = effective / float(mid)
            gross = self.executeur.exposition_brute_usdc()
            available = (self.executeur.cash_disponible_usdc() if is_reduction else
                         self.executeur.capital_disponible_usdc(
                             current_marked_coins=current_marked_coins))
            rk = filtrer_risque(candidate, notional_max=self.notional_max, coin=c["coin"], now_ms=ts_ms,
                                drawdown_gate=self.drawdown_gate, verrou=self.verrou,
                                equity=self.executeur.ledger.equity_usdc,
                                existing_gross_exposure_usd=(gross if gross is not None else math.inf),
                                available_capital_usd=available,
                                cost_reserve_bps=self.executeur.fee_bps,
                                is_reduction=is_reduction,
                                reducible_notional_usd=reducible_notional)
            if not rk.get("autorise"):
                fills.append({"cle": c["cle"], "execute": False, "raison": rk.get("raison")})
                continue
            res = self.executeur.executer(candidate, book=book, mid=mid, ts_ms=ts_ms,
                                          current_marks=market_marks,
                                          current_marked_coins=current_marked_coins,
                                          current_mark_observations=market_mark_observations)
            fill = res.get("fill")
            execution_evidence = (_preuve_execution(
                fill, book=book, coin=c["coin"], decision_ts_ms=ts_ms,
                execution_accepted=res.get("execute"),
            ) if fill is not None else None)
            trace_fill = {"cle": c["cle"], "execute": res.get("execute"), "action": res.get("action"),
                          "raison": res.get("raison"), "fill_price": res.get("fill_price"),
                          "filled_notional": res.get("filled_notional"),
                          "notional_non_execute": round(max(0.0, float(cand.get("notional", 0.0)) -
                                                             float(candidate.get("notional", 0.0))), 8)
                          if is_reduction else 0.0}
            if execution_evidence is not None:
                trace_fill["execution_evidence"] = execution_evidence
            fills.append(trace_fill)
        cross_venue: list[dict[str, Any]] = []
        # ts_ms absent/non numérique (ex. log sans timestamp) → tick non causal : événements déjà rejetés à
        # l'admission, on NE marque PAS (fail-closed, jamais de mark_to_market fabriqué à un temps inventé).
        tick = {"ts_ms": ts_ms, "rejets": rejets, "notes": notes,
                "self_trade": nr["self_trade"]["self_trade"], "n_candidats": len(nr["candidats"]),
                "fills": fills, "cross_venue": cross_venue,
                "mark_observations": market_mark_observations,
                "exposition_brute": self.executeur.exposition_brute_usdc(),
                "capital_disponible": self.executeur.capital_disponible_usdc(
                    current_marked_coins=current_marked_coins),
                "pnl": self.executeur.pnl()}
        self.trace.append(tick)
        return tick

    def traiter_replay(self, flux: list[dict[str, Any]], *, leader_equity_par_vault: dict[str, Any],
                       routes_par_cle: dict[str, list] | None = None) -> dict[str, Any]:
        """Groupe un flux plat d'événements par ts_ms (ordre stable) et traite chaque tick. `flux` provient TOUJOURS
        du feed_adapter en amont (mêmes événements pour tous les points d'entrée)."""
        groupes: OrderedDict[Any, list] = OrderedDict()
        for ev in flux:
            groupes.setdefault(ev.get("ts_ms"), []).append(ev)
        for _, evs in groupes.items():
            self.traiter_tick(evs, leader_equity_par_vault=leader_equity_par_vault,
                              routes_par_cle=routes_par_cle)
        return self.resume()

    def resume(self) -> dict[str, Any]:
        n_fills = sum(1 for t in self.trace for f in t["fills"] if f.get("execute"))
        n_cv = sum(1 for t in self.trace for cv in t.get("cross_venue", []) if cv.get("execute"))
        return {"pnl": self.executeur.pnl(), "ticks": len(self.trace), "fills_executes": n_fills,
                "cross_venue_executes": n_cv, "snapshot": self.executeur.ledger.snapshot()}


__all__ = ["MegaCablage"]
