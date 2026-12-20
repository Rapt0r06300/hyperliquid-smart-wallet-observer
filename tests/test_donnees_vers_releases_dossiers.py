"""FAMILLE « DOSSIERS » (20/12/2026) : les dossiers locaux qu'aucune autre famille n'envoie partent au dépôt PRIVÉ.

Florent : « Absolument toutes nos datas de collecte, rattrapage, téléchargement, tout ce qu'on a dans le dossier en
terme de donnée financière », « Aucune famille oubliée ni aucun octet », « Envoi tout et range tout correctement ».
Le coffre, nos ticks et les téléchargements ont leur famille ; restaient, sans aucune copie en ligne : Hydromancer,
Ironflow et Tardis (``runtime/history``), les rapports et la recherche du labo, le catalogue SAFE, les jeux de données,
les archives de sessions, les sauvegardes, les copies de restauration, l'archive BBO et les corpus du labo.

Vérifié ici :
- chaque dossier est rangé par groupe et par mois, dans « dossier-<groupe>-<mois>.prive » au dépôt privé, index à part ;
- tout fichier part (aucun suffixe oublié), sauf un fichier en cours d'écriture ou un secret ;
- jamais ce qu'une autre famille envoie déjà (téléchargements, ticks, coffre) ;
- un second passage n'envoie rien ; un fichier changé part dans la pièce suivante ;
- jamais au dépôt public ;
- ENVOI SEULEMENT : le labo n'en retire rien du disque, même si une autorisation écrite le disait.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tarfile
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402

spec = importlib.util.spec_from_file_location("dvr_dossiers", RACINE / "tools" / "donnees_vers_releases.py")
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_dossiers"] = DV
spec.loader.exec_module(DV)

PROPRIETAIRE = CEL.DEPOT_PRIVE.split("/")[0]


class FauxDepot:
    def __init__(self, depot: str) -> None:
        self.depot = depot
        self.releases: dict[str, dict[str, dict]] = {}
        self.stock: dict[tuple[str, str], bytes] = {}

    def pieces(self, tag):
        return self.releases.get(tag)

    def creer_release(self, tag, titre, notes):
        self.releases.setdefault(tag, {})

    def envoyer(self, tag, chemin):
        b = Path(chemin).read_bytes()
        self.releases[tag][Path(chemin).name] = {"taille": len(b), "digest": "sha256:" + hashlib.sha256(b).hexdigest(),
                                                 "id": len(self.stock) + 1}
        self.stock[(tag, Path(chemin).name)] = b

    def telecharger_piece(self, tag, nom, chemin):
        Path(chemin).write_bytes(self.stock[(tag, nom)])

    def renommer_piece(self, identifiant, nom):
        for pieces in self.releases.values():
            for ancien, info in list(pieces.items()):
                if info["id"] == identifiant:
                    pieces[nom] = pieces.pop(ancien)


def _api(chemin):
    if chemin == f"repos/{CEL.DEPOT_PRIVE}":
        return {"private": True, "owner": {"login": PROPRIETAIRE}, "forks_count": 0}
    if "collaborators" in chemin:
        return [{"login": PROPRIETAIRE}]
    return []


def _gh():
    prive = FauxDepot(CEL.DEPOT_PRIVE)
    return DV.GitHubDeuxDepots(None, prive, api=_api), prive


def _poser(root: Path, rel: str, contenu: bytes = b"x") -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(contenu)


def _arbre(root: Path) -> None:
    _poser(root, "runtime/history/hydromancer/fills/2026-11-20/a.parquet", b"H" * 30)
    _poser(root, "runtime/history/hydromancer/LISEZMOI.md", b"doc")
    _poser(root, "runtime/history/tardis/2026-12-01.csv.gz", b"T" * 10)
    _poser(root, "runtime/history/telechargements/sqd_fills/2026-12-01.parquet", b"S")     # famille tiers
    _poser(root, "runtime/reports/copy_vault_quant_lab/facteurs/f.bin", b"R" * 7)
    _poser(root, "runtime/reports/copy_vault_quant_lab/facteurs/f.bin.tmp", b"en cours")    # en cours d'écriture
    _poser(root, "runtime/reports/copy_vault_quant_lab/api_key.txt", b"secret")              # jamais
    _poser(root, "catalog/campagne-1/part-0.jsonl.gz", b"C" * 5)
    _poser(root, "runtime/labo_deux_phases_20261215_200026/tranche_001.npz", b"L" * 9)
    _poser(root, "runtime/data/market_ticks/okx/bbo/t.jsonl.gz", b"K")                         # famille ticks
    _poser(root, "runtime/coffre_certifie/local/shards/bbo/s.jsonl.gz", b"V")                   # famille coffre


def _par_tag(paquets):
    vus: dict[str, set[str]] = {}
    for p in paquets:
        vus.setdefault(p.tag, set()).update(p.fichiers)
    return vus


def test_chaque_dossier_est_range_par_groupe_et_par_mois_et_tout_fichier_part(tmp_path) -> None:
    _arbre(tmp_path)
    vus = _par_tag(DV.paquets_des_dossiers(tmp_path, limite_octets=10**9))
    assert vus == {
        "dossier-history-hydromancer-2026-11": {"runtime/history/hydromancer/fills/2026-11-20/a.parquet"},
        "dossier-history-hydromancer-sans-date": {"runtime/history/hydromancer/LISEZMOI.md"},
        "dossier-history-tardis-2026-12": {"runtime/history/tardis/2026-12-01.csv.gz"},
        "dossier-reports-copy_vault_quant_lab-sans-date": {"runtime/reports/copy_vault_quant_lab/facteurs/f.bin"},
        "dossier-catalog-sans-date": {"catalog/campagne-1/part-0.jsonl.gz"},
        "dossier-labo_deux_phases_20261215_200026-sans-date": {"runtime/labo_deux_phases_20261215_200026/tranche_001.npz"},
    }


def test_les_sources_sont_listees_sans_descendre_et_le_lot_d_une_source_ne_lit_qu_elle(tmp_path) -> None:
    _arbre(tmp_path)
    sources = DV.sources_des_dossiers(tmp_path)
    assert {"history-hydromancer", "history-tardis", "reports-copy_vault_quant_lab", "catalog",
            "labo_deux_phases_20261215_200026"} <= set(sources)
    assert "history-telechargements" not in sources
    seule = _par_tag(DV.paquets_des_dossiers(tmp_path, sources=["history-tardis"], limite_octets=10**9))
    assert list(seule) == ["dossier-history-tardis-2026-12"]


def test_le_nom_de_release_dit_le_depot_prive_et_l_index_des_dossiers() -> None:
    for tag in ("dossier-catalog-sans-date.prive", "dossier-history-hydromancer-2026-11.prive.suite2"):
        assert CEL.depot_du_tag(tag) == CEL.DEPOT_PRIVE
        assert CEL.index_de_tag(tag) == CEL.INDEX_DOSSIERS
    assert DV.cle_de_piece("dossier-history-hydromancer-2026-11.prive", "fills__2026-11__p1.tar") == (
        "dossiers", "history-hydromancer/fills", "2026-11")
    assert DV.cle_de_piece("dossier-catalog-sans-date.prive.suite2", "campagne-1__sans-date__p3.tar") == (
        "dossiers", "catalog/campagne-1", "sans-date")


def test_envoi_au_prive_puis_rien_au_second_passage_et_un_fichier_change_part_ensuite(tmp_path) -> None:
    _arbre(tmp_path)
    gh, prive = _gh()
    b = DV.mettre_en_ligne(gh, tmp_path, DV.paquets_des_dossiers(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    assert not b["problemes"] and b["arrete"] is None and b["envoyes"] == 6
    assert set(prive.releases) == {
        "dossier-history-hydromancer-2026-11.prive", "dossier-history-hydromancer-sans-date.prive",
        "dossier-history-tardis-2026-12.prive", "dossier-reports-copy_vault_quant_lab-sans-date.prive",
        "dossier-catalog-sans-date.prive", "dossier-labo_deux_phases_20261215_200026-sans-date.prive"}
    lignes = [json.loads(x) for x in (tmp_path / CEL.INDEX_DOSSIERS).read_text(encoding="utf-8").splitlines()]
    assert {f["chemin"] for x in lignes for f in x["fichiers"]} == {
        "runtime/history/hydromancer/fills/2026-11-20/a.parquet", "runtime/history/hydromancer/LISEZMOI.md",
        "runtime/history/tardis/2026-12-01.csv.gz", "runtime/reports/copy_vault_quant_lab/facteurs/f.bin",
        "catalog/campagne-1/part-0.jsonl.gz", "runtime/labo_deux_phases_20261215_200026/tranche_001.npz"}
    assert not (tmp_path / CEL.INDEX).exists() and not (tmp_path / CEL.INDEX_TIERS).exists()
    # le tar contient le fichier, octet pour octet
    (tag, nom), = [(t, n) for (t, n) in prive.stock if t == "dossier-catalog-sans-date.prive"]
    with tarfile.open(fileobj=__import__("io").BytesIO(prive.stock[(tag, nom)])) as tar:
        assert tar.extractfile("catalog/campagne-1/part-0.jsonl.gz").read() == b"C" * 5

    assert DV.paquets_des_dossiers(tmp_path, limite_octets=10**9) == []
    _poser(tmp_path, "catalog/campagne-1/part-0.jsonl.gz", b"D" * 6)
    neufs = DV.paquets_des_dossiers(tmp_path, limite_octets=10**9)
    assert [(p.tag, p.nom) for p in neufs] == [("dossier-catalog-sans-date", "campagne-1__sans-date__p2.tar")]


def test_jamais_au_depot_public(tmp_path) -> None:
    _arbre(tmp_path)
    public = FauxDepot(CEL.DEPOT)
    b = DV.mettre_en_ligne(public, tmp_path, DV.paquets_des_dossiers(tmp_path, limite_octets=10**9), tmp_path / "tmp")
    assert b["arrete"] and public.releases == {}


def test_le_main_envoie_les_dossiers_source_par_source_au_prive_seulement(tmp_path, monkeypatch) -> None:
    _arbre(tmp_path)
    vus = []
    import collectes_cloud_vers_releases as CC

    def fabrique(depot):
        vus.append(depot)
        return FauxDepot(depot)

    monkeypatch.setattr(CC, "GitHubParGh", fabrique)
    monkeypatch.setattr(DV, "verifier_depot_prive", lambda api: None)
    lots = []
    vrai = DV.envoyer_par_lots

    def espion(gh, root, les_lots, tmp, **k):
        les_lots = list(les_lots)
        lots.extend(nom for nom, _ in les_lots)
        return vrai(gh, root, iter(les_lots), tmp, **k)

    monkeypatch.setattr(DV, "envoyer_par_lots", espion)
    assert DV.main(["--faire", "--seulement", "dossiers", "--pause", "0", "--racine", str(tmp_path),
                    "--tmp", str(tmp_path / "tmp")]) == 0
    assert vus == [CEL.DEPOT_PRIVE]
    assert lots == [f"dossiers {s}" for s in DV.sources_des_dossiers(tmp_path)]


@pytest.mark.parametrize("rel", ["runtime/history/telechargements/x/2026-12-01.parquet",
                                 "runtime/data/market_ticks/okx/bbo/t.jsonl.gz",
                                 "runtime/coffre_certifie/local/shards/bbo/s.jsonl.gz"])
def test_jamais_ce_qu_une_autre_famille_envoie(tmp_path, rel) -> None:
    _poser(tmp_path, rel, b"Z")
    assert DV.paquets_des_dossiers(tmp_path, limite_octets=10**9) == []
