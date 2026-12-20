"""Le coffre vit sur GitHub (15/12/2026) : un fragment absent du disque revient depuis sa release, identique à son
empreinte, sans que le lecteur du labo change ; une pièce abîmée ne rend RIEN et le lecteur reste fail-closed."""
from __future__ import annotations

import hashlib
import io
import json
import tarfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from hl_observer.backtesting import coffre_tranches
from hl_observer.datasets import coffre_en_ligne as CEL

FAM = "runtime/coffre_certifie/local/shards/bbo"
A, B = f"{FAM}/a.jsonl", f"{FAM}/b.jsonl"
LIGNES_A = b'{"coin":"BTC","recv_wall_ts_ms":1795000000000}\n{"coin":"ETH","recv_wall_ts_ms":1795000001000}\n'
LIGNES_B = b'{"coin":"BTC","recv_wall_ts_ms":1795000002000}\n'


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _tar(fichiers: dict[str, bytes]) -> bytes:
    sortie = io.BytesIO()
    with tarfile.open(fileobj=sortie, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for rel, contenu in fichiers.items():
            info = tarfile.TarInfo(rel)
            info.size, info.mtime = len(contenu), 1795000000
            tar.addfile(info, io.BytesIO(contenu))
    return sortie.getvalue()


class Depot:
    """Les releases : (tag, nom) -> octets ; compte les téléchargements."""

    def __init__(self) -> None:
        self.pieces: dict[tuple[str, str], bytes] = {}
        self.appels: list[tuple[str, str]] = []

    def telecharger(self, tag: str, nom: str, chemin: Path) -> None:
        self.appels.append((tag, nom))
        chemin.write_bytes(self.pieces[(tag, nom)])


def _en_ligne(root: Path, *, morceau: int | None = None, abimer: bool = False) -> Depot:
    """A et B en ligne dans une seule pièce (éventuellement coupée en morceaux), puis retirés du disque."""
    contenus = {A: LIGNES_A, B: LIGNES_B}
    tar = _tar(contenus)
    depot = Depot()
    ligne = {"tag": "coffre-local-bbo", "piece": "bbo__2026-11-18__p1.tar", "sha256_piece": _sha(tar),
             "taille_piece": len(tar), "envoye_a": "2026-12-15T15:00:00+01:00",
             "fichiers": [{"chemin": rel, "octets": len(c), "sha256": _sha(c)} for rel, c in contenus.items()]}
    if morceau:
        ligne["morceaux"] = []
        for i in range(0, len(tar), morceau):
            nom = f"bbo__2026-11-18__p1.tar.{i // morceau + 1:03d}"
            depot.pieces[("coffre-local-bbo", nom)] = tar[i:i + morceau]
            ligne["morceaux"].append({"nom": nom, "sha256": _sha(tar[i:i + morceau]), "taille": len(tar[i:i + morceau])})
    else:
        depot.pieces[("coffre-local-bbo", "bbo__2026-11-18__p1.tar")] = tar[:-1] + b"X" if abimer else tar
    (root / CEL.INDEX).parent.mkdir(parents=True, exist_ok=True)
    (root / CEL.INDEX).write_text(json.dumps(ligne) + "\n", encoding="utf-8")
    (root / FAM).mkdir(parents=True, exist_ok=True)
    shards = [{"famille": "bbo", "shard": rel, "sha256": _sha(c), "octets": len(c), "ts_min_ms": 1795000000000,
               "ts_max_ms": 1795000002000, "coins": ["BTC", "ETH"]} for rel, c in contenus.items()]
    (root / "runtime/coffre_certifie/LOCAL_INDEX.json").write_text(json.dumps({"shards": shards}), encoding="utf-8")
    return depot


def test_un_fragment_absent_revient_identique_avec_ses_freres_en_un_seul_telechargement(tmp_path):
    depot = _en_ligne(tmp_path)
    bilan = CEL.ramener(tmp_path, [A], telecharger=depot.telecharger)
    assert bilan["rendus"] == [A, B] and bilan["refuses"] == [] and bilan["inconnus"] == []
    assert (tmp_path / A).read_bytes() == LIGNES_A and (tmp_path / B).read_bytes() == LIGNES_B
    assert depot.appels == [("coffre-local-bbo", "bbo__2026-11-18__p1.tar")]
    notes = [json.loads(x) for x in (tmp_path / CEL.RAMENES).read_text(encoding="utf-8").splitlines()]
    assert {n["chemin"] for n in notes} == {A, B} and all(n["tag"] == "coffre-local-bbo" for n in notes)
    assert not list((tmp_path / CEL.TMP).iterdir())


def test_deux_rapatriements_concurrents_isolent_leurs_fichiers_temporaires(tmp_path):
    depot = _en_ligne(tmp_path)
    archives = depot.pieces[("coffre-local-bbo", "bbo__2026-11-18__p1.tar")]
    barriere = threading.Barrier(2)
    chemins = []
    verrou = threading.Lock()

    def telecharger(tag, nom, chemin):
        with verrou:
            chemins.append(chemin)
        barriere.wait(timeout=5)
        chemin.write_bytes(archives)

    with ThreadPoolExecutor(max_workers=2) as pool:
        bilans = list(pool.map(lambda _: CEL.ramener(tmp_path, [A], telecharger=telecharger), range(2)))

    assert len({str(chemin) for chemin in chemins}) == 2
    assert all(not bilan["refuses"] for bilan in bilans)
    assert (tmp_path / A).read_bytes() == LIGNES_A
    assert (tmp_path / B).read_bytes() == LIGNES_B
    assert not list((tmp_path / CEL.TMP).iterdir())


def test_seul_le_demande_revient_quand_on_ne_veut_pas_les_freres(tmp_path):
    depot = _en_ligne(tmp_path)
    assert CEL.ramener(tmp_path, [A], telecharger=depot.telecharger, freres=False)["rendus"] == [A]
    assert not (tmp_path / B).exists()


def test_un_fragment_deja_present_ne_declenche_aucun_telechargement(tmp_path):
    depot = _en_ligne(tmp_path)
    (tmp_path / A).write_bytes(LIGNES_A)
    (tmp_path / B).write_bytes(LIGNES_B)
    assert CEL.ramener(tmp_path, [A, B], telecharger=depot.telecharger)["rendus"] == [] and depot.appels == []


def test_une_piece_abimee_ne_rend_rien_et_ne_laisse_aucun_reste(tmp_path):
    depot = _en_ligne(tmp_path, abimer=True)
    bilan = CEL.ramener(tmp_path, [A], telecharger=depot.telecharger)
    assert bilan["rendus"] == [] and bilan["refuses"][0]["piece"] == "coffre-local-bbo/bbo__2026-11-18__p1.tar"
    assert not (tmp_path / A).exists() and not list((tmp_path / FAM).iterdir())
    assert not list((tmp_path / CEL.TMP).iterdir())


def test_une_piece_en_morceaux_revient_recollee(tmp_path):
    depot = _en_ligne(tmp_path, morceau=700)
    assert CEL.ramener(tmp_path, [B], telecharger=depot.telecharger)["rendus"] == [A, B]
    assert len(depot.appels) >= 2 and (tmp_path / A).read_bytes() == LIGNES_A


def test_un_fragment_inconnu_ou_sans_index_ne_telecharge_rien(tmp_path):
    depot = _en_ligne(tmp_path)
    assert CEL.ramener(tmp_path, [f"{FAM}/zz.jsonl"], telecharger=depot.telecharger)["inconnus"] == [f"{FAM}/zz.jsonl"]
    (tmp_path / CEL.INDEX).unlink()
    assert CEL.ramener(tmp_path, [A], telecharger=depot.telecharger)["inconnus"] == [A]
    assert depot.appels == []


def test_le_lecteur_du_labo_relit_un_fragment_parti_sur_github_comme_avant(tmp_path, monkeypatch):
    depot = _en_ligne(tmp_path)
    monkeypatch.setattr(CEL, "telecharger_https", depot.telecharger)
    shards = json.loads((tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").read_text(encoding="utf-8"))["shards"]
    c: dict = {}
    lignes = list(coffre_tranches.flux(tmp_path, shards, famille="bbo", compteurs=c))
    assert [x["coin"] for x in lignes] == ["BTC", "ETH", "BTC"] and c["shards_refuses"] == []
    assert c["ramenes_de_github"] == 2


def test_le_lecteur_reste_fail_closed_si_github_rend_une_piece_abimee(tmp_path, monkeypatch):
    depot = _en_ligne(tmp_path, abimer=True)
    monkeypatch.setattr(CEL, "telecharger_https", depot.telecharger)
    shards = json.loads((tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").read_text(encoding="utf-8"))["shards"]
    c: dict = {}
    with pytest.raises(coffre_tranches.TrancheInvalide):
        list(coffre_tranches.flux(tmp_path, shards, famille="bbo", compteurs=c))
    assert {r["motif"] for r in c["shards_refuses"]} == {"ABSENT_DU_DISQUE"}


def test_le_telechargement_https_vise_la_release_publique_et_ecrit_a_cote_d_abord(tmp_path, monkeypatch):
    vus = []

    class Reponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def ouvrir(requete, timeout):
        vus.append(requete.full_url)
        return Reponse(b"octets")

    monkeypatch.setattr(CEL.urllib.request, "urlopen", ouvrir)
    cible = tmp_path / "p.tar"
    CEL.telecharger_https("coffre-local-bbo", "bbo__2026-11-18__p1.tar", cible)
    assert cible.read_bytes() == b"octets" and not list(tmp_path.glob("*.partiel*"))
    assert vus == [f"https://github.com/{CEL.DEPOT}/releases/download/coffre-local-bbo/bbo__2026-11-18__p1.tar"]


def test_la_porte_commune_de_lecture_reprend_un_fragment_parti_sur_github(tmp_path, monkeypatch):
    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    depot = _en_ligne(tmp_path)
    monkeypatch.setattr(CEL, "telecharger_https", depot.telecharger)
    with ouvrir_lecture(tmp_path / A, "rb") as f:
        assert f.read() == LIGNES_A
    with pytest.raises(FileNotFoundError):                 # inconnu de l'index : comme avant
        ouvrir_lecture(tmp_path / FAM / "zz.jsonl", "rb")
    with pytest.raises(FileNotFoundError):                 # hors du coffre : jamais cherché en ligne
        ouvrir_lecture(tmp_path / "ailleurs.jsonl", "rb")
    assert depot.appels == [("coffre-local-bbo", "bbo__2026-11-18__p1.tar")]


def test_la_porte_commune_de_lecture_reprend_aussi_un_tick_parti_sur_github(tmp_path, monkeypatch):
    """But final de Florent (15/12/2026) : plus de données brutes sur le PC. Un tick envoyé (index des ticks) revient
    identique quand un lecteur l'ouvre ; un tick inconnu de cet index reste absent, comme avant."""
    import gzip

    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    tick = "runtime/data/market_ticks/hyperliquid_ws/bbo/BTC/shards/ticks.1795000000000-1795000060000.jsonl.gz"
    contenu = gzip.compress(LIGNES_A, mtime=0)
    tar = _tar({tick: contenu})
    depot = Depot()
    depot.pieces[("ticks-locaux-hyperliquid_ws", "bbo__2026-11-18__p1.tar")] = tar
    ligne = {"tag": "ticks-locaux-hyperliquid_ws", "piece": "bbo__2026-11-18__p1.tar", "sha256_piece": _sha(tar),
             "taille_piece": len(tar), "envoye_a": "2026-12-15T18:30:00+01:00",
             "fichiers": [{"chemin": tick, "octets": len(contenu), "sha256": _sha(contenu)}]}
    (tmp_path / CEL.INDEX_TICKS).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / CEL.INDEX_TICKS).write_text(json.dumps(ligne) + "\n", encoding="utf-8")
    monkeypatch.setattr(CEL, "telecharger_https", depot.telecharger)
    with ouvrir_lecture(tmp_path / tick, "rb") as f:
        assert f.read() == LIGNES_A
    assert (tmp_path / tick).read_bytes() == contenu
    with pytest.raises(FileNotFoundError):
        ouvrir_lecture(tmp_path / tick.replace("BTC", "ETH"), "rb")
    assert depot.appels == [("ticks-locaux-hyperliquid_ws", "bbo__2026-11-18__p1.tar")]
