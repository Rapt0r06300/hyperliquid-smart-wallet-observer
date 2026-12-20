"""D2 de l'audit D (Grok Bot, 15/12/2026) : ``copy_vault_tier_local._charger_tier_local``, constaté par Claude le 15/12.

Deux pertes, chacune seulement comptée (« shards_rejetes », statut PARTIAL) :
- le chargeur ouvrait chaque shard avec ``gzip.open``. Or 18 342 shards sur 20 570 du coffre sont en zstd depuis la
  conversion du Certificateur : ils étaient tous rejetés. Les cotations BBO, qui donnent le coût de spread, en font partie ;
- un shard envoyé sur GitHub puis retiré du disque était rejeté comme « absent ».
Après : lecture par ``ouvrir_lecture`` (gzip, zstd ou clair). Un shard inscrit en ligne revient d'abord, identique à son
empreinte, sinon ``CoffreIncomplet``. Un shard absent jamais mis en ligne reste rejeté, comme avant.
"""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from hl_observer.backtesting.copy_vault_tier_local import _charger_tier_local  # noqa: E402
from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402
from hl_observer.datasets.flux_compresse import CoffreIncomplet, ouvrir_ecriture_zstd  # noqa: E402

spec = importlib.util.spec_from_file_location("dvr_d2", RACINE / "tools" / "donnees_vers_releases.py")
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_d2"] = DV                     # une dataclass veut son module inscrit
spec.loader.exec_module(DV)

SHARDS = "runtime/coffre_certifie/local/shards"
LIGNES = "".join(json.dumps({"coin": "BTC", "ts_ms": 1_795_000_000_000 + i, "px": 100 + i}) + "\n" for i in range(3))


def _ecrire(chemin: Path, compression: str) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    if compression == "gz":
        with gzip.open(chemin, "wt", encoding="utf-8") as f:
            f.write(LIGNES)
    else:
        with ouvrir_ecriture_zstd(chemin) as f:
            f.write(LIGNES.encode("utf-8"))


def _coffre(tmp: Path, formats: tuple[str, ...]) -> tuple[Path, list[str]]:
    racine, entrees, rels = tmp / "depot", [], []
    for k, compression in enumerate(formats):
        rel = f"{SHARDS}/allmids/s{k}__allmids.jsonl.{compression}"
        _ecrire(racine / rel, compression)
        entrees.append({"famille": "allmids", "shard": rel, "sha256": hashlib.sha256((racine / rel).read_bytes()).hexdigest()})
        rels.append(rel)
    (racine / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text(json.dumps({"shards": entrees}),
                                                                             encoding="utf-8")
    return racine, rels


def _bilan(racine: Path) -> tuple:
    r = _charger_tier_local(racine, garder_signaux=False, garder_replay=False)
    return r["statut"], r["shards_injectes"], r["shards_rejetes"], r["signaux_total"]


def _en_ligne_puis_retires(racine: Path, nuage: Path, rels: list[str]) -> None:
    paquet = DV.Paquet("coffre-local-allmids", "allmids__x__p1.tar", rels, sum((racine / r).stat().st_size for r in rels))
    emballe = DV.emballer(racine, paquet, nuage / paquet.nom)
    (racine / CEL.INDEX).parent.mkdir(parents=True, exist_ok=True)
    (racine / CEL.INDEX).write_text(json.dumps({"tag": paquet.tag, "piece": paquet.nom, "sha256_piece": emballe["sha256"],
                                                "taille_piece": emballe["taille"], "fichiers": emballe["fichiers"]}) + "\n",
                                    encoding="utf-8")
    for r in rels:
        (racine / r).unlink()


def test_un_shard_zstd_est_lu_comme_un_shard_gzip(tmp_path):
    racine_gz, _ = _coffre(tmp_path / "gz", ("gz",))
    racine_zst, _ = _coffre(tmp_path / "zst", ("zst",))
    assert _bilan(racine_gz) == ("OK", 1, 0, 3)
    assert _bilan(racine_zst) == _bilan(racine_gz)


def test_un_shard_parti_sur_github_revient_et_le_bilan_ne_change_pas(tmp_path, monkeypatch):
    racine, rels = _coffre(tmp_path, ("gz", "zst"))
    avant = _bilan(racine)
    assert avant == ("OK", 2, 0, 6)
    _en_ligne_puis_retires(racine, tmp_path / "nuage", rels)
    monkeypatch.setattr(CEL, "telecharger_https", lambda tag, nom, chemin: shutil.copyfile(tmp_path / "nuage" / nom, chemin))
    assert _bilan(racine) == avant


def test_un_shard_inscrit_en_ligne_qui_ne_revient_pas_arrete_le_chargement(tmp_path, monkeypatch):
    racine, rels = _coffre(tmp_path, ("gz", "zst"))
    _en_ligne_puis_retires(racine, tmp_path / "nuage", rels)

    def coupe(tag, nom, chemin):
        raise ConnectionError("GitHub injoignable (simulé)")

    monkeypatch.setattr(CEL, "telecharger_https", coupe)
    with pytest.raises(CoffreIncomplet):
        _bilan(racine)


def test_un_shard_absent_jamais_mis_en_ligne_reste_rejete_comme_avant(tmp_path):
    racine, rels = _coffre(tmp_path, ("gz", "zst"))
    (racine / rels[1]).unlink()
    assert _bilan(racine) == ("PARTIAL", 1, 1, 3)
