"""FORWARD PAPER = VRAI PORTEFEUILLE À CAPITAL PARTAGÉ (Flo 26/07, PT-5 + FX-6).

Au lieu d'une médiane de net par candidat, on rejoue le forward comme un portefeuille unique : les signaux de
TOUS les candidats figés se disputent le MÊME capital, dans l'ORDRE CHRONOLOGIQUE. Chaque signal = OPEN à
prix exécutable (ask long / bid short) puis CLOSE au prix exécutable futur (bid long / ask short) à l'horizon.
Les positions coexistent (expositions simultanées) tant que le capital le permet ; le spread est payé dans les
prix, les autres coûts (fees, slippage, impact, funding, latence) sont appliqués UNE fois à l'ouverture.

FX-6 : (1) un signal n'est retenu que s'il est status OK **ET** promotable **ET** exit_source == FWD_BOOK
(jamais un APPROXIMATE) ; (2) la limite par candidat est CONFIGURABLE (None = sans limite) ; (3) les sorties
planifiées (closes) sont PERSISTÉES sur disque (position_id/exit_ts/horizon/candidat/règle) et REPRISES après
crash automatiquement ; (4) on ne ferme JAMAIS une position dont l'échéance réelle n'est pas encore arrivée
simplement parce qu'un appel de campagne se termine. Produit un ledger d'événements réconciliable. 0 ordre réel.
"""
from __future__ import annotations

import json
import hashlib
import inspect
import math
import os
from pathlib import Path


def _evaluer_avec_notionnel(evaluer, episode, *, sens, horizon_ms, notional_usd):
    try:
        parameters = inspect.signature(evaluer).parameters.values()
        accepts_notional = any(
            parameter.name == "notional_usd"
            or parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters
        )
    except (TypeError, ValueError):
        accepts_notional = False
    arguments = {"sens": sens, "horizon_ms": horizon_ms}
    if accepts_notional:
        arguments["notional_usd"] = notional_usd
    return evaluer(episode, **arguments)


def _signal_id(candidat, episode, episode_coin):
    """Stable identity for one strategy/market/episode admission, independent of list order."""
    trial_id = candidat.get("trial_id")
    if not isinstance(trial_id, str) or not trial_id.strip():
        return None
    native_id = episode.get("episode_id")
    if isinstance(native_id, str) and native_id.strip():
        episode_identity = {"kind": "native", "id": native_id.strip()}
    else:
        try:
            canonical_episode = json.dumps(
                episode, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
            )
        except (TypeError, ValueError, OverflowError):
            return None
        episode_identity = {
            "kind": "content_sha256",
            "sha256": hashlib.sha256(canonical_episode.encode("utf-8")).hexdigest(),
        }
    identity = {
        "trial_id": trial_id.strip(),
        "candidate_coin": candidat.get("coin"),
        "regime": candidat.get("regime"),
        "direction": candidat.get("direction"),
        "horizon_ms": candidat.get("horizon_ms"),
        "episode_coin": episode_coin,
        "episode": episode_identity,
    }
    try:
        canonical_identity = json.dumps(
            identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
    except (TypeError, ValueError, OverflowError):
        return None
    return hashlib.sha256(canonical_identity.encode("utf-8")).hexdigest()


def _signaux(geles, corpus_fwd, *, filtrer, evaluer, notional_usd=100.0,
             max_par_candidat=None, stop_event=None):
    """Construit les signaux EXÉCUTABLES et PROMOUVABLES (status OK + promotable + exit_source FWD_BOOK) pour
    tous les candidats figés. `max_par_candidat=None` -> aucune limite (FX-6). Un APPROXIMATE n'entre jamais."""
    if max_par_candidat is not None:
        if type(max_par_candidat) is not int or max_par_candidat < 0:
            raise ValueError("max_par_candidat doit être None ou un entier positif/nul")
        if max_par_candidat == 0:
            return []
    sigs = []
    for c in geles:
        if stop_event is not None and stop_event.is_set():
            break
        sub = filtrer(corpus_fwd, coin=c.get("coin"), regime=c.get("regime"))
        admissibles = c.get("_admissible_event_ids")
        if admissibles is not None:
            if not isinstance(admissibles, (list, tuple, set, frozenset)) or any(
                not isinstance(event_id, str) or not event_id for event_id in admissibles
            ):
                continue
            admissibles = set(admissibles)
            sub = [ep for ep in sub if (ep.get("episode_id") or ep.get("event_id")) in admissibles]
        n = 0
        for ep in sub:
            episode_coin = ep.get("coin")
            if not isinstance(episode_coin, str) or not episode_coin.strip():
                continue
            episode_coin = episode_coin.strip()
            candidate_coin = c.get("coin")
            if candidate_coin is not None:
                if not isinstance(candidate_coin, str) or not candidate_coin.strip():
                    continue
                if candidate_coin.strip().casefold() != episode_coin.casefold():
                    continue
            signal_id = _signal_id(c, ep, episode_coin)
            if signal_id is None:
                continue
            o = _evaluer_avec_notionnel(
                evaluer,
                ep,
                sens=c["direction"],
                horizon_ms=c["horizon_ms"],
                notional_usd=notional_usd,
            )
            if o.get("status") != "OK" or not o.get("promotable") or o.get("exit_source") != "FWD_BOOK":
                continue                                     # FX-6 : seuls les PROMOUVABLES (FWD_BOOK) tradent
            if o.get("quantity_verified") is False:
                continue
            filled_notional = o.get("filled_notional_usd", notional_usd)
            try:
                filled_notional = float(filled_notional)
                filled_quantity = (
                    float(o["filled_quantity"])
                    if o.get("filled_quantity") is not None
                    else None
                )
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(filled_notional) or filled_notional <= 0.0:
                continue
            if filled_quantity is not None and (not math.isfinite(filled_quantity) or filled_quantity <= 0.0):
                continue
            try:
                entry_ts = float(o["entry_ts"])
                exit_ts = float(o["exit_ts"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(entry_ts) or not math.isfinite(exit_ts) or exit_ts < entry_ts:
                continue
            reported_request = o.get("requested_notional_usd")
            if reported_request is not None:
                try:
                    request_value = float(reported_request)
                except (TypeError, ValueError, OverflowError):
                    continue
                if not math.isfinite(request_value) or not math.isclose(
                    request_value, float(notional_usd), rel_tol=1e-9, abs_tol=1e-8
                ):
                    continue
            sigs.append({"trial_id": c["trial_id"], "signal_id": signal_id,
                         "event_id": ep.get("episode_id") or ep.get("event_id"),
                         "coin": episode_coin, "sens": c["direction"],
                         "horizon_ms": c["horizon_ms"], "entry_ts": entry_ts, "exit_ts": exit_ts,
                         "entry_px": o["entry_px"], "exit_px": o["exit_px"],
                         "filled_notional_usd": filled_notional,
                         "filled_quantity": filled_quantity,
                         "fill_fraction": o.get("fill", 1.0),
                          "economic_proof_admissible": o.get("economic_proof_admissible") is True,
                          "fee_evidence_status": o.get("fee_evidence_status", "NOT_PROVIDED"),
                         "couts": {"fees_bps": o.get("fees_bps"), "slippage_bps": o.get("slippage_bps"),
                                   "impact_bps": o.get("impact_bps"), "funding_bps": o.get("funding_bps"),
                                   "latency_bps": o.get("latency_bps")}})
            n += 1
            if max_par_candidat is not None and n >= max_par_candidat:
                break
    sigs.sort(key=lambda s: (s["entry_ts"], s["trial_id"]))
    return sigs


class SortiesEnAttente:
    """Sorties (closes) planifiées PERSISTÉES (FX-6). Chaque entrée : position_id, exit_ts, exit_px, horizon_ms,
    candidat, regle. Elles SURVIVENT au crash (fichier JSON atomique) et sont REPRISES automatiquement : au
    prochain passage, toute sortie dont l'échéance (exit_ts) est atteinte est rejouée, sans intervention."""

    def __init__(self, chemin: Path):
        self.chemin = Path(chemin)
        self.items = self._charger()

    def _charger(self) -> list:
        if not self.chemin.exists():
            return []
        try:
            rows = json.loads(self.chemin.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError) as exc:
            raise RuntimeError("PENDING_STORE_UNREADABLE") from exc
        if not isinstance(rows, list):
            raise RuntimeError("PENDING_STORE_INVALID")
        for row in rows:
            if not isinstance(row, dict):
                raise RuntimeError("PENDING_STORE_INVALID")
            try:
                exit_ts, exit_px, position_id = float(row["exit_ts"]), float(row["exit_px"]), row["position_id"]
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise RuntimeError("PENDING_STORE_INVALID") from exc
            if (not isinstance(position_id, str) or not position_id.strip() or not math.isfinite(exit_ts)
                    or not math.isfinite(exit_px) or exit_px <= 0):
                raise RuntimeError("PENDING_STORE_INVALID")
            signal_id = row.get("signal_id")
            if signal_id is not None and (not isinstance(signal_id, str) or len(signal_id) != 64):
                raise RuntimeError("PENDING_STORE_INVALID")
        return rows

    def _sauver(self):
        self.chemin.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.chemin.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.chemin)

    def ajouter(self, **kw):
        self.items.append(kw)
        self._sauver()

    def retirer(self, position_ids):
        pids = set(position_ids)
        if not pids:
            return
        self.items = [x for x in self.items if x.get("position_id") not in pids]
        self._sauver()

    def assurer(self, **kw):
        """Idempotently persist a position's pending exit after a crash between OPEN and checkpoint."""
        pid = kw.get("position_id")
        existing = [row for row in self.items if row.get("position_id") == pid]
        if existing:
            if len(existing) == 1 and existing[0] == kw:
                return False
            raise RuntimeError("PENDING_EXIT_CONFLICT")
        self.ajouter(**kw)
        return True


def simuler(geles, corpus_fwd, *, filtrer, evaluer, capital: float = 100.0, notional_par_trade: float = 100.0,
            levier: float = 1.0, stop_event=None, portefeuille=None, max_par_candidat=None, pending_path=None,
            maintenant_ms=None, fermer_tout_a_la_fin: bool = False) -> dict:
    """Rejoue le forward à capital PARTAGÉ. `portefeuille` = le portefeuille GLOBAL persistant du run (AF-P3) s'il
    est fourni, sinon un portefeuille paper local. `pending_path` (fichier JSON) PERSISTE les sorties planifiées
    et permet la REPRISE après crash. Par défaut on NE ferme PAS les positions dont l'échéance n'est pas atteinte
    (elles restent ouvertes + persistées). `maintenant_ms` fixe l'instant courant (par défaut = dernier entry_ts
    observé). `fermer_tout_a_la_fin=True` ne sert qu'à un cas de test explicite, jamais au flux normal."""
    if portefeuille is not None:
        pf = portefeuille
    else:
        from portefeuille_paper import PortefeuillePaper
        pf = PortefeuillePaper(capital, levier=levier)
    store = SortiesEnAttente(pending_path) if pending_path is not None else None

    pending = []                                              # (exit_ts, position_id, exit_px, signal_id)
    if store is not None:                                     # REPRISE : recharger les sorties persistées (post-crash)
        for x in store.items:
            try:
                pending.append((float(x["exit_ts"]), x["position_id"], float(x["exit_px"]), x.get("signal_id")))
            except (KeyError, TypeError, ValueError):
                raise RuntimeError("PENDING_STORE_INVALID")

    sigs = _signaux(geles, corpus_fwd, filtrer=filtrer, evaluer=evaluer,
                    notional_usd=notional_par_trade,
                    max_par_candidat=max_par_candidat, stop_event=stop_event)
    n_ouverts = n_refuses = n_dedoublonnes = 0
    decisions = []

    if fermer_tout_a_la_fin:
        maintenant = float("inf")
    elif maintenant_ms is not None:
        maintenant = float(maintenant_ms)
        if not math.isfinite(maintenant):
            raise ValueError("maintenant_ms doit être un timestamp fini")
    else:
        maintenant = max((s["entry_ts"] for s in sigs), default=0.0)
    sigs_en_attente = [s for s in sigs if s["entry_ts"] > maintenant]
    sigs_admissibles = [s for s in sigs if s["entry_ts"] <= maintenant]

    n_sorties_non_confirmees = 0
    echecs_cloture: list[dict] = []

    def _close_already_durable(position_id, signal_id):
        events = getattr(pf, "ledger", None)
        if isinstance(events, list):
            source = events
            close_file = None
        else:
            path = getattr(pf, "ledger_path", None)
            if path is None or not Path(path).is_file():
                return False
            try:
                close_file = Path(path).open("r", encoding="utf-8")
                source = (json.loads(line) for line in close_file if line.strip())
            except (OSError, UnicodeError, ValueError, json.JSONDecodeError):
                return False
        opened_for_signal = signal_id is None
        closed = False
        try:
            for event in source:
                if not isinstance(event, dict) or event.get("position_id") != position_id:
                    continue
                if event.get("type") == "OPEN" and (signal_id is None or event.get("signal_id") == signal_id):
                    opened_for_signal = True
                    closed = False
                elif event.get("type") == "CLOSE" and opened_for_signal:
                    closed = True
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError):
            return False
        finally:
            if close_file is not None:
                close_file.close()
        return opened_for_signal and closed

    def _fermer_du(ts):
        nonlocal pending, n_sorties_non_confirmees, echecs_cloture
        prets = [x for x in pending if x[0] <= ts]
        fermes = []
        echecs_cloture = []
        for exit_ts, pid, exit_px, signal_id in sorted(prets, key=lambda x: (x[0], x[1])):
            result = pf.fermer(pid, prix=exit_px, ts_ms=exit_ts)  # coûts déjà payés à l'ouverture
            confirmed = (
                isinstance(result, dict)
                and result.get("type") == "CLOSE"
                and result.get("position_id") == pid
            )
            if not confirmed and isinstance(result, dict) and result.get("refus") == "POSITION_ABSENTE":
                confirmed = _close_already_durable(pid, signal_id)
            if confirmed:
                fermes.append(pid)
            else:
                reason = result.get("refus", "CLOSE_RECEIPT_MISSING") if isinstance(result, dict) else "CLOSE_RESULT_INVALID"
                echecs_cloture.append({"position_id": pid, "exit_ts": exit_ts, "reason": reason})
        n_sorties_non_confirmees += len(echecs_cloture)
        termines = set(fermes)
        pending = [x for x in pending if x[1] not in termines]
        if store is not None and fermes:
            store.retirer(fermes)                            # uniquement les clôtures confirmées quittent le disque

    for s in sigs_admissibles:
        if stop_event is not None and stop_event.is_set():
            break
        _fermer_du(s["entry_ts"])                            # libère le capital des positions arrivées à échéance
        pid = "%s:%s" % (s["trial_id"], s["signal_id"])
        r = pf.ouvrir(pid, coin=s["coin"], sens=s["sens"], notional=s["filled_notional_usd"],
                      prix=s["entry_px"], ts_ms=s["entry_ts"], couts=s["couts"],
                      filled_quantity=s["filled_quantity"], signal_id=s["signal_id"])
        if r.get("refus"):
            if r.get("refus") == "SIGNAL_DEJA_TRAITE":
                n_dedoublonnes += 1
                position_active = pid in getattr(pf, "positions", {})
                close_durable = _close_already_durable(pid, s["signal_id"])
                if position_active:
                    pending_row = {"position_id": pid, "signal_id": s["signal_id"],
                                   "exit_ts": s["exit_ts"], "exit_px": s["exit_px"],
                                   "horizon_ms": s.get("horizon_ms"), "candidat": s["trial_id"], "regle": "HORIZON"}
                    if not any(row[1] == pid for row in pending):
                        pending.append((s["exit_ts"], pid, s["exit_px"], s["signal_id"]))
                    if store is not None:
                        store.assurer(**pending_row)
                    decisions.append({"trial_id": s["trial_id"], "event_id": s["event_id"],
                                      "signal_id": s["signal_id"], "status": "ALREADY_ADMITTED",
                                      "reason": "DURABLE_OPEN_RECOVERED",
                                      "economic_proof_admissible": s["economic_proof_admissible"],
                                      "fee_evidence_status": s["fee_evidence_status"]})
                elif close_durable:
                    decisions.append({"trial_id": s["trial_id"], "event_id": s["event_id"],
                                      "signal_id": s["signal_id"], "status": "ALREADY_ADMITTED",
                                      "reason": "DURABLE_CLOSE_RECOVERED",
                                      "economic_proof_admissible": s["economic_proof_admissible"],
                                      "fee_evidence_status": s["fee_evidence_status"]})
                else:
                    decisions.append({"trial_id": s["trial_id"], "event_id": s["event_id"],
                                      "signal_id": s["signal_id"], "status": "UNMEASURABLE",
                                      "reason": "DUPLICATE_ADMISSION_STATE_UNVERIFIABLE",
                                      "economic_proof_admissible": s["economic_proof_admissible"],
                                      "fee_evidence_status": s["fee_evidence_status"]})
            else:
                n_refuses += 1
                decisions.append({"trial_id": s["trial_id"], "event_id": s["event_id"],
                                  "signal_id": s["signal_id"], "status": "REFUSED",
                                  "reason": r.get("refus"),
                                  "economic_proof_admissible": s["economic_proof_admissible"],
                                  "fee_evidence_status": s["fee_evidence_status"]})
        else:
            n_ouverts += 1
            pending.append((s["exit_ts"], pid, s["exit_px"], s["signal_id"]))
            if store is not None:                            # PERSISTE la sortie planifiée (survit au crash)
                store.assurer(position_id=pid, signal_id=s["signal_id"],
                              exit_ts=s["exit_ts"], exit_px=s["exit_px"],
                              horizon_ms=s.get("horizon_ms"), candidat=s["trial_id"], regle="HORIZON")
            decisions.append({"trial_id": s["trial_id"], "event_id": s["event_id"],
                              "signal_id": s["signal_id"], "status": "ADMITTED", "reason": None,
                              "economic_proof_admissible": s["economic_proof_admissible"],
                              "fee_evidence_status": s["fee_evidence_status"]})

    # échéances RÉELLEMENT atteintes : on ne ferme que les sorties mûres (exit_ts <= maintenant). Les positions
    # dont l'échéance n'est pas encore arrivée restent OUVERTES et PERSISTÉES (reprises au prochain cycle/redémarrage).
    _fermer_du(maintenant)

    statut_sorties = ("BLOCKED_CLOSE_UNCONFIRMED" if n_sorties_non_confirmees
                      else "WAITING_FOR_EXIT" if pending else "OK")
    n_sans_preuve_economique = sum(not signal["economic_proof_admissible"] for signal in sigs)
    return {"portefeuille": pf, "n_signaux": len(sigs), "n_ouverts": n_ouverts, "n_refuses": n_refuses,
            "n_signaux_sans_preuve_economique": n_sans_preuve_economique,
            "n_signaux_avec_preuve_economique": len(sigs) - n_sans_preuve_economique,
            "n_signaux_en_attente": len(sigs_en_attente),
            "n_signaux_dedoublonnes": n_dedoublonnes,
            "n_sorties_en_attente": len(pending), "n_sorties_non_confirmees": n_sorties_non_confirmees,
            "echecs_cloture": echecs_cloture, "statut_sorties": statut_sorties,
            "decisions": decisions,
            "reconciliation": pf.reconcilier()}


__all__ = ["simuler", "SortiesEnAttente"]
