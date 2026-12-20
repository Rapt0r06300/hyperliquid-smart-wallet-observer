"""Une partition relancee reprend la liste de ses morceaux depuis son index, si son dossier n'a pas bouge (19/12/2026).

MESURE DU 19/12/2026 20:44-20:51 : la relance du BBO a jete 509 424 ticks. Chacune des ~250 partitions relisait son
dossier de morceaux (jusqu'a ~17 000 fichiers) hors cache a sa premiere reecriture d'index, sur un disque sature ; la
file s'est videe des que ces lectures ont abouti.

L'index porte desormais ``index_dossier_mtime_ns`` : l'heure du dossier des morceaux pour laquelle ses listes sont
exactes (celle de la liste gardee en memoire, que l'ecrivain ne garde que si le dossier etait au repos). A la relance,
si le dossier porte toujours cette heure, la liste de l'index est reprise telle quelle ; sinon (un morceau pose ou
retire depuis, par n'importe quel processus), tout est relu comme avant. Les listes ecrites sont les memes.
"""

from __future__ import annotations

import json
import os
import time

from hl_observer.collection import tick_dataset as TD
from hl_observer.collection.tick_dataset import TickDatasetWriter, TickEnvelope


def _enveloppe(ts: int) -> TickEnvelope:
    return TickEnvelope(
        source_id="bybit_public_ws", channel="trades", instrument="A", event_kind="UPDATE",
        raw_payload={"ts": ts}, exchange_ts_ms=ts, received_ts_ms=ts + 5, local_monotonic_ns=ts * 1_000,
        connection_id="c1", sequence=ts, provenance={"access": "read_only", "authenticated": False},
    )


def _partition_avec_morceaux(racine, n: int = 4) -> TickDatasetWriter:
    ecrivain = TickDatasetWriter(racine, stream_name="ticks", rotate_bytes=10_000_000)
    for i in range(n):
        ecrivain.append(_enveloppe(100 + i))
        ecrivain.rotate()
    ecrivain.append(_enveloppe(1_000))
    passe = time.time() - 60                    # le dossier au repos depuis une minute
    os.utime(ecrivain.shards_directory, (passe, passe))
    ecrivain._write_manifest()                   # releve au repos : liste gardee, et son heure ecrite dans l'index
    return ecrivain


def _index(ecrivain: TickDatasetWriter) -> dict:
    return json.loads(ecrivain.manifest_path.read_text(encoding="utf-8"))


def _compter_les_releves(monkeypatch) -> list:
    releves: list = []
    vrai = TickDatasetWriter._lire_les_morceaux

    def compter(self):
        releves.append(self.shards_directory)
        return vrai(self)

    monkeypatch.setattr(TickDatasetWriter, "_lire_les_morceaux", compter)
    return releves


def test_l_index_dit_l_heure_du_dossier_pour_laquelle_ses_listes_sont_exactes(tmp_path):
    ecrivain = _partition_avec_morceaux(tmp_path)
    index = _index(ecrivain)
    assert index["index_dossier_mtime_ns"] == ecrivain.shards_directory.stat().st_mtime_ns
    assert len(index["immutable_shards"]) == 4


def test_une_relance_sur_un_dossier_inchange_ne_le_relit_pas_et_ecrit_les_memes_listes(tmp_path, monkeypatch):
    avant = _index(_partition_avec_morceaux(tmp_path))
    releves = _compter_les_releves(monkeypatch)
    relance = TickDatasetWriter(tmp_path, stream_name="ticks", rotate_bytes=10_000_000)
    relance.append(_enveloppe(2_000))
    relance._write_manifest()
    apres = _index(relance)
    assert releves == []
    assert apres["immutable_shards"] == avant["immutable_shards"]
    assert apres["immutable_shard_manifests"] == avant["immutable_shard_manifests"]


def test_un_morceau_pose_depuis_fait_tout_relire(tmp_path, monkeypatch):
    ecrivain = _partition_avec_morceaux(tmp_path)
    intrus = ecrivain.shards_directory / "ticks.1-2.999.jsonl.gz"
    intrus.write_bytes(b"")
    releves = _compter_les_releves(monkeypatch)
    relance = TickDatasetWriter(tmp_path, stream_name="ticks", rotate_bytes=10_000_000)
    relance._write_manifest()
    assert releves, "le dossier a change : il doit etre relu"
    assert intrus.name in _index(relance)["immutable_shards"]


def test_un_morceau_retire_depuis_fait_tout_relire(tmp_path, monkeypatch):
    ecrivain = _partition_avec_morceaux(tmp_path)
    premier = sorted(ecrivain.shards_directory.glob("ticks.*.jsonl.gz"))[0]
    premier.unlink()
    relance = TickDatasetWriter(tmp_path, stream_name="ticks", rotate_bytes=10_000_000)
    relance._write_manifest()
    assert premier.name not in _index(relance)["immutable_shards"]


def test_un_index_sans_heure_ou_mal_forme_fait_tout_relire(tmp_path, monkeypatch):
    ecrivain = _partition_avec_morceaux(tmp_path)
    for alteration in ({"index_dossier_mtime_ns": None}, {"immutable_shards": "pas une liste"},
                       {"immutable_shards": list(reversed(_index(ecrivain)["immutable_shards"]))}):
        index = _index(ecrivain)
        index.update(alteration)
        mtime = ecrivain.shards_directory.stat().st_mtime_ns
        ecrivain.manifest_path.write_text(json.dumps(index), encoding="utf-8")
        os.utime(ecrivain.shards_directory, ns=(mtime, mtime))
        releves = _compter_les_releves(monkeypatch)
        relance = TickDatasetWriter(tmp_path, stream_name="ticks", rotate_bytes=10_000_000)
        relance._write_manifest()
        assert releves, alteration
        assert _index(relance)["immutable_shards"] == sorted(_index(relance)["immutable_shards"], key=os.path.normcase)
        monkeypatch.undo()


def test_une_liste_relue_trop_pres_d_un_changement_n_est_pas_promise(tmp_path):
    ecrivain = TickDatasetWriter(tmp_path, stream_name="ticks", rotate_bytes=10_000_000)
    ecrivain.append(_enveloppe(1))
    ecrivain.rotate()
    ecrivain._cache_morceaux = None
    os.utime(ecrivain.shards_directory)          # modifie a l'instant : la relecture n'est pas au repos
    ecrivain._write_manifest()
    assert _index(ecrivain).get("index_dossier_mtime_ns") is None
    assert TD.TickDatasetWriter.MARGE_REPOS_DOSSIER_NS == 2_000_000_000


def test_toute_heure_promise_par_l_index_donne_exactement_la_relecture_complete(tmp_path):
    """Propriete : apres des fermetures, des index, des dossiers mis au repos et des fichiers poses par un autre,
    chaque fois que l'index promet une heure ENCORE portee par le dossier, ses listes sont celles d'une relecture."""
    import random

    hasard = random.Random(1912)
    ecrivain = TickDatasetWriter(tmp_path, stream_name="ticks", rotate_bytes=10_000_000)
    promesses = 0
    for pas in range(120):
        choix = hasard.random()
        if choix < 0.35:
            ecrivain.append(_enveloppe(10_000 + pas))
            ecrivain.rotate()
        elif choix < 0.55:
            passe = time.time() - hasard.choice((0.5, 5, 60))
            os.utime(ecrivain.shards_directory, (passe, passe))
        elif choix < 0.65:
            (ecrivain.shards_directory / f"ticks.9-9.{pas}.jsonl.gz").write_bytes(b"")
        elif choix < 0.75:
            ecrivain = TickDatasetWriter(tmp_path, stream_name="ticks", rotate_bytes=10_000_000)
        else:
            ecrivain.append(_enveloppe(10_000 + pas))
            ecrivain._write_manifest()
        if not ecrivain.manifest_path.is_file():
            continue
        index = _index(ecrivain)
        if index.get("index_dossier_mtime_ns") == ecrivain.shards_directory.stat().st_mtime_ns:
            promesses += 1
            assert (index["immutable_shards"], index["immutable_shard_manifests"]) == ecrivain._lire_les_morceaux()
    assert promesses >= 20


def test_au_demarrage_l_index_n_est_lu_qu_une_fois(tmp_path, monkeypatch):
    ecrivain = _partition_avec_morceaux(tmp_path)
    ecrivain.append(_enveloppe(3_000))               # fichier en cours non vide : la reprise lit aussi l'index
    lectures: list = []
    vrai = type(ecrivain.manifest_path).read_text

    def compter(self, *a, **k):
        if self.name == "ticks.manifest.json":
            lectures.append(self)
        return vrai(self, *a, **k)

    monkeypatch.setattr(type(ecrivain.manifest_path), "read_text", compter)
    relance = TickDatasetWriter(tmp_path, stream_name="ticks", rotate_bytes=10_000_000)
    assert len(lectures) == 1
    assert relance._current_records == 2 and relance._cache_morceaux is not None     # lignes 1 000 et 3 000
