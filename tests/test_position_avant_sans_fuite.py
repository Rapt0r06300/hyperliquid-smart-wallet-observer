"""Fuite temporelle mesurée le 10/12/2026 (00:04) : un fill lit la position qu'il a lui-même créée.

``positions_depuis_les_fills`` date chaque observation à l'instant ``ts_ms`` du fill et lui donne la position APRÈS
ce fill. ``position_avant`` garde la dernière observation AU PLUS TARD à l'instant demandé (égalité comprise). Pour la
copie ``fills_forward`` du MÊME fill (sans ``start_position``), elle rend donc la position d'après : un fill qui OUVRE
une position est lu comme un renforcement (``ADD``), la seule action que copie la politique.

Mesure, tranche 3 du plan du 9/12 (3 h) : 37 233 fills d'ouverture classés par la série, dont 36 150 (97 %) par une
observation à la même milliseconde ; en ne lisant que le passé STRICT, 4 883 deviennent « position inconnue » et 4
« OPEN » : 4 887 faux ADD (13 %). Outil : ``mesure_egalite_position.py`` (dossier temporaire du travail).

Correctif attendu (une ligne, ``copy_vault_coffre_vers_labo.position_avant``) : ``bisect_left`` au lieu de
``bisect_right`` — une observation à la même milliseconde qu'un fill ne peut pas être connue avant lui. Essayé sur une
copie du code : ce test passe, et 79 des 80 autres tests qui lisent ``position_avant`` restent verts. Le seul qui
rougit est ``tests/test_action_du_leader.py::test_la_position_ne_regarde_jamais_apres_le_fill``, dont la seconde
assertion dit l'inverse (« pile à l'instant du fill, la position lui est bien antérieure ») : elle date d'avant les
positions DÉRIVÉES des fills (qui valent l'après) et doit être retournée avec le correctif.

Ce fichier est en cours de modification par un autre (changement non commité du 9/12 19:20) : il n'est pas touché ici.
Le test est donc marqué ``xfail`` STRICT : le jour où le correctif arrive, il passe, ``strict`` le fait rougir, et il ne
reste qu'à retirer la marque.

10/12/2026, 18:40 — correctif appliqué (Florent : « fais tout ») : marque ``xfail`` retirée, le test est un test normal.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.backtesting import copy_vault_coffre_vers_labo as C  # noqa: E402
from hl_observer.backtesting import copy_vault_position_derivee as D  # noqa: E402

T = 1_795_068_000_123


def _series_du_jumeau(monkeypatch, tmp_path: Path) -> dict:
    """La série dérivée du jumeau ``fills_backfill`` d'un fill d'OUVERTURE : position 0 -> 2 à l'instant T."""
    index = tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text('{"shards": [{"famille": "fills_backfill"}]}', encoding="utf-8")
    jumeau = {"start_position": 0.0, "sz": 2.0, "signe": 1, "ts_ms": T, "vault": "0xleader", "coin": "BTC"}

    import hl_observer.backtesting.coffre_tranches as vrai
    monkeypatch.setattr(vrai, "selectionner", lambda _tous, **_kw: {"shards": [{"famille": "fills_backfill"}]})
    monkeypatch.setattr(vrai, "flux", lambda _racine, _shards, **_kw: iter([jumeau]))
    series, _audit = D.positions_depuis_les_fills(tmp_path, debut_ms=0, fin_ms=10**15)
    return series


def test_la_serie_derivee_porte_bien_la_position_d_apres(monkeypatch, tmp_path: Path) -> None:
    assert _series_du_jumeau(monkeypatch, tmp_path) == {("0xleader", "BTC"): [(T, 2.0)]}


def test_un_fill_ne_lit_pas_la_position_qu_il_a_lui_meme_creee(monkeypatch, tmp_path: Path) -> None:
    series = _series_du_jumeau(monkeypatch, tmp_path)
    # le leader n'avait RIEN d'observé avant T : la seule information vient du fill lui-même
    assert C.position_avant(series, vault="0xleader", coin="BTC", instant_ms=T) is None


def test_une_milliseconde_plus_tard_la_position_d_apres_est_connue(monkeypatch, tmp_path: Path) -> None:
    series = _series_du_jumeau(monkeypatch, tmp_path)
    assert C.position_avant(series, vault="0xleader", coin="BTC", instant_ms=T + 1) == 2.0
