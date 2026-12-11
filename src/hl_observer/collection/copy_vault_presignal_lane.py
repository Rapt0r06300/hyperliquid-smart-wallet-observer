"""Voie PRÉ-SIGNAL du compagnon : lier la référence à un carnet DÉJÀ REÇU avant le signal.

POURQUOI CE MODULE EST À PART (17/11/2026). Ces deux méthodes ont été écrites le 16/11 dans
``copy_vault_checkpoint_tail.py`` pour réparer le bloqueur P0 (une référence demandée APRÈS le
signal, donc reçue 320 à 1 527 ms trop tard et refusée 77 008 fois sur 98 138). Elles l'avaient
fait dépasser son plafond de 800 lignes. Elles forment un tout — avancer sur le ruban WS continu,
puis émettre la ligne ``REFERENCE`` liée — et sont donc extraites ici en classe de base du
compagnon, sans changement de comportement.

Le compagnon fournit l'état que ces méthodes lisent : ``lane_path``, ``output_path``, ``state`` et
``_dernier_carnet``.
"""
from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from hl_observer.backtesting.copy_vault_executable import CHECKPOINT_COLLECTOR_PROTOCOL
from hl_observer.backtesting.copy_vault_protocol import INSTRUMENT_IDENTITY_SCHEMA
from hl_observer.collection import copy_vault_reference_binding as LIAISON
from hl_observer.collection.copy_vault_checkpoint_contracts import record_checkpoint_stage
from hl_observer.collection.copy_vault_checkpoint_socle import (
    _append_jsonl,
    _file_identity,
    _file_identity_changed,
)
from hl_observer.instrument_identity import preserve_native_instrument_symbol

COMPANION_PROTOCOL = CHECKPOINT_COLLECTOR_PROTOCOL
#: Ruban WS CONTINU des carnets de leaders, écrit par `l2-leaders`. C'est la seule source qui
#: contient des carnets DÉJÀ REÇUS avant un signal ; il porte `connection_id` et `l2_gap_epoch`.
LANE_RELPATH = Path("runtime") / "data" / "copy_vault_l2_lane.jsonl"
#: Carnets retenus par coin. Assez pour couvrir plusieurs lignes arrivées entre deux passes,
#: assez peu pour rester en mémoire bornée (180 coins observés le 16/11).
CARNETS_PAR_COIN = 8
MAX_PRESIGNAL_TARGETS = 5_000


class VoiePreSignal:
    """Les deux gestes de la liaison pré-signal ; hérité par ``CopyVaultCheckpointTail``."""

    lane_path: Path
    output_path: Path
    state: dict[str, Any]
    _dernier_carnet: dict[str, list[dict[str, Any]]]

    def _lire_carnets_du_ruban(
        self, *, required_signals: Sequence[Mapping[str, Any]] = (),
    ) -> int:
        """Avance sur le ruban WS continu et retient le DERNIER carnet lié par coin.

        On ne relit jamais l'historique : au premier passage, l'offset est calé sur la taille du
        fichier (666 Mo le 16/11). Une rotation du ruban recale l'offset sans rien inventer — on
        perd simplement la mémoire des carnets jusqu'au prochain, ce qui refuse des liaisons au
        lieu d'en fabriquer.
        """
        try:
            stat = self.lane_path.stat()
        except OSError:
            return 0
        precedente = self.state.get("lane_file_identity")
        prefix_len = (int(precedente[2]) if isinstance(precedente, list) and len(precedente) > 2
                      and type(precedente[2]) is int else None)
        identite = _file_identity(stat, self.lane_path, prefix_len)
        taille = int(stat.st_size)
        offset = int(self.state.get("lane_offset") or 0)
        if precedente is None or _file_identity_changed(precedente, identite) or taille < offset:
            # Premier passage ou rotation : on se cale sur la fin. Aucune ligne historique n'entre.
            self.state["lane_offset"] = taille
            self.state["lane_file_identity"] = identite
            self._dernier_carnet.clear()
            return 0
        if taille == offset:
            return 0
        try:
            with self.lane_path.open("rb") as handle:
                handle.seek(offset)
                bloc = handle.read()
        except OSError:
            return 0
        fin = bloc.rfind(b"\n")
        if fin < 0:
            return 0
        consomme = bloc[: fin + 1]
        signaux_par_coin: dict[str, list[int]] = {}
        for signal in required_signals[:MAX_PRESIGNAL_TARGETS]:
            if not isinstance(signal, Mapping):
                continue
            coin_brut = signal.get("coin")
            recu = signal.get("received_at_ms")
            if not isinstance(coin_brut, str) or type(recu) is not int or recu <= 0:
                continue
            coin = preserve_native_instrument_symbol(coin_brut)
            if coin:
                signaux_par_coin.setdefault(coin, []).append(recu)
        for signaux in signaux_par_coin.values():
            signaux[:] = sorted(set(signaux))
        meilleures: dict[tuple[str, int], dict[str, Any]] = {}
        lues = 0
        position = offset
        for ligne in consomme.splitlines(keepends=True):
            debut = position
            position += len(ligne)
            nue = ligne.strip()
            if not nue:
                continue
            liaison = LIAISON.liaison_depuis_ligne(nue, source=str(LANE_RELPATH.as_posix()),
                                                   offset=debut)
            if liaison is None:
                continue
            coin = preserve_native_instrument_symbol(liaison["coin"])
            file = self._dernier_carnet.setdefault(coin, [])
            file.append(liaison)
            if len(file) > CARNETS_PAR_COIN:
                del file[:-CARNETS_PAR_COIN]
            signaux = signaux_par_coin.get(coin, ())
            if signaux:
                observe = int(liaison["observed_received_at_ms"])
                position = bisect_right(signaux, observe)
                if position < len(signaux):
                    signal_ms = signaux[position]
                    admissible, _ = LIAISON.eligible(
                        liaison, signal_received_ms=signal_ms,
                    )
                    cle = (coin, signal_ms)
                    precedente = meilleures.get(cle)
                    if admissible and (
                        precedente is None
                        or observe > int(precedente["observed_received_at_ms"])
                    ):
                        meilleures[cle] = liaison
            lues += 1
        # Pin the newest strictly pre-signal row for every signal observed in this
        # fill batch. A later WS burst can then evict the ordinary eight-row ring
        # without silently removing the only causal reference for an older fill.
        for (coin, _signal_ms), liaison in meilleures.items():
            file = self._dernier_carnet.setdefault(coin, [])
            sha = str(liaison.get("line_sha256") or "")
            if not any(str(row.get("line_sha256") or "") == sha for row in file):
                file.append(liaison)
            file.sort(key=lambda row: int(row["observed_received_at_ms"]))
        self.state["lane_offset"] = offset + len(consomme)
        if prefix_len == 0 and self.state["lane_offset"] > 0:
            self.state["lane_file_identity"] = _file_identity(stat, self.lane_path)
        return lues

    def _liaison_pre_signal(
        self, base: Mapping[str, Any], *, signal_received_ms: int,
    ) -> dict[str, Any] | None:
        coin = preserve_native_instrument_symbol(base["coin"])
        candidats = [
            candidat for candidat in self._dernier_carnet.get(coin, ())
            if int(candidat["observed_received_at_ms"]) < int(signal_received_ms)
        ]
        return max(
            candidats, key=lambda row: int(row["observed_received_at_ms"]), default=None,
        )

    def _reference_available(
        self, base: Mapping[str, Any], *, signal_received_ms: int,
    ) -> bool:
        return LIAISON.eligible(
            self._liaison_pre_signal(base, signal_received_ms=signal_received_ms),
            signal_received_ms=signal_received_ms,
        )[0]

    def _emettre_reference_liee(self, base: Mapping[str, Any], *, signal_received_ms: int) -> bool:
        """Écrit la ligne `REFERENCE` depuis un carnet DÉJÀ REÇU avant le signal.

        C'est la réparation du bloqueur P0 : l'ancien chemin programmait une requête REST APRÈS
        avoir lu le fill, donc reçue 320 à 1 527 ms après le signal, donc refusée à juste titre par
        l'exécuteur (77 008 refus sur 98 138 signaux). Ici le carnet a été observé AVANT, et la
        ligne porte de quoi le revérifier : source, offset, SHA-256, connexion, époque de gap.

        Rend ``False`` sans rien écrire si aucun carnet pré-signal n'est éligible. On n'élargit
        aucune fenêtre pour sauver un signal : le refus est compté et nommé.
        """
        coin = preserve_native_instrument_symbol(base["coin"])
        # The ring may also hold a pinned candidate from a same-pass WS burst.
        liaison = self._liaison_pre_signal(base, signal_received_ms=signal_received_ms)
        eligible, raison = LIAISON.eligible(liaison, signal_received_ms=signal_received_ms)
        if not eligible:
            compteur = {
                "NO_PRESIGNAL_BOOK": "reference_no_presignal_book",
                "BOOK_NOT_RECEIVED_BEFORE_SIGNAL": "reference_no_presignal_book",
                "PRESIGNAL_BOOK_TOO_OLD": "reference_presignal_too_old",
            }.get(raison, "reference_no_presignal_book")
            self.state["counters"][compteur] = int(
                self.state["counters"].get(compteur) or 0) + 1
            return False
        age = LIAISON.age_ms(liaison, signal_received_ms=signal_received_ms)
        row = {
            "schema_version": "hypersmart.copy_vault_l2.v1",
            "instrument_identity_schema": INSTRUMENT_IDENTITY_SCHEMA,
            "coin": coin,
            **{k: base[k] for k in ("vault", "direction", "signal_ts_ms", "signal_event_id",
                                    "signal_action") if k in base},
            # L'horodatage de la ligne est celui de l'observation REELLE du carnet, donc AVANT le
            # signal. C'est le fait que l'executeur doit pouvoir verifier.
            "received_at_ms": int(liaison["observed_received_at_ms"]),
            "exchange_ts_ms": int(liaison["observed_exchange_ts_ms"]),
            "bid": float(liaison["bid"]),
            "ask": float(liaison["ask"]),
            "capacity_usd": float(liaison["capacity_usd"]),
            "source": "HYPERLIQUID_L2_WS",
            "data_origin": "REAL_OBSERVED",
            "causal_observation": True,
            "paper_read_only": True,
            "real_execution": False,
            "checkpoint_stage": "REFERENCE",
            "checkpoint_target_ms": int(signal_received_ms),
            "checkpoint_id": f"{base['metaorder_id']}:REFERENCE",
            "metaorder_id": str(base["metaorder_id"]),
            "collector_protocol": COMPANION_PROTOCOL,
            "writer_run_id": str(self.state["writer_run_id"]),
            "clean_epoch_ms": int(self.state["clean_epoch_ms"]),
            "reference_binding": dict(liaison),
            "presignal_age_ms": int(age if age is not None else 0),
        }
        # Les niveaux ne sont recopies QUE s'ils existent tous les deux : le chargeur valide les
        # deux cotes ensemble (`L2_SIDE_MISSING`) et refuse une cle presente a None.
        if liaison.get("bids5") is not None and liaison.get("asks5") is not None:
            row["bids5"] = liaison["bids5"]
            row["asks5"] = liaison["asks5"]
        _append_jsonl(self.output_path, row)
        record_checkpoint_stage(self.state, stage="REFERENCE", outcome="planned")
        record_checkpoint_stage(self.state, stage="REFERENCE", outcome="captured")
        self.state["counters"]["reference_bound_presignal"] = int(
            self.state["counters"].get("reference_bound_presignal") or 0) + 1
        self.state["counters"]["checkpoints_captured"] += 1
        return True


__all__ = ["CARNETS_PAR_COIN", "LANE_RELPATH", "MAX_PRESIGNAL_TARGETS", "VoiePreSignal"]
