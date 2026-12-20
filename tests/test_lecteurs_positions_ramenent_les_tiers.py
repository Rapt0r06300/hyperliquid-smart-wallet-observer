"""AJ (16/12/2026 ; Grok l'avait pris, coupé faute de crédits) : deux lecteurs des téléchargements sautaient EN SILENCE
un fichier des tiers absent du disque. Depuis le 16/12, les téléchargements partent au dépôt PRIVÉ et pourront quitter
le disque ; ces lecteurs doivent alors le RAMENER, jamais l'ignorer.

* ``positions_depuis_fills`` : un jour de fills absent devenait « en attente » pour toujours, une photo par l'API
  absente était sautée, une photo quotidienne absente faisait tomber la lecture.
* ``hydromancer_fills`` : la dernière photo des vaults absente, il prenait une photo PLUS VIEILLE sans le dire ; le
  résumé des comptes d'un jour absent, il refaisait le jour (tout le jour retéléchargé chez Hydromancer).

Inscrit en ligne mais pas ramené : ARRÊT, jamais un résultat calculé sans lui. Jamais en ligne : comportement d'avant.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import io
import json
import sys
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import hydromancer_fills as HF  # noqa: E402
import positions_depuis_fills as PDF  # noqa: E402
import telecharger_donnees as TD  # noqa: E402

from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402


def _parquet(**colonnes) -> bytes:
    buf = io.BytesIO()
    pq.write_table(pa.table(colonnes), buf)
    return buf.getvalue()


def _en_ligne(root: Path, rel: str, octets: bytes) -> None:
    p = root / CEL.INDEX_TIERS
    p.parent.mkdir(parents=True, exist_ok=True)
    ligne = {"tag": "tiers-test-1", "piece": "p001.tar", "sha256_piece": "0" * 64, "taille_piece": 1,
             "fichiers": [{"chemin": rel, "sha256": hashlib.sha256(octets).hexdigest(), "octets": len(octets)}]}
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(ligne) + "\n")


class _Depot:
    """Le dépôt privé simulé : ``ramener`` rend ce qu'il a en stock (ou refuse tout), et note chaque appel."""

    def __init__(self, monkeypatch, *, refuse: bool = False) -> None:
        self.stock: dict[str, bytes] = {}
        self.appels: list[list[str]] = []
        self.refuse = refuse
        monkeypatch.setattr(CEL, "ramener", self.ramener)

    def ramener(self, racine, chemins, *, index=CEL.INDEX, **_k):
        chemins = [str(c).replace("\\", "/") for c in chemins]
        assert index == CEL.INDEX_TIERS
        self.appels.append(chemins)
        if self.refuse:
            return {"rendus": [], "refuses": [f"{c}: sha différent" for c in chemins], "inconnus": []}
        for c in chemins:
            (Path(racine) / c).parent.mkdir(parents=True, exist_ok=True)
            (Path(racine) / c).write_bytes(self.stock[c])
        return {"rendus": chemins, "refuses": [], "inconnus": []}


def _verse_puis_retire(root: Path, depot: _Depot | None, source: str, jeu: str, nom: str, octets: bytes, *,
                       en_ligne: bool = True) -> Path:
    TD.verser(root, source, jeu, nom, octets, {})
    rel = (TD.DOSSIER / source / jeu / nom).as_posix()
    if en_ligne:
        _en_ligne(root, rel, octets)
        if depot is not None:
            depot.stock[rel] = octets
    (root / rel).unlink()                 # ce que fera le retrait : le manifeste de la source n'est pas touché
    return root / rel


def _ms(jour: str, heure: int = 12) -> int:
    return int(dt.datetime.fromisoformat(jour).replace(hour=heure, tzinfo=dt.timezone.utc).timestamp() * 1000)


# ------------------------------------------------------------- positions_depuis_fills : les fills
def test_un_jour_de_fills_retire_mais_en_ligne_est_ramene_au_lieu_d_attendre_pour_toujours(tmp_path, monkeypatch):
    depot = _Depot(monkeypatch)
    f = _verse_puis_retire(tmp_path, depot, "sqd_fills", "comptes_du_labo", "2026-12-10.parquet", b"F" * 30)
    chemins, sources, manquants = PDF.fichiers_de_fills(tmp_path, _ms("2026-12-10", 10), _ms("2026-12-10", 14))
    assert manquants == [] and chemins == [f] and f.read_bytes() == b"F" * 30
    assert sources == ["sqd_fills:comptes_du_labo/2026-12-10.parquet"]


def test_un_jour_de_fills_en_ligne_mais_pas_ramene_arrete_la_lecture(tmp_path, monkeypatch):
    _Depot(monkeypatch, refuse=True)
    _verse_puis_retire(tmp_path, None, "sqd_fills", "comptes_du_labo", "2026-12-10.parquet", b"F" * 30)
    with pytest.raises(RuntimeError, match="pas ramené"):
        PDF.fichiers_de_fills(tmp_path, _ms("2026-12-10", 10), _ms("2026-12-10", 14))


def test_un_jour_jamais_en_ligne_reste_en_attente_et_rien_n_est_ramene_pour_rien(tmp_path, monkeypatch):
    """Un jour vraiment manquant met la fenêtre en attente : l'autre jour, en ligne, n'est pas ramené pour rien."""
    depot = _Depot(monkeypatch)
    _verse_puis_retire(tmp_path, depot, "sqd_fills", "comptes_du_labo", "2026-12-10.parquet", b"F" * 30)
    _verse_puis_retire(tmp_path, depot, "sqd_fills", "comptes_du_labo", "2026-12-11.parquet", b"G" * 30, en_ligne=False)
    _chemins, _sources, manquants = PDF.fichiers_de_fills(tmp_path, _ms("2026-12-10"), _ms("2026-12-11"))
    assert manquants == ["2026-12-11"]
    assert depot.appels == []


# ------------------------------------------------------------- positions_depuis_fills : les photos
def test_une_photo_par_l_api_retiree_est_listee_puis_ramenee_au_moment_d_etre_lue(tmp_path, monkeypatch):
    depot = _Depot(monkeypatch)
    ts = _ms("2026-12-10", 0) + 67_000
    comptes = _parquet(user=["0xabc"], time_ms=[ts])
    photo = _parquet(user=["0xabc"], market=["BTC"], size=["1.5"])
    _verse_puis_retire(tmp_path, depot, PDF.SOURCE_API, "photos", f"2026-12-10/comptes_{ts}.parquet", comptes)
    _verse_puis_retire(tmp_path, depot, PDF.SOURCE_API, "photos", f"2026-12-10/positions_{ts}.parquet", photo)
    liste = PDF.photos_api(tmp_path)
    assert [p["instants"] for p in liste] == [{"0xabc": ts}]
    assert len(depot.appels) == 1 and depot.appels[0][0].endswith(f"comptes_{ts}.parquet"), "la photo attend"
    assert PDF.etat_photo(liste[0], {"0xabc"}) == {"0xabc": {"BTC": Decimal("1.5")}}
    assert depot.appels[-1][0].endswith(f"positions_{ts}.parquet")


def test_une_photo_quotidienne_retiree_est_ramenee_avant_d_etre_lue(tmp_path, monkeypatch):
    depot = _Depot(monkeypatch)
    ts = _ms("2025-10-13", 0) + 540_000
    _verse_puis_retire(tmp_path, depot, PDF.SOURCE_PHOTOS, "snapshots_perp", f"700000000_{ts}.parquet",
                       _parquet(user=["0xabc"], market=["ETH"], size=[2.0]))
    (photo,) = PDF.photos(tmp_path)
    assert PDF.etat_photo(photo, {"0xabc"}) == {"0xabc": {"ETH": Decimal("2.0000000000")}}


def test_une_photo_par_l_api_jamais_en_ligne_reste_sautee_comme_avant(tmp_path, monkeypatch):
    depot = _Depot(monkeypatch)
    ts = _ms("2026-12-10", 0)
    _verse_puis_retire(tmp_path, depot, PDF.SOURCE_API, "photos", f"2026-12-10/comptes_{ts}.parquet",
                       _parquet(user=["0xabc"], time_ms=[ts]), en_ligne=False)
    TD.verser(tmp_path, PDF.SOURCE_API, "photos", f"2026-12-10/positions_{ts}.parquet",
              _parquet(user=["0xabc"], market=["BTC"], size=["1"]), {})
    assert PDF.photos_api(tmp_path) == [] and depot.appels == []


# ------------------------------------------------------------- hydromancer_fills
VAULTS = TD.DOSSIER / "stats_hyperliquid" / "vaults"


def _photo_vaults(adresse: str) -> bytes:
    return gzip.compress(json.dumps([{"summary": {"vaultAddress": adresse}}]).encode("utf-8"))


def test_la_derniere_photo_des_vaults_retiree_est_ramenee_jamais_remplacee_par_une_plus_vieille(tmp_path, monkeypatch):
    depot = _Depot(monkeypatch)
    vieille = tmp_path / VAULTS / "2026-12-01.json.gz"
    vieille.parent.mkdir(parents=True)
    vieille.write_bytes(_photo_vaults("0x" + "1" * 40))
    rel = (VAULTS / "2026-12-10.json.gz").as_posix()
    _en_ligne(tmp_path, rel, _photo_vaults("0x" + "2" * 40))
    depot.stock[rel] = _photo_vaults("0x" + "2" * 40)
    assert HF.adresses_du_labo(tmp_path) == {"0x" + "2" * 40}


def test_la_derniere_photo_des_vaults_en_ligne_mais_pas_ramenee_arrete(tmp_path, monkeypatch):
    _Depot(monkeypatch, refuse=True)
    vieille = tmp_path / VAULTS / "2026-12-01.json.gz"
    vieille.parent.mkdir(parents=True)
    vieille.write_bytes(_photo_vaults("0x" + "1" * 40))
    _en_ligne(tmp_path, (VAULTS / "2026-12-10.json.gz").as_posix(), _photo_vaults("0x" + "2" * 40))
    with pytest.raises(RuntimeError, match="pas ramené"):
        HF.adresses_du_labo(tmp_path)


def test_le_resume_des_comptes_retire_est_ramene_au_lieu_de_refaire_tout_le_jour(tmp_path, monkeypatch):
    depot = _Depot(monkeypatch)
    HF._enregistrer_liste(tmp_path, "e1", {"0xa"}, HF.SOURCE)
    _verse_puis_retire(tmp_path, depot, HF.SOURCE, "resume_comptes", "hyperliquid/2026-11-10.parquet",
                       _parquet(address=["0xa", "0xb"]))
    nouveaux = HF._nouveaux_actifs(tmp_path, {"adresses_sha256": "e1"}, "resume_comptes/hyperliquid/2026-11-10.parquet",
                                   {"0xa", "0xb", "0xc"}, HF.SOURCE)
    assert nouveaux == {"0xb"}
