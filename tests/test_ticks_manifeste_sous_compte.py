"""8/12/2026 — Florent : « Répare tout ». 33 553 morceaux du magasin de ticks étaient refusés ``METADATA_INVALID``
(``event_count_mismatch`` + ``received_bounds_mismatch``). Mesuré en lecture seule : 600 sur 600 suivent le MÊME schéma.
L'écrivain (``TickDatasetWriter``) garde son compte et ses bornes EN MÉMOIRE ; un collecteur relancé reprend le fichier
en cours resté plein, écrit à sa suite, et le manifeste du morceau ne déclare que SES lignes. L'empreinte SHA-256 est
conforme, et les lignes de tête n'existent dans aucun autre morceau (150 sur 150) : de vrais ticks, refusés à tort.

(1) l'écrivain relancé reprend le compte et les bornes du fichier en cours ;
(2) le vérificateur accepte EXACTEMENT ce schéma — compte et bornes MESURÉS, marque visible, manifeste jamais réécrit ;
    tout autre écart reste refusé.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import verifier_store_ticks as V  # noqa: E402

from hl_observer.collection.tick_dataset import TickDatasetWriter, TickEnvelope  # noqa: E402


def _env(recu: int) -> TickEnvelope:
    return TickEnvelope(source_id="hyperliquid_mainnet_readonly", channel="bbo", instrument="BTC", event_kind="BBO",
                        raw_payload={"recu": recu}, received_ts_ms=recu)


def test_un_ecrivain_relance_reprend_le_compte_du_fichier_en_cours(tmp_path: Path) -> None:
    ancien = TickDatasetWriter(tmp_path, stream_name="ticks")
    ancien.append_batch([_env(1_000), _env(2_000)])          # puis coupé sans fermer son morceau
    nouveau = TickDatasetWriter(tmp_path, stream_name="ticks")
    nouveau.append(_env(3_000))
    morceau = nouveau.rotate()
    assert morceau is not None
    meta = json.loads(morceau.with_name(morceau.name + ".manifest.json").read_text(encoding="utf-8"))
    lignes = gzip.decompress(morceau.read_bytes()).decode("utf-8").splitlines()
    assert meta["event_count"] == len(lignes) == 3
    assert (meta["first_received_ts_ms"], meta["last_received_ts_ms"]) == (1_000, 3_000)
    assert V.verifier_shard(morceau)[0] == V.OK


def _tick(recu: int) -> str:
    return json.dumps({"schema_version": V.TICK_RECORD_SCHEMA, "received_ts_ms": recu})


def _morceau(dossier: Path, recus: list[int], *, compte: int, premier: int, dernier: int, **autre) -> Path:
    chemin = dossier / "ticks.1-2.001.jsonl.gz"
    chemin.write_bytes(gzip.compress("".join(_tick(r) + "\n" for r in recus).encode("utf-8")))
    chemin.with_name(chemin.name + ".manifest.json").write_text(json.dumps({
        "bytes": chemin.stat().st_size, "event_count": compte, "file_name": chemin.name,
        "first_received_ts_ms": premier, "last_received_ts_ms": dernier,
        "sha256": hashlib.sha256(chemin.read_bytes()).hexdigest(), "schema_version": "alina.tick_shard_manifest.v2",
        "stream_name": "ticks", "read_only": True, "real_execution": False, **autre}), encoding="utf-8")
    return chemin


def test_le_schema_de_reprise_prouve_est_accepte_avec_compte_et_bornes_mesures(tmp_path: Path) -> None:
    morceau = _morceau(tmp_path, [1_000, 2_000, 3_000, 4_000], compte=2, premier=3_000, dernier=4_000)
    avant = morceau.with_name(morceau.name + ".manifest.json").read_bytes()
    statut, infos = V.verifier_shard(morceau)
    assert statut == V.OK
    assert (infos["evenements"], infos["premier_ms"], infos["dernier_ms"]) == (4, 1_000, 4_000), "mesurés"
    assert V.MANIFESTE_SOUS_COMPTE in infos["metadata_issues"], "la correction reste visible"
    assert morceau.with_name(morceau.name + ".manifest.json").read_bytes() == avant, "manifeste jamais réécrit"


def test_tout_autre_ecart_reste_refuse(tmp_path: Path) -> None:
    cas = {
        "lignes APRÈS les bornes": dict(recus=[1_000, 2_000], compte=1, premier=1_000, dernier=1_000),
        "compte dans les bornes différent": dict(recus=[1_000, 3_000], compte=2, premier=2_000, dernier=3_000),
        "dernière réception différente": dict(recus=[1_000, 2_000, 3_000], compte=1, premier=2_000, dernier=2_500),
        "autre défaut du manifeste": dict(recus=[1_000, 2_000], compte=1, premier=2_000, dernier=2_000,
                                          stream_name=""),
    }
    for nom, params in cas.items():
        dossier = tmp_path / nom.replace(" ", "_").replace("È", "E").replace("è", "e")
        dossier.mkdir()
        recus = params.pop("recus")
        assert V.verifier_shard(_morceau(dossier, recus, **params))[0] == V.METADATA_INVALID, nom


def test_une_empreinte_differente_reste_refusee_meme_avec_le_schema_de_reprise(tmp_path: Path) -> None:
    morceau = _morceau(tmp_path, [1_000, 2_000], compte=1, premier=2_000, dernier=2_000)
    manifeste = morceau.with_name(morceau.name + ".manifest.json")
    meta = json.loads(manifeste.read_text(encoding="utf-8"))
    manifeste.write_text(json.dumps({**meta, "sha256": "0" * 64}), encoding="utf-8")
    assert V.verifier_shard(morceau)[0] == V.SHA_DIFFERENT
