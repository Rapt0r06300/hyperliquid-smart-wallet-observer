"""Historical negative measurement and validation of the current calibration artifact.

POURQUOI CE FICHIER EXISTE
--------------------------
`conftest.py` fait pointer TOUS les tests vers une table TEST_FIXTURE a edge positif, pour
qu'ils puissent exercer la mecanique en aval du verrou. C'est necessaire -- mais ca cree un
angle mort : plus personne ne regarde la VRAIE table.

Ce test lit la table active et protège son intégrité structurelle. Il ne doit pas figer le signe
du prochain résultat : une nouvelle mesure positive ou négative doit pouvoir être examinée.

LE FAIT (mesure hors echantillon le 2026-07-11, 3 572 observations)
-------------------------------------------------------------------
    age 5-15 s    edge = -2,17 bps   (302 obs)
    age 15-60 s   edge = -0,56 bps   (1 582 obs)
    age 60-300 s  edge = -0,23 bps   (1 688 obs)

Ces valeurs sont un résultat historique sur cette fenêtre et ce protocole, pas une loi
permanente du marché. Elles ne démontrent ni rentabilité future ni absence définitive d'edge.

CE QUE CE TEST DEFEND
---------------------
Ce contrôle vérifie que la table est lisible, datée, non-fixture, à échantillon suffisant et
que ses bandes sont cohérentes. Il ne constitue pas une preuve économique : toute nouvelle
mesure positive doit encore passer les validations causales, OOS, coûts et PAPER du dépôt.

Aucun reseau, aucun ordre : on lit un fichier JSON.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
TABLE_REELLE = RACINE / "runtime" / "calibration" / "empirical_edge.json"


def _table() -> dict:
    if not TABLE_REELLE.exists():
        pytest.skip("pas de table d'edge mesuree sur cette machine -- rien a verifier")
    return json.loads(TABLE_REELLE.read_text(encoding="utf-8"))


def test_live_calibration_is_well_formed_without_sign_lock() -> None:
    """Protect evidence quality without forcing the future result to be negative."""
    table = _table()
    bands = table.get("bands") or []
    assert bands, "une calibration sans bande mesurée ne peut pas servir de mesure"
    assert isinstance(table.get("source"), str) and table["source"].strip()
    assert "TEST_FIXTURE" not in table["source"]
    assert table.get("real_execution") is False
    measured_at = table.get("measured_at")
    assert isinstance(measured_at, str) and measured_at
    timestamp = datetime.fromisoformat(measured_at.replace("Z", "+00:00"))
    assert timestamp.tzinfo is not None and timestamp.utcoffset() is not None

    minimum_sample = int(table.get("min_sample_size") or 200)
    previous_max = -1.0
    for band in bands:
        age_min = float(band["age_min_ms"])
        age_max = float(band["age_max_ms"])
        edge = float(band["edge_bps"])
        assert math.isfinite(age_min) and age_min >= 0
        assert math.isfinite(age_max) and age_max > age_min
        assert age_min >= previous_max, "les bandes d'âge doivent être ordonnées et disjointes"
        assert math.isfinite(edge)
        assert int(band["sample_size"]) >= minimum_sample
        assert int(band.get("horizon_ms", table.get("horizon_ms", 0))) > 0
        previous_max = age_max


def test_chaque_bande_repose_sur_un_echantillon_suffisant() -> None:
    """Un edge mesure sur 12 trades n'est pas une mesure : c'est du bruit avec un decimal."""
    table = _table()
    mini = int(table.get("min_sample_size") or 200)
    maigres = [
        b for b in (table.get("bands") or [])
        if int(b.get("sample_size", 0)) < mini
    ]
    assert not maigres, (
        f"bande(s) sous le seuil de {mini} observations : {maigres}. "
        "Une bande maigre laisse passer du bruit deguise en science -- et c'est exactement "
        "comme ca qu'on se refabrique un edge."
    )


def test_la_table_reelle_n_est_JAMAIS_un_TEST_FIXTURE() -> None:
    """Le garde-fou anti-confusion : LIVE et TEST_FIXTURE ne doivent jamais se melanger.

    Si quelqu'un copie la fixture de test par-dessus la table de production, le bot se
    remettrait a ouvrir des positions sur un edge INVENTE de 60 bps. Ce test l'interdit.
    """
    table = _table()
    assert "TEST_FIXTURE" not in str(table.get("source", "")), (
        "la table de PRODUCTION porte source=TEST_FIXTURE : quelqu'un a copie la fixture "
        "de test par-dessus la mesure reelle. Le bot ouvrirait alors des positions sur un "
        "edge INVENTE. C'est exactement l'edge fabrique qu'on a passe des semaines a tuer."
    )
    assert table.get("real_execution") is False, (
        "`real_execution` doit rester false : cette table ne sert QU'A la simulation paper"
    )
