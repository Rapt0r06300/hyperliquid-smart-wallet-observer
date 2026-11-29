"""Harnais technique isolé de parité replay/forward pour le pipeline PAPER Copy-Vault.

Ce module exerce son propre `PipelineCanonique` et ne lance pas le runtime de production.
Le runtime en dépôt passe par `strategies.fusion_runtime` et
`paper_trading.fusion_paper_engine_adapter`; une parité ici n'est ni un replay de marché,
ni une preuve économique, ni la validation de cette chaîne active.

Le harnais réutilise `ops.paper_canonique` (`PaperIntent`, le gate de scope et
`remplir_partiellement`) et teste sa parité interne replay/forward. Le reçu marque
explicitement la portée `ISOLATED_TECHNICAL_HARNESS` et `production_runtime_executed=false`.

Sécurité : `PaperIntent` et `remplir_partiellement` sont paper_only (real_execution=False). 0 réseau, 0 ordre réel.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from decimal import Decimal
from numbers import Real
from typing import Any

from hl_observer.backtesting.copy_vault_protocol import (
    MAX_GROSS_EXPOSURE_USD,
    NOTIONAL_USD,
    canonical_copy_vault_coin,
)
from hl_observer.ops.paper_canonique import (
    PaperIntent,
    ScopeViolation,
    remplir_partiellement,
    strategie_autorisee,
)

_REQUIS = ("seq", "ts_ms", "coin", "mid")
_E2E_STAGES = ("SAFE", "WALLET", "SIGNAL", "RISK", "PAPER", "LEDGER", "OOS")


def _nombre_reel_fini(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (Real, Decimal)):
        return None
    try:
        converted = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return converted if math.isfinite(converted) else None


def paper_pipeline_safety_receipt(result: object) -> dict[str, object]:
    """Validate an E2E technical result without certifying economics or execution."""
    valid = (
        isinstance(result, Mapping)
        and result.get("paper_only") is True
        and result.get("real_execution") is False
        and result.get("economic_verdict") in {"UNMEASURABLE", "PROVEN_TECHNICAL"}
        and result.get("closure_allowed") is False
        and bool(result.get("stages"))
    )
    return {
        "status": "PROVEN" if valid else "REJECTED",
        "verdict": "PAPER_PIPELINE_SAFE" if valid else "PAPER_PIPELINE_UNSAFE",
        "paper_only": True,
        "real_execution": False,
        "economic_promotion": False,
        "mutation": False,
        "fail_closed": not valid,
    }


def e2e_technical_closure_receipt(result: object) -> dict[str, object]:
    """Validate the complete technical stage chain without economic closure."""
    stages = result.get("stages") if isinstance(result, Mapping) else None
    errors = result.get("errors") if isinstance(result, Mapping) else None
    valid = (
        isinstance(result, Mapping)
        and result.get("paper_only") is True
        and result.get("real_execution") is False
        and result.get("economic_verdict") == "UNMEASURABLE"
        and result.get("closure_allowed") is False
        and isinstance(stages, (list, tuple))
        and tuple(stages) == _E2E_STAGES
        and isinstance(errors, list)
        and bool(errors)
        and all(isinstance(item, str) and item for item in errors)
    )
    return {
        "status": "PROVEN" if valid else "REJECTED",
        "verdict": "E2E_TECHNICAL_SAFE" if valid else "E2E_TECHNICAL_UNSAFE",
        "paper_only": True,
        "real_execution": False,
        "economic_verdict": "UNMEASURABLE",
        "closure_allowed": False,
        "promotion": False,
        "fail_closed": not valid,
    }


def _sha256_text(value: object) -> bool:
    text = str(value or "").strip().lower()
    return len(text) == 64 and all(char in "0123456789abcdef" for char in text)


def build_copy_vault_e2e_receipt(
    events: Sequence[Mapping[str, Any]],
    *,
    safe_manifest_sha256: str,
    oos_manifest_sha256: str,
    source_release: str,
) -> dict[str, Any]:
    """Exercise the isolated technical harness without claiming production or economics.

    Every event must carry non-empty lineage references for SAFE, wallet,
    signal, risk, PAPER, ledger and OOS. The function executes this module's
    harness in replay and forward mode; it does not invoke the production runtime.
    Missing provenance,
    non-finite values, a real-execution flag or a parity mismatch returns an
    honest non-closure verdict; no fill, PnL or order is fabricated.
    """

    errors: list[str] = []
    if not _sha256_text(safe_manifest_sha256):
        errors.append("SAFE_MANIFEST_HASH_INVALID")
    if not _sha256_text(oos_manifest_sha256):
        errors.append("OOS_MANIFEST_HASH_INVALID")
    if not str(source_release or "").strip():
        errors.append("SOURCE_RELEASE_MISSING")
    prepared: list[dict[str, Any]] = []
    for index, raw in enumerate(events):
        if not isinstance(raw, Mapping):
            errors.append(f"EVENT_{index}_INVALID")
            continue
        refs = raw.get("stage_refs")
        if not isinstance(refs, Mapping):
            errors.append(f"EVENT_{index}_STAGE_REFS_MISSING")
            continue
        for stage in _E2E_STAGES:
            if not str(refs.get(stage) or "").strip():
                errors.append(f"EVENT_{index}_{stage}_REF_MISSING")
        if str(raw.get("source_status") or "").upper() != "SAFE":
            errors.append(f"EVENT_{index}_SOURCE_NOT_SAFE")
        if raw.get("real_execution") is True:
            errors.append(f"EVENT_{index}_REAL_EXECUTION_FORBIDDEN")
        mid = _nombre_reel_fini(raw.get("mid"))
        valid_mid = mid is not None and mid > 0.0
        if not valid_mid:
            errors.append(f"EVENT_{index}_MID_INVALID")
        prepared.append(dict(raw))
    if not prepared:
        errors.append("EVENTS_MISSING")

    if errors:
        return {
            "verdict": "UNMEASURABLE",
            "closure_allowed": False,
            "economic_verdict": "UNMEASURABLE",
            "stages": list(_E2E_STAGES),
            "errors": sorted(set(errors)),
            "paper_only": True,
            "real_execution": False,
            "evidence_scope": "ISOLATED_TECHNICAL_HARNESS",
            "production_runtime_executed": False,
        }

    forward = executer_forward(prepared)
    replay = executer_replay(prepared)
    parity = forward.scoreboard() == replay.scoreboard()
    if not parity:
        errors.append("REPLAY_FORWARD_PARITY_MISMATCH")
    return {
        "verdict": "PROVEN_TECHNICAL" if parity else "REJECTED",
        "closure_allowed": False,
        "economic_verdict": "UNMEASURABLE",
        "stages": list(_E2E_STAGES),
        "event_count": len(prepared),
        "replay_forward_parity": parity,
        "replay_scoreboard": replay.scoreboard(),
        "forward_scoreboard": forward.scoreboard(),
        "safe_manifest_sha256": str(safe_manifest_sha256).lower(),
        "oos_manifest_sha256": str(oos_manifest_sha256).lower(),
        "source_release": str(source_release).strip(),
        "errors": sorted(set(errors)),
        "paper_only": True,
        "real_execution": False,
        "evidence_scope": "ISOLATED_TECHNICAL_HARNESS",
        "production_runtime_executed": False,
    }


class PipelineCanonique:
    """Exécuteur causal, incrémental. `consommer(event)` traite UN événement (forward) ; `rejouer` boucle
    exactement sur la même méthode (replay). Aucune décision ne dépend du futur (prefix-stable par construction)."""

    def __init__(self, *, notional_usd: float = NOTIONAL_USD, seuil_net_bps: float = 0.0, fee_bps: float = 9.0,
                 book_max_age_ms: float = 5000.0) -> None:
        if isinstance(notional_usd, bool) or not isinstance(notional_usd, (Real, Decimal)):
            raise ValueError("PAPER_NOTIONAL_OUTSIDE_CONTRACT")
        try:
            normalized_notional = float(notional_usd)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("PAPER_NOTIONAL_OUTSIDE_CONTRACT") from exc
        if (not math.isfinite(normalized_notional) or normalized_notional <= 0.0
                or normalized_notional > MAX_GROSS_EXPOSURE_USD):
            raise ValueError("PAPER_NOTIONAL_OUTSIDE_CONTRACT")
        self.notional_usd = normalized_notional
        self.seuil = float(seuil_net_bps)
        self.fee_bps = float(fee_bps)
        self.book_max_age_ms = float(book_max_age_ms)
        self._mid: dict[str, tuple[int, float]] = {}
        self._vus: set[Any] = set()
        self._dernier_seq: Any = None
        self.decisions: list[dict[str, Any]] = []
        self._net_total = 0.0
        self._n_events = 0
        self._n_intents = 0
        self._n_fills = 0
        self._fill_ratios: list[float] = []

    @staticmethod
    def _nombre_reel_fini(value: object) -> float | None:
        return _nombre_reel_fini(value)

    # ── CanonicalEvent : champs requis présents + seq numérique (sinon SCHEMA, jamais exploité en douce) ──
    def _canonical(self, e: Mapping[str, Any]) -> dict[str, Any] | None:
        seq = e.get("seq")
        ts_ms, coin = e.get("ts_ms"), e.get("coin")
        mid = self._nombre_reel_fini(e.get("mid"))
        book_ts = e.get("book_ts_ms")
        edge = e.get("edge_bps")
        edge_value = self._nombre_reel_fini(edge) if edge is not None else None
        side = e.get("side")
        depth = e.get("depth")
        depth_value = self._nombre_reel_fini(depth) if depth is not None else None
        book = e.get("book")
        if (
            type(seq) is not int or seq < 0
            or type(ts_ms) is not int or ts_ms <= 0
            or not isinstance(coin, str) or not coin.strip()
            or mid is None or mid <= 0
            or (book_ts is not None and (type(book_ts) is not int or book_ts < 0))
            or (edge is not None and edge_value is None)
            or (side is not None and (type(side) is not int or side not in (1, -1)))
            or (depth is not None and (depth_value is None or depth_value < 0))
            or (book is not None and not isinstance(book, (list, tuple)))
        ):
            return None
        return {"seq": seq, "ts_ms": ts_ms, "coin": canonical_copy_vault_coin(coin), "mid": mid,
                "book_ts_ms": book_ts, "strategy": e.get("strategy"), "side": side,
                "edge_bps": edge_value, "book": book, "depth": depth_value}

    # ── même politique causale que replay_consistency.filtre_evenements, en streaming ──
    def _causal(self, c: Mapping[str, Any]) -> tuple[str, bool]:
        s = c["seq"]
        if s in self._vus:
            return ("DUPLICATE", False)
        if self._dernier_seq is not None and s < self._dernier_seq:
            return ("ORDERING", False)
        book_ts = c["book_ts_ms"]
        if book_ts is not None:
            if book_ts > c["ts_ms"]:
                return ("FUTURE_BOOK", False)
            if (c["ts_ms"] - book_ts) > self.book_max_age_ms:
                return ("STALE", False)
        return ("OK", True)

    def _log(self, d: dict[str, Any]) -> dict[str, Any]:
        self.decisions.append(d)
        return d

    def consommer(self, event: Mapping[str, Any]) -> dict[str, Any]:
        """FORWARD : traite UN événement. `rejouer` appelle exactement cette méthode (⇒ replay=forward)."""
        self._n_events += 1
        c = self._canonical(event)
        if c is None:
            return self._log({"seq": event.get("seq"), "decision": "NO_TRADE", "raison": "SCHEMA"})
        label, ok = self._causal(c)
        if not ok:                                             # doublon/hors-ordre/périmé : n'altère pas l'état
            return self._log({"seq": c["seq"], "decision": "NO_TRADE", "raison": label})
        self._vus.add(c["seq"])
        self._dernier_seq = c["seq"] if self._dernier_seq is None else max(self._dernier_seq, c["seq"])
        self._mid[c["coin"]] = (c["ts_ms"], c["mid"])          # state
        # signal : requiert strategy + side ±1 + edge_bps ; sinon événement de marché pur (state only)
        if c["strategy"] is None or c["side"] not in (1, -1) or not isinstance(c["edge_bps"], (int, float)):
            return self._log({"seq": c["seq"], "decision": "MARKET", "raison": "pas de signal"})
        net_attendu = float(c["edge_bps"]) - self.fee_bps
        # gate : scope actif + edge net > seuil
        if not strategie_autorisee(c["strategy"]):
            return self._log({"seq": c["seq"], "decision": "NO_TRADE", "raison": "SCOPE"})
        if net_attendu <= self.seuil:
            return self._log({"seq": c["seq"], "decision": "NO_TRADE", "raison": "EDGE_TROP_FAIBLE",
                              "net_bps": round(net_attendu, 4)})
        # PaperIntent : contrat unique (refuse hors scope au point d'émission)
        try:
            intent = PaperIntent(strategy=c["strategy"], coin=c["coin"], side=int(c["side"]),
                                 notional_usd=self.notional_usd, signal_observable_at_ms=c["ts_ms"])
        except (ScopeViolation, ValueError) as exc:
            return self._log({"seq": c["seq"], "decision": "NO_TRADE",
                              "raison": f"INTENT_REFUSE:{type(exc).__name__}"})
        self._n_intents += 1
        # CausalExec / Fill : marche le carnet de l'événement (aucun look-ahead)
        niveaux = c["book"] or [(c["mid"], float(c["depth"]) if c["depth"] is not None else self.notional_usd)]
        fill = remplir_partiellement(self.notional_usd, niveaux)
        fr = fill["fill_ratio"] or 0.0
        if fr <= 0:
            return self._log({"seq": c["seq"], "decision": "NO_FILL", "raison": "LIQUIDITE"})
        self._n_fills += 1
        self._fill_ratios.append(fr)
        net_realise = fr * net_attendu                         # Ledger : net réalisé ∝ fill ratio
        self._net_total += net_realise
        return self._log({"seq": c["seq"], "decision": "FILL", "strategy": c["strategy"], "coin": c["coin"],
                          "side": int(c["side"]), "fill_ratio": round(fr, 6), "net_bps": round(net_realise, 4),
                          "intent": intent.as_dict()})

    def scoreboard(self) -> dict[str, Any]:
        fr = (sum(self._fill_ratios) / len(self._fill_ratios)) if self._fill_ratios else None
        return {"n_events": self._n_events, "n_intents": self._n_intents, "n_fills": self._n_fills,
                "net_bps_total": round(self._net_total, 4),
                "net_bps_moyen": (round(self._net_total / self._n_fills, 4) if self._n_fills else None),
                "fill_ratio_moyen": (round(fr, 6) if fr is not None else None),
                "equity": round(1.0 + self._net_total / 1e4, 8)}


def executer_forward(events: Sequence[Mapping[str, Any]], **kw: Any) -> PipelineCanonique:
    """FORWARD : les événements arrivent un par un (streaming live)."""
    p = PipelineCanonique(**kw)
    for e in events:
        p.consommer(e)
    return p


def executer_replay(events: Sequence[Mapping[str, Any]], **kw: Any) -> PipelineCanonique:
    """REPLAY : mêmes événements rejoués. MÊME classe, MÊME méthode `consommer` ⇒ MÊME scoreboard."""
    return executer_forward(list(events), **kw)


__all__ = [
    "PipelineCanonique",
    "build_copy_vault_e2e_receipt",
    "executer_forward",
    "executer_replay",
    "e2e_technical_closure_receipt",
    "paper_pipeline_safety_receipt",
]
