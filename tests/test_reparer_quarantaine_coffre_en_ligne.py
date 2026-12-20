"""D3 de l'audit D (Grok Bot, 15/12/2026) : ``reparer_quarantaine.retirer_ce_que_le_coffre_a`` et le coffre sur GitHub.

Vérifié par Claude le 15/12/2026, sans changer le code : le morceau est ouvert par ``ouvrir_lecture``, qui ramène
lui-même un fragment du coffre inscrit en ligne et absent du disque. Une ligne déjà au coffre est donc retirée de la
quarantaine même quand son morceau est parti sur GitHub. Si le morceau ne revient pas, il est compté
« shard_illisible » et la ligne reste à verser : pas de perte, puisque le scelleur arbitre les doublons et refuse quand
ses propres morceaux manquent (C3 de l'audit).
"""
from __future__ import annotations

import gzip
import importlib.util
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import reparer_quarantaine as RQ  # noqa: E402

from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402

spec = importlib.util.spec_from_file_location("dvr_d3", RACINE / "tools" / "donnees_vers_releases.py")
DV = importlib.util.module_from_spec(spec)
sys.modules["dvr_d3"] = DV                     # une dataclass veut son module inscrit
spec.loader.exec_module(DV)

NOW, FAMILLE = 1_795_000_000_000, "trades_marche"
REL = f"runtime/coffre_certifie/local/shards/{FAMILLE}/aujourd_hui.jsonl.gz"


def _trade(tid: int) -> dict:
    return {"schema_version": "hypersmart.copy_vault_trades.v1", "coin": "ZEC", "exchange_ts_ms": NOW,
            "received_at_ms": NOW + 108, "price": 954.39, "size": 0.02, "aggressor_side": "BUY",
            "hash": f"0x{tid:04x}", "tid": tid, "source": "HYPERLIQUID_TRADES_WS"}


def _coffre_puis_en_ligne(root: Path, nuage: Path) -> dict:
    (root / REL).parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(root / REL, "wt", encoding="utf-8") as g:
        g.write(json.dumps(_trade(1)) + "\n")
    (root / RQ.INDEX).parent.mkdir(parents=True, exist_ok=True)
    (root / RQ.INDEX).write_text(json.dumps({"shards": [{"famille": FAMILLE, "shard": REL, "ts_min_ms": NOW - 3_600_000,
                                                          "ts_max_ms": NOW}]}), encoding="utf-8")
    paquet = DV.Paquet("coffre-local-trades_marche", "trades_marche__x__p1.tar", [REL], (root / REL).stat().st_size)
    emballe = DV.emballer(root, paquet, nuage / paquet.nom)
    (root / CEL.INDEX).parent.mkdir(parents=True, exist_ok=True)
    (root / CEL.INDEX).write_text(json.dumps({"tag": paquet.tag, "piece": paquet.nom, "sha256_piece": emballe["sha256"],
                                              "taille_piece": emballe["taille"], "fichiers": emballe["fichiers"]}) + "\n",
                                  encoding="utf-8")
    (root / REL).unlink()
    return {FAMILLE: {RQ._empreinte(RQ.C.identite(x, FAMILLE)): (NOW, "lane") for x in (_trade(1), _trade(2))}}


def test_une_ligne_deja_au_coffre_parti_sur_github_est_quand_meme_retiree(tmp_path, monkeypatch):
    par = _coffre_puis_en_ligne(tmp_path / "depot", tmp_path / "nuage")
    monkeypatch.setattr(CEL, "telecharger_https", lambda tag, nom, chemin: shutil.copyfile(tmp_path / "nuage" / nom, chemin))
    bilan: Counter = Counter()
    RQ.retirer_ce_que_le_coffre_a(tmp_path / "depot", par, bilan)
    assert len(par[FAMILLE]) == 1 and bilan[f"deja_au_coffre:{FAMILLE}"] == 1
    assert bilan[f"shard_illisible:{FAMILLE}"] == 0 and (tmp_path / "depot" / REL).is_file()


def test_un_morceau_qui_ne_revient_pas_est_dit_illisible_et_la_ligne_reste_a_verser(tmp_path, monkeypatch):
    par = _coffre_puis_en_ligne(tmp_path / "depot", tmp_path / "nuage")

    def coupe(tag, nom, chemin):
        raise ConnectionError("GitHub injoignable (simulé)")

    monkeypatch.setattr(CEL, "telecharger_https", coupe)
    bilan: Counter = Counter()
    RQ.retirer_ce_que_le_coffre_a(tmp_path / "depot", par, bilan)
    assert len(par[FAMILLE]) == 2 and bilan[f"shard_illisible:{FAMILLE}"] == 1
