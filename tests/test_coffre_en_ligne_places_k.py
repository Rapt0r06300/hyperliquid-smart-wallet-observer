"""Tâche K : l'index des places rend EXACTEMENT ce que rendait la lecture complète.

Tests de Grok Bot (archive K du 16/12/2026), branchés ici sur le VRAI module ``hl_observer.datasets.coffre_en_ligne`` ;
la référence est l'ancien code, figé dans ``tests/donnees_k/coffre_en_ligne_avant_k.py``. Données : synthétiques uniquement.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import random
import sys
import tarfile
import time
from pathlib import Path

import pytest

ICI = Path(__file__).resolve().parent
from hl_observer.datasets import coffre_en_ligne as C  # noqa: E402

_spec = importlib.util.spec_from_file_location("coffre_en_ligne_avant_k", ICI / "donnees_k" / "coffre_en_ligne_avant_k.py")
A = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(A)

I = C.INDEX_TICKS  # noqa: E741 (nom des tests de Grok)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _contenu(rel: str) -> bytes:
    return f"contenu synthétique de {rel}\n".encode()


@pytest.fixture(autouse=True)
def _cache_vide():
    if hasattr(C, "_PLACES"):
        C._PLACES.clear()
    yield
    if hasattr(C, "_PLACES"):
        C._PLACES.clear()


def _ecrire_index(racine: Path, lignes: list, *, fin="\n", brut: str | None = None) -> Path:
    cible = racine / I
    cible.parent.mkdir(parents=True, exist_ok=True)
    texte = brut if brut is not None else "".join(
        (x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)) + fin for x in lignes)
    cible.write_bytes(texte.encode("utf-8"))
    return cible


def _piece(tag, nom, chemins, *, morceaux=False, sha_faux=None):
    fichiers = [{"chemin": c, "sha256": sha_faux or _sha(_contenu(c)), "octets": len(_contenu(c))} for c in chemins]
    ligne = {"tag": tag, "piece": nom, "sha256_piece": "0" * 64, "taille_piece": 1, "fichiers": fichiers}
    if morceaux:
        ligne["morceaux"] = [{"nom": nom + ".001", "sha256": "1" * 64, "taille": 1}]
    return ligne


def _index_aleatoire(graine: int, n_pieces=60) -> list:
    """Pièces, réinscriptions (la dernière gagne), doublons dans une ligne, lignes vides de fichiers, morceaux."""
    hasard = random.Random(graine)
    lignes, tous = [], []
    for p in range(n_pieces):
        fam = hasard.choice(["trades", "book", "bbo"])
        jour = f"2026-12-{hasard.randint(1, 5):02d}"
        n = hasard.randint(0, 12)
        chemins = [f"data/ticks/{fam}/{jour}/C{hasard.randint(0, 3)}/f{p}-{j}.gz" for j in range(n)]
        if tous and hasard.random() < 0.3:
            chemins += hasard.sample(tous, min(3, len(tous)))     # réinscrit ailleurs
        if chemins and hasard.random() < 0.2:
            chemins.append(chemins[0])                             # doublon dans la ligne
        tous += chemins
        lignes.append(_piece(f"ticks-locaux-{fam}-{jour}", f"p{p:03d}.tar", chemins, morceaux=hasard.random() < 0.3))
        if hasard.random() < 0.1:
            lignes.append("   ")
    return lignes


# --------------------------------------------------------------------------------- équivalence : lecture des entrées

@pytest.mark.parametrize("graine", range(8))
@pytest.mark.parametrize("fin", ["\n", "\r\n"])
def test_entrees_identiques_a_la_lecture_complete(tmp_path, graine, fin):
    _ecrire_index(tmp_path, _index_aleatoire(graine), fin=fin)
    complet = A.lire_index(tmp_path, I)
    assert C.lire_index(tmp_path, I) == complet, "lire_index ne change pas"
    hasard = random.Random(graine)
    voulus = hasard.sample(sorted(complet), min(15, len(complet))) + ["data/ticks/inconnu.gz"]
    for freres in (True, False):
        vue = C._index_pour(tmp_path, I, voulus, freres=freres)
        for rel in voulus:
            assert vue.get(rel) == complet.get(rel)
        if freres:
            for rel in voulus:
                for f in (complet.get(rel) or {}).get("fichiers", []):
                    assert vue.get(f["chemin"]) == complet.get(f["chemin"])


@pytest.mark.parametrize("graine", range(8))
def test_inscrits_sous_identique(tmp_path, graine):
    _ecrire_index(tmp_path, _index_aleatoire(graine))
    dossiers = {rel.rsplit("/", 1)[0] for rel in A.lire_index(tmp_path, I)}
    dossiers |= {"data/ticks", "data/ticks/trades", "data", "", "/", "data\\ticks\\book\\2026-12-01\\C1", "inconnu"}
    for d in sorted(dossiers):
        for motif in ("*", "f1*", "*-0.gz", "?[0-9]*", "F1*"):
            assert C.inscrits_sous(tmp_path, d, motif, index=I) == A.inscrits_sous(tmp_path, d, motif, index=I), (d, motif)
            assert C.inscrits_sous(tmp_path, d, motif, index=I) == A.inscrits_sous(tmp_path, d, motif, index=I)


def test_index_absent_rien(tmp_path):
    assert C.inscrits_sous(tmp_path, "data", index=I) == A.inscrits_sous(tmp_path, "data", index=I) == []
    assert C.assurer_presents(tmp_path, ["data/x.gz"], index=I) == ["data/x.gz"]


# ------------------------------------------------------------------------------- équivalence : ramener de bout en bout

def _monter_coffre(racine: Path, depot: Path, pieces: dict[str, list[str]], *, abimer: str | None = None):
    """Construit de vraies pièces tar (synthétiques) dans ``depot`` et l'index qui les inscrit."""
    lignes = []
    for nom, chemins in pieces.items():
        tampon = io.BytesIO()
        with tarfile.open(fileobj=tampon, mode="w") as tar:
            for c in chemins:
                donnees = _contenu(c) if c != abimer else b"abime"
                info = tarfile.TarInfo(c)
                info.size, info.mtime = len(donnees), 1_700_000_000
                tar.addfile(info, io.BytesIO(donnees))
        octets = tampon.getvalue()
        (depot / nom).write_bytes(octets)
        ligne = _piece("ticks-locaux-x", nom, chemins)
        ligne["sha256_piece"], ligne["taille_piece"] = _sha(octets), len(octets)
        lignes.append(ligne)
    _ecrire_index(racine, lignes)


def _telecharger(depot: Path, journal: list):
    def telecharger(tag, nom, chemin):
        journal.append(nom)
        Path(chemin).write_bytes((depot / nom).read_bytes())
    return telecharger


def _ramener(module, racine, depot, voulus, **k):
    journal = []
    bilan = module.ramener(racine, voulus, telecharger=_telecharger(depot, journal), index=I, noter=False, **k)
    fichiers = sorted(str(p.relative_to(racine)).replace("\\", "/") for p in (racine / "data").rglob("*") if p.is_file())
    return bilan, journal, fichiers


@pytest.mark.parametrize("freres", [True, False])
def test_ramener_meme_bilan_memes_fichiers(tmp_path, freres):
    pieces = {"a.tar": [f"data/t/a/{i}.gz" for i in range(5)], "b.tar": [f"data/t/b/{i}.gz" for i in range(4)],
              "c.tar": ["data/t/c/0.gz", "data/t/c/../x.gz"], "d.tar": ["data/t/d/0.gz", "data/t/d/1.gz"]}
    sorties = []
    for nom, module in (("ancien", A), ("nouveau", C)):
        racine, depot = tmp_path / nom / "r", tmp_path / nom / "depot"
        depot.mkdir(parents=True)
        _monter_coffre(racine, depot, pieces, abimer="data/t/d/1.gz")
        (racine / "data/t/a").mkdir(parents=True)
        (racine / "data/t/a/1.gz").write_bytes(_contenu("data/t/a/1.gz"))    # déjà là
        sorties.append(_ramener(module, racine, depot,
                                ["data/t/a/0.gz", "data/t/a/1.gz", "data/t/b/2.gz", "data/t/c/0.gz", "data/t/d/0.gz",
                                 "data/inconnu.gz"], freres=freres))
    assert sorties[0] == sorties[1]
    assert sorties[1][0]["inconnus"] == ["data/inconnu.gz"]
    # sans les frères, d/1.gz (abîmé) n'est pas demandé : rien n'est refusé ; avec eux, il l'est
    assert bool(sorties[1][0]["refuses"]) is freres


def test_assurer_presents_identique(tmp_path):
    pieces = {"a.tar": [f"data/t/a/{i}.gz" for i in range(3)]}
    resultats = []
    for nom, module in (("ancien", A), ("nouveau", C)):
        racine, depot = tmp_path / nom / "r", tmp_path / nom / "depot"
        depot.mkdir(parents=True)
        _monter_coffre(racine, depot, pieces)
        module.telecharger_https = _telecharger(depot, [])          # aucun réseau
        try:
            encore = module.assurer_presents(racine, ["data/t/a/0.gz", "data/absent.gz"], index=I)
        finally:
            module.telecharger_https = A.telecharger_https if module is A else C.telecharger_https
        resultats.append((encore, sorted(p.name for p in (racine / "data/t/a").iterdir())))
    assert resultats[0] == resultats[1] == (["data/absent.gz"], ["0.gz", "1.gz", "2.gz"])


# ------------------------------------------------------------------------- repli : mêmes erreurs, mêmes réponses qu'avant

@pytest.mark.parametrize("cassure", [
    '{"tag": "t", "piece": "p"}',                                          # entrée incomplète
    '{"tag": "t", "piece": "p", "sha256_piece": "0", "fichiers": "x"}',    # fichiers invalides
    '{"tag": "t", "piece": "p", "sha256_piece": "0", "fichiers": [{"chemin": "a"}]}',
    '{"tag": "t", "piece": "p", "sha256_piece": "0", "fichiers": [{"chemin": "a", "sha256": "0", "octets": 1}]}',
    "pas du json",
    "[1, 2]",
])
def test_index_invalide_meme_refus_qu_avant(tmp_path, cassure):
    bonne = _piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"])
    _ecrire_index(tmp_path, [bonne, cassure])
    b_ancien = A.ramener(tmp_path, ["data/t/a/0.gz"], index=I, telecharger=lambda *a: None, noter=False)
    b_nouveau = C.ramener(tmp_path, ["data/t/a/0.gz"], index=I, telecharger=lambda *a: None, noter=False)
    assert b_nouveau == b_ancien and b_nouveau["refuses"] and b_nouveau["refuses"][0]["piece"] == str(I)
    with pytest.raises(Exception) as ea:
        A.inscrits_sous(tmp_path, "data/t/a", index=I)
    with pytest.raises(Exception) as en:
        C.inscrits_sous(tmp_path, "data/t/a", index=I)
    assert type(en.value) is type(ea.value) and str(en.value) == str(ea.value)


@pytest.mark.parametrize("entre_lignes", [True, False])
@pytest.mark.parametrize("separateur", ["\u2028", "\u2029", "\x85", "\x0c", "\r"])
def test_separateurs_que_splitlines_coupe_meme_reponse(tmp_path, separateur, entre_lignes):
    """``read_text().splitlines()`` coupe aussi sur ces caractères : la lecture par places repasse alors par l'ancien
    chemin et rend la même chose, erreur comprise."""
    a = json.dumps(_piece("ticks-locaux-x", "a.tar", [f"data/t/a/x{separateur}y.gz", "data/t/a/0.gz"]), ensure_ascii=False)
    b = json.dumps(_piece("ticks-locaux-x", "b.tar", ["data/t/a/1.gz"]))
    _ecrire_index(tmp_path, [], brut=a + "\n" + b + (separateur + b if entre_lignes else "") + "\n")
    for appel in (lambda m: m.inscrits_sous(tmp_path, "data/t/a", index=I),
                  lambda m: m.ramener(tmp_path, ["data/t/a/1.gz"], index=I, telecharger=lambda *x: None, noter=False,
                                      dossier_tmp=tmp_path / "tmp")):
        try:
            attendu = ("ok", appel(A))
        except Exception as e:  # noqa: BLE001
            attendu = ("erreur", type(e), str(e))
        try:
            obtenu = ("ok", appel(C))
        except Exception as e:  # noqa: BLE001
            obtenu = ("erreur", type(e), str(e))
        assert _sans_temporaire(obtenu) == _sans_temporaire(attendu)


def _sans_temporaire(reponse):
    """16/12/2026 14:5x : le NOM du fichier temporaire n'est pas la réponse. Depuis la correction de 13:34
    (``telecharger_piece_entiere`` : « morceau.partiel » dans un dossier jetable, au lieu de « b.tar.<pid> »), le
    message « No such file or directory » cite un autre chemin ; la pièce refusée et la raison restent comparées."""
    import re

    texte = json.dumps(reponse, default=str, ensure_ascii=False)
    return re.sub(r"No such file or directory: '[^']*'", "No such file or directory: <temporaire>", texte)


def test_bom_utf8_meme_reponse(tmp_path):
    ligne = json.dumps(_piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"]))
    (tmp_path / I).parent.mkdir(parents=True)
    (tmp_path / I).write_bytes(b"\xef\xbb\xbf" + ligne.encode() + b"\n")
    with pytest.raises(ValueError) as ea:
        A.inscrits_sous(tmp_path, "data/t/a", index=I)
    with pytest.raises(ValueError) as en:
        C.inscrits_sous(tmp_path, "data/t/a", index=I)
    assert str(en.value) == str(ea.value)


# ----------------------------------------------------------------------- ce qui change : on ne relit plus tout l'index

def test_inscrits_sous_ne_relit_pas_l_index_a_chaque_appel(tmp_path, monkeypatch):
    _ecrire_index(tmp_path, _index_aleatoire(3))
    _vieillir(tmp_path)
    attendu = A.inscrits_sous(tmp_path, "data/ticks/book/2026-12-02/C1", index=I)
    appels = []
    vrai = C.lire_index
    monkeypatch.setattr(C, "lire_index", lambda *a, **k: appels.append(1) or vrai(*a, **k))
    for _ in range(3):
        assert C.inscrits_sous(tmp_path, "data/ticks/book/2026-12-02/C1", index=I) == attendu
    assert appels == [], "aucune lecture complète"


def test_ramener_ne_relit_pas_tout_l_index(tmp_path, monkeypatch):
    depot = tmp_path / "depot"
    depot.mkdir()
    _monter_coffre(tmp_path, depot, {"a.tar": ["data/t/a/0.gz", "data/t/a/1.gz"]})
    monkeypatch.setattr(C, "lire_index", lambda *a, **k: (_ for _ in ()).throw(AssertionError("lecture complète")))
    bilan, _j, fichiers = _ramener(C, tmp_path, depot, ["data/t/a/0.gz"])
    assert bilan["rendus"] == ["data/t/a/0.gz", "data/t/a/1.gz"] and fichiers == ["data/t/a/0.gz", "data/t/a/1.gz"]


def test_l_index_des_places_suit_les_changements_du_fichier(tmp_path):
    """Ajout d'une ligne, réécriture par remplacement, réécriture sur place à taille égale : jamais une réponse périmée."""
    _ecrire_index(tmp_path, [_piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"])])
    _vieillir(tmp_path)
    assert C.inscrits_sous(tmp_path, "data/t/a", index=I) == ["data/t/a/0.gz"]
    assert len(C._PLACES) == 1
    with open(tmp_path / I, "a", encoding="utf-8") as h:
        h.write(json.dumps(_piece("ticks-locaux-x", "b.tar", ["data/t/a/1.gz"])) + "\n")
    assert C.inscrits_sous(tmp_path, "data/t/a", index=I) == ["data/t/a/0.gz", "data/t/a/1.gz"]
    neuf = tmp_path / "neuf.ndjson"
    neuf.write_text(json.dumps(_piece("ticks-locaux-x", "c.tar", ["data/t/a/7.gz"])) + "\n", encoding="utf-8")
    os.replace(neuf, tmp_path / I)
    _vieillir(tmp_path)
    assert C.inscrits_sous(tmp_path, "data/t/a", index=I) == ["data/t/a/7.gz"]
    if sys.platform == "win32":
        return                # Linux seulement : sous Windows, st_ctime est la date de création (voir LISEZMOI)
    st = os.stat(tmp_path / I)
    time.sleep(0.05)      # au-delà du grain de ctime (≈ 4 ms ici) ; en dessous, voir les limites du LISEZMOI
    texte = (tmp_path / I).read_text(encoding="utf-8").replace("7.gz", "8.gz")
    (tmp_path / I).write_text(texte, encoding="utf-8")
    os.utime(tmp_path / I, ns=(st.st_atime_ns, st.st_mtime_ns))         # même taille, même date de modification
    assert C.inscrits_sous(tmp_path, "data/t/a", index=I) == ["data/t/a/8.gz"], "ctime a changé"


def test_ligne_changee_entre_places_et_lecture_repli_complet(tmp_path, monkeypatch):
    """Si la ligne lue à sa place n'inscrit plus le chemin, on relit tout, comme avant."""
    _ecrire_index(tmp_path, [_piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"]),
                             _piece("ticks-locaux-x", "b.tar", ["data/t/b/0.gz"])])
    connu = C._places(tmp_path, I)
    faux = dict(connu[2])
    faux["data/t/b/0.gz"] = 0                                    # pointe vers la ligne de a.tar
    monkeypatch.setattr(C, "_places", lambda r, i: (connu[0], connu[1], faux, connu[3]))
    vue = C._index_pour(tmp_path, I, ["data/t/b/0.gz"], freres=True)
    assert vue["data/t/b/0.gz"] == A.lire_index(tmp_path, I)["data/t/b/0.gz"]


def test_fichier_modifie_pendant_la_construction_pas_de_cache(tmp_path, monkeypatch):
    _ecrire_index(tmp_path, [_piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"])])
    versions = iter([(1,), (2,)])
    monkeypatch.setattr(C, "_version", lambda chemin: next(versions))
    assert C._places(tmp_path, I) is None and C._PLACES == {}


def _vieillir(racine: Path) -> None:
    vieux = os.stat(racine / I).st_mtime_ns - 10 * 10**9
    os.utime(racine / I, ns=(vieux, vieux))


def test_trois_index_gardes_au_plus(tmp_path):
    """16/12/2026 : coffre, ticks et, depuis le dépôt privé, tiers : trois index gardés, pas un de plus."""
    assert C._PLACES_GARDEES == 3
    for k in range(C._PLACES_GARDEES + 1):
        r = tmp_path / str(k)
        _ecrire_index(r, [_piece("ticks-locaux-x", "a.tar", [f"data/t/a/{k}.gz"])])
        _vieillir(r)
        assert C.inscrits_sous(r, "data/t/a", index=I) == [f"data/t/a/{k}.gz"]
    assert len(C._PLACES) == C._PLACES_GARDEES and str((tmp_path / "0" / I).resolve()) not in C._PLACES


def test_un_index_modifie_a_l_instant_n_est_pas_garde(tmp_path, monkeypatch):
    """Comme git : un fichier modifié moins de ``_DELAI_SUR_NS`` avant la lecture n'est pas gardé (une réécriture sur
    place dans la même tranche d'horloge ne se verrait pas). Il est relu au prochain appel."""
    _ecrire_index(tmp_path, [_piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"])])
    assert C._places(tmp_path, I) is not None and C._PLACES == {}
    vieux = os.stat(tmp_path / I).st_mtime_ns - 10 * C._DELAI_SUR_NS
    os.utime(tmp_path / I, ns=(vieux, vieux))
    assert C._places(tmp_path, I) is not None and len(C._PLACES) == 1


def test_un_index_crlf_est_garde_comme_un_index_lf(tmp_path):
    _ecrire_index(tmp_path, _index_aleatoire(4), fin="\r\n")
    _vieillir(tmp_path)
    assert C.inscrits_sous(tmp_path, "data/t/a", index=I) == A.inscrits_sous(tmp_path, "data/t/a", index=I)
    assert len(C._PLACES) == 1, "un index CRLF profite aussi des places"


def test_chemin_non_texte_meme_reponse(tmp_path):
    ligne = _piece("ticks-locaux-x", "a.tar", ["data/t/a/0.gz"])
    ligne["fichiers"].append({"chemin": 5, "sha256": "0" * 64, "octets": 1})
    _ecrire_index(tmp_path, [ligne])
    for appel in (lambda m: m.inscrits_sous(tmp_path, "data/t/a", index=I),
                  lambda m: m.ramener(tmp_path, ["data/t/a/0.gz"], index=I, telecharger=lambda *x: None, noter=False,
                                      dossier_tmp=tmp_path / "tmp")):
        res = []
        for m in (A, C):
            try:
                res.append(("ok", appel(m)))
            except Exception as e:  # noqa: BLE001
                res.append(("erreur", type(e), str(e)))
        assert res[0] == res[1]
