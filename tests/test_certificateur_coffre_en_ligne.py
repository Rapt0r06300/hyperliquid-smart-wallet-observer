"""Le coffre vit sur GitHub (15/12/2026) : quand le Certificateur relit le coffre pour ne jamais redéposer une ligne
déjà certifiée, un fragment parti du disque revient d'abord depuis sa release. S'il ne peut pas revenir identique, le
Certificateur ne dépose RIEN pour cette source (avant : le fragment absent était sauté sans un mot -> doublons)."""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import sceller_coffre_local as S  # noqa: E402

from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402

LOT = "20261201T000000Z"
SHARD = f"runtime/coffre_certifie/local/shards/bbo/{LOT}__bbo_tape.jsonl.gz"
LIGNES = [{"coin": "BTC", "recv_wall_ts_ms": 1795000000000 + i, "bid": 1.0, "ask": 2.0} for i in range(3)]


def _gz(lignes: list[dict]) -> bytes:
    return gzip.compress("".join(json.dumps(x) + "\n" for x in lignes).encode(), mtime=0)


def _monter(root: Path, monkeypatch, *, abimer: bool = False) -> tuple[Path, Path]:
    contenu = _gz(LIGNES)
    sortie = io.BytesIO()
    with tarfile.open(fileobj=sortie, mode="w", format=tarfile.PAX_FORMAT) as tar:
        info = tarfile.TarInfo(SHARD)
        info.size = len(contenu)
        tar.addfile(info, io.BytesIO(contenu))
    tar_octets = sortie.getvalue()
    sha = hashlib.sha256(contenu).hexdigest()
    ligne = {"tag": "coffre-local-bbo", "piece": "bbo__2026-11-18__p1.tar",
             "sha256_piece": hashlib.sha256(tar_octets).hexdigest(), "taille_piece": len(tar_octets),
             "fichiers": [{"chemin": SHARD, "octets": len(contenu), "sha256": sha}]}
    (root / CEL.INDEX).parent.mkdir(parents=True, exist_ok=True)
    (root / CEL.INDEX).write_text(json.dumps(ligne) + "\n", encoding="utf-8")
    coffre = root / "runtime" / "coffre_certifie"
    (coffre / "local" / "shards" / "bbo").mkdir(parents=True, exist_ok=True)
    (coffre / "LOCAL_INDEX.json").write_text(json.dumps({"shards": [
        {"famille": "bbo", "shard": SHARD, "sha256": sha, "ts_min_ms": 1795000000000, "ts_max_ms": 1795000000002}]}),
        encoding="utf-8")
    servi = tar_octets[:-1] + b"X" if abimer else tar_octets
    monkeypatch.setattr(CEL, "telecharger_https", lambda tag, nom, chemin: Path(chemin).write_bytes(servi))
    source = root / "runtime" / "data" / "bbo_tape.jsonl"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("".join(json.dumps(x) + "\n" for x in LIGNES), encoding="utf-8")
    return coffre, source


def test_la_fenetre_relit_un_fragment_revenu_de_github(tmp_path, monkeypatch):
    coffre, source = _monter(tmp_path, monkeypatch)
    vus: set = set()
    assert S._precharger_identites_fenetre(coffre, source, "bbo", vus, set()) == 3
    assert (tmp_path / SHARD).is_file() and len(vus) == 3


def test_la_fenetre_ne_depose_rien_si_le_fragment_ne_revient_pas_identique(tmp_path, monkeypatch):
    coffre, source = _monter(tmp_path, monkeypatch, abimer=True)
    assert S._precharger_identites_fenetre(coffre, source, "bbo", set(), set()) is None
    assert not (tmp_path / SHARD).exists()


def test_le_lot_ayant_scelle_le_ruban_revient_de_github(tmp_path, monkeypatch):
    coffre, source = _monter(tmp_path, monkeypatch)
    vus: set = set()
    assert S._precharger_identites(coffre, [LOT], source, "bbo", vus) == 3 and vus


def test_le_lot_introuvable_en_ligne_identique_bloque_le_depot(tmp_path, monkeypatch):
    coffre, source = _monter(tmp_path, monkeypatch, abimer=True)
    assert S._precharger_identites(coffre, [LOT], source, "bbo", set()) is None


def test_tous_les_lots_du_ruban_reviennent_de_github(tmp_path, monkeypatch):
    coffre, source = _monter(tmp_path, monkeypatch)
    vus: set = set()
    assert S._precharger_identites_du_ruban(coffre, source, "bbo", vus, set()) == 3 and vus


def test_un_ruban_dont_un_lot_ne_revient_pas_reste_a_refaire(tmp_path, monkeypatch):
    coffre, source = _monter(tmp_path, monkeypatch, abimer=True)
    faits: set = set()
    assert S._precharger_identites_du_ruban(coffre, source, "bbo", set(), faits) is None
    assert faits == set()                     # le prochain essai relira, au lieu de croire le ruban déjà chargé
