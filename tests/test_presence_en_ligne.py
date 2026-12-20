"""Tâche H de Grok Bot (15/12/2026) : un fichier retiré du disque et inscrit en ligne à l'identique n'est plus « absent ».

Grok n'avait pas ``coffre_en_ligne`` (il n'était que sur ce PC) : ces tests passent par le VRAI module et le VRAI
format d'index (une ligne par pièce : tag, piece, sha256_piece, fichiers[chemin, octets, sha256]).
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))
sys.path.insert(0, str(RACINE / "tools"))

import verifier_store_ticks as V  # noqa: E402

from hl_observer.datasets import coffre_en_ligne as CEL  # noqa: E402
from hl_observer.datasets.presence_en_ligne import VueEnLigne  # noqa: E402

PARTI = "runtime/coffre_certifie/local/shards/fills/parti.jsonl.zst"
TICK = "runtime/data/market_ticks/hyperliquid/trades/BTC/shards/ticks.1-2.3.jsonl.gz"


def _inscrire(racine: Path, fichiers: list[dict], *, index: Path = CEL.INDEX) -> None:
    chemin = racine / index
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("a", encoding="utf-8", newline="\n") as sortie:
        sortie.write(json.dumps({"tag": "coffre-local-fills", "piece": "fills__2026-11-18__p1.tar",
                                 "sha256_piece": "b" * 64, "taille_piece": 10, "fichiers": fichiers}) + "\n")


def test_la_vue_lit_le_vrai_index_en_ligne_et_exige_empreinte_et_taille(tmp_path):
    _inscrire(tmp_path, [{"chemin": PARTI, "octets": 7, "sha256": "A" * 64}])
    _inscrire(tmp_path, [{"chemin": TICK, "octets": 3, "sha256": "c" * 64}], index=CEL.INDEX_TICKS)
    vue = VueEnLigne(tmp_path)
    assert vue.active and vue.raison is None
    assert vue.compte(PARTI, sha256="a" * 64, octets=7)
    assert vue.compte(tmp_path / TICK, sha256="c" * 64, octets=3)
    assert not vue.compte(PARTI, sha256="a" * 64, octets=8)
    assert not vue.compte(PARTI, sha256="d" * 64, octets=7)
    assert not vue.compte(PARTI, sha256=None, octets=7)
    (tmp_path / PARTI).parent.mkdir(parents=True)
    (tmp_path / PARTI).write_bytes(b"1234567")
    assert not vue.compte(PARTI, sha256="a" * 64, octets=7), "un fichier encore sur le disque reste à l'audit disque"


def test_un_index_en_ligne_illisible_ne_compte_rien_et_le_dit(tmp_path):
    _inscrire(tmp_path, [{"chemin": PARTI, "octets": 7, "sha256": "a" * 64}])
    with (tmp_path / CEL.INDEX).open("a", encoding="utf-8") as sortie:
        sortie.write(json.dumps({"tag": "x", "piece": "y"}) + "\n")  # entrée incomplète : lire_index lève
    vue = VueEnLigne(tmp_path)
    assert vue.active and not vue.compte(PARTI, sha256="a" * 64, octets=7)
    assert vue.champs_raison()["index_en_ligne_indisponible"].startswith("LECTURE_INDEX_EN_LIGNE_EN_ERREUR")


def test_sans_index_en_ligne_la_vue_est_inactive(tmp_path):
    vue = VueEnLigne(tmp_path)
    assert not vue.active and vue.champs_raison() == {} and not vue.compte(PARTI, sha256="a" * 64)


def _etat_ticks(racine: Path, lignes: list[tuple[str, str, int, int, str]]) -> sqlite3.Connection:
    cnx = sqlite3.connect(":memory:")
    cnx.execute("CREATE TABLE shards (chemin TEXT PRIMARY KEY, sha256 TEXT, octets INTEGER, present INTEGER, "
                "statut TEXT)")
    cnx.executemany("INSERT INTO shards VALUES (?,?,?,?,?)", lignes)
    return cnx


def test_les_ticks_partis_en_ligne_ne_sont_plus_des_absents_mais_une_anomalie_le_reste(tmp_path):
    autre = TICK.replace("ticks.1-2.3", "ticks.4-5.6")
    anomalie = TICK.replace("ticks.1-2.3", "ticks.7-8.9")
    cnx = _etat_ticks(tmp_path, [(TICK, "c" * 64, 3, 0, "OK"), (autre, "e" * 64, 5, 0, "OK"),
                                 (anomalie, "f" * 64, 9, 0, "INVALIDE")])
    assert V._absents_en_ligne(tmp_path, cnx) == {}, "sans index en ligne : rapport inchangé"
    _inscrire(tmp_path, [{"chemin": TICK, "octets": 3, "sha256": "c" * 64},
                         {"chemin": anomalie, "octets": 9, "sha256": "f" * 64}], index=CEL.INDEX_TICKS)
    assert V._absents_en_ligne(tmp_path, cnx) == {"shards_en_ligne": 1, "octets_en_ligne": 3}


def test_l_audit_de_l_index_local_ne_plante_plus_sur_un_index_en_ligne_illisible(tmp_path):
    # Avant H, la porte locale du 15/12 (16:07) laissait remonter l'erreur de lire_index : tout le recensement
    # s'arrêtait. Maintenant l'alerte reste (shard absent) et la raison est écrite.
    from hl_observer.datasets import recensement_donnees as R

    store = tmp_path / "runtime/coffre_certifie/local/shards/fills"
    store.mkdir(parents=True)
    (tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json").write_text(json.dumps({"shards": [
        {"shard": PARTI, "octets": 7, "sha256": hashlib.sha256(b"1234567").hexdigest()}], "shards_remplaces": []}),
        encoding="utf-8")
    (tmp_path / CEL.INDEX).parent.mkdir(parents=True)
    (tmp_path / CEL.INDEX).write_text(json.dumps({"tag": "x"}) + "\n", encoding="utf-8")
    local = R.recenser(tmp_path, verifier_sha=True)["magasins_non_verifies"]["runtime/coffre_certifie/local"][
        "inventaire_physique"]["réconciliation_local_index"]
    assert local["shards_actifs_absents"] == 1 and local["shards_actifs_en_ligne"] == 0
    assert local["index_en_ligne_indisponible"].startswith("LECTURE_INDEX_EN_LIGNE_EN_ERREUR")
    assert local["statut"] == "ÉCARTS_PHYSIQUES_DÉTECTÉS"
