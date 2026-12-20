"""17/12/2026 13:49 : l'envoi lancé le 16/12 à 17:27 s'est ARRÊTÉ net sur ``FileNotFoundError`` dans
``paquets_des_ticks`` : un fichier de ``bybit_public_ws/bbo/AUSDT/shards`` listé par ``os.walk`` n'existait plus quand
sa taille a été lue (collecteurs rallumés EN DIRECT le 16/12 à 17:36 : ils renomment et tournent leurs fichiers sans
arrêt). Les places suivantes (bybit_public_ws, gate, hyperliquid, okx) ne sont pas parties.

Un fichier qui disparaît entre la liste et sa lecture n'est pas une donnée perdue : il a été renommé ou tourné par son
collecteur, et le prochain envoi le trouve sous son nouveau nom. Il est donc laissé de côté, sans arrêter l'envoi ;
rien n'est inventé, rien n'est retiré."""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))
MODULE = Path(os.environ.get("DISPARU_MODULE") or RACINE / "tools" / "donnees_vers_releases.py")  # copie : mutations
spec = importlib.util.spec_from_file_location("dvr_disparu", MODULE)
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_disparu"] = DV                     # une dataclass veut son module inscrit
spec.loader.exec_module(DV)

FANTOME = "ticks.1797511677413-1797511681101.1797511681200.jsonl.gz.tmp"


def _ticks(root: Path) -> Path:
    d = root / "runtime/data/market_ticks/bybit_public_ws/bbo/AUSDT/shards"
    d.mkdir(parents=True)
    m = d / "ticks.1795000000000-1795000001000.1.jsonl.gz"
    m.write_bytes(b"M" * 40)
    os.utime(m, (1795000000, 1795000000))
    return m


def _walk_avec_fantome(vrai_walk, nom_fantome: str):
    """``os.walk`` tel qu'un collecteur vivant le donne : un nom listé qui n'existe déjà plus."""
    def walk(depart, *a, **k):
        for dossier, sous, noms in vrai_walk(depart, *a, **k):
            if Path(dossier).name == "shards" or Path(dossier).name == "jours":
                noms = [*noms, nom_fantome]
            yield dossier, sous, noms
    return walk


def test_un_tick_disparu_entre_la_liste_et_sa_taille_n_arrete_pas_l_envoi(tmp_path, monkeypatch):
    m = _ticks(tmp_path)
    monkeypatch.setattr(DV.os, "walk", _walk_avec_fantome(os.walk, FANTOME))
    paquets = DV.paquets_des_ticks(tmp_path, limite_octets=10**9)
    fichiers = [f for p in paquets for f in p.fichiers]
    assert fichiers == [m.relative_to(tmp_path).as_posix()]


def test_une_donnee_tierce_disparue_entre_la_liste_et_sa_taille_n_arrete_pas_l_envoi(tmp_path, monkeypatch):
    d = tmp_path / "runtime/history/telechargements/source_a/jours"
    d.mkdir(parents=True)
    (d / "2026-12-01.parquet").write_bytes(b"P" * 30)
    monkeypatch.setattr(DV.os, "walk", _walk_avec_fantome(os.walk, "2026-12-02.parquet"))
    paquets = DV.paquets_des_tiers(tmp_path, limite_octets=10**9)
    assert [f for p in paquets for f in p.fichiers] == ["runtime/history/telechargements/source_a/jours/2026-12-01.parquet"]


class FauxGitHub:
    def __init__(self) -> None:
        self.releases: dict = {}

    def pieces(self, tag):
        return self.releases.get(tag)

    def creer_release(self, tag, titre, notes):
        self.releases.setdefault(tag, {})

    def envoyer(self, tag, chemin: Path):
        import hashlib
        b = chemin.read_bytes()
        self.releases[tag][chemin.name] = {"taille": len(b), "digest": "sha256:" + hashlib.sha256(b).hexdigest()}


def test_un_fichier_deja_en_ligne_disparu_avant_sa_relecture_est_laisse_de_cote(tmp_path):
    """Listé avec sa taille, inscrit à l'index, puis disparu avant la relecture de son contenu."""
    m = _ticks(tmp_path)
    DV.mettre_en_ligne(FauxGitHub(), tmp_path, DV.paquets_des_ticks(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    rel = m.relative_to(tmp_path).as_posix()
    taille = m.stat().st_size
    m.unlink()
    groupes = {("ticks-locaux-bybit_public_ws", "bbo__2026-11-18"): [(rel, taille)]}
    assert DV._paquets_neufs(tmp_path, groupes, 10**9, DV.INDEX_TICKS) == []
