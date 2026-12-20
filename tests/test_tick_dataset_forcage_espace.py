"""Forcages sur le disque ESPACES pour les collecteurs BBO et natif (19/12/2026).

MESURE DU 19/12/2026 20:55-21:20 (BBO, pid 39380, lecture des piles sans toucher le processus) : le fil qui pilote les
lots passe ~45 % de son temps a attendre les ``fsync`` de fin de lot (~250 partitions par lot, 64 a la fois) sur un
SSD sature ; la file monte par vagues (79 000) et ~140 000 ticks sont jetes en dix minutes. Un lot du BBO prend toute
la file : sous charge, il en part un toutes les une a deux secondes, et chaque lot forcait toutes ses partitions.

AVEC ``forcage_min_s`` (0 = comme avant, par defaut) : une partition n'est forcee que si ses premieres donnees non
forcees ont au moins ce delai, a la fin de N'IMPORTE QUEL lot (meme un lot qui ne la touche pas). Toujours forcee
avant son index et avant sa fermeture en morceau. Une coupure de courant peut perdre au plus ce delai (plus un lot) ;
la file en memoire en porte deja bien plus. Un arret du processus ne perd rien : les octets sont deja dans le systeme.
Un index du (``flush_every``, ``manifest_interval_s``) force sa partition au meme lot, quel que soit le delai.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from hl_observer.collection import tick_dataset as TD
from hl_observer.collection.partitioned_tick_dataset import PartitionedTickDatasetWriter
from hl_observer.collection.tick_dataset import TickEnvelope

RACINE = Path(__file__).resolve().parents[1]
S = 1_000_000_000


def _enveloppe(instrument: str, ts: int) -> TickEnvelope:
    return TickEnvelope(
        source_id="bybit_public_ws", channel="trades", instrument=instrument, event_kind="UPDATE",
        raw_payload={"ts": ts, "instrument": instrument}, exchange_ts_ms=ts, received_ts_ms=ts + 5,
        local_monotonic_ns=ts * 1_000, connection_id="c1", sequence=ts,
        provenance={"access": "read_only", "authenticated": False},
    )


def _livre_okx(instrument: str, ts: int, seq: int, prec: int) -> TickEnvelope:
    e = TickEnvelope(
        source_id="okx_public_ws", channel="l2Book", instrument=instrument, event_kind="SNAPSHOT",
        raw_payload={"ts": ts, "seq": seq, "instrument": instrument}, exchange_ts_ms=ts, received_ts_ms=ts + 5,
        local_monotonic_ns=ts * 1_000, connection_id="a", sequence=seq,
        provenance={"access": "read_only", "authenticated": False},
    )
    e.parsed_summary = {"prev_sequence": prec, "depth_curve_replay_ready": True, "bid_levels": 1, "ask_levels": 1}
    return e


@pytest.fixture
def horloge(monkeypatch):
    t = [10_000 * S]
    monkeypatch.setattr(TD.time, "monotonic_ns", lambda: t[0])
    return t


def _journal(monkeypatch) -> list:
    journal: list = []
    vrai_fsync, vrai_remplacer = os.fsync, TD.remplacer_avec_reprises

    def fsync(fd):
        journal.append(("fsync", threading.get_ident()))
        return vrai_fsync(fd)

    def remplacer(source, cible, *a, **k):
        journal.append(("remplacer", str(cible)))
        return vrai_remplacer(source, cible, *a, **k)

    monkeypatch.setattr(TD.os, "fsync", fsync)
    monkeypatch.setattr(TD, "remplacer_avec_reprises", remplacer)
    return journal


def _forcages(journal: list) -> int:
    return sum(1 for e in journal if e[0] == "fsync")


def _partition(ecrivain: PartitionedTickDatasetWriter, instrument: str):
    return ecrivain._writers[("bybit_public_ws", "trades", instrument)]


def test_sans_delai_chaque_lot_force_ses_partitions_comme_avant(tmp_path, monkeypatch, horloge):
    ecrivain = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    ecrivain.append_batch([_enveloppe("A", 1), _enveloppe("B", 2)])
    journal = _journal(monkeypatch)
    ecrivain.append_batch([_enveloppe("A", 3), _enveloppe("B", 4)])
    assert _forcages(journal) == 2
    assert not any(w._fsync_en_attente for w in ecrivain._writers.values())


def test_avec_delai_seules_les_donnees_assez_anciennes_sont_forcees(tmp_path, monkeypatch, horloge):
    ecrivain = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000, flush_every=100_000, forcage_min_s=5.0)
    ecrivain.append_batch([_enveloppe("A", 1), _enveloppe("B", 2)])     # partitions creees hors de la mesure
    horloge[0] += 6 * S
    ecrivain.append_batch([_enveloppe("Z", 3)])                          # force A et B (6 s), pas Z
    journal = _journal(monkeypatch)

    horloge[0] += 1 * S
    ecrivain.append_batch([_enveloppe("A", 10), _enveloppe("B", 11)])   # A et B en attente depuis maintenant
    assert _forcages(journal) == 0
    horloge[0] += 3 * S
    ecrivain.append_batch([_enveloppe("B", 12)])                         # B : la premiere attente garde son heure
    assert _forcages(journal) == 0
    horloge[0] += 2 * S
    ecrivain.append_batch([_enveloppe("C", 13)])                         # A et B ont 5 s ; Z en a 6 ; C est neuf
    assert _forcages(journal) == 3
    assert {k[2] for k, w in ecrivain._writers.items() if w._fsync_en_attente} == {"C"}


def test_les_octets_sont_ecrits_meme_sans_forcage(tmp_path, monkeypatch, horloge):
    ecrivain = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000, flush_every=100_000, forcage_min_s=60.0)
    ecrivain.append_batch([_enveloppe("A", 1)])
    ecrivain.append_batch([_enveloppe("A", 2)])
    lignes = _partition(ecrivain, "A").current_path.read_text(encoding="utf-8").splitlines()
    assert len(lignes) == 2


def test_l_index_n_est_jamais_ecrit_avant_le_forcage_de_ses_donnees(tmp_path, monkeypatch, horloge):
    ecrivain = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000, manifest_interval_s=1.0,
                                            forcage_min_s=60.0)
    journal = _journal(monkeypatch)
    for n in range(4):
        ecrivain.append_batch([_enveloppe("A", 100 + n)])
        horloge[0] += 2 * S                                              # l'index est du a chaque lot
    evenements = [e[0] if e[0] == "fsync" else ("index" if e[1].endswith("ticks.manifest.json") else "autre")
                  for e in journal]
    assert evenements.count("index") == 4
    for i, e in enumerate(evenements):
        if e == "index":
            assert evenements[i - 1] == "fsync", evenements


def test_une_partition_est_forcee_avant_d_etre_fermee_en_morceau(tmp_path, monkeypatch, horloge):
    ecrivain = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=300, forcage_min_s=60.0)
    journal = _journal(monkeypatch)
    for n in range(6):
        ecrivain.append_batch([_enveloppe("A", 100 + n)])
    morceaux = [i for i, e in enumerate(journal) if e[0] == "remplacer" and e[1].endswith(".jsonl.gz")]
    assert morceaux, "le test doit fermer au moins un morceau"
    for i in morceaux:
        assert any(e[0] == "fsync" for e in journal[:i])


def test_un_forcage_rate_sur_un_carnet_natif_hors_du_lot_marque_le_trou(tmp_path, monkeypatch, horloge):
    ecrivain = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000, flush_every=100_000, forcage_min_s=5.0)
    ecrivain.append_batch([_livre_okx("L1", 1000, 10, -1)])               # en attente, pas force
    cle = ("okx_public_ws", "l2Book", "L1")
    assert ecrivain._writers[cle]._fsync_en_attente
    horloge[0] += 6 * S

    def panne(_fd):
        raise OSError("disque")

    monkeypatch.setattr(TD.os, "fsync", panne)
    with pytest.raises(OSError):
        ecrivain.append_batch([_enveloppe("B", 5)])                        # le lot ne touche pas L1
    assert cle in ecrivain._l2_gap_pending



def test_un_forcage_rate_d_un_carnet_natif_dont_l_index_est_du_marque_le_trou(tmp_path, monkeypatch, horloge):
    """L'index du force la partition AVEC les autres (meme si le delai n'est pas atteint) : un echec y marque le trou."""
    ecrivain = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000, flush_every=1, forcage_min_s=60.0)
    ecrivain.append_batch([_livre_okx("L1", 1000, 10, -1)])
    cle = ("okx_public_ws", "l2Book", "L1")

    def panne(_fd):
        raise OSError("disque")

    monkeypatch.setattr(TD.os, "fsync", panne)
    with pytest.raises(OSError):
        ecrivain.append_batch([_livre_okx("L1", 1001, 11, 10)])          # index du a chaque ligne ; delai loin
    assert cle in ecrivain._l2_gap_pending

@pytest.mark.parametrize("outil", ["tools/collecter_bbo.py", "tools/collecter_native_venues.py"])
def test_les_collecteurs_bbo_et_natif_espacent_leurs_forcages(outil):
    texte = (RACINE / outil).read_text(encoding="utf-8")
    assert "FORCAGE_MIN_S = 5.0" in texte
    assert "forcage_min_s=FORCAGE_MIN_S" in texte
