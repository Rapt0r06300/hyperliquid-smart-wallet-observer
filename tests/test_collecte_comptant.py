"""Collecte EN DIRECT du comptant Hyperliquid (cotations + transactions), à part des contrats (4/12/2026).

Florent, le 4/12/2026 : « On ne peut pas le réparer avec rattrapage cmd via certification ? » — « Les cotations au
comptant » — « Oui ». Hyperliquid ne garde pas l'historique des prix acheteur/vendeur : la seule réparation durable est
de les ENREGISTRER en direct. Le collecteur de marché reçoit un mode « comptant » : noms vérifiés auprès de la liste
officielle des paires (un nom inconnu ferme toute la connexion), cotations et transactions dans des fichiers À PART, que
le Certificateur scelle dans leurs propres familles (jamais mêlées aux contrats).
"""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import collecter_market_lane as L  # noqa: E402
import sceller_coffre_local as S  # noqa: E402
from hl_observer.collection import univers_comptant as U  # noqa: E402
from hl_observer.datasets import coffre_certifie as CC  # noqa: E402

SPOT_META = {"tokens": [{"name": "USDC", "index": 0}, {"name": "PURR", "index": 1}, {"name": "HYPE", "index": 150},
                        {"name": "UBTC", "index": 197}],
             "universe": [{"name": "PURR/USDC", "tokens": [1, 0], "index": 0},
                          {"name": "@107", "tokens": [150, 0], "index": 107},
                          {"name": "@142", "tokens": [197, 0], "index": 142}]}


def test_la_liste_officielle_des_paires_au_comptant_se_lit_et_se_garde(tmp_path: Path) -> None:
    assert U.noms_depuis_spot_meta(SPOT_META) == {"PURR/USDC": "PURR", "@107": "HYPE", "@142": "UBTC"}
    appels = []

    def post(charge):
        appels.append(charge)
        return SPOT_META

    assert U.charger_univers_comptant(tmp_path, post=post, now=1000.0) == {"PURR/USDC", "@107", "@142"}
    assert U.charger_univers_comptant(tmp_path, post=post, now=1001.0) == {"PURR/USDC", "@107", "@142"}
    assert appels == [{"type": "spotMeta"}], "la deuxième lecture vient du cache"

    def panne(_charge):
        raise OSError("réseau coupé")

    assert U.charger_univers_comptant(tmp_path / "vide", post=panne, now=0.0) is None, "pas vérifiable : None, jamais vide"


def test_une_cotation_du_comptant_se_lit_comme_une_cotation_du_coffre() -> None:
    data = {"coin": "@107", "time": 1_000_000, "bbo": [{"px": "40.10", "sz": "5", "n": 2}, {"px": "40.12", "sz": "3", "n": 1}]}
    row = L.parser_bbo(data, recv_ms=1_000_050)
    assert row["coin"] == "@107" and (row["bid_px"], row["ask_px"]) == (40.10, 40.12)
    assert row["exchange_ts_ms"] == 1_000_000 and row["recv_wall_ts_ms"] == 1_000_050 and row["causal_observation"] is True
    assert row["schema_version"] == "hypersmart.copy_vault_bbo.v1" and row["marche"] == "comptant"
    assert L.parser_bbo({**data, "bbo": [None, {"px": "40.12", "sz": "3"}]}, recv_ms=1_000_050) is None, "un côté vide : rien"
    assert L.parser_bbo({**data, "bbo": [{"px": "40.13", "sz": "1"}, {"px": "40.12", "sz": "1"}]}, recv_ms=1) is None, "croisée"


def test_le_mode_comptant_ecrit_a_part_verifie_les_noms_au_comptant_et_suit_les_cotations() -> None:
    args = L.analyser(["--comptant"])
    reglages = L.reglages(args)
    assert reglages["coins_file"] == "config/comptant_coins.json" and reglages["bbo"] and not reglages["candle"]
    assert str(reglages["trades_out"]).replace("\\", "/").endswith("runtime/data/copy_vault_comptant_trades_lane.jsonl")
    assert str(reglages["bbo_out"]).replace("\\", "/").endswith("runtime/data/copy_vault_comptant_bbo_lane.jsonl")
    assert reglages["univers"] is U.charger_univers_comptant
    normal = L.reglages(L.analyser([]))
    assert normal["coins_file"] == L.DEFAULT_COINS_FILE and not normal["bbo"] and normal["candle"], "les contrats ne changent pas"
    assert str(normal["trades_out"]).replace("\\", "/").endswith("runtime/data/copy_vault_trades_lane.jsonl")


def test_le_certificateur_range_le_comptant_dans_ses_propres_familles() -> None:
    assert CC.detecter_famille("copy_vault_comptant_trades_lane.jsonl") == ("trades_comptant", "HYPERLIQUID_TRADES_WS")
    assert CC.detecter_famille("copy_vault_comptant_bbo_lane.jsonl") == ("bbo_comptant", "HYPERLIQUID_BBO_WS")
    assert CC.detecter_famille("copy_vault_trades_lane.jsonl")[0] == "trades_marche", "les contrats ne bougent pas"
    cotation = L.parser_bbo({"coin": "@107", "time": 10**12, "bbo": [{"px": "40.1", "sz": "5"}, {"px": "40.12", "sz": "3"}]},
                            recv_ms=10**12 + 40)
    norm, decision, _ = CC.certifier_record(cotation, famille="bbo_comptant", source="HYPERLIQUID_BBO_WS", now_ms=10**13)
    assert norm is not None and decision != CC.QUARANTAINE and CC.identite(norm, "bbo_comptant")[0] == "bbo_comptant"
    assert S._ts_primaire(norm, "bbo_comptant") == 10**12 + 40
    trade = L.parser_trade({"coin": "@107", "px": "40.11", "sz": "2", "time": 10**12, "side": "B", "tid": 7, "hash": "0x1"},
                           recv_ms=10**12 + 30)
    norm, decision, _ = CC.certifier_record(trade, famille="trades_comptant", source="HYPERLIQUID_TRADES_WS", now_ms=10**13)
    assert norm is not None and decision != CC.QUARANTAINE and CC.identite(norm, "trades_comptant")[0] == "trades_comptant"
    assert S._ts_primaire(norm, "trades_comptant") == 10**12


def test_l_explorateur_lance_aussi_la_lane_du_comptant(tmp_path: Path, monkeypatch) -> None:
    """La lane des contrats est lancée EXACTEMENT comme avant ; celle du comptant s'y ajoute (4/12/2026). Effet à la
    prochaine relance des collecteurs (le processus de l'explorateur garde son code en mémoire)."""
    import explorer_autonome as E

    lances = []

    class Faux:
        def __init__(self, commande, **_k):
            lances.append([str(c) for c in commande])

    monkeypatch.setattr(E.subprocess, "Popen", Faux)
    E._lancer_collecteurs(tmp_path, 1500)
    scripts = [(Path(c[2]).name, c[5:]) for c in lances]
    assert ("collecter_market_lane.py", []) in scripts, "les contrats : inchangés"
    assert ("collecter_market_lane.py", ["--comptant"]) in scripts
    assert ("collecter_explorer_lane.py", ["--toutes-actions"]) in scripts
