"""REGISTRE RUN-LEVEL DES CANDIDATS FIGÉS + SUIVI LIVE (Flo 26/07, FX-5).

Le forward historique (sur archive, après le gel) est un PRÉ-FORWARD : il teste un candidat avant le vrai suivi
live, mais ce N'EST PAS le « forward live ». Le forward LIVE réel = ce registre : chaque candidat figé est
suivi cycle après cycle sur les épisodes qui arrivent dans le CanonicalStore APRÈS son freeze_exchange_ts.

Chaque entrée porte : candidate_id, freeze_exchange_ts, last_forward_event_id, durée live, PnL/ROI/DD live,
n_episodes_live. GARANTIE DURE : une pépite « positive en live » ne peut utiliser QUE des épisodes dont
l'exchange_ts est STRICTEMENT supérieur à son freeze_exchange_ts (jamais de réutilisation d'avant-gel). Les
candidats des cycles précédents CONTINUENT d'être suivis à chaque nouveau cycle. Persistant, reprenable.
0 réseau, 0 ordre.
"""
from __future__ import annotations

import json
import hashlib
import math
import os
import time
from pathlib import Path


def _ts_episode(e: dict):
    """Horloge d'un épisode : exchange_ts prioritaire, puis ts_ms (cohérent avec le CanonicalStore, FX-8)."""
    for cle in ("exchange_ts", "ts_ms", "ts_wall_ms"):
        if e.get(cle) is not None:
            try:
                return float(e[cle])
            except (TypeError, ValueError):
                continue
    return None


def _profit_factor(nets) -> float | None:
    """PF = somme des gains / |somme des pertes| (None si aucune perte -> non mesurable)."""
    g = sum(x for x in nets if x > 0)
    p = -sum(x for x in nets if x < 0)
    return round(g / p, 4) if p > 0 else None


def _ic_bas(nets) -> float | None:
    """Borne basse de l'IC 95 % de la médiane par bootstrap-bloc (réutilise validation_recherche ; None si trop peu)."""
    try:
        import validation_recherche as V18
        return V18.bootstrap_bloc([float(x) for x in nets]).get("ic_bas")
    except Exception:  # noqa: BLE001
        return None


def filtrer_apres_freeze(episodes, freeze_exchange_ts: float) -> list:
    """Ne garde QUE les épisodes STRICTEMENT postérieurs au gel (exchange_ts > freeze_exchange_ts). Garde-fou
    dur contre l'utilisation d'un épisode d'avant-gel pour prétendre à un edge live."""
    fz = float(freeze_exchange_ts)
    out = []
    for e in episodes or []:
        ts = _ts_episode(e)
        if ts is not None and ts > fz:
            out.append(e)
    return out


class RegistreCandidatsLive:
    """État persistant au niveau du run (registre_candidats_live.json). Idempotent : un candidat n'est jamais
    re-figé (son freeze_exchange_ts est immuable une fois posé)."""

    def __init__(self, rundir: Path):
        self.path = Path(rundir) / "registre_candidats_live.json"
        self.attente_path = Path(rundir) / "registre_candidats_live_attente.json"
        self.identity_path = Path(rundir) / "registre_candidats_live_identites.jsonl"
        self.etat = self._charger(self.path)                 # {candidate_id: {...}} (candidats GELÉS)
        self.attente = self._charger(self.attente_path)      # {candidate_id: {...}} (en attente d'horloge live)
        self._identity_events: dict[str, list[dict]] = {}
        self._identity_seen: dict[str, set[str]] = {}
        self._identity_seq: dict[str, int] = {}
        self._identity_hash: dict[str, str] = {}
        self.identity_journal_valid = self._charger_journal_identites()
        self._recuperer_journal_identites()

    def _charger(self, chemin: Path) -> dict:
        try:
            return json.loads(Path(chemin).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _charger_journal_identites(self) -> bool:
        """Load a checksummed, per-candidate append-only identity journal; any gap closes admission."""
        previous_hash: dict[str, str] = {}
        zero_hash = "0" * 64
        if not self.identity_path.is_file():
            return True
        try:
            with self.identity_path.open("r", encoding="utf-8") as journal:
                for line in journal:
                    if not line.strip():
                        continue
                    record = json.loads(line)
                    if not isinstance(record, dict):
                        raise ValueError("IDENTITY_ROW_NOT_OBJECT")
                    candidate_id = record.get("candidate_id")
                    event_id = record.get("event_id")
                    kind = record.get("kind")
                    sequence = record.get("sequence")
                    if not isinstance(candidate_id, str) or not candidate_id:
                        raise ValueError("IDENTITY_CANDIDATE_INVALID")
                    if not isinstance(event_id, str) or not event_id:
                        raise ValueError("IDENTITY_EVENT_INVALID")
                    if kind not in {"LIVE_EPISODE", "LEGACY_SEEN"}:
                        raise ValueError("IDENTITY_KIND_INVALID")
                    expected_sequence = self._identity_seq.get(candidate_id, 0) + 1
                    if type(sequence) is not int or sequence != expected_sequence:
                        raise ValueError("IDENTITY_SEQUENCE_GAP")
                    if event_id in self._identity_seen.setdefault(candidate_id, set()):
                        raise ValueError("IDENTITY_DUPLICATE_IN_JOURNAL")
                    net = record.get("net_bps")
                    if kind == "LIVE_EPISODE":
                        if isinstance(net, bool) or not isinstance(net, (int, float)) or not math.isfinite(float(net)):
                            raise ValueError("IDENTITY_NET_INVALID")
                    elif net is not None:
                        raise ValueError("LEGACY_IDENTITY_HAS_NET")
                    expected_previous = previous_hash.get(candidate_id, zero_hash)
                    if record.get("previous_sha256") != expected_previous:
                        raise ValueError("IDENTITY_CHAIN_BROKEN")
                    payload = {key: record[key] for key in (
                        "candidate_id", "sequence", "event_id", "kind", "net_bps", "previous_sha256"
                    )}
                    for optional_key in ("portfolio_decision", "portfolio_reason", "signal_id",
                                         "fee_evidence_status", "economic_proof_admissible"):
                        if optional_key in record:
                            payload[optional_key] = record[optional_key]
                    decision = record.get("portfolio_decision")
                    if decision is not None and decision not in {
                        "ADMITTED", "ALREADY_ADMITTED", "REFUSED", "UNMEASURABLE"
                    }:
                        raise ValueError("IDENTITY_PORTFOLIO_DECISION_INVALID")
                    if record.get("signal_id") is not None:
                        signal_id = record["signal_id"]
                        if (not isinstance(signal_id, str) or len(signal_id) != 64
                                or any(character not in "0123456789abcdef" for character in signal_id.lower())):
                            raise ValueError("IDENTITY_SIGNAL_ID_INVALID")
                    fee_status = record.get("fee_evidence_status")
                    if fee_status is not None and (not isinstance(fee_status, str) or not fee_status.strip()
                                                    or len(fee_status) > 80):
                        raise ValueError("IDENTITY_FEE_EVIDENCE_STATUS_INVALID")
                    proof_admissible = record.get("economic_proof_admissible")
                    if proof_admissible is not None and type(proof_admissible) is not bool:
                        raise ValueError("IDENTITY_ECONOMIC_PROOF_FLAG_INVALID")
                    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                                           allow_nan=False)
                    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
                    if record.get("record_sha256") != digest:
                        raise ValueError("IDENTITY_CHECKSUM_MISMATCH")
                    self._identity_events.setdefault(candidate_id, []).append(record)
                    self._identity_seen[candidate_id].add(event_id)
                    self._identity_seq[candidate_id] = sequence
                    previous_hash[candidate_id] = digest
                    self._identity_hash[candidate_id] = digest
        except (OSError, UnicodeError, ValueError, TypeError, json.JSONDecodeError):
            self._identity_events.clear()
            self._identity_seen.clear()
            self._identity_seq.clear()
            self._identity_hash.clear()
            return False
        return True

    def _append_journal_identites(self, records: list[dict]) -> list[dict]:
        """Durably append new identities before publishing their aggregate metrics in the snapshot."""
        if not self.identity_journal_valid:
            raise OSError("IDENTITY_JOURNAL_UNVERIFIABLE")
        prepared = []
        zero_hash = "0" * 64
        next_sequences = dict(self._identity_seq)
        next_hashes = dict(self._identity_hash)
        for item in records:
            candidate_id = item["candidate_id"]
            event_id = item["event_id"]
            sequence = next_sequences.get(candidate_id, 0) + 1
            previous = next_hashes.get(candidate_id, zero_hash)
            payload = {
                "candidate_id": candidate_id,
                "sequence": sequence,
                "event_id": event_id,
                "kind": item["kind"],
                "net_bps": item.get("net_bps"),
                "previous_sha256": previous,
            }
            for optional_key in ("portfolio_decision", "portfolio_reason", "signal_id",
                                 "fee_evidence_status", "economic_proof_admissible"):
                if optional_key in item:
                    payload[optional_key] = item[optional_key]
            canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                                   allow_nan=False)
            digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            prepared.append({**payload, "record_sha256": digest})
            next_sequences[candidate_id] = sequence
            next_hashes[candidate_id] = digest
        if not prepared:
            return []
        self.identity_path.parent.mkdir(parents=True, exist_ok=True)
        with self.identity_path.open("a", encoding="utf-8", newline="\n") as journal:
            for record in prepared:
                journal.write(json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")
            journal.flush()
            os.fsync(journal.fileno())
        for record in prepared:
            candidate_id = record["candidate_id"]
            self._identity_events.setdefault(candidate_id, []).append(record)
            self._identity_seen.setdefault(candidate_id, set()).add(record["event_id"])
            self._identity_seq[candidate_id] = record["sequence"]
            self._identity_hash[candidate_id] = record["record_sha256"]
        return prepared

    @staticmethod
    def _appliquer_evenements(c: dict, records: list[dict], *, cap_vus: int = 5000) -> None:
        nets_ajoutes = []
        vus = list(c.get("vus") or [])
        for record in records:
            if record.get("kind") != "LIVE_EPISODE":
                continue
            event_id = record["event_id"]
            net = float(record["net_bps"])
            cum = float(c.get("pnl_live_bps", 0.0)) + net
            pic = max(float(c.get("pic_live_bps", 0.0)), cum)
            dd = max(float(c.get("dd_live_bps", 0.0)), pic - cum)
            c["pnl_live_bps"] = round(cum, 4)
            c["pic_live_bps"] = round(pic, 4)
            c["dd_live_bps"] = round(dd, 4)
            c["roi_live_pct"] = round(cum / 100.0, 4)
            c["n_episodes_live"] = int(c.get("n_episodes_live", 0)) + 1
            c["positif_live"] = bool(c["n_episodes_live"] > 0 and cum > 0)
            if event_id not in vus:
                vus.append(event_id)
            c["last_forward_event_id"] = event_id
            nets_ajoutes.append(net)
        if nets_ajoutes:
            c["vus"] = vus[-cap_vus:]
            nets = (list(c.get("nets") or []) + nets_ajoutes)[-500:]
            c["nets"] = nets
            c["pf_live"] = _profit_factor(nets)
            c["ic_bas_live"] = _ic_bas(nets)

    def _recuperer_journal_identites(self) -> None:
        """Replay journal rows that reached disk before a snapshot checkpoint was interrupted."""
        if not self.identity_journal_valid:
            for candidate in self.etat.values():
                candidate["identity_history_complete"] = False
            return
        changed = False
        seed_records = []
        recoveries = []
        for candidate_id, candidate in self.etat.items():
            known_ids = candidate.get("vus") or []
            if not isinstance(known_ids, list) or any(not isinstance(item, str) or not item for item in known_ids):
                self.identity_journal_valid = False
                break
            candidate_records = self._identity_events.get(candidate_id, [])
            raw_applied = candidate.get("identity_journal_seq")
            if raw_applied is None:
                # Legacy snapshots kept only a bounded, unordered set. If counts exceed known identities, older
                # identities are irrecoverably absent; retain the data but never treat its history as complete.
                applied = 0
                complete = int(candidate.get("n_episodes_live", 0)) <= len(set(known_ids))
                if any(record.get("kind") == "LIVE_EPISODE" for record in candidate_records):
                    complete = False
                changed = True
            elif type(raw_applied) is int and raw_applied >= 0:
                applied = raw_applied
                complete = bool(candidate.get("identity_history_complete", True))
                if applied > self._identity_seq.get(candidate_id, 0):
                    self.identity_journal_valid = False
                    break
            else:
                self.identity_journal_valid = False
                break
            candidate["identity_history_complete"] = complete
            if raw_applied is not None and any(
                event_id not in self._identity_seen.get(candidate_id, set()) for event_id in known_ids
            ):
                self.identity_journal_valid = False
                break
            if raw_applied is None:
                for event_id in known_ids:
                    if event_id not in self._identity_seen.get(candidate_id, set()):
                        seed_records.append({"candidate_id": candidate_id, "event_id": event_id,
                                             "kind": "LEGACY_SEEN", "net_bps": None})
            recoveries.append((candidate_id, candidate, applied, candidate_records, raw_applied is None))

        if not self.identity_journal_valid:
            for candidate in self.etat.values():
                candidate["identity_history_complete"] = False
            return
        if seed_records:
            try:
                self._append_journal_identites(seed_records)
                changed = True
            except OSError:
                self.identity_journal_valid = False
                for candidate in self.etat.values():
                    candidate["identity_history_complete"] = False
                return
        for candidate_id, candidate, applied, records, legacy_snapshot in recoveries:
            unapplied = [record for record in records if record["sequence"] > applied]
            if unapplied:
                self._appliquer_evenements(candidate, unapplied)
                changed = True
            candidate["identity_journal_seq"] = self._identity_seq.get(candidate_id, 0)
            if legacy_snapshot:
                changed = True
        if changed:
            self._sauver()

    def _sauver_fichier(self, chemin: Path, obj: dict):
        Path(chemin).parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(chemin).with_suffix(".json.tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, chemin)

    def _sauver(self):
        self._sauver_fichier(self.path, self.etat)

    def _sauver_attente(self):
        self._sauver_fichier(self.attente_path, self.attente)

    def figer(self, candidate_id: str, *, freeze_exchange_ts, meta: dict | None = None) -> dict:
        """Fige un candidat (immuable). GR/micro-fix point 1 : on NE GÈLE JAMAIS avec un freeze_exchange_ts <= 0
        (horloge live invalide) — le candidat passe alors en WAITING_FOR_LIVE_CLOCK (aucun gel). Si déjà figé,
        renvoie l'entrée existante SANS changer son freeze."""
        if candidate_id in self.etat:
            return self.etat[candidate_id]
        if freeze_exchange_ts is None or float(freeze_exchange_ts) <= 0.0:
            self.attente[candidate_id] = {"candidate_id": candidate_id, "statut": "WAITING_FOR_LIVE_CLOCK",
                                          "meta": meta or {}, "maj_ms": int(time.time() * 1000)}
            self._sauver_attente()
            return self.attente[candidate_id]                # PAS de gel : horloge live absente
        self.etat[candidate_id] = {
            "candidate_id": candidate_id, "freeze_exchange_ts": float(freeze_exchange_ts),
            "last_forward_event_id": None, "n_episodes_live": 0, "duree_live_ms": 0.0,
            "pnl_live_bps": 0.0, "roi_live_pct": 0.0, "pic_live_bps": 0.0, "dd_live_bps": 0.0,
            "pf_live": None, "ic_bas_live": None, "nets": [],
            "vus": [], "positif_live": False, "meta": meta or {}, "fige_ms": int(time.time() * 1000),
            "identity_journal_seq": self._identity_seq.get(candidate_id, 0),
            "identity_history_complete": self.identity_journal_valid and not self._identity_events.get(candidate_id)}
        if candidate_id in self.attente:                     # promu de l'attente au gel (horloge live devenue valide)
            self.attente.pop(candidate_id, None)
            self._sauver_attente()
        self._sauver()
        return self.etat[candidate_id]

    def episodes_admissibles(self, candidate_id: str, episodes) -> list:
        """Épisodes utilisables pour CE candidat = STRICTEMENT après SON freeze_exchange_ts (garantie dure)."""
        c = self.etat.get(candidate_id)
        if not c:
            return []
        return filtrer_apres_freeze(episodes, c["freeze_exchange_ts"])

    def identites_deja_vues(self, candidate_id: str) -> set[str]:
        """Return the durable deduplication set, not the bounded display-only `vus` ring."""
        if not self.identity_journal_valid:
            raise RuntimeError("IDENTITY_JOURNAL_UNVERIFIABLE")
        return set(self._identity_seen.get(candidate_id, set()))

    def suivre(self, candidate_id: str, *, paires=None, nets_live=None, last_event_id=None,
               maintenant_ms=None, cap_vus: int = 5000, decisions: dict | None = None,
               require_decision: bool = False) -> dict | None:
        """Accumulate only episode IDs proven new by the durable identity journal.

        `vus` is only a bounded display ring; it is never the deduplication authority. Unidentified `nets_live`
        remain diagnostic and mark this candidate's identity history incomplete, so they cannot prove promotion.
        """
        c = self.etat.get(candidate_id)
        if not c:
            return None
        if type(cap_vus) is not int or cap_vus <= 0:
            raise ValueError("cap_vus doit être un entier strictement positif")
        if not self.identity_journal_valid:
            c["identity_history_complete"] = False
            self._sauver()
            return c

        nouveaux = []
        en_attente = set()
        decisions = decisions if isinstance(decisions, dict) else {}
        if paires is not None:
            for pair in paires:
                try:
                    event_id, net = pair
                except (TypeError, ValueError):
                    continue
                if not isinstance(event_id, str) or not event_id:
                    continue
                decision = decisions.get(event_id)
                if require_decision and not isinstance(decision, dict):
                    continue
                if (event_id in self._identity_seen.get(candidate_id, set())
                        or event_id in en_attente):
                    continue
                if isinstance(net, bool) or not isinstance(net, (int, float)) or not math.isfinite(float(net)):
                    continue
                record = {"candidate_id": candidate_id, "event_id": event_id,
                          "kind": "LIVE_EPISODE", "net_bps": float(net)}
                if isinstance(decision, dict):
                    status = decision.get("status")
                    reason = decision.get("reason")
                    signal_id = decision.get("signal_id")
                    fee_status = decision.get("fee_evidence_status")
                    economic_proof_admissible = decision.get("economic_proof_admissible")
                    if status not in {"ADMITTED", "ALREADY_ADMITTED", "REFUSED", "UNMEASURABLE"}:
                        if require_decision:
                            continue
                    else:
                        record["portfolio_decision"] = status
                        if isinstance(reason, str) and reason:
                            record["portfolio_reason"] = reason[:160]
                        if signal_id is not None:
                            record["signal_id"] = signal_id
                        if isinstance(fee_status, str) and fee_status:
                            record["fee_evidence_status"] = fee_status[:80]
                        if type(economic_proof_admissible) is bool:
                            record["economic_proof_admissible"] = economic_proof_admissible
                nouveaux.append(record)
                en_attente.add(event_id)

        dernier_nouveau = None
        if nouveaux:
            durable = self._append_journal_identites(nouveaux)
            self._appliquer_evenements(c, durable, cap_vus=cap_vus)
            c["identity_journal_seq"] = self._identity_seq.get(candidate_id, 0)
            dernier_nouveau = durable[-1]["event_id"]
        elif paires is None and nets_live:
            # Compatibility path without native IDs: retained for diagnostics, explicitly ineligible as proof.
            ajout = [float(value) for value in nets_live
                     if not isinstance(value, bool) and isinstance(value, (int, float))
                     and math.isfinite(float(value))]
            if ajout:
                c["identity_history_complete"] = False
        else:
            ajout = []

        if paires is None and nets_live and ajout:
            cum = float(c.get("pnl_live_bps", 0.0))
            pic = float(c.get("pic_live_bps", 0.0))
            dd = float(c.get("dd_live_bps", 0.0))
            for net in ajout:
                cum += net
                pic = max(pic, cum)
                dd = max(dd, pic - cum)
            c["pnl_live_bps"] = round(cum, 4)
            c["pic_live_bps"] = round(pic, 4)
            c["dd_live_bps"] = round(dd, 4)
            c["roi_live_pct"] = round(cum / 100.0, 4)
            c["n_episodes_live"] = int(c.get("n_episodes_live", 0)) + len(ajout)
            c["positif_live"] = bool(c["n_episodes_live"] > 0 and cum > 0)
            nets = (list(c.get("nets") or []) + ajout)[-500:]
            c["nets"] = nets
            c["pf_live"] = _profit_factor(nets)
            c["ic_bas_live"] = _ic_bas(nets)
        if dernier_nouveau is not None:
            c["last_forward_event_id"] = dernier_nouveau
        elif paires is None and last_event_id is not None and c.get("last_forward_event_id") is None:
            c["last_forward_event_id"] = last_event_id
        if maintenant_ms is not None:
            c["duree_live_ms"] = round(float(maintenant_ms) - c["freeze_exchange_ts"], 2)
        self._sauver()
        return c

    def candidats(self) -> list:
        return list(self.etat.values())

    def resume(self) -> dict:
        cs = self.candidats()
        return {"n_candidats": len(cs), "n_positifs_live": sum(1 for c in cs if c.get("positif_live")),
                "n_avec_donnee_live": sum(1 for c in cs if (c.get("n_episodes_live") or 0) > 0),
                "n_attente_horloge_live": len(self.attente),
                "identity_journal_valid": self.identity_journal_valid,
                "n_historiques_identite_incomplets": sum(
                    1 for c in cs if c.get("identity_history_complete") is not True
                )}


__all__ = ["RegistreCandidatsLive", "filtrer_apres_freeze"]
