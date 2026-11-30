"""Compteur d'erreurs : jamais de vieux plantage recompté, « échecs 0 » n'est pas une erreur, rotation gérée."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import compteur_erreurs as C  # noqa: E402


def test_les_categories_ne_confondent_pas_zero_echec_et_un_echec():
    assert C.classer("[vaults] 300 ecrits pour 150 leaders (echecs 0)") is None
    assert C.classer("[vaults] 298 ecrits (echecs 2)") == "echec"
    assert C.classer("Traceback (most recent call last):") == "plantage"
    assert C.classer("ValueError: bad") == "plantage"
    assert C.classer("[userfills] socket A reconnect (sent 1011)") == "reconnexion"
    assert C.classer("HTTP 429 trop de requetes") == "refus"
    assert C.classer("tout va bien") is None


def test_seuls_les_octets_nouveaux_comptent_et_la_rotation_repart_du_debut(tmp_path):
    logs = tmp_path / C.LOGS
    logs.mkdir(parents=True)
    f = logs / "a.log"
    f.write_text("Traceback (most recent call last):\nancien\n", encoding="utf-8")
    premier = C.compter(tmp_path, ecrire=True, now=1.0)
    assert premier["premier_passage"] and premier["total"] == {}                 # le passé n'est jamais rejoué
    with f.open("a", encoding="utf-8") as h:
        h.write("ok\nKeyError: x\n(echecs 3)\nreconnect\n")
    deux = C.compter(tmp_path, ecrire=True, now=2.0)
    assert deux["total"] == {"plantage": 1, "echec": 1, "reconnexion": 1}
    assert C.compter(tmp_path, ecrire=True, now=3.0)["total"] == {}              # rien de nouveau
    f.write_text("ECHEC\n", encoding="utf-8")                                   # journal tourné : plus court qu'avant
    assert C.compter(tmp_path, ecrire=True, now=4.0)["total"] == {"echec": 1}
    assert C.depuis(tmp_path, 10.0, now=4.5) == {"plantage": 1, "echec": 2, "reconnexion": 1}
