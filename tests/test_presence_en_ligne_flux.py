"""Tâche Q (17/12/2026) : ``VueEnLigne`` relisait TOUT l'index des ticks par ``lire_index`` (2,3 Go, 9,3 M chemins :
plus de 10 Go de mémoire). Elle lit maintenant un gros index EN FLUX dans une table compacte (empreintes de 16 octets),
avec EXACTEMENT les mêmes réponses de ``compte`` ; un petit index (au plus ``LECTURE_ENTIERE_MAX_OCTETS``) est relu
comme avant. Chaque cas compare les deux lectures sur le même module : l'ancienne voie est le code d'avant, inchangé.
"""
from __future__ import annotations

import importlib.util
import json
import os
import random
import sys
import tracemalloc
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
if not (RACINE / "src" / "hl_observer").is_dir():
    RACINE = Path(r"C:\Users\flo\Desktop\Projet invest")
sys.path.insert(0, str(RACINE / "src"))

from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402

MODULE = Path(os.environ.get("PEL_MODULE") or RACINE / "src" / "hl_observer" / "datasets" / "presence_en_ligne.py")
spec = importlib.util.spec_from_file_location("pel_flux", MODULE)
PEL = importlib.util.module_from_spec(spec)
sys.modules["pel_flux"] = PEL
spec.loader.exec_module(PEL)

T = "runtime/data/market_ticks/okx_public_ws/bbo/BTC/shards/ticks.{}.jsonl.gz"
C = "runtime/coffre_certifie/local/shards/fills/{}.jsonl.zst"


def _ligne(fichiers, *, tag="ticks-locaux-okx_public_ws", piece="bbo__2026-11-18__p1.tar", **plus) -> str:
    return json.dumps({"tag": tag, "piece": piece, "sha256_piece": "b" * 64, "taille_piece": 1, "fichiers": fichiers,
                       **plus}, ensure_ascii=False) + "\n"


def _ecrire(racine: Path, index, lignes, *, mode="w") -> None:
    p = racine / index
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, mode, encoding="utf-8", newline="") as f:
        f.writelines(lignes)


def _vues(racine: Path, monkeypatch):
    """(vue lue comme avant, vue lue en flux) sur les mêmes fichiers."""
    monkeypatch.setattr(PEL, "LECTURE_ENTIERE_MAX_OCTETS", 1 << 40)
    avant = PEL.VueEnLigne(racine)
    monkeypatch.setattr(PEL, "LECTURE_ENTIERE_MAX_OCTETS", 0)
    lire = CEL.lire_index

    def interdit(*a, **k):
        raise AssertionError("gros index relu en entier")
    monkeypatch.setattr(CEL, "lire_index", interdit)
    try:
        flux = PEL.VueEnLigne(racine)
    finally:
        monkeypatch.setattr(CEL, "lire_index", lire)
    return avant, flux


SHA = ["a" * 64, "A" * 64, "c" * 64, "C" * 64, "d" * 64, "", None, 7, "AbCdEf"]
OCTETS = [None, 0, 1, 3, 7, True, 3.0, "3", -1, 2 ** 70]


def _toutes_les_questions(racine: Path, chemins):
    for c in chemins:
        for forme in (c, racine / c if isinstance(c, str) else c, c.replace("/", "\\") if isinstance(c, str) else c):
            for s in SHA:
                for o in OCTETS:
                    yield forme, s, o


def _memes_reponses(racine, avant, flux, chemins) -> int:
    n = 0
    for forme, s, o in _toutes_les_questions(racine, chemins):
        assert avant.compte(forme, sha256=s, octets=o) == flux.compte(forme, sha256=s, octets=o), (forme, s, o)
        n += avant.compte(forme, sha256=s, octets=o)
    assert (avant.active, avant.raison) == (flux.active, flux.raison)
    assert avant.champs_raison() == flux.champs_raison()
    return n


def test_le_module_annonce_la_lecture_en_flux():
    assert PEL.LECTURE_EN_FLUX is True


def test_memes_reponses_reinscription_deux_index_et_valeurs_bizarres(tmp_path, monkeypatch):
    _ecrire(tmp_path, CEL.INDEX, [_ligne([{"chemin": C.format(1), "octets": 7, "sha256": "A" * 64},
                                          {"chemin": T.format(9), "octets": 9, "sha256": "d" * 64}],
                                         tag="coffre-local-fills", piece="fills__2026-11-18__p1.tar")])
    _ecrire(tmp_path, CEL.INDEX_TICKS, [
        _ligne([{"chemin": T.format(1), "octets": 3, "sha256": "c" * 64},
                {"chemin": T.format(2), "octets": True, "sha256": "a" * 64},
                {"chemin": T.format(3), "octets": "3", "sha256": 7},
                {"chemin": T.format(4), "octets": 2 ** 70, "sha256": None}]),
        "\n",
        _ligne([{"chemin": T.format(1), "octets": 7, "sha256": "A" * 64},        # réinscrit : la dernière gagne
                {"chemin": T.format(9), "octets": 3, "sha256": "c" * 64},        # les ticks gagnent sur le coffre
                {"chemin": "../dehors", "octets": 1, "sha256": "a" * 64},
                {"chemin": "/absolu", "octets": 1, "sha256": "a" * 64},
                {"chemin": T.format(5), "octets": 3.0, "sha256": "AbCdEf"},
                {"chemin": T.format("é€"), "octets": 1, "sha256": "a" * 64}], piece="bbo__2026-11-18__p2.tar"),
        _ligne([], piece="vide__p3.tar"),
    ])
    avant, flux = _vues(tmp_path, monkeypatch)
    chemins = [C.format(1), *(T.format(k) for k in (1, 2, 3, 4, 5, 9, "é€", 8)), "../dehors", "/absolu", 12, None,
               Path("/ailleurs/x")]
    assert _memes_reponses(tmp_path, avant, flux, chemins) > 0
    assert flux.compte(T.format(1), sha256="a" * 64, octets=7) and not flux.compte(T.format(1), sha256="c" * 64)
    assert flux.compte(T.format(9), sha256="C" * 64, octets=3) and not flux.compte(T.format(9), sha256="d" * 64)
    (tmp_path / T.format(1)).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / T.format(1)).write_bytes(b"x")
    assert _memes_reponses(tmp_path, avant, flux, [T.format(1)]) == 0       # sur le disque : jamais compté


def test_memes_reponses_sur_un_index_tire_au_hasard(tmp_path, monkeypatch):
    hasard = random.Random(17)
    lignes = []
    for k in range(60):
        fichiers = [{"chemin": T.format(hasard.randrange(150)), "octets": hasard.choice([1, 2, 3, True, "2"]),
                     "sha256": hasard.choice(["a" * 64, "A" * 64, "c" * 64, None])} for _ in range(hasard.randrange(6))]
        lignes.append(_ligne(fichiers, piece=f"bbo__2026-11-18__p{k}.tar"))
        if hasard.random() < 0.1:
            lignes.append("   \n")
    _ecrire(tmp_path, CEL.INDEX_TICKS, lignes)
    avant, flux = _vues(tmp_path, monkeypatch)
    n = 0
    for k in range(160):
        for s in ("a" * 64, "c" * 64, None):
            for o in (None, 1, 2, 3, True):
                r = avant.compte(T.format(k), sha256=s, octets=o)
                assert r == flux.compte(T.format(k), sha256=s, octets=o), (k, s, o)
                n += r
    assert n > 50


def test_crlf_et_index_general_seul(tmp_path, monkeypatch):
    _ecrire(tmp_path, CEL.INDEX, [_ligne([{"chemin": C.format(2), "octets": 7, "sha256": "C" * 64}]).replace("\n", "\r\n")])
    avant, flux = _vues(tmp_path, monkeypatch)
    assert _memes_reponses(tmp_path, avant, flux, [C.format(2)]) > 0


@pytest.mark.parametrize("mauvaise", [
    json.dumps({"tag": "x", "piece": "y"}) + "\n",                                          # entrée incomplète
    _ligne("pas une liste"),
    _ligne([{"chemin": T.format(1), "octets": 1}]),                                          # fichier incomplet
    _ligne([{"chemin": T.format(1), "octets": 1, "sha256": "a" * 64}], morceaux="pas une liste"),
    json.dumps({"tag": "x", "piece": "y", "sha256_piece": "b" * 64,                        # morceaux_de lève
                "fichiers": [{"chemin": T.format(1), "octets": 1, "sha256": "a" * 64}]}) + "\n",
    _ligne([{"chemin": [T.format(1)], "octets": 1, "sha256": "a" * 64}]),                     # chemin non hachable
    "{pas du json\n",
    "[1, 2]\n",
    _ligne([{"chemin": T.format(1), "octets": 1, "sha256": "a" * 64}])[:-2] + "\x0b" + "}\n",  # séparateur ambigu
    _ligne([{"chemin": T.format(1), "octets": 1, "sha256": "a" * 64}])[:-1],                  # dernière ligne coupée
])
def test_un_index_douteux_ne_compte_rien_dans_les_deux_lectures(tmp_path, monkeypatch, mauvaise):
    _ecrire(tmp_path, CEL.INDEX, [_ligne([{"chemin": C.format(1), "octets": 7, "sha256": "a" * 64}])])
    _ecrire(tmp_path, CEL.INDEX_TICKS, [_ligne([{"chemin": T.format(2), "octets": 1, "sha256": "a" * 64}]), mauvaise])
    avant, flux = _vues(tmp_path, monkeypatch)
    if avant.raison is None:            # « dernière ligne coupée » peut rester lisible : alors mêmes réponses
        _memes_reponses(tmp_path, avant, flux, [C.format(1), T.format(1), T.format(2)])
        return
    assert flux.raison and flux.raison.startswith("LECTURE_INDEX_EN_LIGNE_EN_ERREUR")
    if "\x0b" not in mauvaise:         # séparateur : l'ancienne lecture coupait la ligne (JSON), la nouvelle le dit
        assert flux.raison == avant.raison
    assert flux.active and not flux.compte(C.format(1), sha256="a" * 64, octets=7)    # rien, même le coffre
    assert not flux.compte(T.format(2), sha256="a" * 64, octets=1)


@pytest.mark.parametrize("ecrit", ["./" + T.format(1), T.format(1).replace("/", "\\")])
def test_chemin_non_normalise_dans_un_gros_index_rien_ne_compte(tmp_path, monkeypatch, ecrit):
    """« ./x » et « x » désignent le même fichier ; l'ordre de l'ancienne lecture entre eux n'est pas gardé en flux :
    au lieu de deviner, un gros index qui en contient ne compte rien (et le dit)."""
    _ecrire(tmp_path, CEL.INDEX_TICKS, [_ligne([{"chemin": ecrit, "octets": 1, "sha256": "a" * 64}])])
    avant, flux = _vues(tmp_path, monkeypatch)
    assert avant.compte(T.format(1), sha256="a" * 64, octets=1)
    assert flux.raison and flux.raison.startswith("LECTURE_INDEX_EN_LIGNE_EN_ERREUR")
    assert not flux.compte(T.format(1), sha256="a" * 64, octets=1)


def test_empreintes_de_chemin_qui_commencent_pareil(tmp_path, monkeypatch):
    """Deux chemins dont les 8 premiers octets d'empreinte sont égaux (forcé ici) restent distincts."""
    vraie = PEL._empreinte_octets
    monkeypatch.setattr(PEL, "_empreinte_octets", lambda texte: (5).to_bytes(8, "little") + vraie(texte)[8:])
    _ecrire(tmp_path, CEL.INDEX_TICKS, [_ligne([{"chemin": T.format(k), "octets": k, "sha256": "a" * 64}
                                                for k in range(40)])])
    avant, flux = _vues(tmp_path, monkeypatch)
    assert _memes_reponses(tmp_path, avant, flux, [T.format(k) for k in (0, 1, 17, 39, 40)]) > 0
    assert all(flux.compte(T.format(k), sha256="a" * 64, octets=k) for k in range(40))


def test_une_empreinte_inscrite_non_texte_ne_compte_jamais(tmp_path, monkeypatch):
    """Même si l'empreinte demandée tombait sur la valeur rangée pour « pas un texte »."""
    vraie = PEL._empreinte_octets
    monkeypatch.setattr(PEL, "_empreinte_octets", lambda texte: bytes(16) if texte == "a" * 64 else vraie(texte))
    _ecrire(tmp_path, CEL.INDEX_TICKS, [_ligne([{"chemin": T.format(1), "octets": 1, "sha256": None},
                                                {"chemin": T.format(2), "octets": 1, "sha256": 12}])])
    avant, flux = _vues(tmp_path, monkeypatch)
    _memes_reponses(tmp_path, avant, flux, [T.format(1), T.format(2)])
    assert not flux.compte(T.format(1), sha256="a" * 64, octets=1)


def test_un_module_sans_lecture_en_flux_garde_l_ancienne_lecture(tmp_path, monkeypatch):
    _ecrire(tmp_path, CEL.INDEX_TICKS, [_ligne([{"chemin": T.format(1), "octets": 1, "sha256": "a" * 64}])])

    class Module:
        INDEX_TICKS = CEL.INDEX_TICKS
        lire_index = staticmethod(CEL.lire_index)
    monkeypatch.setattr(PEL, "LECTURE_ENTIERE_MAX_OCTETS", 0)
    vue = PEL.VueEnLigne(tmp_path, module=Module())
    assert vue.raison is None and vue.compte(T.format(1), sha256="a" * 64, octets=1)


def test_sans_index_toujours_inactive(tmp_path, monkeypatch):
    monkeypatch.setattr(PEL, "LECTURE_ENTIERE_MAX_OCTETS", 0)
    vue = PEL.VueEnLigne(tmp_path)
    assert not vue.active and not vue.compte(T.format(1), sha256="a" * 64) and vue.champs_raison() == {}


def test_memoire_bornee(tmp_path, monkeypatch):
    lignes = [_ligne([{"chemin": T.format(f"{k}-{j}"), "octets": j, "sha256": f"{k:032x}{j:032x}"} for j in range(400)],
                     piece=f"bbo__2026-11-18__p{k}.tar") for k in range(150)]
    _ecrire(tmp_path, CEL.INDEX_TICKS, lignes)
    pics = []
    for limite in (1 << 40, 0):
        monkeypatch.setattr(PEL, "LECTURE_ENTIERE_MAX_OCTETS", limite)
        tracemalloc.start()
        vue = PEL.VueEnLigne(tmp_path)
        pics.append(tracemalloc.get_traced_memory()[1])
        tracemalloc.stop()
        assert vue.compte(T.format("149-399"), sha256=f"{149:032x}{399:032x}", octets=399)
        del vue
    assert pics[1] * 4 < pics[0], pics
