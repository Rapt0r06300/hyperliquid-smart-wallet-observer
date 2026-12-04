"""Bougies du COMPTANT Hyperliquid, rattrapées par le Certificateur et rangées dans leur PROPRE famille (4/12/2026).

Florent, le 4/12/2026 : « On ne peut pas le réparer avec rattrapage cmd via certification ? » — « Les cotations au
comptant » — « Oui ». Hyperliquid ne garde aucun historique des prix acheteur/vendeur : le rattrapage ne peut ramener que
les BOUGIES (prix et volume), jusqu'à 5 000 en arrière (≈ 208 jours en bougies d'une heure). Elles vont dans une famille
à part, ``candle_comptant`` : mêlées aux bougies des contrats, elles doubleraient HYPE, BTC… dans les études qui
comparent les marchés entre eux.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import rattrapage_comptant as R  # noqa: E402
import sceller_coffre_local as S  # noqa: E402

from hl_observer.datasets import coffre_certifie as CC  # noqa: E402

H = 3_600_000


def test_le_certificateur_range_les_bougies_du_comptant_dans_leur_propre_famille() -> None:
    assert CC.detecter_famille("candles_comptant_1h.jsonl") == ("candle_comptant", "REST_BACKFILL_COMPTANT_1H")
    assert CC.detecter_famille("candles_1h.jsonl") == ("candle", "REST_BACKFILL_1H"), "les contrats ne bougent pas"
    ligne = {"t_ms": 10 * H, "o": 1.0, "h": 2.0, "l": 0.5, "c": 1.5, "v": 10.0, "coin": "@107", "interval": "1h",
             "source": "REST_BACKFILL_COMPTANT_1H", "paire_contrat": "HYPE"}
    norm, decision, _raison = CC.certifier_record(ligne, famille="candle_comptant", source="REST_BACKFILL_COMPTANT_1H",
                                                  now_ms=10**13)
    assert norm is not None and decision != CC.QUARANTAINE and norm["coin"] == "@107" and norm["paire_contrat"] == "HYPE"
    assert CC.identite(norm, "candle_comptant") == ("candle_comptant", "@107", "1h", 10 * H)
    assert S._ts_primaire(norm, "candle_comptant") == 10 * H, "datée par son ouverture, comme une bougie"


def _ecrire_paires(racine: Path) -> None:
    chemin = racine / R.PAIRES
    chemin.parent.mkdir(parents=True)
    chemin.write_text(json.dumps([{"comptant": "@107", "contrat": "HYPE"}, {"comptant": "UDZ_USDC", "contrat": "2Z"},
                                  {"comptant": "@107", "contrat": "HYPE"}, {"comptant": "@142", "contrat": "BTC"}]),
                      encoding="utf-8")


def _poster(appels: list):
    def poster(coin: str, intervalle: str, a: int, b: int):
        appels.append((coin, a, b))
        debut = -(-a // H) * H
        return [{"t": t, "T": t + H - 1, "s": coin, "i": intervalle, "o": "1.0", "c": "1.1", "h": "1.2", "l": "0.9",
                 "v": "5.0", "n": 3} for t in range(debut, b, H)]
    return poster


def test_le_rattrapage_du_comptant_ecrit_a_part_et_ne_reprend_que_le_neuf(tmp_path: Path) -> None:
    _ecrire_paires(tmp_path)
    appels: list = []
    maintenant = 500_000 * H + 30 * 60_000                     # 2027 ; une bougie encore en cours n'est jamais écrite
    bilan = R.rattraper(tmp_path, now_ms=maintenant, poster=_poster(appels), dire=lambda _t: None, pause_s=0)
    assert [a[0] for a in appels] == ["@107", "@142"], "les noms natifs « @ » seulement, sans doublon"
    assert appels[0][1] == maintenant - R.PROFONDEUR * H, "jusqu'à 5 000 heures en arrière la première fois"
    lignes = [json.loads(x) for x in (tmp_path / R.SORTIE).read_text(encoding="utf-8").splitlines()]
    assert lignes and {x["coin"] for x in lignes} == {"@107", "@142"}
    assert all(x["source"] == "REST_BACKFILL_COMPTANT_1H" and x["interval"] == "1h" for x in lignes)
    assert {x["paire_contrat"] for x in lignes if x["coin"] == "@107"} == {"HYPE"}
    assert max(x["t_ms"] for x in lignes) == 499_999 * H, "la bougie ouverte à 500 000 h n'est pas close"
    assert bilan["bougies"] == len(lignes)
    appels.clear()
    R.rattraper(tmp_path, now_ms=maintenant + 2 * H, poster=_poster(appels), dire=lambda _t: None, pause_s=0)
    assert appels[0][1] == 500_000 * H, "reprise juste après la dernière bougie écrite"
    lignes2 = [json.loads(x) for x in (tmp_path / R.SORTIE).read_text(encoding="utf-8").splitlines()]
    assert len(lignes2) == len(lignes) + 4, "deux bougies neuves par paire, rien de réécrit"


def test_sans_liste_de_paires_le_rattrapage_du_comptant_ne_fait_rien(tmp_path: Path) -> None:
    bilan = R.rattraper(tmp_path, now_ms=1_000 * H, poster=_poster([]), dire=lambda _t: None, pause_s=0)
    assert bilan["paires"] == 0 and not (tmp_path / R.SORTIE).exists()
