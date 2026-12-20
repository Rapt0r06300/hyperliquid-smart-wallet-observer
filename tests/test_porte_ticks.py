"""Porte des ticks : un lecteur de ticks ne lit jamais une liste amputée par la mise en ligne (audit D, P15-P18).

Grok Bot, tâche G (15/12/2026) ; appliquée par Claude le 15/12/2026. Le banc ancien/nouveau de Grok (34 tests en
processus séparés, avec un faux coffre en ligne) est passé sur le PC à 22:18 ; son 35e test ne vaut que sous Linux
(un « \\ » dans un nom de fichier). Ce test-ci passe par la VRAIE chaîne : le tar d'``emballer``, l'index, le retrait,
puis la porte, le vrai ``coffre_en_ligne.ramener`` et l'extraction. Seul le téléchargement HTTPS est remplacé par une
copie locale.
"""
from __future__ import annotations

import gzip
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))

from hl_observer.backtesting.lead_lag_source_alignment import discover_market_tick_windows  # noqa: E402
from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402
from hl_observer.datasets import source_discovery as SD  # noqa: E402
from hl_observer.datasets.porte_ticks import TicksIncomplets  # noqa: E402
from hl_observer.datasets.source_discovery import load_family_source_paths  # noqa: E402
from hl_observer.ops.market_truth_replay import iter_tick_records, load_ticks  # noqa: E402
from hl_observer.simulation.lead_lag_l2_history import discover_l2_sources  # noqa: E402

spec = importlib.util.spec_from_file_location("dvr_porte", RACINE / "tools" / "donnees_vers_releases.py")
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_porte"] = DV                     # une dataclass veut son module inscrit
spec.loader.exec_module(DV)

TICKS = "runtime/data/market_ticks"
FLUX = "hyperliquid_market_ticks"
T0, H = 1_700_000_000_000, 3_600_000


def _lignes(debut: int, n: int, instrument: str = "BTC") -> str:
    return "".join(json.dumps({"schema_version": "hypersmart.tick.v1", "instrument": instrument, "px": 100 + i,
                               "received_ts_ms": debut + i * 1000, "written_ts_ms": debut + i * 1000 + 5}) + "\n"
                   for i in range(n))


def _gz(chemin: Path, texte: str) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with gzip.GzipFile(chemin, "wb", mtime=0) as f:
        f.write(texte.encode())


def _depot(tmp: Path) -> Path:
    """Shards scellés, ancien rangement ``shards/``, partition imbriquée, fichier courant, manifeste des familles."""
    racine = tmp / "depot"
    d = racine / TICKS
    for k in range(4):
        _gz(d / f"{FLUX}.{T0 + k * H}-{T0 + (k + 1) * H - 1}.1.jsonl.gz", _lignes(T0 + k * H, 3))
    for k in range(4, 6):
        _gz(d / "shards" / f"{FLUX}.{T0 + k * H}-{T0 + (k + 1) * H - 1}.1.jsonl.gz", _lignes(T0 + k * H, 3, "ETH"))
    (d / "BTC" / "2026").mkdir(parents=True)
    (d / "BTC" / "2026" / "partition.jsonl").write_text(_lignes(T0 + 9 * H, 2, "SOL"), encoding="utf-8")
    (d / f"{FLUX}.current.jsonl").write_text(_lignes(T0 + 7 * H, 4), encoding="utf-8")
    os.utime(d / f"{FLUX}.current.jsonl", ns=(10**18, (T0 + 8 * H) * 10**6))
    rapports = racine / "runtime" / "reports" / "datasets"
    rapports.mkdir(parents=True)
    (rapports / "SELECTION_PROVENANCE.json").write_text("{}", encoding="utf-8")
    fichiers = _ticks(racine)
    groupes = {"market_ticks": {"files": [{"path": f, "bytes": (racine / f).stat().st_size} for f in fichiers]}}
    (rapports / "FAMILY_SOURCES.json").write_text(json.dumps({"groups": groupes}), encoding="utf-8")
    return racine


def _ticks(racine: Path) -> list[str]:
    return sorted(p.relative_to(racine).as_posix() for p in (racine / TICKS).rglob("*") if p.is_file())


def _lectures(racine: Path) -> dict:
    def rel(p) -> str:
        return Path(p).resolve().relative_to(racine.resolve()).as_posix()

    d = racine / TICKS
    return {"p15": (list(iter_tick_records(d)), load_ticks(d)[1]),
            "p16": [rel(p) for p in discover_l2_sources(racine)],
            "p17": [(rel(w.path), w.start_ms, w.end_ms) for w in discover_market_tick_windows(racine)],
            "p18": [rel(p) for p in load_family_source_paths(racine, "market_ticks")]}


def _mettre_en_ligne_puis_retirer(racine: Path, nuage: Path) -> list[str]:
    """Comme l'envoi : un tar reproductible, sa ligne dans l'index des ticks ; puis le retrait du disque."""
    fichiers = _ticks(racine)
    paquet = DV.Paquet("ticks-locaux-test", "test__p1.tar", fichiers, sum((racine / f).stat().st_size for f in fichiers))
    emballe = DV.emballer(racine, paquet, nuage / paquet.nom)
    index = racine / CEL.INDEX_TICKS
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(json.dumps({"tag": paquet.tag, "piece": paquet.nom, "sha256_piece": emballe["sha256"],
                                 "taille_piece": emballe["taille"], "fichiers": emballe["fichiers"]}) + "\n",
                     encoding="utf-8")
    for f in fichiers:
        (racine / f).unlink()
    return fichiers


def test_les_quatre_lecteurs_lisent_la_meme_chose_apres_retrait_des_ticks_mis_en_ligne(tmp_path, monkeypatch):
    racine, nuage = _depot(tmp_path), tmp_path / "nuage"
    avant = _lectures(racine)                                   # pas d'index : la porte ne fait rien
    fichiers = _mettre_en_ligne_puis_retirer(racine, nuage)
    assert _ticks(racine) == []
    monkeypatch.setattr(CEL, "telecharger_https", lambda tag, nom, chemin: shutil.copyfile(nuage / nom, chemin))
    assert _lectures(racine) == avant
    assert _ticks(racine) == fichiers


def test_un_tick_inscrit_en_ligne_qui_ne_revient_pas_fait_refuser_la_lecture(tmp_path, monkeypatch):
    racine = _depot(tmp_path)
    _mettre_en_ligne_puis_retirer(racine, tmp_path / "nuage")

    def coupe(tag, nom, chemin):
        raise ConnectionError("GitHub injoignable (simulé)")

    monkeypatch.setattr(CEL, "telecharger_https", coupe)
    for lecteur in (lambda: list(iter_tick_records(racine / TICKS)), lambda: discover_l2_sources(racine),
                    lambda: discover_market_tick_windows(racine),
                    lambda: load_family_source_paths(racine, "market_ticks")):
        with pytest.raises(TicksIncomplets):
            lecteur()


def test_manifeste_dataset_ne_peut_pas_omettre_un_tick_absent_de_l_index(tmp_path):
    racine = _depot(tmp_path)
    manifeste = racine / "runtime" / "reports" / "datasets" / "FAMILY_SOURCES.json"
    payload = json.loads(manifeste.read_text(encoding="utf-8"))
    present = payload["groups"]["market_ticks"]["files"][0]
    payload["groups"]["market_ticks"]["files"] = [
        present,
        {"path": f"{TICKS}/non-inscrit.jsonl.gz", "bytes": 8},
    ]
    manifeste.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(TicksIncomplets, match=r"absent\(s\) de l'index en ligne"):
        load_family_source_paths(racine, "market_ticks")


def test_manifeste_dataset_borne_le_rapatriement_au_lieu_de_telecharger_tous_les_ticks(tmp_path, monkeypatch):
    racine = _depot(tmp_path)
    appels = []
    monkeypatch.setattr(SD, "ramener_ticks", lambda *args, **kwargs: appels.append((args, kwargs)))

    chemins = load_family_source_paths(racine, "market_ticks")

    assert len(chemins) == len(_ticks(racine))
    assert appels == []


def test_groupe_vide_du_manifeste_dataset_ne_declenche_pas_de_redescouverte(tmp_path, monkeypatch):
    racine = _depot(tmp_path)
    manifeste = racine / "runtime" / "reports" / "datasets" / "FAMILY_SOURCES.json"
    payload = json.loads(manifeste.read_text(encoding="utf-8"))
    payload["groups"]["market_ticks"]["files"] = []
    manifeste.write_text(json.dumps(payload), encoding="utf-8")
    appels = []
    monkeypatch.setattr(SD, "ramener_ticks", lambda *args, **kwargs: appels.append((args, kwargs)))
    monkeypatch.setattr(SD, "discover_family_sources", lambda root: {"market_ticks": [racine / "hors-selection"]})

    assert load_family_source_paths(racine, "market_ticks") == []
    assert appels == []
