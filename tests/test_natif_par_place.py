"""Collecteur natif : UN processus par place (12/12/2026).

Mesure du 12/12 14:30-14:40 : le collecteur natif tenait les 4 places dans UN processus Python ; son fil de réception
(52 %) et son fil d'écriture (37 %) se partageaient un seul cœur (verrou global de Python) et 150 000 à 250 000 ticks
étaient jetés toutes les 5 minutes, Certificateur en pause. Chaque place a désormais son processus ; le parent fusionne
leurs pouls dans le fichier officiel, seul il bat le battement « native-venues » et construit le paquet de fin.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hl_observer.collection.tick_dataset import TickEnvelope
from tools import collecter_native_venues as native_module

N = native_module.NPP   # le module que main() appelle vraiment (tools/ est sur sys.path)


def _pouls(place: str, **ecrase):
    base = {
        "schema_version": "alina.native_venues_heartbeat.v1",
        "pid": 100,
        "collection_run_id": "native-1",
        "ts": 1_000.0,
        "duration_s": 10.0,
        "state": "RUNNING",
        "stop_reason": None,
        "discovered_registry_coins": 200,
        "subscribed_symbols": {v: (50 if v == place else 0) for v in ("bybit", "okx", "gate", "bitget")},
        "records_written": 10,
        "queue_depth": 3,
        "queue_estimated_bytes": 300,
        "queue_estimated_byte_limit": 1_000,
        "queue_drops": 2,
        "queue_drops_by_venue": {place: 2},
        "queue_drops_by_channel": {place: {"bbo": 2}},
        "invalid_receive_timestamp_count": 0,
        "invalid_receive_timestamp_by_venue": {},
        "queue_oversized_drops": 0,
        "writer_batch_pending": False,
        "writer_batch_records": 0,
        "writer_batch_age_s": 0.5,
        "reconnects": {v: 0 for v in ("bybit", "okx", "gate", "bitget")},
        "last_event_ms": {v: (5_000 if v == place else 0) for v in ("bybit", "okx", "gate", "bitget")},
        "last_exchange_ts": {v: (4_000 if v == place else 0) for v in ("bybit", "okx", "gate", "bitget")},
        "channel_counts": {place: {"bbo": 7}},
        "required_venues": [place] if place in ("bybit", "okx") else [],
        "required_venues_ready": True,
        "read_only": True,
        "real_execution": False,
    }
    base.update(ecrase)
    return base


def test_chaque_place_a_son_fichier_de_pouls():
    officiel = Path("runtime/data/native_venues_heartbeat.json")
    assert N.chemin_du_pouls(officiel, "bitget") == Path("runtime/data/native_venues_heartbeat.bitget.json")


def test_commande_d_un_enfant_ne_couvre_qu_une_place():
    cmd = N.commande_enfant(Path("tools/collecter_native_venues.py"), Path("C:/racine"), "okx",
                            Path("runtime/data/native_venues_heartbeat.okx.json"),
                            ["--max-symbols", "50", "--rotate-mb", "512"])
    assert cmd[:3] == [sys.executable, "-u", str(Path("tools/collecter_native_venues.py"))]
    assert cmd[cmd.index("--venues") + 1] == "okx"
    assert cmd[cmd.index("--heartbeat") + 1] == str(Path("runtime/data/native_venues_heartbeat.okx.json"))
    assert "--enfant" in cmd
    assert cmd[-4:] == ["--max-symbols", "50", "--rotate-mb", "512"]


def test_fusion_additionne_les_compteurs_et_garde_chaque_place():
    a = _pouls("bybit", pid=11, ts=1_000.0, records_written=10, queue_drops=2)
    b = _pouls("bitget", pid=22, ts=990.0, records_written=30, queue_drops=5, writer_batch_pending=True,
               writer_batch_age_s=2.5, queue_drops_by_venue={"bitget": 5})
    f = N.fusionner({"bybit": a, "bitget": b}, pid=7, run_id="native-1", maintenant=1_001.0)
    assert f["schema_version"] == "alina.native_venues_heartbeat.v1"
    assert f["pid"] == 7 and f["collection_run_id"] == "native-1"
    assert f["state"] == "RUNNING"
    assert f["ts"] == 990.0                                  # le pouls le plus ancien : un enfant figé se voit
    assert f["records_written"] == 40 and f["queue_drops"] == 7
    assert f["queue_depth"] == 6 and f["queue_estimated_byte_limit"] == 2_000
    assert f["queue_drops_by_venue"] == {"bybit": 2, "bitget": 5}
    assert f["queue_drops_by_channel"] == {"bybit": {"bbo": 2}, "bitget": {"bbo": 2}}
    assert f["subscribed_symbols"] == {"bybit": 50, "okx": 0, "gate": 0, "bitget": 50}
    assert f["last_event_ms"] == {"bybit": 5_000, "okx": 0, "gate": 0, "bitget": 5_000}
    assert f["channel_counts"] == {"bybit": {"bbo": 7}, "bitget": {"bbo": 7}}
    assert f["writer_batch_pending"] is True and f["writer_batch_age_s"] == 2.5
    assert f["discovered_registry_coins"] == 200             # le même registre vu par chacun : pas une somme
    assert f["required_venues"] == ["bybit"] and f["required_venues_ready"] is True
    assert f["processus_par_place"]["bitget"]["pid"] == 22
    assert f["places_sans_pouls"] == []
    assert f["read_only"] is True and f["real_execution"] is False


def test_fusion_sans_tous_les_pouls_ne_dit_pas_running():
    f = N.fusionner({"bybit": _pouls("bybit"), "okx": None}, pid=7, run_id="native-1", maintenant=1_005.0)
    assert f["state"] == "STARTING"
    assert f["places_sans_pouls"] == ["okx"]
    assert f["required_venues_ready"] is False               # okx est requise et n'a encore rien dit


def test_un_enfant_qui_s_arrete_rend_l_ensemble_stopping():
    f = N.fusionner({"bybit": _pouls("bybit"), "okx": _pouls("okx", state="STOPPING", stop_reason="DURATION_REACHED")},
                    pid=7, run_id="native-1", maintenant=1_005.0)
    assert f["state"] == "STOPPING" and f["stop_reason"] == "DURATION_REACHED"


def test_pouls_d_un_ancien_processus_ignore(tmp_path):
    chemin = tmp_path / "native_venues_heartbeat.okx.json"
    chemin.write_text('{"pid": 123, "ts": 1.0, "state": "RUNNING"}', encoding="utf-8")
    assert N.lire_pouls(chemin, pid_attendu=999) is None
    assert N.lire_pouls(chemin, pid_attendu=123)["pid"] == 123
    assert N.lire_pouls(tmp_path / "absent.json", pid_attendu=1) is None


def test_main_partage_par_place_par_defaut(monkeypatch, tmp_path):
    appels = []
    monkeypatch.delenv("ALINA_NATIF_UN_SEUL_PROCESSUS", raising=False)
    monkeypatch.setattr(native_module.NPP, "piloter", lambda **k: appels.append(k) or 0)
    monkeypatch.setattr(native_module, "_run", lambda *a, **k: pytest.fail("un seul processus pour 2 places"))
    assert native_module.main(["--root", str(tmp_path), "--venues", "bitget,bybit"]) == 0
    assert appels and appels[0]["places"] == ("bybit", "bitget")   # ordre canonique de VENUES
    options = appels[0]["options"]
    assert "--max-symbols" in options and "--rotate-mb" in options and "--venues" not in options


@pytest.mark.parametrize("argv, env", [
    (["--venues", "bybit"], None),
    (["--venues", "bybit,okx", "--enfant", "--heartbeat", "runtime/data/x.json"], None),
    (["--venues", "bybit,okx"], "1"),
])
def test_main_reste_en_un_processus(monkeypatch, tmp_path, argv, env):
    vus = []

    async def faux_run(root, **k):
        vus.append(k)
        return 0

    if env is None:
        monkeypatch.delenv("ALINA_NATIF_UN_SEUL_PROCESSUS", raising=False)
    else:
        monkeypatch.setenv("ALINA_NATIF_UN_SEUL_PROCESSUS", env)
    monkeypatch.setattr(native_module.NPP, "piloter", lambda **k: pytest.fail("ne doit pas partager"))
    monkeypatch.setattr(native_module, "_run", faux_run)
    assert native_module.main(["--root", str(tmp_path), *argv]) == 0
    assert len(vus) == 1
    if "--enfant" in argv:
        assert vus[0]["enfant"] is True and vus[0]["heartbeat_path"] == Path("runtime/data/x.json")
    else:
        assert vus[0]["enfant"] is False and vus[0]["heartbeat_path"] == native_module.HEARTBEAT


def test_un_enfant_ecrit_son_pouls_sans_battement_officiel_ni_paquet(monkeypatch, tmp_path):
    class FakeCoordinator:
        def __init__(self, *, on_snapshot, **_k):
            self.on_snapshot = on_snapshot
            self.bybit_client = SimpleNamespace(last_instrument_metadata=(), rest_base_url="https://api.bybit.com")
            self.emis = False

        def discover(self):
            return ["BTCUSDT"]

        def refresh_clock_sync(self):
            return None

        def symbols_for(self, venue):
            return ("BTCUSDT",) if venue == "bybit" else ()

        async def run_bybit(self):
            while True:
                if not self.emis:
                    self.emis = True
                    self.on_snapshot(TickEnvelope(source_id="bybit_public_readonly", channel="orderbook_snapshot",
                                                  instrument="BTCUSDT", event_kind="L2_SNAPSHOT",
                                                  raw_payload={"t": 1}, received_ts_ms=1_700_000_000_000,
                                                  exchange_ts_ms=1_700_000_000_000))
                await asyncio.sleep(0.01)

        async def run_clock_sync(self):
            await asyncio.sleep(60)

        def health(self, *, now_ms):
            return {"checked_at_ms": now_ms}

    class FakeWriter:
        def __init__(self, *_a, **_k):
            self.rows = []

        def append_batch(self, rows):
            self.rows.extend(rows)
            return len(rows)

        def rotate_all(self):
            return None

        def stats(self, *, include_partitions=True):
            return {"partition_count": 1, "records_written": len(self.rows), "read_only": True,
                    "real_execution": False}

    async def vide(*_a, **_k):
        return []

    chemins, battements, paquets = [], [], []
    monkeypatch.setattr(native_module, "RecordingNativeVenueCoordinator", FakeCoordinator)
    monkeypatch.setattr(native_module, "PartitionedTickDatasetWriter", FakeWriter)
    monkeypatch.setattr(native_module, "build_bundle", lambda *a, **k: paquets.append(1) or {})
    monkeypatch.setattr(native_module, "_atomic_json", lambda path, payload, **_k: chemins.append(path) or True)
    monkeypatch.setattr(native_module.HB, "battre", lambda *a, **k: battements.append(a))
    monkeypatch.setattr(native_module, "fetch_bybit_funding_settlements", vide)
    pouls = Path("runtime/data/native_venues_heartbeat.bybit.json")
    assert asyncio.run(native_module._run(tmp_path, max_symbols=1, stale_after_ms=1_000, duration_s=2.5,
                                          universe_refresh_s=0, enabled_venues=("bybit",),
                                          heartbeat_path=pouls, enfant=True)) == 0
    assert chemins and set(chemins) == {tmp_path / pouls}
    assert battements == [] and paquets == []


def test_un_enfant_n_enregistre_les_metadonnees_que_de_sa_place(monkeypatch):
    vus = []
    monkeypatch.setattr(native_module.NativeVenueCoordinator, "_record_discovery_metadata",
                        lambda self, venue, client, rows: vus.append(venue))
    seul_okx = native_module.RecordingNativeVenueCoordinator(on_snapshot=lambda _e: None, clock_domain_id="t",
                                                             venues_metadonnees=("okx",))
    tout = native_module.RecordingNativeVenueCoordinator(on_snapshot=lambda _e: None, clock_domain_id="t")
    for venue in ("bybit", "okx", "gate", "bitget"):
        seul_okx._record_discovery_metadata(venue, None, [])
    assert vus == ["okx"]                                    # les autres places sont écrites par leur propre processus
    vus.clear()
    for venue in ("bybit", "okx", "gate", "bitget"):
        tout._record_discovery_metadata(venue, None, [])
    assert vus == ["bybit", "okx", "gate", "bitget"]         # un seul processus : comportement inchangé


ENFANT_FACTICE = r'''
import json, os, sys, time
from pathlib import Path
a = sys.argv[1:]
root = Path(a[a.index("--root") + 1])
place = a[a.index("--venues") + 1]
pouls = root / a[a.index("--heartbeat") + 1]
marqueur = root / "runtime" / "data" / "lanceur_session_marqueur.txt"
compteur = root / ("lancements_" + place)
n = int(compteur.read_text() if compteur.exists() else "0") + 1
compteur.write_text(str(n))
(root / ("run_" + place + "_" + str(n))).write_text(os.environ.get("ALINA_COLLECTION_RUN_ID", ""))
if "--crash-au-premier" in a and n == 1:
    sys.exit(1)
pouls.parent.mkdir(parents=True, exist_ok=True)
def ecrire(state):
    d = {"pid": os.getpid(), "ts": time.time(), "state": state, "records_written": 5, "queue_drops": 1,
         "queue_drops_by_venue": {place: 1}, "last_event_ms": {place: 1000}, "last_exchange_ts": {place: 900},
         "required_venues_ready": True, "channel_counts": {place: {"bbo": 5}},
         "funding_history_counts": {"bybit": 2 if place == "bybit" else 0, "okx": 0},
         "dataset": {"records_written": 5, "partition_count": 1, "read_only": True}}
    tmp = pouls.with_name(pouls.name + ".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    os.replace(tmp, pouls)
ecrire("RUNNING")
m0 = marqueur.read_text() if marqueur.exists() else ""
debut = time.time()
while time.time() - debut < 60:
    if "--duree-courte" in a and time.time() - debut > 1.0:
        break
    if (marqueur.read_text() if marqueur.exists() else "") != m0:
        break
    time.sleep(0.1)
ecrire("STOPPED")
'''


def _brancher(monkeypatch, tmp_path):
    ecrits, battements, paquets = [], [], []
    monkeypatch.setattr(native_module, "_atomic_json", lambda path, payload, **_k: ecrits.append((path, payload)) or True)
    monkeypatch.setattr(native_module.HB, "battre", lambda *a, **k: battements.append(k))
    monkeypatch.setattr(native_module, "build_bundle", lambda *a, **k: paquets.append(k) or {"paquet": True})
    script = tmp_path / "enfant_factice.py"
    script.write_text(ENFANT_FACTICE, encoding="utf-8")
    return ecrits, battements, paquets, script


def _vivant(pid):
    import psutil
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def test_piloter_session_bornee_fusionne_puis_paquet_unique(monkeypatch, tmp_path):
    monkeypatch.delenv("ALINA_COLLECTION_RUN_ID", raising=False)
    ecrits, battements, paquets, script = _brancher(monkeypatch, tmp_path)
    code = N.piloter(racine=tmp_path, places=("bybit", "okx"), options=["--duree-courte"], natif=native_module,
                     duree_s=1.0, script=script, pas_s=0.1)
    assert code == 0
    assert len(paquets) == 1 and paquets[0]["collection_queue_drops"] == 2
    final = ecrits[-1][1]
    assert ecrits[-1][0] == tmp_path / native_module.HEARTBEAT
    assert final["state"] == "STOPPED" and final["records_written"] == 10 and final["queue_drops"] == 2
    assert final["funding_history_counts"] == {"bybit": 2, "okx": 0}
    assert final["dataset"]["records_written"] == 10 and final["dataset_v2_bundle"] == {"paquet": True}
    runs = {(tmp_path / f"run_{p}_1").read_text() for p in ("bybit", "okx")}
    assert len(runs) == 1 and runs == {final["collection_run_id"]}   # un seul identifiant de session pour les deux
    assert battements and all(b["pid"] == final["pid"] for b in battements)
    assert not any(_vivant(v["pid"]) for v in final["processus_par_place"].values() if v.get("pid"))


def test_piloter_relance_une_place_tombee_puis_s_arrete_au_marqueur(monkeypatch, tmp_path):
    import threading
    import time as _t
    ecrits, _battements, paquets, script = _brancher(monkeypatch, tmp_path)
    marqueur = tmp_path / native_module.MARQUEUR
    marqueur.parent.mkdir(parents=True, exist_ok=True)
    marqueur.write_text("session-1", encoding="utf-8")
    resultat = {}
    t = threading.Thread(target=lambda: resultat.setdefault("code", N.piloter(
        racine=tmp_path, places=("gate",), options=["--crash-au-premier"], natif=native_module, duree_s=0.0,
        script=script, pas_s=0.1, relance_min_s=0.2)))
    t.start()
    fin = _t.time() + 30
    while _t.time() < fin and not (tmp_path / "lancements_gate").exists():
        _t.sleep(0.1)
    while _t.time() < fin and (tmp_path / "lancements_gate").read_text() != "2":
        _t.sleep(0.1)
    _t.sleep(0.5)
    marqueur.write_text("session-2", encoding="utf-8")
    t.join(60)
    assert not t.is_alive() and resultat["code"] == 0
    assert (tmp_path / "lancements_gate").read_text() == "2"          # tombée une fois, relancée une fois
    final = ecrits[-1][1]
    assert final["state"] == "STOPPED" and final["relances_par_place"] == {"gate": 1}
    assert len(paquets) == 1
    assert not any(_vivant(v["pid"]) for v in final["processus_par_place"].values() if v.get("pid"))
