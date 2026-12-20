"""Tâche M2ter : cataloguer_complet compte les ticks inscrits en ligne et absents du disque (statut EN_LIGNE) dans
sa SEULE comptabilité ; ``sources`` et ``source_plan`` (lus par COR.construire et l'empreinte du corpus) restent
identiques à avant.

Tests de Grok Bot (archive M2ter du 16/12/2026), branchés ici sur le VRAI tools/catalogue_archives_recherche.py ;
l'ancien (après M2bis, avant M2ter) est figé dans tests/donnees_m2ter/. Aucun réseau : faux coffre_en_ligne ; vrai
tools/lecteurs_recherche.py."""
from __future__ import annotations

import csv
import importlib.util
import json
import os
import sys
import threading
from pathlib import Path

import pytest

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI))
sys.path.insert(1, str(ICI.parent / "tools"))
import faux_coffre_en_ligne as FAUX  # noqa: E402
import lecteurs_recherche  # noqa: E402,F401  (cataloguer_complet l'importe par son nom)

NOM_COFFRE = "hl_observer.datasets.coffre_en_ligne"
SHA = "c" * 64
TICKS = "runtime/data/market_ticks/hyperliquid/trades/shards"


def _charger(chemin: str, nom: str):
    spec = importlib.util.spec_from_file_location(nom, chemin)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CAT = _charger(os.environ.get("CAT_MODULE", str(ICI.parent / "tools" / "catalogue_archives_recherche.py")), "cat_m2ter")
ANCIEN = _charger(os.environ.get("CAT_ANCIEN", str(ICI / "donnees_m2ter" / "catalogue_avant_m2ter.py")), "cat_m2ter_ancien")


@pytest.fixture(autouse=True)
def coffre(monkeypatch):
    monkeypatch.setitem(sys.modules, NOM_COFFRE, FAUX)
    FAUX.APPELS.clear()


def _disque(root: Path) -> None:
    base = root / TICKS
    base.mkdir(parents=True)
    (base / "BTC__2026-12-01.jsonl").write_text('{"coin":"BTC","ts_ms":1}\n', encoding="utf-8")
    (root / "runtime/data/x.jsonl").write_text('{"coin":"BTC","ts_ms":1}\n{"coin":"ETH","ts_ms":2}\n', encoding="utf-8")
    (root / "runtime/data/y.jsonl").write_text('{"coin":"SOL","ts_ms":3}\n', encoding="utf-8")


def _index(root: Path) -> None:
    FAUX.inscrire(root, [
        {"chemin": f"{TICKS}/BTC__2026-12-01.jsonl", "sha256": SHA, "octets": 25},       # déjà sur le disque
        {"chemin": f"{TICKS}/ETH__2026-12-01.jsonl.gz", "sha256": SHA, "octets": 1000},  # absent : EN_LIGNE
        {"chemin": f"{TICKS}/SOL__2026-12-02.jsonl.gz", "sha256": SHA, "octets": 500},   # absent : EN_LIGNE
        {"chemin": "runtime/data/continuous/z.jsonl.gz", "sha256": SHA, "octets": 7},    # anti auto-ingestion
        {"chemin": "ailleurs/hors.gz", "sha256": SHA, "octets": 9},                      # hors des dossiers
    ], ticks=True)


def _lancer(mod, root: Path, rundir: Path, **kw):
    sortie = mod.cataloguer_complet(root, rundir, **kw)
    with open(rundir / "results/data_source_accounting.csv", encoding="utf-8", newline="") as h:
        lignes = list(csv.DictReader(h))
    fichier = json.loads((rundir / "catalogue/DATA_CATALOG_COMPLET.json").read_text(encoding="utf-8"))
    return sortie, lignes, fichier


def _octets(rundir: Path) -> dict[str, bytes]:
    return {str(p.relative_to(rundir)): p.read_bytes() for p in sorted(rundir.rglob("*")) if p.is_file()}


def _deux(tmp_path: Path, *, index: bool, **kw):
    sorties = []
    for nom, mod in (("ancien", ANCIEN), ("nouveau", CAT)):
        root = tmp_path / nom / "root"
        _disque(root)
        if index:
            _index(root)
        rundir = root / "runtime/research_lab/run1"
        sorties.append((_lancer(mod, root, rundir, **kw), rundir))
    return sorties


# --------------------------------------------------------------------------------- ce qui ne change pas

def test_sans_index_tout_est_identique_octet_pour_octet(tmp_path):
    (a, rd_a), (n, rd_n) = _deux(tmp_path, index=False)
    assert n[0] == a[0]
    assert _octets(rd_n) == _octets(rd_a)


def test_sources_et_source_plan_identiques_meme_avec_index(tmp_path):
    (a, _), (n, _) = _deux(tmp_path, index=True)
    assert n[0]["sources"] == a[0]["sources"]
    assert n[0]["source_plan"] == a[0]["source_plan"]
    assert n[0]["n_sources"] == a[0]["n_sources"]
    assert n[2]["sources"] == a[2]["sources"]
    assert all(e.get("statut") != "EN_LIGNE" for e in n[0]["sources"])


def test_les_comptes_d_avant_ne_bougent_pas(tmp_path):
    (a, _), (n, _) = _deux(tmp_path, index=True)
    for cle, valeur in a[0]["accounting"].items():
        assert n[0]["accounting"][cle] == valeur, cle


# --------------------------------------------------------------------------------- ce qui change (rouge sur l'ancien)

def test_le_manque_se_voit_dans_la_comptabilite(tmp_path):
    (_, _), (n, _) = _deux(tmp_path, index=True)
    acc = n[0]["accounting"]
    assert acc["n_en_ligne"] == 2 and acc["octets_en_ligne"] == 1500
    bilan = acc["en_ligne_ticks"]
    assert bilan["inscrits"] == 5 and bilan["ajoutes"] == 2 and bilan["deja_sur_disque"] == 1
    assert bilan["hors_perimetre"] == 2 and bilan["raison"] is None


def test_lignes_en_ligne_dans_le_csv_et_le_catalogue_complet(tmp_path):
    (a, _), (n, _) = _deux(tmp_path, index=True)
    en_ligne = [ligne for ligne in n[1] if ligne["statut"] == "EN_LIGNE"]
    assert sorted(Path(ligne["chemin"]).name for ligne in en_ligne) == ["ETH__2026-12-01.jsonl.gz", "SOL__2026-12-02.jsonl.gz"]
    assert all(ligne["events"] == "0" and ligne["sha256_integral"] == "False" and ligne["vivant"] == "False" for ligne in en_ligne)
    assert n[1][:len(a[1])] == a[1]            # les lignes d'avant, en tête et dans le même ordre ; EN_LIGNE ensuite
    assert [e["statut"] for e in n[2]["en_ligne"]] == ["EN_LIGNE", "EN_LIGNE"]
    assert all(e["sha256"] == SHA and e["sha256_source"] == "index_en_ligne" for e in n[2]["en_ligne"])


def test_present_sur_le_disque_jamais_en_ligne(tmp_path):
    (_, _), (n, _) = _deux(tmp_path, index=True)
    assert not any("BTC__2026-12-01" in e["chemin"] for e in n[2]["en_ligne"])


def test_continuous_et_overnight_ecartes_comme_sur_le_disque(tmp_path):
    root = tmp_path / "root"
    _disque(root)
    FAUX.inscrire(root, [{"chemin": "runtime/data/x_overnight_1/a.jsonl.gz", "sha256": SHA, "octets": 3},
                         {"chemin": "runtime/data/continuous/b.jsonl.gz", "sha256": SHA, "octets": 4},
                         {"chemin": f"{TICKS}/ok.jsonl.gz", "sha256": SHA, "octets": 5}], ticks=True)
    s, _, f = _lancer(CAT, root, root / "runtime/research_lab/run1")
    assert [Path(e["chemin"]).name for e in f["en_ligne"]] == ["ok.jsonl.gz"]
    assert s["accounting"]["n_en_ligne"] == 1 and s["accounting"]["octets_en_ligne"] == 5
    assert s["accounting"]["en_ligne_ticks"]["hors_perimetre"] == 2


@pytest.mark.parametrize("mode,raison", [("absent", "MODULE_COFFRE_EN_LIGNE_ABSENT"),
                                         ("casse", "LECTURE_INDEX_EN_LIGNE_EN_ERREUR")])
def test_coffre_indisponible_raison_visible_et_sources_intactes(tmp_path, monkeypatch, mode, raison):
    (a, _), (_, _) = _deux(tmp_path / "ref", index=True)
    monkeypatch.setitem(sys.modules, NOM_COFFRE, None if mode == "absent" else FAUX._Casse)
    root = tmp_path / "root"
    _disque(root)
    _index(root)
    s, lignes, f = _lancer(CAT, root, root / "runtime/research_lab/run1")
    acc = s["accounting"]
    assert acc["n_en_ligne"] == 0 and acc["en_ligne_ticks"]["raison"].startswith(raison)
    assert f["en_ligne"] == [] and not any(ligne["statut"] == "EN_LIGNE" for ligne in lignes)
    assert [e["chemin"] for e in s["sources"]] == [e["chemin"] for e in a[0]["sources"]]


# --------------------------------------------------------------------------------- lots et arrêt

def test_lot_non_final_identique_a_avant_et_lot_final_compte(tmp_path):
    for offset, final in ((0, False), (2, True)):
        (a, rd_a), (n, rd_n) = _deux(tmp_path / str(offset), index=True, source_offset=offset, max_sources=2)
        assert n[0]["bootstrap_complete"] is final
        if not final:
            assert _octets(rd_n) == _octets(rd_a) and n[0] == a[0]
            assert FAUX.APPELS == [], "l'index n'est lu qu'au lot final"
        else:
            assert n[0]["accounting"]["n_en_ligne"] == 2
            assert n[0]["sources"] == a[0]["sources"]


def test_plan_fourni_par_source_paths_lot_final_compte(tmp_path):
    (a, _), (n, _) = _deux(tmp_path, index=True, source_paths=["runtime/data/x.jsonl"])
    assert n[0]["sources"] == a[0]["sources"] and n[0]["accounting"]["n_en_ligne"] == 2


def test_passage_arrete_rien_n_est_compte(tmp_path):
    arret = threading.Event()
    arret.set()
    (a, rd_a), (n, rd_n) = _deux(tmp_path, index=True, stop_event=arret)
    assert n[0] == a[0] and _octets(rd_n) == _octets(rd_a)
    assert FAUX.APPELS == []
