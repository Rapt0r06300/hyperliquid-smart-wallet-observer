"""PORTEFEUILLE PAPER RÉEL (Flo 26/07, LABO-CONTINU-PROD-TRUTH PT-5).

Remplace le « forward markout » (une médiane de net par candidat) par un VRAI portefeuille paper à capital
PARTAGÉ : chaque décision devient une position identifiée (position_id) avec un cycle OPEN/ADD/REDUCE/CLOSE,
un notionnel réellement rempli, un cash commun (les positions se disputent le même capital), des expositions
simultanées, un PnL latent ET réalisé, des coûts séparés (fees, spread, slippage, impact, funding), une
equity et un drawdown. La réconciliation RECONSTRUIT tout depuis le ledger d'événements, indépendamment des
compteurs courants — si les deux divergent, `coherent=False` (jamais maquillé). 0 ordre réel, paper-only.
"""
from __future__ import annotations

import json
import hashlib
import math
from pathlib import Path

COUTS = ("fees_bps", "spread_bps", "slippage_bps", "impact_bps", "funding_bps", "latency_bps")
TOLERANCE_USD = 1e-6


def _sha256_json(value: dict) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _valider_recu_mark(recu: object, *, coin: str, prix: float) -> bool:
    """Check receipt shape, binding and integrity; it does not authenticate its market-data source."""
    if not isinstance(recu, dict):
        return False
    try:
        exchange_ts = float(recu["exchange_ts_ms"])
        received_ts = float(recu["received_at_ms"])
        receipt_price = float(recu["price"])
        source = recu["source"]
        source_sha = recu["payload_sha256"]
        receipt_sha = recu["receipt_sha256"]
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    payload = dict(recu)
    payload.pop("receipt_sha256", None)
    try:
        expected_sha = _sha256_json(payload)
    except (TypeError, ValueError, OverflowError):
        return False
    return bool(
        recu.get("schema_version") == "alina.paper.mark-receipt.v1"
        and recu.get("coin") == coin
        and not isinstance(recu.get("price"), bool)
        and receipt_price == prix
        and not isinstance(recu.get("exchange_ts_ms"), bool)
        and not isinstance(recu.get("received_at_ms"), bool)
        and math.isfinite(exchange_ts)
        and math.isfinite(received_ts)
        and 0 <= exchange_ts <= received_ts
        and isinstance(source, str)
        and bool(source.strip())
        and isinstance(source_sha, str)
        and len(source_sha) == 64
        and all(character in "0123456789abcdef" for character in source_sha.lower())
        and isinstance(receipt_sha, str)
        and receipt_sha == expected_sha
    )


def _cost_usd(notional: float, couts: dict | None) -> float:
    """Somme des coûts (bps) appliquée au notionnel -> USD; invalide n'est jamais converti en zéro."""
    if couts is None:
        return 0.0
    if not isinstance(couts, dict):
        raise ValueError("COST_INVALID")
    valeurs = []
    for key in COUTS:
        value = couts.get(key, 0.0)
        if isinstance(value, bool):
            raise ValueError("COST_INVALID")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("COST_INVALID") from exc
        if not math.isfinite(number) or number < 0:
            raise ValueError("COST_INVALID")
        valeurs.append(number)
    tot_bps = sum(valeurs)
    return notional * tot_bps / 1e4


class PortefeuillePaper:
    """Capital partagé. Levier borne la marge par position. Aucune position n'ouvre si la marge dépasse le
    cash disponible (capital réellement partagé). Tout événement est journalisé dans un ledger append-only."""

    def __init__(self, capital_initial: float = 100.0, *, levier: float = 1.0):
        self.capital_initial = float(capital_initial)
        if not math.isfinite(self.capital_initial) or self.capital_initial <= 0:
            raise ValueError("CAPITAL_INITIAL_INVALID")
        self.cash = float(capital_initial)
        self.levier = float(levier)
        if not math.isfinite(self.levier) or self.levier < 1.0:
            raise ValueError("LEVERAGE_INVALID")
        self.positions: dict[str, dict] = {}
        self.ledger: list[dict] = []
        self._signal_ids: set[str] = set()
        self.realized = 0.0
        self.frais_cumules = 0.0
        self.pic_equity = float(capital_initial)
        self.max_drawdown = 0.0
        self._marks: dict[str, float] = {}
        self._mark_receipts: dict[str, dict] = {}

    # ── marge partagée ──
    def _marge(self, notional: float) -> float:
        return abs(notional) / self.levier

    def marge_engagee(self) -> float:
        return sum(self._marge(p["notional"]) for p in self.positions.values())

    def cash_disponible(self) -> float:
        return self.cash

    # ── cycle de vie ──
    def ouvrir(self, position_id: str, *, coin: str, sens: int, notional: float, prix: float,
               ts_ms: float = 0.0, couts: dict | None = None,
               filled_quantity: float | None = None, signal_id: str | None = None) -> dict:
        if signal_id is not None:
            if not isinstance(signal_id, str) or len(signal_id) != 64:
                return {"refus": "SIGNAL_ID_INVALIDE", "position_id": position_id}
            if signal_id in self._signal_ids:
                return {"refus": "SIGNAL_DEJA_TRAITE", "position_id": position_id}
        if position_id in self.positions:
            return {"refus": "POSITION_EXISTE", "position_id": position_id}
        if not math.isfinite(float(notional)) or notional <= 0 or not math.isfinite(float(prix)) or prix <= 0:
            return {"refus": "TAILLE_OU_PRIX_INVALIDE", "position_id": position_id}
        quantity = float(notional) / float(prix) if filled_quantity is None else float(filled_quantity)
        if (
            not math.isfinite(quantity)
            or quantity <= 0.0
            or not math.isclose(quantity * float(prix), float(notional), rel_tol=1e-8, abs_tol=1e-8)
        ):
            return {"refus": "FILL_QUANTITY_INCOHERENT", "position_id": position_id}
        marge = self._marge(notional)
        try:
            cout = _cost_usd(notional, couts)
        except ValueError:
            return {"refus": "COUT_INVALIDE", "position_id": position_id}
        if marge + cout > self.cash + 1e-9:                    # capital PARTAGÉ : pas d'ouverture au-delà du cash
            return {"refus": "CAPITAL_INSUFFISANT", "besoin": round(marge + cout, 4), "cash": round(self.cash, 4)}
        self.cash -= (marge + cout)
        self.frais_cumules += cout
        self.realized -= cout                                   # les coûts d'ouverture pèsent sur le réalisé
        self.positions[position_id] = {"position_id": position_id, "coin": coin, "sens": int(sens),
                                       "notional": float(notional), "entry_px": float(prix),
                                       "quantity": quantity, "marge": marge}
        self._marks[coin] = float(prix)
        self._mark_receipts.pop(coin, None)
        event_kwargs = {"coin": coin, "sens": sens, "notional": notional, "prix": prix,
                        "quantity": quantity, "cout_usd": cout, "ts_ms": ts_ms}
        if signal_id is not None:
            self._signal_ids.add(signal_id)
            event_kwargs["signal_id"] = signal_id
        return self._evt("OPEN", position_id, **event_kwargs)

    def ajouter(self, position_id: str, *, notional: float, prix: float, ts_ms: float = 0.0,
                couts: dict | None = None, filled_quantity: float | None = None) -> dict:
        p = self.positions.get(position_id)
        if not p:
            return {"refus": "POSITION_ABSENTE", "position_id": position_id}
        if not math.isfinite(float(notional)) or notional <= 0 or not math.isfinite(float(prix)) or prix <= 0:
            return {"refus": "TAILLE_OU_PRIX_INVALIDE", "position_id": position_id}
        quantite_ajoutee = float(notional) / float(prix) if filled_quantity is None else float(filled_quantity)
        if (
            not math.isfinite(quantite_ajoutee)
            or quantite_ajoutee <= 0.0
            or not math.isclose(quantite_ajoutee * float(prix), float(notional), rel_tol=1e-8, abs_tol=1e-8)
        ):
            return {"refus": "FILL_QUANTITY_INCOHERENT", "position_id": position_id}
        marge_sup = self._marge(notional)
        try:
            cout = _cost_usd(notional, couts)
        except ValueError:
            return {"refus": "COUT_INVALIDE", "position_id": position_id}
        if marge_sup + cout > self.cash + 1e-9:
            return {"refus": "CAPITAL_INSUFFISANT"}
        # Le prix moyen est pondéré par les unités achetées, pas par les dollars.
        tot = p["notional"] + notional
        p["quantity"] = float(p["quantity"]) + quantite_ajoutee
        p["entry_px"] = tot / p["quantity"] if p["quantity"] else prix
        p["notional"] = tot
        p["marge"] += marge_sup
        self.cash -= (marge_sup + cout)
        self.frais_cumules += cout
        self.realized -= cout
        self._marks[p["coin"]] = float(prix)
        self._mark_receipts.pop(p["coin"], None)
        return self._evt("ADD", position_id, coin=p["coin"], sens=p["sens"], notional=notional, prix=prix,
                         quantity=quantite_ajoutee, cout_usd=cout, ts_ms=ts_ms)

    def _pnl_usd(self, p: dict, prix_sortie: float, notional: float) -> float:
        """PnL sur la fraction du coût de base portée par `notional`, en unités réelles."""
        entry_px = float(p["entry_px"])
        base_notional = float(p["notional"])
        quantity = float(p["quantity"])
        if not all(math.isfinite(value) for value in (entry_px, base_notional, quantity, prix_sortie, notional)):
            raise ValueError("COST_BASIS_NON_FINITE")
        if base_notional == 0.0 and quantity == 0.0 and notional == 0.0:
            return 0.0
        if entry_px <= 0 or base_notional <= 0 or quantity <= 0:
            raise ValueError("COST_BASIS_INVALID")
        fraction = float(notional) / base_notional
        return int(p["sens"]) * (float(prix_sortie) - entry_px) * quantity * fraction

    def reduire(self, position_id: str, *, fraction: float, prix: float, ts_ms: float = 0.0,
                couts: dict | None = None) -> dict:
        p = self.positions.get(position_id)
        if not p:
            return {"refus": "POSITION_ABSENTE", "position_id": position_id}
        fraction = max(0.0, min(1.0, float(fraction)))
        notional_reduit = p["notional"] * fraction
        quantity_reduite = float(p["quantity"]) * fraction
        pnl = self._pnl_usd(p, prix, notional_reduit)
        try:
            cout = _cost_usd(notional_reduit, couts)
        except ValueError:
            return {"refus": "COUT_INVALIDE", "position_id": position_id}
        marge_liberee = self._marge(notional_reduit)
        self.cash += marge_liberee + pnl - cout
        self.realized += pnl - cout
        self.frais_cumules += cout
        p["notional"] -= notional_reduit
        p["quantity"] = max(0.0, float(p["quantity"]) - quantity_reduite)
        p["marge"] -= marge_liberee
        self._marks[p["coin"]] = float(prix)
        self._mark_receipts.pop(p["coin"], None)
        type_evt = "CLOSE" if p["notional"] <= 1e-9 else "REDUCE"   # une réduction totale = CLOSE (ledger honnête)
        evt = self._evt(type_evt, position_id, coin=p["coin"], sens=p["sens"], notional=notional_reduit,
                        prix=prix, quantity=quantity_reduite, cout_usd=cout, pnl_usd=pnl, ts_ms=ts_ms)
        if p["notional"] <= 1e-9:
            self.positions.pop(position_id, None)
        return evt

    def fermer(self, position_id: str, *, prix: float, ts_ms: float = 0.0, couts: dict | None = None) -> dict:
        p = self.positions.get(position_id)
        if not p:
            return {"refus": "POSITION_ABSENTE", "position_id": position_id}
        return self.reduire(position_id, fraction=1.0, prix=prix, ts_ms=ts_ms, couts=couts)

    # ── valorisation ──
    def marquer(self, prix_par_coin: dict, *, recus: dict | None = None) -> dict:
        """Apply marks only with an integrity-checked receipt bound to coin and price.

        The receipt hash proves payload integrity/binding only, not source authenticity. Actual economic
        proof still requires the canonical market-truth admission path.
        """
        if not isinstance(prix_par_coin, dict) or not prix_par_coin:
            return {"refus": "MARKS_INVALIDES", "appliques": 0}
        recus = recus if isinstance(recus, dict) else {}
        a_appliquer = []
        for coin, raw_price in prix_par_coin.items():
            if not isinstance(coin, str) or not coin.strip() or isinstance(raw_price, bool):
                return {"refus": "MARK_INVALIDE", "coin": str(coin), "appliques": 0}
            try:
                price = float(raw_price)
            except (TypeError, ValueError, OverflowError):
                return {"refus": "MARK_INVALIDE", "coin": coin, "appliques": 0}
            if not math.isfinite(price) or price <= 0 or not _valider_recu_mark(recus.get(coin), coin=coin, prix=price):
                return {"refus": "MARK_RECEIPT_INVALID", "coin": coin, "appliques": 0}
            recu = dict(recus[coin])
            last_coin_event = next((event for event in reversed(self.ledger)
                                    if isinstance(event, dict) and event.get("coin") == coin), None)
            if last_coin_event is not None:
                try:
                    last_exchange_ts = float(last_coin_event.get("ts_ms"))
                except (TypeError, ValueError, OverflowError):
                    return {"refus": "MARK_HISTORY_INVALID", "coin": coin, "appliques": 0}
            else:
                last_exchange_ts = -math.inf
            if float(recu["exchange_ts_ms"]) < last_exchange_ts:
                return {"refus": "MARK_RECEIPT_STALE", "coin": coin, "appliques": 0}
            a_appliquer.append((coin, price, recu))
        for coin, price, recu in a_appliquer:
            self._marks[coin] = price
            self._mark_receipts[coin] = recu
            self._evt("MARK", "mark:" + coin, coin=coin, prix=price,
                      ts_ms=float(recu["exchange_ts_ms"]), recu_mark=recu)
        return {"appliques": len(a_appliquer), "status": "RECEIPT_INTEGRITY_ONLY"}

    def pnl_latent(self) -> float:
        return sum(self._pnl_usd(p, self._marks.get(p["coin"], p["entry_px"]), p["notional"])
                   for p in self.positions.values())

    def equity(self) -> float:
        return self.cash + self.marge_engagee() + self.pnl_latent()

    def _maj_drawdown(self) -> None:
        eq = self.equity()
        self.pic_equity = max(self.pic_equity, eq)
        self.max_drawdown = max(self.max_drawdown, self.pic_equity - eq)

    # ── ledger + réconciliation ──
    def _evt(self, type_: str, position_id: str, **kw) -> dict:
        evt = {"type": type_, "position_id": position_id, **kw,
               "cash_apres": round(self.cash, 6), "realized_apres": round(self.realized, 6)}
        self.ledger.append(evt)
        self._maj_drawdown()
        return evt

    def ecrire_ledger(self, chemin: Path) -> None:
        chemin = Path(chemin)
        chemin.parent.mkdir(parents=True, exist_ok=True)
        with chemin.open("w", encoding="utf-8") as f:
            for e in self.ledger:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")

    def reconcilier(self) -> dict:
        """RECONSTRUIT indépendamment depuis le ledger : realized (REDUCE/CLOSE − coûts), cash, equity,
        drawdown, ROI total/déployé. `coherent` compare la reconstruction aux compteurs courants."""
        errors: list[str] = []
        cash = self.capital_initial
        realized = 0.0
        fees = 0.0
        positions: dict[str, dict] = {}
        marks: dict[str, float] = {}
        mark_receipts: dict[str, dict] = {}
        peak_margin = 0.0
        peak_equity = self.capital_initial
        max_drawdown = 0.0
        for index, event in enumerate(self.ledger):
            if not isinstance(event, dict):
                errors.append(f"EVENT_INVALID:{index}")
                continue
            kind = event.get("type")
            pid = event.get("position_id")
            try:
                if kind in {"OPEN", "ADD", "REDUCE", "CLOSE"}:
                    coin = event["coin"]
                    sens = int(event["sens"])
                    notional = float(event["notional"])
                    price = float(event["prix"])
                    quantity = float(event["quantity"])
                    cost = float(event["cout_usd"])
                    if (not isinstance(coin, str) or sens not in {-1, 1}
                            or not all(math.isfinite(x) for x in (notional, price, quantity, cost))
                            or notional <= 0 or price <= 0 or quantity <= 0 or cost < 0):
                        raise ValueError("EVENT_FIELDS_INVALID")
                    fees += cost
                    marks[coin] = price
                    mark_receipts.pop(coin, None)
                    if kind == "OPEN":
                        if pid in positions:
                            raise ValueError("POSITION_ALREADY_OPEN")
                        if not math.isclose(quantity * price, notional, rel_tol=1e-8, abs_tol=1e-8):
                            raise ValueError("OPEN_FILL_NOTIONAL_MISMATCH")
                        margin = notional / self.levier
                        cash -= margin + cost
                        realized -= cost
                        positions[pid] = {"position_id": pid, "coin": coin, "sens": sens,
                                          "notional": notional, "entry_px": price,
                                          "quantity": quantity, "marge": margin}
                    elif kind == "ADD":
                        position = positions.get(pid)
                        if (not position or position["coin"] != coin or position["sens"] != sens
                                or not math.isclose(quantity * price, notional, rel_tol=1e-8, abs_tol=1e-8)):
                            raise ValueError("ADD_WITHOUT_POSITION")
                        margin = notional / self.levier
                        cash -= margin + cost
                        realized -= cost
                        position["entry_px"] = (position["notional"] + notional) / (position["quantity"] + quantity)
                        position["notional"] += notional
                        position["quantity"] += quantity
                        position["marge"] += margin
                    else:
                        position = positions.get(pid)
                        if not position or position["coin"] != coin or position["sens"] != sens:
                            raise ValueError("CLOSE_WITHOUT_POSITION")
                        if (notional > position["notional"] + TOLERANCE_USD
                                or quantity > position["quantity"] + 1e-9
                                or not math.isclose(quantity * position["entry_px"], notional,
                                                    rel_tol=1e-8, abs_tol=TOLERANCE_USD)):
                            raise ValueError("CLOSE_EXCEEDS_POSITION")
                        pnl = sens * (price - position["entry_px"]) * quantity
                        recorded_pnl = float(event["pnl_usd"])
                        if not math.isclose(pnl, recorded_pnl, rel_tol=1e-8, abs_tol=TOLERANCE_USD):
                            raise ValueError("PNL_EVENT_INCOHERENT")
                        fraction = notional / position["notional"]
                        released_margin = position["marge"] * fraction
                        cash += released_margin + pnl - cost
                        realized += pnl - cost
                        position["notional"] -= notional
                        position["quantity"] -= quantity
                        position["marge"] -= released_margin
                        if kind == "CLOSE":
                            if position["notional"] > TOLERANCE_USD or position["quantity"] > 1e-8:
                                raise ValueError("CLOSE_LEFT_POSITION")
                            positions.pop(pid)
                        elif position["notional"] <= TOLERANCE_USD or position["quantity"] <= 1e-8:
                            raise ValueError("REDUCE_CLOSED_POSITION")
                elif kind == "MARK":
                    coin, price, receipt = event["coin"], float(event["prix"]), event["recu_mark"]
                    if (not isinstance(coin, str) or not math.isfinite(price) or price <= 0
                            or not _valider_recu_mark(receipt, coin=coin, prix=price)
                            or float(event["ts_ms"]) != float(receipt["exchange_ts_ms"])):
                        raise ValueError("MARK_RECEIPT_INVALID")
                    previous = mark_receipts.get(coin)
                    if previous and float(receipt["exchange_ts_ms"]) < float(previous["exchange_ts_ms"]):
                        raise ValueError("MARK_RECEIPT_OUT_OF_ORDER")
                    marks[coin] = price
                    mark_receipts[coin] = dict(receipt)
                else:
                    raise ValueError("EVENT_TYPE_UNKNOWN")
                snap_cash = float(event["cash_apres"])
                snap_realized = float(event["realized_apres"])
                if (not math.isclose(cash, snap_cash, rel_tol=1e-8, abs_tol=TOLERANCE_USD)
                        or not math.isclose(realized, snap_realized, rel_tol=1e-8, abs_tol=TOLERANCE_USD)):
                    raise ValueError("LEDGER_SNAPSHOT_MISMATCH")
                margin_now = sum(position["marge"] for position in positions.values())
                if cash < -TOLERANCE_USD:
                    raise ValueError("CASH_BELOW_ZERO")
                peak_margin = max(peak_margin, margin_now)
                equity_now = cash + margin_now + sum(
                    position["sens"] * (marks[position["coin"]] - position["entry_px"]) * position["quantity"]
                    for position in positions.values()
                )
                peak_equity = max(peak_equity, equity_now)
                max_drawdown = max(max_drawdown, peak_equity - equity_now)
            except (KeyError, TypeError, ValueError, OverflowError, ZeroDivisionError) as exc:
                errors.append(f"LEDGER_INVALID:{index}:{exc}")
                break

        equity_rebuilt = cash + sum(position["marge"] for position in positions.values()) + sum(
            position["sens"] * (marks[position["coin"]] - position["entry_px"]) * position["quantity"]
            for position in positions.values() if position["coin"] in marks
        ) if all(position["coin"] in marks for position in positions.values()) else None
        try:
            equity_observed = self.equity()
        except (TypeError, ValueError, OverflowError, ZeroDivisionError):
            equity_observed = None
        state_matches = (
            math.isclose(cash, self.cash, rel_tol=1e-8, abs_tol=TOLERANCE_USD)
            and math.isclose(realized, self.realized, rel_tol=1e-8, abs_tol=TOLERANCE_USD)
            and math.isclose(fees, self.frais_cumules, rel_tol=1e-8, abs_tol=TOLERANCE_USD)
            and set(positions) == set(self.positions)
            and all(
                positions[pid].get(key) == self.positions[pid].get(key)
                if key in {"position_id", "coin", "sens"}
                else math.isclose(float(positions[pid][key]), float(self.positions[pid].get(key)), rel_tol=1e-8, abs_tol=TOLERANCE_USD)
                for pid in positions for key in ("position_id", "coin", "sens", "notional", "entry_px", "quantity", "marge")
            )
            and marks == self._marks
            and mark_receipts == self._mark_receipts
            and math.isclose(peak_equity, self.pic_equity, rel_tol=1e-8, abs_tol=TOLERANCE_USD)
            and math.isclose(max_drawdown, self.max_drawdown, rel_tol=1e-8, abs_tol=TOLERANCE_USD)
            and (equity_rebuilt is None or equity_observed is not None
                 and math.isclose(equity_rebuilt, equity_observed, rel_tol=1e-8, abs_tol=TOLERANCE_USD))
        )
        coherent = not errors and state_matches
        roi_total = ((equity_rebuilt - self.capital_initial) / self.capital_initial * 100.0
                     if equity_rebuilt is not None else None)
        roi_deploye = realized / peak_margin * 100.0 if peak_margin > 0 else None
        mark_receipt_integrity_ok = not any("MARK_RECEIPT" in error for error in errors)
        if positions:
            valuation_status = "MARK_RECEIPT_HASH_BOUND_NOT_SOURCE_AUTHENTICATED" if mark_receipts else "EXECUTION_FILL_REFERENCE_ONLY"
        else:
            valuation_status = "CLOSED_POSITIONS_REALIZED"
        return {"capital_initial": round(self.capital_initial, 4), "cash": round(self.cash, 4),
                "marge_engagee": round(self.marge_engagee(), 4), "pnl_realise": round(self.realized, 4),
                "cash_reconstruit": round(cash, 4), "ecart_cash": round(self.cash - cash, 4),
                "pnl_realise_reconstruit": round(realized, 4), "frais_cumules": round(self.frais_cumules, 4),
                "frais_reconstruits": round(fees, 4), "ecart_frais": round(self.frais_cumules - fees, 4),
                "positions_reconstruites": positions, "recu_mark_integrite_ok": mark_receipt_integrity_ok,
                "authenticite_source_mark_verifiee": False, "valorisation_status": valuation_status,
                "equity_reconstruite": round(equity_rebuilt, 4) if equity_rebuilt is not None else None,
                "equity": round(equity_observed, 4) if equity_observed is not None else None,
                "drawdown_usd": round(self.max_drawdown, 4), "pic_marge_usd": round(peak_margin, 4),
                "roi_total_pct": (round(roi_total, 4) if roi_total is not None else None),
                "roi_deploye_pct": (round(roi_deploye, 4) if roi_deploye is not None else None),
                "positions_ouvertes": len(self.positions), "n_evenements": len(self.ledger),
                "erreurs_reconciliation": errors, "coherent": bool(coherent)}


__all__ = ["PortefeuillePaper", "COUTS"]
