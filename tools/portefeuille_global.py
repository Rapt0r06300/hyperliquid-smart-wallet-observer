"""PORTEFEUILLE GLOBAL VIVANT ET PERSISTANT DU RUN (Flo 26/07, AF-P3). UN seul objet pour tout le run :
capital/cash/marge uniques, positions PERSISTANTES, OPEN/ADD/REDUCE/CLOSE/FLIP, expositions simultanées,
concurrence RÉELLE entre candidats (refus si capital insuffisant), checkpoint + REPRISE des positions après
crash, valorisation live, equity curve chronologique, drawdown réel. La réconciliation compare INDÉPENDAMMENT
le ledger reconstruit au snapshot courant (`coherent` calculé, JAMAIS codé True). 0 ordre réel, paper-only.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

COUTS = ("fees_bps", "spread_bps", "slippage_bps", "impact_bps", "funding_bps", "latency_bps")


def _cost_usd(notional: float, couts: dict | None) -> float:
    if not couts:
        return 0.0
    return abs(notional) * sum(float(couts.get(k) or 0.0) for k in COUTS) / 1e4


class PortefeuilleGlobal:
    """État sur disque : state.json (snapshot) + ledger.jsonl (append-only). Reprenable après crash."""

    def __init__(self, dossier: Path, *, capital_initial: float = 100.0, levier: float = 3.0,
                 max_expo_coin_frac: float = 0.5):
        self.dir = Path(dossier)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.dir / "state.json"
        self.ledger_path = self.dir / "ledger.jsonl"
        self.max_expo_coin_frac = float(max_expo_coin_frac)
        st = self._charger()
        self.capital_initial = st.get("capital_initial", float(capital_initial))
        self.levier = st.get("levier", float(levier))
        self.cash = st.get("cash", self.capital_initial)
        self.realized = st.get("realized", 0.0)
        self.frais_cumules = st.get("frais_cumules", 0.0)
        self.pic_equity = st.get("pic_equity", self.capital_initial)
        self.max_drawdown = st.get("max_drawdown", 0.0)
        self.positions = st.get("positions", {})             # PERSISTANTES : reprises telles quelles après crash
        self._marks = st.get("marks", {})
        self.turnover = st.get("turnover", 0.0)
        self._basis_unverified: set[str] = set()
        self._signal_ids: set[str] = set()
        self._signal_ids_loaded = False
        self._signal_ledger_valid = True
        self._restaurer_quantites_legacy()

    # ── persistance ──
    def _charger(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _restaurer_quantites_legacy(self) -> None:
        """Recover exact open units for old snapshots from their append-only event ledger."""
        legacy_ids = {
            str(position_id)
            for position_id, position in self.positions.items()
            if not _position_basis_valid(position)
        }
        if not legacy_ids:
            return
        if not self.ledger_path.is_file():
            self._basis_unverified = legacy_ids
            return

        rebuilt: dict[str, dict] = {}
        closed_ids: set[str] = set()
        try:
            with self.ledger_path.open("r", encoding="utf-8") as ledger_file:
                for line in ledger_file:
                    if not line.strip():
                        continue
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        raise ValueError("portfolio ledger row is not an object")
                    position_id = str(event.get("position_id") or "")
                    if position_id not in legacy_ids:
                        continue
                    event_type = event.get("type")
                    if event_type in {"OPEN", "ADD"}:
                        notional = _positive_finite(event.get("notional"))
                        price = _positive_finite(event.get("prix"))
                        coin = str(event.get("coin") or "")
                        sens = event.get("sens")
                        if notional is None or price is None or not coin or type(sens) is not int:
                            raise ValueError("portfolio ledger entry cannot prove cost basis")
                        quantity = notional / price
                        if not math.isfinite(quantity) or quantity <= 0.0:
                            raise ValueError("portfolio ledger quantity is invalid")
                        if event_type == "OPEN":
                            rebuilt[position_id] = {
                                "basis": notional,
                                "quantity": quantity,
                                "coin": coin,
                                "sens": sens,
                            }
                            closed_ids.discard(position_id)
                        else:
                            current = rebuilt.get(position_id)
                            if current is None or current["coin"] != coin or current["sens"] != sens:
                                raise ValueError("portfolio ADD has no matching open position")
                            current["basis"] += notional
                            current["quantity"] += quantity
                    elif event_type in {"REDUCE", "CLOSE"}:
                        current = rebuilt.get(position_id)
                        notional = _positive_finite(event.get("notional"))
                        if current is None or notional is None or notional > current["basis"] + 1e-8:
                            raise ValueError("portfolio reduction cannot be reconciled")
                        fraction = min(1.0, notional / current["basis"])
                        current["basis"] = max(0.0, current["basis"] - notional)
                        current["quantity"] *= 1.0 - fraction
                        if event_type == "CLOSE" or current["basis"] <= 1e-8:
                            rebuilt.pop(position_id, None)
                            closed_ids.add(position_id)
                    else:
                        raise ValueError("unknown portfolio event prevents basis recovery")
        except (OSError, UnicodeError, ValueError, TypeError, json.JSONDecodeError):
            self._basis_unverified = legacy_ids
            return

        for position_id in legacy_ids:
            position = self.positions[position_id]
            recovered = rebuilt.get(position_id)
            expected_basis = _positive_finite(position.get("notional"))
            raw_basis = _finite_number(position.get("notional"))
            if recovered is None and raw_basis == 0.0 and position_id in closed_ids:
                self.positions.pop(position_id, None)
                continue
            if (
                recovered is None
                or expected_basis is None
                or abs(recovered["basis"] - expected_basis) > max(1e-7, expected_basis * 1e-9)
                or recovered["coin"] != position.get("coin")
                or recovered["sens"] != position.get("sens")
                or not math.isfinite(recovered["quantity"])
                or recovered["quantity"] <= 0.0
            ):
                self._basis_unverified.add(position_id)
                continue
            position["quantity"] = recovered["quantity"]
            position["entry_px"] = recovered["basis"] / recovered["quantity"]

    def _sauver(self):
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({
            "capital_initial": self.capital_initial, "levier": self.levier, "cash": self.cash,
            "realized": self.realized, "frais_cumules": self.frais_cumules, "pic_equity": self.pic_equity,
            "max_drawdown": self.max_drawdown, "positions": self.positions, "marks": self._marks,
            "turnover": self.turnover}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _append(self, evt: dict):
        with self.ledger_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(evt, ensure_ascii=False) + "\n")

    def _charger_signal_ids(self) -> bool:
        """Load stable forward admission identities from the authoritative append-only ledger once."""
        if self._signal_ids_loaded:
            return self._signal_ledger_valid
        self._signal_ids_loaded = True
        if not self.ledger_path.is_file():
            return True
        try:
            with self.ledger_path.open("r", encoding="utf-8") as ledger_file:
                for line in ledger_file:
                    if not line.strip():
                        continue
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        raise ValueError("portfolio ledger row is not an object")
                    signal_id = event.get("signal_id")
                    if signal_id is not None:
                        if not isinstance(signal_id, str) or len(signal_id) != 64:
                            raise ValueError("portfolio ledger signal identity is invalid")
                        self._signal_ids.add(signal_id)
        except (OSError, UnicodeError, ValueError, TypeError, json.JSONDecodeError):
            self._signal_ledger_valid = False
        return self._signal_ledger_valid

    # ── marge / expositions ──
    def _marge(self, notional: float) -> float:
        return abs(notional) / self.levier

    def marge_engagee(self) -> float:
        return sum(self._marge(p["notional"]) for p in self.positions.values())

    def exposition_coin(self, coin: str) -> float:
        return sum(abs(p["notional"]) for p in self.positions.values() if p["coin"] == coin)

    # ── cycle de vie ──
    def ouvrir(self, position_id: str, *, coin: str, sens: int, notional: float, prix: float,
               ts_ms: float = 0.0, couts: dict | None = None,
               filled_quantity: float | None = None, signal_id: str | None = None) -> dict:
        if signal_id is not None:
            if not isinstance(signal_id, str) or len(signal_id) != 64:
                return {"refus": "SIGNAL_ID_INVALIDE"}
            if not self._charger_signal_ids():
                return {"refus": "SIGNAL_LEDGER_INVERIFIABLE"}
            if signal_id in self._signal_ids:
                return {"refus": "SIGNAL_DEJA_TRAITE"}
        if self._basis_unverified:
            return {"refus": "COUT_REVENU_INVERIFIABLE", "positions": sorted(self._basis_unverified)}
        if position_id in self.positions:
            return {"refus": "POSITION_EXISTE"}
        if _positive_finite(notional) is None or _positive_finite(prix) is None:
            return {"refus": "TAILLE_OU_PRIX_INVALIDE"}
        quantity = float(notional) / float(prix) if filled_quantity is None else _positive_finite(filled_quantity)
        if (
            quantity is None
            or not math.isclose(quantity * float(prix), float(notional), rel_tol=1e-8, abs_tol=1e-8)
        ):
            return {"refus": "FILL_QUANTITY_INCOHERENT"}
        marge = self._marge(notional); cout = _cost_usd(notional, couts)
        if marge + cout > self.cash + 1e-9:                  # capital PARTAGÉ : concurrence réelle
            return {"refus": "CAPITAL_INSUFFISANT", "cash": round(self.cash, 4)}
        if (self.exposition_coin(coin) + abs(notional)) > self.capital_initial * self.max_expo_coin_frac:
            return {"refus": "LIMITE_CONCENTRATION_COIN", "coin": coin}
        self.cash -= (marge + cout); self.realized -= cout; self.frais_cumules += cout; self.turnover += abs(notional)
        self.positions[position_id] = {"position_id": position_id, "coin": coin, "sens": int(sens),
                                       "notional": float(notional), "entry_px": float(prix),
                                       "quantity": quantity}
        self._marks[coin] = float(prix)
        if signal_id is not None:
            self._signal_ids.add(signal_id)
        return self._evt("OPEN", position_id, coin=coin, sens=sens, notional=notional, prix=prix,
                         quantity=quantity, cout_usd=cout, ts_ms=ts_ms, **(
                             {"signal_id": signal_id} if signal_id is not None else {}
                         ))

    def ajouter(self, position_id: str, *, notional: float, prix: float, ts_ms: float = 0.0,
                couts: dict | None = None, filled_quantity: float | None = None) -> dict:
        if self._basis_unverified:
            return {"refus": "COUT_REVENU_INVERIFIABLE", "positions": sorted(self._basis_unverified)}
        p = self.positions.get(position_id)
        if not p:
            return {"refus": "POSITION_ABSENTE"}
        if _positive_finite(notional) is None or _positive_finite(prix) is None:
            return {"refus": "TAILLE_OU_PRIX_INVALIDE"}
        quantite_ajoutee = float(notional) / float(prix) if filled_quantity is None else _positive_finite(filled_quantity)
        if (
            quantite_ajoutee is None
            or not math.isclose(quantite_ajoutee * float(prix), float(notional), rel_tol=1e-8, abs_tol=1e-8)
        ):
            return {"refus": "FILL_QUANTITY_INCOHERENT"}
        plafond_coin = self.capital_initial * self.max_expo_coin_frac
        if not math.isfinite(plafond_coin) or plafond_coin < 0.0:
            return {"refus": "LIMITE_CONCENTRATION_CONFIG_INVALIDE"}
        if self.exposition_coin(p["coin"]) + abs(float(notional)) > plafond_coin + 1e-9:
            return {"refus": "LIMITE_CONCENTRATION_COIN", "coin": p["coin"]}
        marge = self._marge(notional); cout = _cost_usd(notional, couts)
        if marge + cout > self.cash + 1e-9:
            return {"refus": "CAPITAL_INSUFFISANT"}
        tot = p["notional"] + notional
        p["quantity"] = float(p["quantity"]) + quantite_ajoutee
        p["entry_px"] = tot / p["quantity"] if p["quantity"] else prix
        p["notional"] = tot
        self.cash -= (marge + cout); self.realized -= cout; self.frais_cumules += cout; self.turnover += abs(notional)
        self._marks[p["coin"]] = float(prix)
        return self._evt("ADD", position_id, coin=p["coin"], sens=p["sens"], notional=notional, prix=prix,
                         quantity=quantite_ajoutee, cout_usd=cout, ts_ms=ts_ms)

    def _pnl(self, p, prix, notional):
        entry_px = float(p["entry_px"])
        base_notional = float(p["notional"])
        quantity = float(p["quantity"])
        if not all(math.isfinite(value) for value in (entry_px, base_notional, quantity, prix, notional)):
            raise RuntimeError("COST_BASIS_NON_FINITE")
        if base_notional == 0.0 and quantity == 0.0 and float(notional) == 0.0:
            return 0.0
        if entry_px <= 0.0 or base_notional <= 0.0 or quantity <= 0.0:
            raise RuntimeError("COST_BASIS_UNVERIFIED")
        fraction = float(notional) / base_notional
        return int(p["sens"]) * (float(prix) - entry_px) * quantity * fraction

    def reduire(self, position_id: str, *, fraction: float, prix: float, ts_ms: float = 0.0, couts: dict | None = None) -> dict:
        if self._basis_unverified:
            return {"refus": "COUT_REVENU_INVERIFIABLE", "positions": sorted(self._basis_unverified)}
        p = self.positions.get(position_id)
        if not p:
            return {"refus": "POSITION_ABSENTE"}
        fraction = max(0.0, min(1.0, float(fraction)))
        nr = p["notional"] * fraction
        quantity_reduite = float(p["quantity"]) * fraction
        pnl = self._pnl(p, prix, nr); cout = _cost_usd(nr, couts); ml = self._marge(nr)
        self.cash += ml + pnl - cout; self.realized += pnl - cout; self.frais_cumules += cout; self.turnover += abs(nr)
        p["notional"] -= nr; p["quantity"] = max(0.0, float(p["quantity"]) - quantity_reduite)
        self._marks[p["coin"]] = float(prix)
        t = "CLOSE" if p["notional"] <= 1e-9 else "REDUCE"
        close_position = p["notional"] <= 1e-9
        if close_position:
            self.positions.pop(position_id, None)
        evt = self._evt(t, position_id, coin=p["coin"], sens=p["sens"], notional=nr, prix=prix,
                        quantity=quantity_reduite, cout_usd=cout, pnl_usd=pnl, ts_ms=ts_ms)
        return evt

    def fermer(self, position_id: str, *, prix: float, ts_ms: float = 0.0, couts: dict | None = None) -> dict:
        return self.reduire(position_id, fraction=1.0, prix=prix, ts_ms=ts_ms, couts=couts)

    def flip(self, position_id: str, *, prix: float, ts_ms: float = 0.0, couts: dict | None = None) -> dict:
        """FLIP : ferme la position et en rouvre une de sens OPPOSÉ, même notionnel (si le capital suit)."""
        p = self.positions.get(position_id)
        if not p:
            return {"refus": "POSITION_ABSENTE"}
        coin, sens, notional = p["coin"], p["sens"], p["notional"]
        self.fermer(position_id, prix=prix, ts_ms=ts_ms, couts=couts)
        return self.ouvrir(position_id + ":flip", coin=coin, sens=-sens, notional=notional, prix=prix, ts_ms=ts_ms, couts=couts)

    # ── valorisation ──
    def marquer(self, prix_par_coin: dict):
        for c, px in (prix_par_coin or {}).items():
            self._marks[c] = float(px)
        self._sauver()

    def pnl_latent(self) -> float:
        if self._basis_unverified:
            raise RuntimeError("COST_BASIS_UNVERIFIED: " + ", ".join(sorted(self._basis_unverified)))
        return sum(self._pnl(p, self._marks.get(p["coin"], p["entry_px"]), p["notional"]) for p in self.positions.values())

    def equity(self) -> float:
        return self.cash + self.marge_engagee() + self.pnl_latent()

    def _evt(self, type_, position_id, **kw) -> dict:
        evt = {"type": type_, "position_id": position_id, **kw,
               "cash_apres": round(self.cash, 6), "realized_apres": round(self.realized, 6)}
        self._append(evt)
        eq = self.equity(); self.pic_equity = max(self.pic_equity, eq); self.max_drawdown = max(self.max_drawdown, self.pic_equity - eq)
        self._sauver()                                        # CHECKPOINT à chaque événement (reprise après crash)
        return evt

    # ── réconciliation indépendante ──
    def reconcilier(self) -> dict:
        """Reconstruit realized + cash depuis le LEDGER (streaming) et compare au snapshot courant. `coherent`
        est CALCULÉ (jamais codé True)."""
        cash = self.capital_initial; realized = 0.0; marge = 0.0
        n = {"OPEN": 0, "ADD": 0, "REDUCE": 0, "CLOSE": 0}
        if self.ledger_path.exists():
            with self.ledger_path.open("r", encoding="utf-8", errors="ignore") as fled:  # STREAMING (FX-7), pas splitlines()
                for l in fled:
                    l = l.strip()
                    if not l:
                        continue
                    try:
                        e = json.loads(l)
                    except ValueError:
                        continue
                    t = e.get("type"); cout = float(e.get("cout_usd") or 0.0); pnl = float(e.get("pnl_usd") or 0.0)
                    m = abs(float(e.get("notional") or 0.0)) / self.levier
                    if t in ("OPEN", "ADD"):
                        cash -= (m + cout); realized -= cout; marge += m; n[t] += 1
                    elif t in ("REDUCE", "CLOSE"):
                        cash += (m + pnl - cout); realized += pnl - cout; marge = max(0.0, marge - m); n[t] += 1
        basis_verified = not self._basis_unverified
        current_equity = None
        latent = None
        if basis_verified:
            try:
                latent = self.pnl_latent()
                current_equity = self.cash + self.marge_engagee() + latent
            except (RuntimeError, ValueError, TypeError, OverflowError):
                basis_verified = False
        coherent = basis_verified and abs(cash - self.cash) < 1e-4 and abs(realized - self.realized) < 1e-4
        roi_total = (
            (current_equity - self.capital_initial) / self.capital_initial * 100.0
            if current_equity is not None and self.capital_initial
            else None
        )
        deploye = max(self.capital_initial - self.cash, 1e-9)
        return {"capital_initial": round(self.capital_initial, 4), "cash_snapshot": round(self.cash, 4),
                "cash_ledger": round(cash, 4), "realized_snapshot": round(self.realized, 4),
                "realized_ledger": round(realized, 4),
                "pnl_latent": round(latent, 4) if latent is not None else None,
                "equity": round(current_equity, 4) if current_equity is not None else None,
                "drawdown_usd": round(self.max_drawdown, 4), "positions_ouvertes": len(self.positions),
                "roi_total_pct": (round(roi_total, 4) if roi_total is not None else None),
                "roi_deploye_pct": round(self.realized / deploye * 100.0, 4), "turnover": round(self.turnover, 4),
                "evenements": n, "cost_basis_verified": bool(basis_verified),
                "cost_basis_unverified_positions": sorted(self._basis_unverified),
                "coherent": bool(coherent)}


def _positive_finite(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 0.0 else None


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _position_basis_valid(position: object) -> bool:
    if not isinstance(position, dict):
        return False
    notional = _positive_finite(position.get("notional"))
    entry_px = _positive_finite(position.get("entry_px"))
    quantity = _positive_finite(position.get("quantity"))
    if notional is None or entry_px is None or quantity is None:
        return False
    return abs(entry_px * quantity - notional) <= max(1e-7, notional * 1e-9)


__all__ = ["PortefeuilleGlobal", "COUTS"]
