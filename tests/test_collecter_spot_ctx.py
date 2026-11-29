"""Collecteur des prix au comptant : il archive des faits, jamais une valeur inventée, et ne touche pas au réseau en test."""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import collecter_spot_ctx as S  # noqa: E402

REPONSE = [
    {"tokens": [{"name": "USDC", "index": 0}, {"name": "UBTC", "index": 197}, {"name": "PETIT", "index": 5},
                {"name": "VIDE", "index": 6}],
     "universe": [{"tokens": [197, 0], "name": "@142", "index": 142}, {"tokens": [5, 0], "name": "@9", "index": 9},
                  {"tokens": [6, 0], "name": "@10", "index": 10}, {"tokens": [99, 0], "name": "@11", "index": 11}]},
    [{"coin": "@142", "markPx": "60029.0", "midPx": "60028.5", "dayNtlVlm": "17733002.3"},
     {"coin": "@9", "markPx": "1.5", "midPx": "1.5", "dayNtlVlm": "500.0"},             # trop peu traité
     {"coin": "@10", "markPx": "2.0", "midPx": None, "dayNtlVlm": "250000.0"},          # carnet vide d'un côté
     {"coin": "@11", "markPx": "3.0", "midPx": "3.0", "dayNtlVlm": "900000.0"}],        # jeton inconnu : écarté
]


def test_le_parseur_garde_les_noms_natifs_et_ecarte_ce_qui_est_illisible():
    p = S.parser_spot(REPONSE)
    assert set(p) == {"@142", "@10"}
    assert p["@142"] == {"base": "UBTC", "cote": "USDC", "mark": 60029.0, "mid": 60028.5, "vol24h": 17733002.3}
    assert p["@10"]["mid"] is None and p["@10"]["mark"] == 2.0          # milieu absent : None, jamais le prix de marque
    assert S.parser_spot(None) == {} and S.parser_spot([{}, []]) == {}


def test_une_passe_ajoute_au_fichier_du_jour_sans_reseau(tmp_path):
    appels = []

    def poster(charge):
        appels.append(charge)
        return REPONSE

    jour = 1_795_000_000.0
    assert S.une_passe(tmp_path, poster=poster, now=jour) == 2
    assert S.une_passe(tmp_path, poster=poster, now=jour + 60) == 2
    assert appels == [{"type": "spotMetaAndAssetCtxs"}] * 2
    fichiers = sorted((tmp_path / S.DOSSIER).glob("spot_ctx_*.jsonl"))
    assert len(fichiers) == 1                                           # même jour UTC : même fichier, en ajout
    lignes = [json.loads(x) for x in fichiers[0].read_text(encoding="utf-8").splitlines()]
    assert len(lignes) == 4 and lignes[0]["paire"] == "@142" and lignes[0]["read_only"] is True
    assert lignes[0]["real_execution"] is False and lignes[2]["ts_ms"] - lignes[0]["ts_ms"] == 60_000
    assert json.loads((tmp_path / S.HEARTBEAT).read_text(encoding="utf-8"))["paires"] == 2


def test_un_reseau_en_panne_n_archive_rien(tmp_path):
    def poster(charge):
        raise OSError("réseau coupé")

    assert S.une_passe(tmp_path, poster=poster) == 0
    assert not (tmp_path / S.DOSSIER).exists()
