"""D1 de l'audit D (Grok Bot, 15/12/2026) : ``etude_copiabilite.select_shards`` et le coffre parti sur GitHub.

Avant : un shard envoyé sur GitHub puis retiré du disque sortait en « fichier_absent » : l'étude mesurait MOINS, en le
disant seulement dans son diagnostic. Après : un shard inscrit en ligne revient d'abord, identique à son empreinte ; s'il
ne revient pas, ``CoffreIncomplet`` arrête l'étude. Un shard absent et jamais mis en ligne garde le comportement d'avant.
La chaîne est la vraie (tar d'``emballer``, index en ligne, ``coffre_en_ligne.ramener``) ; seul le HTTPS est une copie.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import etude_copiabilite as E  # noqa: E402

from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402
from hl_observer.datasets.flux_compresse import CoffreIncomplet  # noqa: E402

spec = importlib.util.spec_from_file_location("dvr_d1", RACINE / "tools" / "donnees_vers_releases.py")
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_d1"] = DV                     # une dataclass veut son module inscrit
spec.loader.exec_module(DV)

SHARDS = "runtime/coffre_certifie/local/shards"


def _coffre(tmp: Path) -> tuple[Path, list[str]]:
    racine = tmp / "depot"
    entrees, rels = [], []
    for famille, nom, octets in (("bbo", "a__bbo_tape.jsonl.zst", b"bbo-1\n"), ("bbo", "b__bbo_tape.jsonl.zst", b"bbo-2\n"),
                                 ("allmids", "c__allmids.jsonl.zst", b"mids\n")):
        rel = f"{SHARDS}/{famille}/{nom}"
        (racine / rel).parent.mkdir(parents=True, exist_ok=True)
        (racine / rel).write_bytes(octets)
        entrees.append({"famille": famille, "shard": rel, "sha256": hashlib.sha256(octets).hexdigest(),
                        "octets": len(octets)})
        rels.append(rel)
    (racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text(json.dumps({"shards": entrees}),
                                                                             encoding="utf-8")
    return racine, rels


def _en_ligne_puis_retires(racine: Path, nuage: Path, rels: list[str]) -> None:
    paquet = DV.Paquet("coffre-local-bbo", "bbo__x__p1.tar", rels, sum((racine / r).stat().st_size for r in rels))
    emballe = DV.emballer(racine, paquet, nuage / paquet.nom)
    (racine / CEL.INDEX).parent.mkdir(parents=True, exist_ok=True)
    (racine / CEL.INDEX).write_text(json.dumps({"tag": paquet.tag, "piece": paquet.nom, "sha256_piece": emballe["sha256"],
                                                "taille_piece": emballe["taille"], "fichiers": emballe["fichiers"]}) + "\n",
                                    encoding="utf-8")
    for r in rels:
        (racine / r).unlink()


def _choix(racine: Path) -> tuple[dict, list]:
    choisis, exclus = E.select_shards(racine, {"bbo": "", "allmids": ""})
    return {f: [x["shard"] for x in v] for f, v in choisis.items()}, exclus


def test_un_shard_parti_sur_github_revient_et_l_etude_choisit_les_memes_shards(tmp_path, monkeypatch):
    racine, rels = _coffre(tmp_path)
    avant = _choix(racine)
    assert avant[1] == [] and sum(len(v) for v in avant[0].values()) == 3
    _en_ligne_puis_retires(racine, tmp_path / "nuage", rels[:2])
    monkeypatch.setattr(CEL, "telecharger_https", lambda tag, nom, chemin: shutil.copyfile(tmp_path / "nuage" / nom, chemin))
    assert _choix(racine) == avant
    assert all((racine / r).is_file() for r in rels)


def test_un_shard_inscrit_en_ligne_qui_ne_revient_pas_arrete_l_etude(tmp_path, monkeypatch):
    racine, rels = _coffre(tmp_path)
    _en_ligne_puis_retires(racine, tmp_path / "nuage", rels[:2])

    def coupe(tag, nom, chemin):
        raise ConnectionError("GitHub injoignable (simulé)")

    monkeypatch.setattr(CEL, "telecharger_https", coupe)
    with pytest.raises(CoffreIncomplet):
        _choix(racine)


def test_un_shard_absent_jamais_mis_en_ligne_reste_dit_absent_comme_avant(tmp_path):
    racine, rels = _coffre(tmp_path)
    (racine / rels[2]).unlink()
    choisis, exclus = _choix(racine)
    assert exclus == [{"shard": rels[2], "reason": "fichier_absent"}] and choisis["allmids"] == []
