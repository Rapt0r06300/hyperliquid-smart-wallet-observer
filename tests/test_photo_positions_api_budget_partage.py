"""La photo des positions PARTAGE l'API avec les collecteurs (19/12/2026).

Mesuré le 19/12 à 22:10 : les collecteurs rallumés le 16/12 déclarent ~880 des 1 200 de poids par minute de l'IP
(``runtime/data/rest_budget.json``). La photo allait à 1 000 par minute (80 % du budget) : branchée telle quelle dans le
téléchargement du pilote, elle aurait fait refuser (429) les requêtes des collecteurs pendant ~20 min chaque jour.
Elle prend maintenant le reste du budget, jamais moins qu'un plancher qui la fait finir en moins de 3 h, et relit le
budget en route. Faux réseau et fausse horloge en mémoire.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "src", ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import photo_positions_api as PA  # noqa: E402

MAINTENANT_S = 1_797_714_000.0


def _budget(root: Path, sources: dict[str, tuple[float, float]]) -> None:
    """sources : nom -> (poids par minute, âge en secondes)."""
    chemin = root / "runtime" / "data" / "rest_budget.json"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps({nom: {"poids_par_min_moyen": p, "ts_ms": int((MAINTENANT_S - age) * 1000)}
                                  for nom, (p, age) in sources.items()}), encoding="utf-8")


def test_sans_budget_connu_le_rythme_reste_celui_de_toujours(tmp_path):
    assert PA.pause_selon_le_budget(tmp_path, maintenant_s=MAINTENANT_S) == PA.PAUSE_S


def test_collecteurs_gourmands_la_photo_prend_le_plancher_sans_depasser_le_budget(tmp_path):
    _budget(tmp_path, {"collecter_vaults": (288.0, 10), "collecter_userfills_poll": (240.0, 10),
                       "garde_rest_ws": (133.3, 20), "backfill_vault_fills": (120.0, 5),
                       "metaorder_shadow": (73.4, 30), "collecter_allmids": (26.0, 5)})
    pause = PA.pause_selon_le_budget(tmp_path, maintenant_s=MAINTENANT_S)
    photo_par_min = PA.POIDS * 60.0 / pause
    assert photo_par_min == PA.PLANCHER_POIDS_MIN                      # le reste (~100) est sous le plancher
    assert 880.7 + photo_par_min <= PA.BUDGET_POIDS_MIN                # jamais au-delà de l'IP avec la mesure du jour
    assert 9_848 * pause / 3600 < 3.0                                  # la photo du jour finit en moins de 3 h


def test_budget_libre_la_photo_prend_le_reste_moins_la_marge(tmp_path):
    _budget(tmp_path, {"collecter_vaults": (300.0, 10)})
    pause = PA.pause_selon_le_budget(tmp_path, maintenant_s=MAINTENANT_S)
    attendu = PA.BUDGET_POIDS_MIN - 300.0 - PA.MARGE_POIDS_MIN
    assert abs(PA.POIDS * 60.0 / pause - attendu) < 1e-6
    assert pause >= PA.PAUSE_S                                         # jamais plus vite qu'avant


def test_une_mesure_perimee_ou_la_photo_elle_meme_ne_comptent_pas(tmp_path):
    _budget(tmp_path, {"collecter_vaults": (900.0, 3600), PA.SOURCE_BUDGET: (1000.0, 5)})
    assert PA.pause_selon_le_budget(tmp_path, maintenant_s=MAINTENANT_S) == PA.PAUSE_S


def test_budget_illisible_le_plancher_protege_les_collecteurs(tmp_path):
    chemin = tmp_path / "runtime" / "data" / "rest_budget.json"
    chemin.parent.mkdir(parents=True)
    chemin.write_text("{pas du json", encoding="utf-8")
    pause = PA.pause_selon_le_budget(tmp_path, maintenant_s=MAINTENANT_S)
    assert PA.POIDS * 60.0 / pause == PA.PLANCHER_POIDS_MIN            # illisible : on suppose l'IP occupée


def test_la_photo_relit_le_rythme_en_route(tmp_path):
    vus: list[int] = []
    ms = [1_797_190_000_000]

    def pause() -> float:
        vus.append(len(vus))
        return 0.5

    def demander(adresse: str) -> dict:
        return {"marginSummary": {"accountValue": "1"}, "time": ms[0], "assetPositions": []}

    def dormir(s: float) -> None:
        ms[0] += int(s * 1000)
    adresses = {f"0x{i:04x}" for i in range(2 * PA.RELIRE_LE_BUDGET_TOUS_LES + 1)}
    PA.photo(tmp_path, adresses, demander=demander, maintenant_ms=lambda: ms[0], dormir=dormir, pause_s=pause)
    assert len(vus) == 3                                               # au départ, puis tous les N comptes
    duree_s = (ms[0] - 1_797_190_000_000) / 1000
    assert duree_s >= 0.5 * (len(adresses) - 1)                        # le rythme relu est bien tenu
