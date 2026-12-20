"""Tâche AF (Grok, 16/12/2026 ; faite par Claude le 17/12/2026, Grok coupé faute de crédits) : la vérification
d'échantillon et le retrait lisent l'index EN FLUX. Avant, ils passaient par ``lire_index`` : tout l'index en mémoire
(EN_LIGNE_TICKS.ndjson : 2,3 Go, 9,3 M fichiers ; plus de 10 Go au pic). Mêmes pièces, mêmes fichiers dans le même
ordre, même empreinte, mêmes erreurs ; un index modifié pendant la lecture arrête tout (rien ne part)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
import tracemalloc
from collections.abc import Callable
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
if not (RACINE / "src" / "hl_observer").is_dir():          # copie de travail hors du dépôt
    RACINE = Path(r"C:\Users\flo\Desktop\Projet invest")
sys.path.insert(0, str(RACINE / "src"))
MODULE = Path(os.environ.get("AF_MODULE") or RACINE / "tools" / "donnees_vers_releases.py")
spec = importlib.util.spec_from_file_location("dvr_af", MODULE)
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_af"] = DV                     # une dataclass veut son module inscrit
spec.loader.exec_module(DV)
CEL = DV.CEL


# ----------------------------------------------------------------------------------------- la version d'avant, recopiée

def _pieces_avant(root: Path, index: Path) -> dict:
    pieces: dict = {}
    for rel, e in CEL.lire_index(root, index).items():
        p = pieces.setdefault((e["tag"], e["piece"]), {"sha256_piece": e["sha256_piece"], "morceaux": e["morceaux"],
                                                        "fichiers": []})
        p["fichiers"].append({"chemin": rel, "sha256": e["sha256"], "octets": e["octets"]})
    return pieces


def _empreinte_avant(pieces: dict) -> str:
    h = hashlib.sha256()
    for (tag, nom), piece in sorted(pieces.items()):
        contenu = [tag, nom, piece["sha256_piece"], piece["morceaux"],
                   sorted(piece["fichiers"], key=lambda f: f["chemin"])]
        h.update(json.dumps(contenu, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


# ------------------------------------------------------------------------------------------------------- les index

REL = Path("runtime") / "donnees_en_ligne" / "EN_LIGNE_TICKS.ndjson"


def _f(chemin: str, sha: str = "a", octets: int = 1) -> dict:
    return {"chemin": chemin, "sha256": sha * 64, "octets": octets}


def _l(tag: str, piece: str, fichiers: list[dict], *, sha_piece: str = "0", morceaux: list | None = None) -> dict:
    ligne = {"tag": tag, "piece": piece, "sha256_piece": sha_piece * 64, "taille_piece": 10, "fichiers": fichiers}
    if morceaux is not None:
        ligne["morceaux"] = morceaux
    return ligne


def _ecrire(root: Path, lignes: list, *, fin: str = "\n", brut_en_plus: str = "") -> Path:
    (root / REL).parent.mkdir(parents=True, exist_ok=True)
    with open(root / REL, "w", encoding="utf-8", newline="") as h:
        for x in lignes:
            h.write((x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)) + fin)
        h.write(brut_en_plus)
    return REL


M = "runtime/data/market_ticks/okx_public_ws/bbo/BTC/shards/"
CAS: dict[str, Callable[[], list]] = {
    "simple": lambda: [_l("ticks-locaux-a", "bbo__2026-12-01__p1.tar", [_f(M + "1"), _f(M + "2", "b")]),
                       _l("ticks-locaux-b", "bbo__2026-12-01__p1.tar", [_f(M + "3", "c")])],
    # A réinscrit plus loin dans une autre pièce (contenu changé) : la dernière inscription gagne, A garde sa place
    # (première apparition) dans l'ordre des fichiers de sa nouvelle pièce
    "reinscription": lambda: [_l("t", "x__2026-12-01__p1.tar", [_f("A"), _f("B", "b")]),
                              _l("t", "x__2026-12-02__p1.tar", [_f("C", "c")], sha_piece="1"),
                              _l("t", "x__2026-12-02__p2.tar", [_f("D", "d"), _f("A", "e", 7)], sha_piece="2")],
    # tous les fichiers d'une pièce réinscrits ailleurs : la pièce disparaît
    "piece_videe": lambda: [_l("t", "x__2026-12-01__p1.tar", [_f("A"), _f("B")]),
                            _l("t", "x__2026-12-01__p2.tar", [_f("B", "c"), _f("A", "d")], sha_piece="3")],
    # même (tag, pièce) inscrit deux fois avec des empreintes différentes : celle du fichier apparu en premier gagne
    # (W, resté sur la 1re ligne, est apparu le premier : sa ligne donne l'empreinte et les morceaux)
    "piece_en_double": lambda: [_l("t", "p.tar", [_f("W"), _f("Z"), _f("Y")], sha_piece="1"),
                                _l("u", "q.tar", [_f("Z", "z")], sha_piece="4"),
                                _l("t", "p.tar", [_f("X"), _f("Y", "y")], sha_piece="2",
                                   morceaux=[{"nom": "p.tar.001", "sha256": "5" * 64, "taille": 3},
                                             {"nom": "p.tar.002", "sha256": "6" * 64, "taille": 4}])],
    # (Y, apparu le premier, est réinscrit sur la 2e ligne : c'est elle qui donne l'empreinte et les morceaux)
    "piece_en_double_b": lambda: [_l("t", "p.tar", [_f("Y"), _f("W")], sha_piece="1"),
                                  _l("t", "p.tar", [_f("X"), _f("Y", "y")], sha_piece="2",
                                     morceaux=[{"nom": "p.tar.001", "sha256": "5" * 64, "taille": 3},
                                               {"nom": "p.tar.002", "sha256": "6" * 64, "taille": 4}])],
    "chemin_double_dans_une_ligne": lambda: [_l("t", "p.tar", [_f("A"), _f("B"), _f("A", "c", 9)]),
                                             _l("t", "q.tar", [_f("C")])],
    "ligne_sans_fichier_et_morceaux": lambda: [
        {"tag": "t", "piece": "vide.tar", "sha256_piece": "0" * 64, "fichiers": []},
        _l("t", "grosse.tar", [_f("G1"), _f("G2")], morceaux=[{"nom": "grosse.tar.001", "sha256": "1" * 64, "taille": 5},
                                                              {"nom": "grosse.tar.002", "sha256": "2" * 64, "taille": 6}])],
    "unicode_et_lignes_vides": lambda: [_l("t", "é.tar", [_f("runtime/é/ü"), _f("runtime/\u00e9\u0301")]), "   ",
                                        _l("t", "f.tar", [_f("runtime/𝔘")])],
    "vide": lambda: [],
}


def _verifier_egal(root: Path, rel: Path, *, en_flux: bool = True) -> None:
    avant = _pieces_avant(root, rel)
    flux = DV._pieces_de_l_index(root, rel)
    assert isinstance(flux, DV._PiecesEnFlux) is en_flux
    assert sorted(flux) == sorted(avant)
    assert len(flux) == len(avant)
    for cle in sorted(avant):
        assert flux[cle] == avant[cle], cle                 # même empreinte de pièce, mêmes fichiers, même ordre
        assert flux.morceaux(cle) == avant[cle]["morceaux"]
    assert DV._empreinte_pieces(flux) == _empreinte_avant(avant)


@pytest.mark.parametrize("cas", sorted(CAS))
def test_memes_pieces_meme_ordre_meme_empreinte_qu_avant(tmp_path: Path, cas: str) -> None:
    _verifier_egal(tmp_path, _ecrire(tmp_path, CAS[cas]()))


@pytest.mark.parametrize("cas", ["reinscription", "piece_en_double"])
def test_fins_de_ligne_crlf(tmp_path: Path, cas: str) -> None:
    _verifier_egal(tmp_path, _ecrire(tmp_path, CAS[cas](), fin="\r\n"))


def test_index_absent_rien(tmp_path: Path) -> None:
    flux = DV._pieces_de_l_index(tmp_path, REL)
    assert list(flux) == [] and len(flux) == 0
    assert DV._empreinte_pieces(flux) == _empreinte_avant({})


@pytest.mark.parametrize("ligne, erreur", [
    ({"tag": "t", "piece": "p", "fichiers": []}, ValueError),                              # sha256_piece absent
    ({"tag": "t", "piece": "p", "sha256_piece": "0", "fichiers": {}}, ValueError),         # liste invalide
    (_l("t", "p", [{"chemin": "a", "sha256": "0"}]), ValueError),                          # octets absent
    ({"tag": "t", "piece": "p", "sha256_piece": "0", "fichiers": [_f("a")]}, KeyError),     # taille_piece absente
    ("{pas du json", json.JSONDecodeError),
])
def test_memes_erreurs_qu_avant(tmp_path: Path, ligne, erreur) -> None:
    rel = _ecrire(tmp_path, [_l("t", "ok.tar", [_f("o")]), ligne])
    with pytest.raises(erreur) as avant:
        _pieces_avant(tmp_path, rel)
    with pytest.raises(erreur) as flux:
        DV._pieces_de_l_index(tmp_path, rel)
    assert str(flux.value) == str(avant.value)


@pytest.mark.parametrize("ligne, erreur", [
    ({"tag": "t", "piece": "p", "fichiers": []}, ValueError),
    ({"tag": "t", "piece": "p", "sha256_piece": "0", "fichiers": {}}, ValueError),
    (_l("t", "p", [{"chemin": "a", "sha256": "0"}]), ValueError),
    ({"tag": "t", "piece": "p", "sha256_piece": "0", "fichiers": [_f("a")]}, KeyError),
    ("{pas du json", json.JSONDecodeError),
])
def test_gros_index_memes_erreurs_sans_lecture_entiere(tmp_path: Path, monkeypatch, ligne, erreur) -> None:
    rel = _ecrire(tmp_path, [_l("t", "ok.tar", [_f("o")]), ligne])
    with pytest.raises(erreur) as avant:
        _pieces_avant(tmp_path, rel)
    monkeypatch.setattr(DV, "LECTURE_ENTIERE_MAX_OCTETS", 0)
    monkeypatch.setattr(CEL, "lire_index", lambda *a, **k: pytest.fail("index relu en entier"))
    with pytest.raises(erreur) as flux:
        DV._pieces_de_l_index(tmp_path, rel)
    assert str(flux.value) == str(avant.value)


def test_separateur_ambigu_petit_index_relu_en_entier_comme_avant(tmp_path: Path) -> None:
    rel = _ecrire(tmp_path, [_l("t", "p.tar", [_f("a")])],
                  brut_en_plus=json.dumps(_l("t", "q.tar", [_f("b")])) + "\u2028" + json.dumps(_l("t", "r.tar", [_f("c")]))
                  + "\r" + json.dumps(_l("t", "s.tar", [_f("a", "d")])) + "\n")
    _verifier_egal(tmp_path, rel, en_flux=False)


def test_separateur_ambigu_gros_index_refuse_au_lieu_de_tout_lire(tmp_path: Path, monkeypatch) -> None:
    rel = _ecrire(tmp_path, [_l("t", "p.tar", [_f("a\u2028b")])])
    monkeypatch.setattr(DV, "LECTURE_ENTIERE_MAX_OCTETS", 10)
    monkeypatch.setattr(CEL, "lire_index", lambda *a, **k: pytest.fail("index relu en entier"))
    with pytest.raises(ValueError, match="séparateur"):
        DV._pieces_de_l_index(tmp_path, rel)


def test_index_modifie_apres_la_lecture_refuse(tmp_path: Path) -> None:
    rel = _ecrire(tmp_path, CAS["reinscription"]())
    flux = DV._pieces_de_l_index(tmp_path, rel)
    texte = (tmp_path / rel).read_bytes()
    (tmp_path / rel).write_bytes(texte.replace(b"b" * 64, b"9" * 64, 1))         # même longueur, autre contenu
    with pytest.raises(DV.IndexModifie):
        flux[("t", "x__2026-12-01__p1.tar")]


# ------------------------------------------------------------------- la vraie chaîne, sans jamais tout l'index en mémoire

class FauxGitHub:
    def __init__(self) -> None:
        self.releases: dict[str, dict[str, dict]] = {}
        self.stock: dict[tuple[str, str], bytes] = {}

    def pieces(self, tag):
        return self.releases.get(tag)

    def creer_release(self, tag, titre, notes):
        self.releases.setdefault(tag, {})

    def envoyer(self, tag, chemin: Path):
        b = chemin.read_bytes()
        self.stock[(tag, chemin.name)] = b
        self.releases[tag][chemin.name] = {"taille": len(b), "digest": "sha256:" + hashlib.sha256(b).hexdigest()}

    def telecharger_piece(self, tag, nom, chemin: Path):
        chemin.write_bytes(self.stock[(tag, nom)])


def _ticks(root: Path, n: int = 3) -> list[Path]:
    morceaux = []
    for k in range(n):
        d = root / "runtime/data/market_ticks/okx_public_ws/bbo" / f"C{k}" / "shards"
        d.mkdir(parents=True, exist_ok=True)
        m = d / f"ticks.{1795000000000 + 86_400_000 * k}-{1795000001000 + 86_400_000 * k}.1.jsonl.gz"
        m.write_bytes(f"morceau {k}".encode() * 5)
        (d / (m.name + ".manifest.json")).write_text("{}", encoding="utf-8")
        for p in (m, d / (m.name + ".manifest.json")):
            os.utime(p, (1795000000, 1795000000))
        morceaux.append(m)
    return morceaux


def _interdire_la_lecture_entiere(monkeypatch) -> None:
    for nom in ("lire_index", "lignes_index"):
        monkeypatch.setattr(CEL, nom, lambda *a, _n=nom, **k: pytest.fail(f"{_n} : index relu en entier"))


def test_verification_et_retrait_des_ticks_sans_jamais_tout_lire(tmp_path: Path, monkeypatch) -> None:
    morceaux = _ticks(tmp_path)
    gh = FauxGitHub()
    DV.mettre_en_ligne(gh, tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    _interdire_la_lecture_entiere(monkeypatch)
    v = DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1, index=DV.INDEX_TICKS)
    assert v["ecarts"] == [] and v["verifiees"] == v["total_pieces"] == 3
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: False, index=DV.INDEX_TICKS,
                       dossier_tmp=tmp_path / "tmp")
    assert bilan["arrete"] is None and bilan["retires"] == 6
    assert not any(m.exists() for m in morceaux)


def test_l_empreinte_de_la_verification_ne_change_pas(tmp_path: Path) -> None:
    """Une vérification notée par l'ancienne lecture reste valable : même ``index_empreinte``."""
    _ticks(tmp_path)
    gh = FauxGitHub()
    DV.mettre_en_ligne(gh, tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    v = DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1, index=DV.INDEX_TICKS)
    assert v["ecarts"] == []
    assert DV.derniere_verification(tmp_path, DV.INDEX_TICKS)["index_empreinte"] == _empreinte_avant(
        _pieces_avant(tmp_path, DV.INDEX_TICKS))


def test_index_modifie_pendant_le_retrait_arrete_tout(tmp_path: Path, monkeypatch) -> None:
    morceaux = _ticks(tmp_path)
    gh = FauxGitHub()
    DV.mettre_en_ligne(gh, tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    DV.verifier_echantillon(gh, tmp_path, tmp_path / "tmp", part=1.0, graine=1, index=DV.INDEX_TICKS)
    vrai = DV._verifier_piece
    appels = []

    def verifier_puis_abimer(*a, **k):
        vrai(*a, **k)
        if not appels:                                    # après la 1re pièce : l'index change sous nos pieds
            brut = (tmp_path / DV.INDEX_TICKS).read_bytes()
            (tmp_path / DV.INDEX_TICKS).write_bytes(brut.replace(b'"octets": ', b'"octets":  ', 1)[:-1] + b"\n")
        appels.append(1)

    monkeypatch.setattr(DV, "_verifier_piece", verifier_puis_abimer)
    bilan = DV.retirer(gh, tmp_path, faire=True, garder=lambda source, groupe, jour: False, index=DV.INDEX_TICKS,
                       dossier_tmp=tmp_path / "tmp")
    assert bilan["arrete"] and "modifié" in bilan["arrete"]
    assert sum(m.exists() for m in morceaux) == 2                # seule la 1re pièce, vérifiée avant, est partie


def test_memoire_bornee(tmp_path: Path) -> None:
    """60 000 fichiers sur 30 lignes : la lecture en flux pèse au moins 3 fois moins que la lecture entière."""
    lignes = [_l("ticks-locaux-a", f"bbo__2026-12-{1 + k % 28:02d}__p{k}.tar",
                 [_f(f"runtime/data/market_ticks/a/bbo/C{k}/shards/ticks.{k:04d}{j:06d}-x.1.jsonl.gz", "c", j)
                  for j in range(2000)]) for k in range(30)]
    rel = _ecrire(tmp_path, lignes)
    del lignes

    def pic(lire) -> int:
        tracemalloc.start()
        try:
            pieces = lire()
            DV._empreinte_pieces(pieces)
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    avant = pic(lambda: _pieces_avant(tmp_path, rel))
    flux = pic(lambda: DV._pieces_de_l_index(tmp_path, rel))
    assert flux * 3 < avant, (flux, avant)


def test_les_morceaux_se_lisent_en_flux_ou_dans_une_simple_table():
    """17/12/2026 : une table ``(tag, pièce) -> pièce`` (l'ancien format, injecté par le test de Codex
    ``test_codex_coffre_telechargement_gh``) donne ses morceaux comme avant AF ; la lecture en flux, par sa méthode."""
    table = {("t", "p"): {"morceaux": [{"nom": "p.001"}, {"nom": "p.002"}]}}
    assert DV._morceaux_de_la_piece(table, ("t", "p")) == [{"nom": "p.001"}, {"nom": "p.002"}]

    class EnFlux:
        def morceaux(self, cle):
            return [cle]

        def __getitem__(self, cle):
            raise AssertionError("les fichiers de la pièce ne sont pas relus")

    assert DV._morceaux_de_la_piece(EnFlux(), ("t", "p")) == [("t", "p")]
