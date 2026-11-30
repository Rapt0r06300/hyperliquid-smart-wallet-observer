"""Listes publiques : choix des comptes sans vaults ni teneurs de marché, décisions groupées, copie 6 min plus tard."""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import listes_publiques_hl as L  # noqa: E402


def _ligne(a, capital, roi, pnl, vlm):
    return {"ethAddress": a, "accountValue": str(capital), "windowPerformances": [["month", {"pnl": str(pnl), "roi": str(roi), "vlm": str(vlm)}]]}


def test_choix_des_comptes():
    lignes = [_ligne("0xA", 2e5, 0.5, 1e5, 1e6), _ligne("0xV", 2e5, 0.9, 1e5, 1e6), _ligne("0xP", 5e4, 0.8, 1e4, 1e5),
              _ligne("0xM", 2e5, 0.7, 1e5, 1e9), _ligne("0xB", 3e5, 900.0, 6e4, 1e6), _ligne("0xL", 3e5, 0.3, -1e3, 1e6),
              _ligne("0xZ", 4e5, 0.9, 3e5, 0.0)]
    c = L.choisir_comptes(lignes, vaults={"0xv"}, n=5)
    # vault, petit compte, teneur de marché, perdant et compte SANS échange écartés ; classement sur gain / capital
    # (0xA : 0,5 ; 0xB : 0,2), jamais sur le roi publié (900 pour 0xB, faussé par ses dépôts)
    assert [x["compte"] for x in c] == ["0xa", "0xb"]


def test_decisions_et_copie_six_minutes_plus_tard():
    f = [{"coin": "BTC", "dir": "Open Long", "time": 0}, {"coin": "BTC", "dir": "Open Long", "time": 120_000},
         {"coin": "BTC", "dir": "Close Long", "time": 200_000}, {"coin": "ETH", "dir": "Open Short", "time": 1_000_000},
         {"coin": "xyz:NVDA", "dir": "Open Long", "time": 0}]
    d = L.decisions(f)
    assert [(x["coin"], x["signe"], x["t"]) for x in d] == [("BTC", 1.0, 120_000), ("ETH", -1.0, 1_000_000)]
    pas = 300_000
    bougies = {"BTC": [(k * pas, (k + 1) * pas - 1, 100.0 if k < 10 else 101.0) for k in range(200)]}
    n = L.nets(d[:1], bougies, 4, frais_bps=0.0)
    assert len(n) == 1 and abs(n[0][1] - 100.0) < 1e-6             # entrée 6 min après (100), sortie 4 h après (101) : +100 bps


def test_telecharger_garde_le_brut_en_gzip_et_ne_refait_rien(tmp_path):
    appels = []
    p = L.telecharger(tmp_path, "2026-11-30", lire=lambda u: appels.append(u) or b'{"ok": 1}')
    assert len(appels) == 2 and json.loads(gzip.decompress(p["vaults"].read_bytes())) == {"ok": 1}
    L.telecharger(tmp_path, "2026-11-30", lire=lambda u: appels.append(u) or b"{}")
    assert len(appels) == 2
