"""Tâche Q : ``coffre_en_ligne.chemins_inscrits`` rend EXACTEMENT ``sorted(lire_index(...))`` (mêmes erreurs), et
``porte_ticks`` répond comme avant en ne relisant plus tout l'index.

Code testé : celui du projet. Référence : la sauvegarde du code d'avant Q (runtime/sauvegardes_grokbot/U_20261216_045347). Données synthétiques.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import random
from pathlib import Path

import pytest

ICI = Path(__file__).resolve().parent
PROJET = ICI.parent
SAUVEGARDE = PROJET / "runtime" / "sauvegardes_grokbot" / "U_20261216_045347"   # code d'avant la tache Q


def _charger(nom: str, chemin: Path):
    spec = importlib.util.spec_from_file_location(nom, chemin)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


C = _charger("coffre_q_cible", PROJET / "src/hl_observer/datasets/coffre_en_ligne.py")
A = _charger("coffre_q_ancien", SAUVEGARDE / "coffre_en_ligne.py")
PT = _charger("porte_q_cible", PROJET / "src/hl_observer/datasets/porte_ticks.py")
PA = _charger("porte_q_ancien", SAUVEGARDE / "porte_ticks.py")
INDEX_T = C.INDEX_TICKS


@pytest.fixture(autouse=True)
def _cache_vide():
    for m in (C, A):
        m._PLACES.clear()
    yield
    for m in (C, A):
        m._PLACES.clear()


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _piece(tag, nom, chemins):
    fichiers = [{"chemin": c, "sha256": _sha(c.encode()), "octets": len(c)} for c in chemins]
    return {"tag": tag, "piece": nom, "sha256_piece": "0" * 64, "taille_piece": 1, "fichiers": fichiers}


def _ecrire(racine: Path, lignes=(), *, fin="\n", brut: bytes | None = None) -> Path:
    cible = racine / INDEX_T
    cible.parent.mkdir(parents=True, exist_ok=True)
    if brut is None:
        brut = "".join((x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)) + fin for x in lignes).encode()
    cible.write_bytes(brut)
    return cible


def _vieillir(racine: Path) -> None:
    vieux = os.stat(racine / INDEX_T).st_mtime_ns - 10 * 10**9
    os.utime(racine / INDEX_T, ns=(vieux, vieux))


def _aleatoire(graine: int, n=50) -> list:
    """Ticks et autres dossiers, réinscriptions, doublons, lignes vides, chemins en \\ et en ./ ."""
    h = random.Random(graine)
    lignes, tous = [], []
    for p in range(n):
        fam = h.choice(["trades", "book", "bbo"])
        base = h.choice(["runtime/data/market_ticks", "runtime/data/market_ticks", "./runtime/data/market_ticks",
                         "runtime\\data\\market_ticks", "runtime/data/autre", "runtime/data/market_ticks_bis"])
        chemins = [f"{base}/{fam}/2026-12-0{h.randint(1, 5)}/f{p}-{j}.{h.choice(['gz', 'csv', 'json'])}"
                   for j in range(h.randint(0, 9))]
        if tous and h.random() < 0.3:
            chemins += h.sample(tous, min(3, len(tous)))
        if chemins and h.random() < 0.2:
            chemins.append(chemins[0])
        tous += chemins
        lignes.append(_piece(f"ticks-locaux-{fam}", f"p{p:03d}.tar", chemins))
        if h.random() < 0.1:
            lignes.append("  ")
    return lignes


def _resultat(appel):
    try:
        return ("ok", appel())
    except Exception as e:  # noqa: BLE001
        return ("erreur", type(e).__name__, str(e))


# ------------------------------------------------------------------- la fonction publique : même liste, mêmes erreurs

@pytest.mark.parametrize("graine", range(10))
@pytest.mark.parametrize("fin", ["\n", "\r\n"])
@pytest.mark.parametrize("vieux", [False, True])
def test_chemins_inscrits_egale_lire_index_trie(tmp_path, graine, fin, vieux):
    _ecrire(tmp_path, _aleatoire(graine), fin=fin)
    if vieux:
        _vieillir(tmp_path)
    attendu = sorted(A.lire_index(tmp_path, INDEX_T))
    for _ in range(3):                                         # 1er appel : construction ; ensuite : cache
        assert C.chemins_inscrits(tmp_path, INDEX_T) == attendu
        assert C.chemins_inscrits(str(tmp_path), INDEX_T) == attendu


def test_index_par_defaut_et_absent(tmp_path):
    assert C.chemins_inscrits(tmp_path) == sorted(A.lire_index(tmp_path)) == []
    assert C.chemins_inscrits(tmp_path, INDEX_T) == []
    (tmp_path / C.INDEX).parent.mkdir(parents=True)
    (tmp_path / C.INDEX).write_text(json.dumps(_piece("coffre-x", "a.tar", ["b", "a"])) + "\n", encoding="utf-8")
    assert C.chemins_inscrits(tmp_path) == ["a", "b"]


def test_index_dossier_ou_vide(tmp_path):
    (tmp_path / INDEX_T).mkdir(parents=True)
    assert C.chemins_inscrits(tmp_path, INDEX_T) == sorted(A.lire_index(tmp_path, INDEX_T)) == []
    r = tmp_path / "vide"
    _ecrire(r, brut=b"")
    assert C.chemins_inscrits(r, INDEX_T) == []


@pytest.mark.parametrize("cassure", [
    '{"tag": "t", "piece": "p"}',
    '{"tag": "t", "piece": "p", "sha256_piece": "0", "fichiers": "x"}',
    '{"tag": "t", "piece": "p", "sha256_piece": "0", "fichiers": [{"chemin": "a"}]}',
    '{"tag": "t", "piece": "p", "sha256_piece": "0", "fichiers": [{"chemin": "a", "sha256": "0", "octets": 1}]}',
    '{"tag": "t", "piece": "p", "sha256_piece": "0", "taille_piece": 1, "fichiers": [{"chemin": 7, "sha256": "0", "octets": 1}]}',
    "pas du json",
    "[1, 2]",
])
def test_index_invalide_meme_erreur(tmp_path, cassure):
    _ecrire(tmp_path, [_piece("ticks-locaux-x", "a.tar", ["z"]), cassure])
    _vieillir(tmp_path)
    attendu = _resultat(lambda: sorted(A.lire_index(tmp_path, INDEX_T)))
    assert _resultat(lambda: C.chemins_inscrits(tmp_path, INDEX_T)) == attendu


@pytest.mark.parametrize("brut", [
    b"\xef\xbb\xbf" + json.dumps(_piece("t", "a.tar", ["a"])).encode() + b"\n",          # BOM
    json.dumps(_piece("t", "a.tar", ["a\u2028b", "c"]), ensure_ascii=False).encode() + b"\n",
    json.dumps(_piece("t", "a.tar", ["a"])).encode() + b"\r" + json.dumps(_piece("t", "b.tar", ["b"])).encode() + b"\n",
    json.dumps(_piece("t", "a.tar", ["a"])).encode() + b"\x0c\n",
    b"\xff\xfe pas de l'utf-8\n",
])
def test_cas_douteux_meme_reponse(tmp_path, brut):
    _ecrire(tmp_path, brut=brut)
    _vieillir(tmp_path)
    attendu = _resultat(lambda: sorted(A.lire_index(tmp_path, INDEX_T)))
    assert _resultat(lambda: C.chemins_inscrits(tmp_path, INDEX_T)) == attendu


def test_index_reecrit_entre_deux_appels(tmp_path):
    _ecrire(tmp_path, [_piece("t", "a.tar", ["a", "b"])])
    _vieillir(tmp_path)
    assert C.chemins_inscrits(tmp_path, INDEX_T) == ["a", "b"]
    _ecrire(tmp_path, [_piece("t", "a.tar", ["a", "b"]), _piece("t", "c.tar", ["c"])])
    _vieillir(tmp_path)
    assert C.chemins_inscrits(tmp_path, INDEX_T) == sorted(A.lire_index(tmp_path, INDEX_T)) == ["a", "b", "c"]


def test_liste_rendue_neuve(tmp_path):
    _ecrire(tmp_path, [_piece("t", "a.tar", ["a", "b"])])
    _vieillir(tmp_path)
    premiere = C.chemins_inscrits(tmp_path, INDEX_T)
    premiere.append("intrus")
    premiere.sort(reverse=True)
    assert C.chemins_inscrits(tmp_path, INDEX_T) == ["a", "b"]


def test_ne_relit_pas_l_index(tmp_path, monkeypatch):
    _ecrire(tmp_path, _aleatoire(4))
    _vieillir(tmp_path)
    attendu = sorted(A.lire_index(tmp_path, INDEX_T))
    C.chemins_inscrits(tmp_path, INDEX_T)
    appels = []
    vrai = C.lire_index
    monkeypatch.setattr(C, "lire_index", lambda *a, **k: appels.append(1) or vrai(*a, **k))
    for _ in range(3):
        assert C.chemins_inscrits(tmp_path, INDEX_T) == attendu
    assert appels == []


def test_partage_le_cache_de_k(tmp_path, monkeypatch):
    """Une seule construction pour inscrits_sous et chemins_inscrits (même index des places)."""
    _ecrire(tmp_path, _aleatoire(5))
    _vieillir(tmp_path)
    constructions = []
    vrai = C._batir_places
    monkeypatch.setattr(C, "_batir_places", lambda *a: constructions.append(1) or vrai(*a))
    C.inscrits_sous(tmp_path, "runtime/data/market_ticks/book", index=INDEX_T)
    C.chemins_inscrits(tmp_path, INDEX_T)
    assert constructions == [1]


# --------------------------------------------------------------------------------------- porte_ticks : mêmes réponses

def _cas_porte(tmp_path, graine):
    _ecrire(tmp_path, _aleatoire(graine))
    _vieillir(tmp_path)
    dossiers = ["runtime/data/market_ticks", "runtime/data/market_ticks/book", "runtime\\data\\market_ticks\\trades",
                "./runtime/data/market_ticks/bbo/", "runtime/data/autre", "runtime/data", "inconnu"]
    motifs = [("*",), ("*.gz",), ("*.csv", "f1*"), ("F*",), ()]
    return dossiers, motifs


@pytest.mark.parametrize("graine", range(6))
def test_ticks_inscrits_identique(tmp_path, graine):
    dossiers, motifs = _cas_porte(tmp_path, graine)
    for d in dossiers:
        for m in motifs:
            attendu = _resultat(lambda d=d, m=m: PA.ticks_inscrits(tmp_path, dossier=d, motifs=m, module=A))
            assert _resultat(lambda d=d, m=m: PT.ticks_inscrits(tmp_path, dossier=d, motifs=m, module=C)) == attendu, (d, m)
            assert _resultat(lambda d=d, m=m: PT.ticks_inscrits(tmp_path, dossier=d, motifs=m, module=C)) == attendu


@pytest.mark.parametrize("cassure", ["pas du json", '{"tag": "t"}'])
def test_ticks_inscrits_meme_refus(tmp_path, cassure):
    _ecrire(tmp_path, [_piece("t", "a.tar", ["runtime/data/market_ticks/a.gz"]), cassure])
    _vieillir(tmp_path)
    attendu = _resultat(lambda: PA.ticks_inscrits(tmp_path, module=A))
    assert attendu[0] == "erreur"
    assert _resultat(lambda: PT.ticks_inscrits(tmp_path, module=C)) == attendu


def test_ticks_sans_index_et_sans_module(tmp_path, monkeypatch):
    assert PT.ticks_inscrits(tmp_path, module=C) == PA.ticks_inscrits(tmp_path, module=A) == []
    _ecrire(tmp_path, [_piece("t", "a.tar", ["runtime/data/market_ticks/a.gz"])])
    monkeypatch.setattr(PT, "_module_en_ligne", lambda: None)
    monkeypatch.setattr(PA, "_module_en_ligne", lambda: None)
    a = _resultat(lambda: PA.ticks_inscrits(tmp_path))
    assert a[0] == "erreur" and _resultat(lambda: PT.ticks_inscrits(tmp_path)) == a


class _ModuleAncien:
    """Un coffre_en_ligne d'avant Q (sans chemins_inscrits) : la porte doit garder lire_index."""

    def __init__(self, vrai):
        self.INDEX_TICKS = vrai.INDEX_TICKS
        self.appels = []
        self._vrai = vrai

    def lire_index(self, racine, index):
        self.appels.append(str(index))
        return self._vrai.lire_index(racine, index)


@pytest.mark.parametrize("non_appelable", [False, True])
def test_porte_avec_un_coffre_sans_la_fonction(tmp_path, non_appelable):
    dossiers, _motifs = _cas_porte(tmp_path, 2)
    vieux = _ModuleAncien(A)
    if non_appelable:
        vieux.chemins_inscrits = "pas une fonction"
    for d in dossiers[:3]:
        assert PT.ticks_inscrits(tmp_path, dossier=d, module=vieux) == PA.ticks_inscrits(tmp_path, dossier=d, module=A)
    assert len(vieux.appels) == 3


def test_porte_ne_relit_plus_l_index(tmp_path, monkeypatch):
    dossiers, _ = _cas_porte(tmp_path, 1)
    attendu = [PA.ticks_inscrits(tmp_path, dossier=d, module=A) for d in dossiers]
    PT.ticks_inscrits(tmp_path, module=C)
    appels = []
    vrai = C.lire_index
    monkeypatch.setattr(C, "lire_index", lambda *a, **k: appels.append(1) or vrai(*a, **k))
    assert [PT.ticks_inscrits(tmp_path, dossier=d, module=C) for d in dossiers] == attendu
    assert appels == []


def test_ramener_ticks_meme_bilan(tmp_path, monkeypatch):
    """Tout est déjà là : même bilan, rien n'est demandé au coffre ; un absent : même refus."""
    lignes = _aleatoire(7)
    _ecrire(tmp_path, lignes)
    _vieillir(tmp_path)
    for rel in A.lire_index(tmp_path, INDEX_T):
        p = tmp_path / PA._normaliser(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    for d in ("runtime/data/market_ticks", "runtime/data/market_ticks/book"):
        assert PT.ramener_ticks(tmp_path, dossier=d, module=C) == PA.ramener_ticks(tmp_path, dossier=d, module=A)
    cible = min(PA.ticks_inscrits(tmp_path, module=A))
    (tmp_path / cible).unlink()
    for m in (A, C):
        monkeypatch.setattr(m, "assurer_presents", lambda racine, chemins, index=None: list(chemins))
    a = _resultat(lambda: PA.ramener_ticks(tmp_path, module=A))
    assert a[0] == "erreur" and _resultat(lambda: PT.ramener_ticks(tmp_path, module=C)) == a


def test_ramener_si_ticks_identique(tmp_path, monkeypatch):
    _ecrire(tmp_path, [_piece("t", "a.tar", ["runtime/data/market_ticks/a/1.gz", "runtime/data/market_ticks/a/2.gz"])])
    _vieillir(tmp_path)
    demandes = {"A": [], "C": []}
    monkeypatch.setattr(A, "assurer_presents", lambda racine, chemins, index=None: demandes["A"].append(list(chemins)) or [])
    monkeypatch.setattr(C, "assurer_presents", lambda racine, chemins, index=None: demandes["C"].append(list(chemins)) or [])
    for m, porte, _cle in ((A, PA, "A"), (C, PT, "C")):
        r = _resultat(lambda porte=porte, m=m: porte.ramener_si_ticks(tmp_path, ["runtime/data/market_ticks/a/2.gz", "ailleurs.gz"],
                                                       module=m))
        assert r[0] == "erreur"
    assert demandes["A"] == demandes["C"] == [["runtime/data/market_ticks/a/2.gz"]]
