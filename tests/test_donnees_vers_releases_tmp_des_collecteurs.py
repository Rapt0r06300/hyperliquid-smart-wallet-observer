"""18/12/2026 11:54 : l'envoi des ticks lancé par dot le 17/12 a fini avec 550 paquets en ligne sur 556. Les 6 autres
sont tombés sur ``[WinError 2] Le fichier spécifié est introuvable`` : ``….jsonl.gz.tmp`` (dossier ``shards``) et
``ticks.manifest.json.tmp``. Un collecteur écrit d'abord ces ``.tmp`` puis les renomme aussitôt
(``TickDatasetWriter`` : morceau, fiche du morceau, manifeste du flux) ; ``.current.jsonl`` est vidé, jamais effacé.

Un ``.tmp`` n'est donc jamais une donnée : la donnée part au prochain envoi sous son nom final. Le prendre dans un
paquet fait échouer le paquet entier quand le collecteur le renomme entre la liste et l'emballage, et le garder ouvert
pendant la lecture gêne ce renommage. Il n'entre plus dans aucun paquet ; rien n'est retiré, rien n'est inventé."""
from __future__ import annotations

import hashlib
import importlib.util
import os
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))
MODULE = Path(os.environ.get("TMP_COLLECTEURS_MODULE") or RACINE / "tools" / "donnees_vers_releases.py")  # copie : mutations
spec = importlib.util.spec_from_file_location("dvr_tmp_collecteurs", MODULE)
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_tmp_collecteurs"] = DV              # une dataclass veut son module inscrit
spec.loader.exec_module(DV)

FLUX = "runtime/data/market_ticks/bybit_public_ws/l2Book/ANDDUSDT"


def _flux(root: Path) -> dict[str, Path]:
    """Un flux tel qu'un collecteur vivant le laisse : morceau fini + sa fiche, manifeste, fichier courant, et deux
    ``.tmp`` en cours de renommage (les deux formes vues le 18/12)."""
    d = root / FLUX
    (d / "shards").mkdir(parents=True)
    f = {
        "morceau": d / "shards" / "ticks.1797542826320-1797542871477.1797542915540584100.jsonl.gz",
        "fiche": d / "shards" / "ticks.1797542826320-1797542871477.1797542915540584100.jsonl.gz.manifest.json",
        "manifeste": d / "ticks.manifest.json",
        "courant": d / "ticks.current.jsonl",
        "tmp_morceau": d / "shards" / "ticks.1797542900000-1797542910000.1797542915999999999.jsonl.gz.tmp",
        "tmp_manifeste": d / "ticks.manifest.json.tmp",
    }
    for i, p in enumerate(f.values()):
        p.write_bytes(bytes([65 + i]) * (20 + i))
    return f


def _rel(root: Path, p: Path) -> str:
    return p.relative_to(root).as_posix()


def test_un_tmp_de_collecteur_n_entre_dans_aucun_paquet(tmp_path):
    f = _flux(tmp_path)
    fichiers = sorted(x for p in DV.paquets_des_ticks(tmp_path, limite_octets=10**9) for x in p.fichiers)
    assert fichiers == sorted(_rel(tmp_path, f[k]) for k in ("morceau", "fiche", "manifeste", "courant"))


def test_un_tmp_en_majuscules_est_aussi_laisse_sur_le_pc(tmp_path):
    f = _flux(tmp_path)
    # nom sans jumeau en minuscules : sous Windows, « ….TMP » écraserait sinon le « ….tmp » déjà là
    maj = f["morceau"].with_name("ticks.1797542920000-1797542930000.1797542935000000000.jsonl.gz.TMP")
    maj.write_bytes(b"Z" * 9)
    assert maj.name in os.listdir(maj.parent)
    fichiers = {x for p in DV.paquets_des_ticks(tmp_path, limite_octets=10**9) for x in p.fichiers}
    assert _rel(tmp_path, maj) not in fichiers


class FauxGitHub:
    def __init__(self) -> None:
        self.releases: dict = {}

    def pieces(self, tag):
        return self.releases.get(tag)

    def creer_release(self, tag, titre, notes):
        self.releases.setdefault(tag, {})

    def envoyer(self, tag, chemin: Path):
        b = chemin.read_bytes()
        self.releases[tag][chemin.name] = {"taille": len(b), "digest": "sha256:" + hashlib.sha256(b).hexdigest()}


def test_le_renommage_d_un_tmp_entre_la_liste_et_l_emballage_ne_fait_plus_tomber_le_paquet(tmp_path):
    """Le cas du 18/12 : listé, puis renommé par son collecteur avant ``emballer``."""
    f = _flux(tmp_path)
    paquets = DV.paquets_des_ticks(tmp_path, limite_octets=10**9)
    os.replace(f["tmp_manifeste"], f["manifeste"])
    os.replace(f["tmp_morceau"], f["tmp_morceau"].with_name(f["tmp_morceau"].name[:-len(".tmp")]))
    bilan = DV.mettre_en_ligne(FauxGitHub(), tmp_path, paquets, tmp_path / "envoi")
    assert bilan["problemes"] == []
    assert bilan["envoyes"] == len(paquets) >= 1
