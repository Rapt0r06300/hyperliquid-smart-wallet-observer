"""« Aucun écran ne doit bug » (10/12/2026) : la vérification des ticks lancée à la main (`--budget-s 3600`) restait muette
une heure entière : la ligne de commande ne branchait pas l'avancement que ``verifier_store`` sait déjà donner."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))
sys.path.insert(0, str(RACINE / "tests"))

import verifier_store_ticks as V  # noqa: E402
from test_verifier_store_ticks import _shard  # noqa: E402


def test_la_ligne_de_commande_donne_l_avancement_avant_le_bilan(tmp_path, capsys):
    _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1-2.3.jsonl.gz")
    _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "ETH", "ticks.1-2.4.jsonl.gz")
    assert V.main(["--root", str(tmp_path), "--intervalle-progression-s", "0"]) == 0
    lignes = capsys.readouterr().out.splitlines()
    avancement = [ligne for ligne in lignes if ligne.startswith("[ticks] avancement")]
    assert len(avancement) == 2, lignes
    assert "2 dossier(s) fait(s)" in avancement[-1] and "anomalies 0" in avancement[-1]
    assert "hyperliquid_mainnet_readonly/bbo/ETH" in avancement[-1]
    assert lignes[-1].startswith("[ticks] 2/2 shard(s) OK")       # le bilan reste la dernière ligne


def test_par_defaut_l_avancement_est_espace(tmp_path, capsys):
    _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "BTC", "ticks.1-2.3.jsonl.gz")
    _shard(tmp_path, "hyperliquid_mainnet_readonly", "bbo", "ETH", "ticks.1-2.4.jsonl.gz")
    assert V.main(["--root", str(tmp_path)]) == 0
    avancement = [ligne for ligne in capsys.readouterr().out.splitlines() if ligne.startswith("[ticks] avancement")]
    assert len(avancement) == 1        # la première ligne tout de suite, puis au plus une toutes les 30 s
