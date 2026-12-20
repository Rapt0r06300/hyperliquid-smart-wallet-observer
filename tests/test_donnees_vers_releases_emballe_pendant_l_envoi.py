"""20/12/2026 : l'envoi emballait un paquet, PUIS l'envoyait, puis emballait le suivant. Pour les ~500 Go de la famille
« dossiers », emballer (lire, écrire le tar) et envoyer (16-19 Mo/s) s'additionnaient. Désormais le paquet suivant
s'emballe PENDANT l'envoi du précédent. Le choix de la release, l'envoi, la vérification et l'index restent faits un
paquet à la fois, dans l'ordre.

Chaque paquet a son propre dossier temporaire : deux groupes de « dossiers » peuvent donner le même nom de pièce
(``racine__2026-12.tar`` dans deux releases) ; l'un ne doit jamais écraser l'autre pendant son envoi."""
from __future__ import annotations

import hashlib
import importlib.util
import sys
import threading
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("dvr_emb", RACINE / "tools" / "donnees_vers_releases.py")
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_emb"] = DV
spec.loader.exec_module(DV)


class FauxGitHub:
    depot = DV.CEL.DEPOT_PRIVE

    def __init__(self):
        self.releases: dict[str, dict[str, dict]] = {}
        self.envois: list[tuple[str, str]] = []
        self.contenus: dict[tuple[str, str], bytes] = {}

    def pieces(self, tag):
        return self.releases.get(tag)

    def creer_release(self, tag, titre, notes):
        self.releases.setdefault(tag, {})

    def envoyer(self, tag, chemin: Path):
        b = chemin.read_bytes()
        self.releases[tag][chemin.name] = {"taille": len(b), "digest": "sha256:" + hashlib.sha256(b).hexdigest()}
        self.envois.append((tag, chemin.name))
        self.contenus[(tag, chemin.name)] = b


def _paquets(root: Path, specs: list[tuple[str, str, bytes]]) -> list:
    paquets = []
    for k, (tag, nom, contenu) in enumerate(specs):
        rel = f"runtime/reports/g{k}/f{k}.json"
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(contenu)
        paquets.append(DV.Paquet(tag=tag, nom=nom, fichiers=[rel], octets=len(contenu)))
    return paquets


def _emballage_attendu_pendant_l_envoi(monkeypatch, gh: FauxGitHub, piece_envoyee: str, rang_attendu: int) -> None:
    """L'envoi de ``piece_envoyee`` ne finit que si le ``rang_attendu``-ième emballage est FINI pendant cet envoi."""
    emballes = []
    fini = threading.Event()
    vrai_emb, vrai_env = DV.emballer, gh.envoyer

    def emb(root, paquet, sortie):
        r = vrai_emb(root, paquet, sortie)
        emballes.append(paquet.nom)
        if len(emballes) == rang_attendu:
            fini.set()
        return r

    def env(tag, chemin):
        if chemin.name == piece_envoyee and len(gh.envois) == 0 and not fini.wait(5):
            raise AssertionError(f"le paquet n° {rang_attendu} n'a pas été emballé pendant l'envoi de {piece_envoyee}")
        vrai_env(tag, chemin)

    monkeypatch.setattr(DV, "emballer", emb)
    gh.envoyer = env


def test_le_paquet_suivant_s_emballe_pendant_l_envoi_du_precedent(tmp_path, monkeypatch) -> None:
    paquets = _paquets(tmp_path, [("dossier-reports-2026-12", "a__2026-12.tar", b"A" * 40),
                                  ("dossier-reports-2026-12", "b__2026-12.tar", b"B" * 40),
                                  ("dossier-reports-2026-12", "c__2026-12.tar", b"C" * 40)])
    gh = FauxGitHub()
    _emballage_attendu_pendant_l_envoi(monkeypatch, gh, "a__2026-12.tar", 2)
    bilan = DV.mettre_en_ligne(gh, tmp_path, paquets, tmp_path / "tmp")
    assert not bilan["problemes"] and bilan["envoyes"] == 3
    assert [n for _, n in gh.envois] == ["a__2026-12.tar", "b__2026-12.tar", "c__2026-12.tar"], "l'ordre est gardé"
    assert not list((tmp_path / "tmp").iterdir())


def test_deux_pieces_du_meme_nom_dans_deux_releases_ne_s_ecrasent_jamais(tmp_path, monkeypatch) -> None:
    paquets = _paquets(tmp_path, [("dossier-reports-2026-12", "racine__2026-12.tar", b"R" * 40),
                                  ("dossier-history-2026-12", "racine__2026-12.tar", b"H" * 40)])
    gh = FauxGitHub()
    _emballage_attendu_pendant_l_envoi(monkeypatch, gh, "racine__2026-12.tar", 2)
    bilan = DV.mettre_en_ligne(gh, tmp_path, paquets, tmp_path / "tmp")
    assert not bilan["problemes"] and bilan["envoyes"] == 2
    lignes = [x for x in DV._lignes_index_en_flux(tmp_path, DV.INDEX_DOSSIERS)]
    assert {x["tag"]: x["fichiers"][0]["chemin"] for x in lignes} == {
        "dossier-reports-2026-12.prive": "runtime/reports/g0/f0.json",
        "dossier-history-2026-12.prive": "runtime/reports/g1/f1.json"}
    for x in lignes:                                         # chaque release a reçu SA pièce, empreinte de l'index
        assert gh.releases[x["tag"]]["racine__2026-12.tar"]["digest"] == "sha256:" + x["sha256_piece"]
    assert not list((tmp_path / "tmp").iterdir())


def test_un_refus_de_rythme_arrete_tout_et_le_paquet_emballe_d_avance_ne_part_pas(tmp_path) -> None:
    paquets = _paquets(tmp_path, [("dossier-reports-2026-12", f"{n}__2026-12.tar", n.encode() * 40) for n in "abcd"])
    gh = FauxGitHub()
    vrai_env = gh.envoyer

    def env(tag, chemin):
        if chemin.name == "b__2026-12.tar":
            raise RuntimeError("HTTP 403: You have exceeded a secondary rate limit")
        vrai_env(tag, chemin)

    gh.envoyer = env
    bilan = DV.mettre_en_ligne(gh, tmp_path, paquets, tmp_path / "tmp")
    assert bilan["arrete"] and [n for _, n in gh.envois] == ["a__2026-12.tar"]
    assert not list((tmp_path / "tmp").iterdir()), "le paquet emballé d'avance est retiré du dossier temporaire"


def test_une_panne_de_lecture_des_releases_remonte_comme_avant_sans_rien_laisser(tmp_path) -> None:
    paquets = _paquets(tmp_path, [("dossier-reports-2026-12", "a__2026-12.tar", b"A" * 40),
                                  ("dossier-history-2026-12", "b__2026-12.tar", b"B" * 40)])
    gh = FauxGitHub()
    vraies = gh.pieces

    def pieces(tag):
        if tag.startswith("dossier-history"):
            raise RuntimeError("HTTP 502: GitHub indisponible")
        return vraies(tag)

    gh.pieces = pieces
    with pytest.raises(RuntimeError, match="502"):
        DV.mettre_en_ligne(gh, tmp_path, paquets, tmp_path / "tmp")
    assert not list((tmp_path / "tmp").iterdir())


def test_un_paquet_qui_ne_s_emballe_pas_n_empeche_pas_les_suivants(tmp_path) -> None:
    paquets = _paquets(tmp_path, [("dossier-reports-2026-12", f"{n}__2026-12.tar", n.encode() * 40) for n in "abc"])
    (tmp_path / paquets[1].fichiers[0]).unlink()             # disparu entre la liste et l'emballage
    gh = FauxGitHub()
    bilan = DV.mettre_en_ligne(gh, tmp_path, paquets, tmp_path / "tmp")
    assert [n for _, n in gh.envois] == ["a__2026-12.tar", "c__2026-12.tar"]
    assert [p["piece"] for p in bilan["problemes"]] == ["dossier-reports-2026-12/b__2026-12.tar"]
    assert not list((tmp_path / "tmp").iterdir())
