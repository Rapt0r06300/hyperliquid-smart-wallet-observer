"""Tâche M2bis : ticks en ligne inscrits dans DATA_CATALOG.json (statut EN_LIGNE), sans être ramenés.

Le module testé est choisi par la variable CAT_MODULE (chemin du fichier catalogue_archives_recherche.py) ;
par défaut ../nouveau/. CAT_ANCIEN désigne l'ancien fichier pour la preuve « sans index, sortie identique ».
Aucun réseau : faux coffre_en_ligne (lire_index lit le NDJSON local)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI))
import faux_coffre_en_ligne as FAUX  # noqa: E402

NOM_COFFRE = "hl_observer.datasets.coffre_en_ligne"


def _charger(chemin: str, nom: str):
    spec = importlib.util.spec_from_file_location(nom, chemin)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# Dans le dépôt (Claude, 16/12) : le module testé est tools/ ; l'ancien est la copie figée d'avant M2bis.
CAT = _charger(os.environ.get("CAT_MODULE", str(ICI.parent / "tools" / "catalogue_archives_recherche.py")), "cat_teste")
ANCIEN = _charger(os.environ.get("CAT_ANCIEN", str(ICI / "donnees_m2bis" / "catalogue_avant_m2bis.py")), "cat_ancien")
SHA_A = "a" * 64
SHA_B = "B" * 64


@pytest.fixture(autouse=True)
def coffre(monkeypatch):
    monkeypatch.setitem(sys.modules, NOM_COFFRE, FAUX)
    FAUX.APPELS.clear()


def _disque(root: Path) -> None:
    base = root / "runtime/data/market_ticks/hyperliquid/trades/shards"
    base.mkdir(parents=True)
    (base / "BTC__2026-12-01.jsonl.gz").write_bytes(b"\x1f\x8bpresent")
    (root / "runtime/data/x.jsonl").write_text('{"coin":"BTC","ts_ms":1}\n{"coin":"ETH","ts_ms":2}\n', encoding="utf-8")


def _index(root: Path, lignes: list[dict]) -> None:
    FAUX.inscrire(root, lignes, ticks=True)


def _lancer(mod, root: Path, rundir: Path, **kw):
    resume = mod.cataloguer(root, rundir, **kw)
    cat = json.loads((rundir / "catalogue/DATA_CATALOG.json").read_text(encoding="utf-8"))
    return resume, cat


def _fichiers(rundir: Path) -> dict[str, bytes]:
    return {n: (rundir / "catalogue" / n).read_bytes() for n in ("DATA_CATALOG.json", "DATA_CATALOG.csv", "DATA_QUALITY.md")}


T = "runtime/data/market_ticks/hyperliquid/trades/shards/"


def test_sans_index_sortie_identique_a_l_ancien(tmp_path):
    _disque(tmp_path)
    _lancer(ANCIEN, tmp_path, tmp_path / "sortie_ancien")
    _lancer(CAT, tmp_path, tmp_path / "sortie_nouveau")
    assert _fichiers(tmp_path / "sortie_ancien") == _fichiers(tmp_path / "sortie_nouveau")


def test_ticks_absents_inscrits_en_ligne_avec_taille_et_sha_de_l_index(tmp_path):
    _disque(tmp_path)
    _index(tmp_path, [{"chemin": T + "BTC__2026-11-20.jsonl.gz", "sha256": SHA_A, "octets": 123},
                      {"chemin": T + "BTC__2026-11-20.jsonl.gz.manifest.json", "sha256": SHA_B, "octets": 7}])
    resume, cat = _lancer(CAT, tmp_path, tmp_path / "sortie")
    en_ligne = {e["chemin"].replace("\\", "/"): e for e in cat["sources"] if e["statut"] == "EN_LIGNE"}
    assert en_ligne[T + "BTC__2026-11-20.jsonl.gz"] == {
        "chemin": str(Path(T + "BTC__2026-11-20.jsonl.gz")), "octets": 123, "sha256": SHA_A, "format": "gz",
        "statut": "EN_LIGNE", "vivant": False}
    assert en_ligne[T + "BTC__2026-11-20.jsonl.gz.manifest.json"]["sha256"] == SHA_B
    assert resume["par_statut"]["EN_LIGNE"] == 2
    assert resume["en_ligne_ticks"]["ajoutes"] == 2 and resume["en_ligne_ticks"]["octets_ajoutes"] == 130
    assert resume["n_sources"] == 4 and resume["octets_total"] == sum(e["octets"] for e in cat["sources"])


def test_rien_n_est_ramene_sur_le_disque(tmp_path):
    _disque(tmp_path)
    _index(tmp_path, [{"chemin": T + "ETH__2026-11-20.jsonl.gz", "sha256": SHA_A, "octets": 5}])
    avant = sorted(p.relative_to(tmp_path).as_posix() for p in (tmp_path / "runtime/data").rglob("*"))
    _lancer(CAT, tmp_path, tmp_path / "sortie")
    apres = sorted(p.relative_to(tmp_path).as_posix() for p in (tmp_path / "runtime/data").rglob("*"))
    assert avant == apres
    assert FAUX.APPELS == ["runtime/donnees_en_ligne/EN_LIGNE_TICKS.ndjson"]


def test_entrees_du_disque_identiques_a_l_ancien_avec_index(tmp_path):
    _disque(tmp_path)
    _index(tmp_path, [{"chemin": T + "ETH__2026-11-20.jsonl.gz", "sha256": SHA_A, "octets": 5}])
    _, ancien = _lancer(ANCIEN, tmp_path, tmp_path / "sortie_ancien")
    _, nouveau = _lancer(CAT, tmp_path, tmp_path / "sortie_nouveau")
    assert [e for e in nouveau["sources"] if e["statut"] != "EN_LIGNE"] == ancien["sources"]
    assert len(nouveau["sources"]) == len(ancien["sources"]) + 1


def test_present_sur_disque_jamais_ajoute_et_sha_du_disque_garde(tmp_path):
    _disque(tmp_path)
    _index(tmp_path, [{"chemin": T + "BTC__2026-12-01.jsonl.gz", "sha256": SHA_A, "octets": 999}])
    resume, cat = _lancer(CAT, tmp_path, tmp_path / "sortie")
    e = [s for s in cat["sources"] if s["chemin"].replace("\\", "/") == T + "BTC__2026-12-01.jsonl.gz"]
    assert len(e) == 1 and e[0]["statut"] != "EN_LIGNE" and e[0]["sha256"] != SHA_A and e[0]["octets"] != 999
    assert resume["en_ligne_ticks"]["deja_sur_disque"] == 1 and resume["en_ligne_ticks"]["ajoutes"] == 0


def test_present_mais_au_dela_de_la_borne_pas_ajoute(tmp_path):
    _disque(tmp_path)
    _index(tmp_path, [{"chemin": T + "BTC__2026-12-01.jsonl.gz", "sha256": SHA_A, "octets": 1}])
    resume, cat = _lancer(CAT, tmp_path, tmp_path / "sortie", max_fichiers=1)
    assert all(e["statut"] != "EN_LIGNE" for e in cat["sources"])
    assert resume["en_ligne_ticks"]["deja_sur_disque"] == 1


@pytest.mark.parametrize("chemin", [
    "autre/market_ticks/x.jsonl.gz",              # hors des dossiers catalogués
    T + "x.txt",                                   # extension non cataloguée
    "runtime/data/../../etc/x.jsonl.gz",           # remontée
    "/runtime/data/x.jsonl.gz",                    # absolu
    "C:/runtime/data/x.jsonl.gz",                  # lecteur Windows
    "runtime/data//x.jsonl.gz",                    # segment vide
])
def test_hors_perimetre_refuse(tmp_path, chemin):
    _disque(tmp_path)
    _index(tmp_path, [{"chemin": chemin, "sha256": SHA_A, "octets": 1}])
    resume, cat = _lancer(CAT, tmp_path, tmp_path / "sortie")
    assert all(e["statut"] != "EN_LIGNE" for e in cat["sources"])
    assert resume["en_ligne_ticks"]["hors_perimetre"] == 1


def test_chemin_windows_normalise_et_dans_le_rundir_refuse(tmp_path):
    _disque(tmp_path)
    rundir = tmp_path / "runtime/data/run"
    _index(tmp_path, [{"chemin": (T + "SOL__2026-11-20.jsonl.gz").replace("/", "\\"), "sha256": SHA_A, "octets": 3},
                      {"chemin": "runtime/data/run/catalogue/vieux.json", "sha256": SHA_A, "octets": 3}])
    resume, cat = _lancer(CAT, tmp_path, rundir)
    en_ligne = [e["chemin"].replace("\\", "/") for e in cat["sources"] if e["statut"] == "EN_LIGNE"]
    assert en_ligne == [T + "SOL__2026-11-20.jsonl.gz"]
    assert resume["en_ligne_ticks"]["hors_perimetre"] == 1


@pytest.mark.parametrize("fiche", [
    {"sha256": "abc", "octets": 1}, {"sha256": "g" * 64, "octets": 1}, {"sha256": None, "octets": 1},
    {"sha256": SHA_A, "octets": "1"}, {"sha256": SHA_A, "octets": True}, {"sha256": SHA_A, "octets": -1},
    {"sha256": SHA_A, "octets": 1.0},
])
def test_fiche_invalide_jamais_devinee(tmp_path, fiche):
    _disque(tmp_path)
    _index(tmp_path, [{"chemin": T + "ETH__2026-11-20.jsonl.gz", **fiche}])
    resume, cat = _lancer(CAT, tmp_path, tmp_path / "sortie")
    assert all(e["statut"] != "EN_LIGNE" for e in cat["sources"])
    assert resume["en_ligne_ticks"]["fiche_invalide"] == 1


@pytest.mark.parametrize("mode,raison", [("absent", "MODULE_COFFRE_EN_LIGNE_ABSENT"),
                                         ("casse", "LECTURE_INDEX_EN_LIGNE_EN_ERREUR")])
def test_coffre_indisponible_aucune_entree_et_raison_visible(tmp_path, monkeypatch, mode, raison):
    _disque(tmp_path)
    _index(tmp_path, [{"chemin": T + "ETH__2026-11-20.jsonl.gz", "sha256": SHA_A, "octets": 5}])
    monkeypatch.setitem(sys.modules, NOM_COFFRE, None if mode == "absent" else FAUX._Casse)
    resume, cat = _lancer(CAT, tmp_path, tmp_path / "sortie")
    assert all(e["statut"] != "EN_LIGNE" for e in cat["sources"])
    assert resume["en_ligne_ticks"]["raison"].startswith(raison)
    assert raison in (tmp_path / "sortie/catalogue/DATA_QUALITY.md").read_text(encoding="utf-8")


def test_rapport_qualite_et_csv(tmp_path):
    _disque(tmp_path)
    _index(tmp_path, [{"chemin": T + "ETH__2026-11-20.jsonl.gz", "sha256": SHA_A, "octets": 5}])
    _lancer(CAT, tmp_path, tmp_path / "sortie")
    md = (tmp_path / "sortie/catalogue/DATA_QUALITY.md").read_text(encoding="utf-8")
    assert "Ticks en ligne (non ramenés) : 1 ajouté(s) sur 1 inscrit(s)" in md
    assert "| EN_LIGNE |" in md
    csv = (tmp_path / "sortie/catalogue/DATA_CATALOG.csv").read_text(encoding="utf-8")
    assert ",EN_LIGNE,5," in csv and SHA_A in csv
