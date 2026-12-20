"""D4 de l'audit D (Grok Bot, 15/12/2026) : ``sz_decimals_certifies.lire`` et les ticks partis sur GitHub.

Avant : un lot de ``instrument_metadata`` (sous ``market_ticks``) envoyé sur GitHub puis retiré du disque était compté
« FICHIER_ILLISIBLE » et la table des précisions perdait ce marché. Après : la porte des ticks (tâche G) le ramène
d'abord, identique à son empreinte, sinon ``TicksIncomplets``. Un lot absent jamais mis en ligne reste refusé, comme avant.
"""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402
from hl_observer.datasets import sz_decimals_certifies as SZ  # noqa: E402
from hl_observer.datasets.porte_ticks import TicksIncomplets  # noqa: E402

spec = importlib.util.spec_from_file_location("dvr_d4", RACINE / "tools" / "donnees_vers_releases.py")
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_d4"] = DV                     # une dataclass veut son module inscrit
spec.loader.exec_module(DV)

LOTS = [f"runtime/data/market_ticks/hyperliquid_public_rest/instrument_metadata/{m}/shards/ticks.1-1.{k}.jsonl.gz"
        for k, m in enumerate(("AAVE", "BTC"))]


def _depot(tmp: Path) -> Path:
    racine = tmp / "depot"
    (racine / SZ.ETAT).parent.mkdir(parents=True, exist_ok=True)
    cnx = sqlite3.connect(racine / SZ.ETAT)
    cnx.execute("CREATE TABLE shards (chemin TEXT, sha256 TEXT, source TEXT, canal TEXT, present INT, statut TEXT)")
    for rel in LOTS:
        marche = Path(rel).parts[-3]
        (racine / rel).parent.mkdir(parents=True, exist_ok=True)
        ligne = {"channel": "instrument_metadata", "instrument": marche, "received_ts_ms": 1_795_000_000_000,
                 "raw_payload": json.dumps({"name": marche, "szDecimals": 3}), "parsed_summary": {"sz_decimals": 3}}
        (racine / rel).write_bytes(gzip.compress((json.dumps(ligne) + "\n").encode("utf-8"), mtime=0))
        cnx.execute("INSERT INTO shards VALUES (?, ?, 'hyperliquid_public_rest', 'instrument_metadata', 1, 'OK')",
                    (rel, hashlib.sha256((racine / rel).read_bytes()).hexdigest()))
    cnx.commit()
    cnx.close()
    return racine


def _en_ligne_puis_retires(racine: Path, nuage: Path) -> None:
    paquet = DV.Paquet("ticks-locaux-hyperliquid_public_rest", "instrument_metadata__x__p1.tar", LOTS,
                       sum((racine / r).stat().st_size for r in LOTS))
    emballe = DV.emballer(racine, paquet, nuage / paquet.nom)
    (racine / CEL.INDEX_TICKS).parent.mkdir(parents=True, exist_ok=True)
    (racine / CEL.INDEX_TICKS).write_text(json.dumps({"tag": paquet.tag, "piece": paquet.nom,
                                                      "sha256_piece": emballe["sha256"], "taille_piece": emballe["taille"],
                                                      "fichiers": emballe["fichiers"]}) + "\n", encoding="utf-8")
    for r in LOTS:
        (racine / r).unlink()


def test_un_lot_parti_sur_github_revient_et_la_lecture_ne_change_pas(tmp_path, monkeypatch):
    racine = _depot(tmp_path)
    avant = SZ.lire(racine)
    assert avant[1]["lots_lus"] == 2 and avant[1]["lots_refuses"] == {}
    _en_ligne_puis_retires(racine, tmp_path / "nuage")
    monkeypatch.setattr(CEL, "telecharger_https", lambda tag, nom, chemin: shutil.copyfile(tmp_path / "nuage" / nom, chemin))
    assert SZ.lire(racine) == avant


def test_un_lot_inscrit_en_ligne_qui_ne_revient_pas_fait_refuser_la_lecture(tmp_path, monkeypatch):
    racine = _depot(tmp_path)
    _en_ligne_puis_retires(racine, tmp_path / "nuage")

    def coupe(tag, nom, chemin):
        raise ConnectionError("GitHub injoignable (simulé)")

    monkeypatch.setattr(CEL, "telecharger_https", coupe)
    with pytest.raises(TicksIncomplets):
        SZ.lire(racine)


def test_un_lot_absent_jamais_mis_en_ligne_reste_refuse_comme_avant(tmp_path):
    racine = _depot(tmp_path)
    (racine / LOTS[1]).unlink()
    table, rapport = SZ.lire(racine)
    assert rapport["lots_refuses"] == {"FICHIER_ILLISIBLE": 1} and rapport["lots_lus"] == 1


# --- Tâche M de Grok Bot (audit E, 15/12/2026) : le Certificateur passe un lot retiré à present=0 -----------------------

def _certificateur_voit_les_retraits(racine: Path) -> None:
    """Ce que fait ``verifier_store_ticks`` après un retrait : le lot passe à present=0 (SOURCE_FILE_MISSING)."""
    cnx = sqlite3.connect(racine / SZ.ETAT)
    cnx.execute("UPDATE shards SET present=0")
    cnx.commit()
    cnx.close()


def test_m1_un_lot_retire_que_le_certificateur_dit_absent_revient_quand_meme(tmp_path, monkeypatch):
    """Avant M1 : la requête ne prenait que present=1 ; après le passage du Certificateur, le lot parti sur GitHub
    sortait de la table SANS alerte (le marché devenait « non mesurable »)."""
    racine = _depot(tmp_path)
    avant = SZ.lire(racine)
    _en_ligne_puis_retires(racine, tmp_path / "nuage")
    _certificateur_voit_les_retraits(racine)
    monkeypatch.setattr(CEL, "telecharger_https", lambda tag, nom, chemin: shutil.copyfile(tmp_path / "nuage" / nom, chemin))
    assert SZ.lire(racine) == avant


def test_m1_un_lot_dit_absent_et_jamais_mis_en_ligne_reste_hors_de_la_table_comme_avant(tmp_path):
    racine = _depot(tmp_path)
    (racine / LOTS[1]).unlink()
    cnx = sqlite3.connect(racine / SZ.ETAT)
    cnx.execute("UPDATE shards SET present=0 WHERE chemin=?", (LOTS[1],))
    cnx.commit()
    cnx.close()
    _table, rapport = SZ.lire(racine)
    assert rapport["lots_certifies"] == 1 and rapport["lots_lus"] == 1 and rapport["lots_refuses"] == {}


def test_m2_l_inventaire_du_labo_retrouve_les_ticks_partis_sur_github(tmp_path, monkeypatch):
    """Avant M2 : ``os.walk`` ne voyait plus un tick retiré ; il sortait des entrées du labo α sans alerte."""
    from hl_observer.ops.lab_inventaire import inventorier

    def vue(inv):
        return sorted((f["rel"], f["octets"], f["hash"], f["lisible"]) for f in inv["fichiers"])

    racine = _depot(tmp_path)
    avant = vue(inventorier(racine))
    assert len({rel for rel, *_ in avant}) == len(LOTS)
    _en_ligne_puis_retires(racine, tmp_path / "nuage")
    monkeypatch.setattr(CEL, "telecharger_https", lambda tag, nom, chemin: shutil.copyfile(tmp_path / "nuage" / nom, chemin))
    assert vue(inventorier(racine)) == avant


def test_m2_si_les_ticks_ne_reviennent_pas_l_inventaire_refuse(tmp_path, monkeypatch):
    from hl_observer.ops.lab_inventaire import inventorier

    racine = _depot(tmp_path)
    _en_ligne_puis_retires(racine, tmp_path / "nuage")

    def coupe(tag, nom, chemin):
        raise ConnectionError("GitHub injoignable (simulé)")

    monkeypatch.setattr(CEL, "telecharger_https", coupe)
    with pytest.raises(TicksIncomplets):
        inventorier(racine)
