"""16/12/2026 (Claude, après la tâche M2bis de Grok) : le catalogue de la recherche (``cataloguer``) montre les ticks
partis sur GitHub, avec le VRAI ``coffre_en_ligne`` et un index au VRAI format (une ligne par pièce, ses fichiers
dedans). Les tests de Grok passent par un faux module à l'index simplifié : ceux-ci prouvent que le vrai marche aussi.
Rien n'est ramené : aucun réseau, aucun fichier écrit hors du catalogue."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import catalogue_archives_recherche as CAT  # noqa: E402

from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402

REL = "runtime/data/market_ticks/hyperliquid/trades/BTC/shards/ticks.1-2.3.jsonl.gz"
SHA = "c" * 64


def _ligne_vraie(fichiers: list[dict]) -> dict:
    return {"tag": "ticks-locaux-hyperliquid", "piece": "trades__2026-12-01__p1.tar", "sha256_piece": "d" * 64,
            "taille_piece": 4096, "fichiers": fichiers}


def _inscrire(root: Path, lignes: list[dict]) -> None:
    index = root / CEL.INDEX_TICKS
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("".join(json.dumps(x) + "\n" for x in lignes), encoding="utf-8")


def _tout(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*")}


@pytest.fixture(autouse=True)
def _jamais_de_reseau(monkeypatch):
    def interdit(*_a, **_k):
        raise AssertionError("le catalogue ne doit RIEN ramener")
    monkeypatch.setattr(CEL, "telecharger_https", interdit)
    monkeypatch.setattr(CEL, "ramener", interdit)


def test_un_tick_parti_sur_github_apparait_en_ligne_avec_la_taille_et_l_empreinte_de_l_index(tmp_path):
    (tmp_path / "runtime/data").mkdir(parents=True)
    _inscrire(tmp_path, [_ligne_vraie([{"chemin": REL, "octets": 1234, "sha256": SHA}])])
    rundir = tmp_path / "runtime/research_lab/run_1"
    avant = _tout(tmp_path)
    resume = CAT.cataloguer(tmp_path, rundir)
    cat = json.loads((rundir / "catalogue/DATA_CATALOG.json").read_text(encoding="utf-8"))
    en_ligne = [e for e in cat["sources"] if e.get("statut") == "EN_LIGNE"]
    assert [(Path(e["chemin"]).as_posix(), e["octets"], e["sha256"]) for e in en_ligne] == [(REL, 1234, SHA)]
    assert resume["en_ligne_ticks"]["ajoutes"] == 1 and resume["en_ligne_ticks"]["raison"] is None
    assert not (tmp_path / REL).exists()
    nouveaux = _tout(tmp_path) - avant
    assert all(n == "runtime/research_lab" or n.startswith("runtime/research_lab/run_1") for n in nouveaux), nouveaux


def test_un_tick_encore_sur_le_disque_n_est_pas_compte_deux_fois(tmp_path):
    (tmp_path / REL).parent.mkdir(parents=True)
    (tmp_path / REL).write_bytes(b"\x1f\x8b local")
    _inscrire(tmp_path, [_ligne_vraie([{"chemin": REL, "octets": 1234, "sha256": SHA}])])
    resume = CAT.cataloguer(tmp_path, tmp_path / "runtime/research_lab/run_1")
    assert resume["en_ligne_ticks"]["deja_sur_disque"] == 1
    assert resume["en_ligne_ticks"]["ajoutes"] == 0


def test_un_vrai_index_abime_n_ajoute_rien_et_dit_pourquoi(tmp_path):
    (tmp_path / "runtime/data").mkdir(parents=True)
    _inscrire(tmp_path, [{"tag": "ticks-locaux-hyperliquid", "piece": "p.tar"}])  # « fichiers » manquant
    rundir = tmp_path / "runtime/research_lab/run_1"
    resume = CAT.cataloguer(tmp_path, rundir)
    assert resume["en_ligne_ticks"]["ajoutes"] == 0
    assert resume["en_ligne_ticks"]["raison"].startswith("LECTURE_INDEX_EN_LIGNE_EN_ERREUR")
    cat = json.loads((rundir / "catalogue/DATA_CATALOG.json").read_text(encoding="utf-8"))
    assert not [e for e in cat["sources"] if e.get("statut") == "EN_LIGNE"]
