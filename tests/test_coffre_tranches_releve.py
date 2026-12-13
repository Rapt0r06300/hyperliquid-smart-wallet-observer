"""Relevé des lignes d'un morceau déjà lu : `flux` ne redécode plus ce qu'il va écarter (12/12/2026).

Mesure du 12/12/2026 sur une tranche de 3 h de la phase 1 : 9,7 millions de lignes décodées en JSON pour en
garder 550 000. Un morceau `fills_forward` de rattrapage couvre 63 heures (484 Mo compressés) : chacune des
~21 tranches de ces 63 heures le décodait en entier. Après une lecture complète et valide, `flux` retient
l'heure et le marché de chaque ligne ; les lectures suivantes du même fichier (même signature, même famille)
ne décodent plus que les lignes gardées.

Ces tests exigent que le résultat soit IDENTIQUE à une lecture sans relevé : mêmes lignes, même ordre, mêmes
compteurs, mêmes refus. Seul le travail fait change.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.backtesting import coffre_tranches as T  # noqa: E402

T0 = 1_790_000_000_000


@pytest.fixture(autouse=True)
def _releves_vides():
    T._RELEVES.clear()
    yield
    T._RELEVES.clear()


def _ecrire(tmp_path: Path, nom: str, lignes: list, *, famille: str = "fills_forward") -> dict:
    rel = f"runtime/coffre_certifie/local/shards/{famille}/{nom}.jsonl.gz"
    chemin = tmp_path / rel
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(chemin, "wt", encoding="utf-8") as fh:
        for ligne in lignes:
            fh.write((ligne if isinstance(ligne, str) else json.dumps(ligne)) + "\n")
    return {"famille": famille, "shard": rel, "sha256": hashlib.sha256(chemin.read_bytes()).hexdigest()}


def _lire(tmp_path, entree, **options):
    compteurs: dict = {}
    try:
        lignes = list(T.flux(tmp_path, [entree], compteurs=compteurs, **options))
        erreur = None
    except T.TrancheInvalide as exc:
        lignes, erreur = None, str(exc)
    return lignes, compteurs, erreur


def _sans_releve(tmp_path, entree, **options):
    T._RELEVES.clear()
    resultat = _lire(tmp_path, entree, **options)
    T._RELEVES.clear()
    return resultat


def _fill(coin, ts, **autres):
    return {"coin": coin, "ts_ms": ts, "px": 1.5, "sz": 0.1, "dir": "Open Long", "hash": f"h{coin}{ts}", **autres}


LIGNES = [_fill("BTC" if i % 3 else "ETH", T0 + (i * 7919) % 200) for i in range(120)] + ["", "   "] + [
    _fill("SOL", T0 + 50), _fill("BTC", T0 + 199)]

OPTIONS = [
    {"famille": "fills_forward"},
    {"famille": "fills_forward", "debut_ms": T0 + 20, "fin_ms": T0 + 60},
    {"famille": "fills_forward", "debut_ms": T0 + 20, "fin_ms": T0 + 60, "coins": ["BTC"]},
    {"famille": "fills_forward", "coins": ["SOL", "ETH"]},
    {"famille": "fills_forward", "debut_ms": T0 + 500, "fin_ms": T0 + 900},
    {"famille": "fills_forward", "debut_ms": T0 + 199, "fin_ms": T0 + 199, "coins": ["BTC", "ADA"]},
]


@pytest.mark.parametrize("options", OPTIONS)
def test_une_lecture_par_le_releve_rend_exactement_la_lecture_sans_releve(tmp_path, options):
    entree = _ecrire(tmp_path, "rattrapage", LIGNES)
    attendu = _sans_releve(tmp_path, entree, **options)

    _lire(tmp_path, entree, famille="fills_forward")          # lecture complète : le relevé est pris
    assert len(T._RELEVES) == 1
    obtenu = _lire(tmp_path, entree, **options)

    assert obtenu == attendu


def test_le_releve_ne_redecode_que_les_lignes_gardees(tmp_path, monkeypatch):
    entree = _ecrire(tmp_path, "rattrapage", LIGNES)
    _lire(tmp_path, entree, famille="fills_forward")
    appels = {"n": 0}
    vrai = json.loads

    def compter(*args, **kwargs):
        appels["n"] += 1
        return vrai(*args, **kwargs)

    monkeypatch.setattr(T.json, "loads", compter)
    lignes, compteurs, erreur = _lire(tmp_path, entree, famille="fills_forward", debut_ms=T0 + 20, fin_ms=T0 + 60,
                                      coins=["BTC"])

    assert erreur is None and lignes
    # une fois pour lire la ligne gardée, une fois pour la rendre depuis le tampon : rien pour les autres
    assert appels["n"] == 2 * len(lignes)
    assert compteurs["lignes_hors_coin"] + compteurs["lignes_hors_fenetre"] + len(lignes) == 122


def test_une_ligne_non_datable_hors_marche_empeche_le_releve_et_garde_les_refus(tmp_path):
    lignes = [_fill("BTC", T0 + 1), {"coin": "ETH", "px": 1.0}, _fill("BTC", T0 + 2)]
    entree = _ecrire(tmp_path, "trou", lignes)

    accepte = _lire(tmp_path, entree, famille="fills_forward", coins=["BTC"])
    assert accepte[2] is None and len(accepte[0]) == 2
    assert T._RELEVES == {}                                   # jamais un relevé d'un morceau pas entièrement valide
    refuse = _lire(tmp_path, entree, famille="fills_forward")
    assert refuse[2] is not None
    assert any(r["motif"] == "HORLOGE_NON_ATTRIBUABLE" for r in refuse[1]["shards_refuses"])
    assert refuse == _sans_releve(tmp_path, entree, famille="fills_forward")


@pytest.mark.parametrize("ligne", ["{bad", "null", "{\"ts_ms\": 5}"])
def test_un_morceau_refuse_n_est_jamais_releve(tmp_path, ligne):
    entree = _ecrire(tmp_path, "refuse", [_fill("BTC", T0), ligne, _fill("BTC", T0 + 1)])

    premier = _lire(tmp_path, entree, famille="fills_forward")
    second = _lire(tmp_path, entree, famille="fills_forward")

    assert premier[2] is not None and premier == second
    assert T._RELEVES == {}


def test_un_morceau_reecrit_est_relu_en_entier(tmp_path):
    entree = _ecrire(tmp_path, "change", [_fill("BTC", T0 + i) for i in range(10)])
    _lire(tmp_path, entree, famille="fills_forward")
    chemin = tmp_path / entree["shard"]
    vieux = chemin.stat()

    entree = _ecrire(tmp_path, "change", [_fill("ETH", T0 + i) for i in range(12)])
    os.utime(chemin, ns=(vieux.st_atime_ns, vieux.st_mtime_ns + 1_000_000_000))
    lignes, _compteurs, erreur = _lire(tmp_path, entree, famille="fills_forward", coins=["ETH"])

    assert erreur is None and len(lignes) == 12 and {ligne["coin"] for ligne in lignes} == {"ETH"}


def test_le_releve_depend_de_la_famille_et_de_son_horloge(tmp_path):
    lignes = [{"coin": "BTC", "ts_ms": T0 + i, "received_at_ms": T0 + 1000 - i, "szi": 1.0} for i in range(30)]
    entree = _ecrire(tmp_path, "deux_horloges", lignes)
    entree_position = {**entree, "famille": "position"}
    options = {"debut_ms": T0 + 980, "fin_ms": T0 + 995}

    attendu = _sans_releve(tmp_path, entree_position, famille="position", **options)
    _lire(tmp_path, entree, famille="fills_forward")
    obtenu = _lire(tmp_path, entree_position, famille="position", **options)

    assert obtenu == attendu and len(obtenu[0]) == 16


def test_les_releves_restent_bornes_en_memoire(tmp_path, monkeypatch):
    entrees = [_ecrire(tmp_path, f"m{n}", [_fill("BTC", T0 + i) for i in range(200)]) for n in range(4)]
    monkeypatch.setattr(T, "MAX_OCTETS_RELEVES", 2 * 200 * 12 + 100)

    for entree in entrees:
        _lire(tmp_path, entree, famille="fills_forward")

    assert len(T._RELEVES) == 2
    assert sum(releve.octets for releve in T._RELEVES.values()) <= T.MAX_OCTETS_RELEVES
    for entree in entrees:                                    # un relevé oublié se relit simplement en entier
        assert _lire(tmp_path, entree, famille="fills_forward", debut_ms=T0 + 5, fin_ms=T0 + 9)[0] == [
            _fill("BTC", T0 + i) for i in range(5, 10)]


def test_un_morceau_trop_gros_pour_le_budget_n_est_pas_releve(tmp_path, monkeypatch):
    entree = _ecrire(tmp_path, "gros", [_fill("BTC", T0 + i) for i in range(500)])
    monkeypatch.setattr(T, "MAX_OCTETS_RELEVES", 1000)

    lignes, _compteurs, erreur = _lire(tmp_path, entree, famille="fills_forward")

    assert erreur is None and len(lignes) == 500 and T._RELEVES == {}
